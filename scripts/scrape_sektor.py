"""
Herhangi bir sektörün verisini gosom/google-maps-scraper (Docker) ile çeker ve
TARAMA DEVAM EDERKEN sonuçları periyodik olarak `places` tablosuna yükler --
böylece ayrı bir terminaldeki izle.py ilerlemeyi gerçek zamanlı gösterebilir.

Sektör önce scripts/sektor_ekle.py ile tanımlanmış olmalıdır.

Kurulum:
    pip install -r requirements.txt
    docker pull gosom/google-maps-scraper:latest-rod

Kullanım:
    python scripts/scrape_sektor.py guzellik_salonu
    python scripts/scrape_sektor.py dis_klinigi --yeniden
"""
import argparse
import os
import subprocess
import sys
import time

import psycopg2
import psycopg2.extras

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from csv_yukle import CsvKuyrukOkuyucu, satirlari_yukle  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")
SEKTOR = None  # main() icinde komut satirindan atanir
IMAJ = "gosom/google-maps-scraper:latest-rod"
OKUMA_ARALIGI_SN = 4


def calistir(cmd, **kw):
    print("  $", " ".join(cmd))
    return subprocess.run(cmd, check=True, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sektor", help="Sektör kodu (once sektor_ekle.py ile tanimlanmis olmali)")
    ap.add_argument("--yeniden", action="store_true", help="'tamam' gorevleri de tekrar cek")
    ap.add_argument("--depth", type=int, default=1)
    ap.add_argument("--exit-on-inactivity", default="3m")
    args = ap.parse_args()

    global SEKTOR
    SEKTOR = args.sektor

    # sektor tanimli mi kontrol et
    _kontrol = psycopg2.connect(**DB)
    with _kontrol.cursor() as _c:
        _c.execute("SELECT ad FROM sektorler WHERE sektor=%s", (SEKTOR,))
        _r = _c.fetchone()
        if not _r:
            _kontrol.close()
            sys.exit(f"HATA: '{SEKTOR}' sektorler tablosunda tanimli degil.\n"
                     f"Once calistir: python scripts\\sektor_ekle.py {SEKTOR}")
        print(f"Sektör: {_r[0]} ({SEKTOR})")
        _c.execute("SELECT count(*) FROM scrape_gorevleri WHERE sektor=%s AND durum!='tamam'", (SEKTOR,))
        print(f"Bekleyen görev: {_c.fetchone()[0]}")
    _kontrol.close()

    print(f"[1/3] Sorgu dosyası üretiliyor ({SEKTOR}) ...")
    uret_cmd = [sys.executable, os.path.join(BASE, "scripts", "gorev_dosyasi_uret.py"), SEKTOR]
    if args.yeniden:
        uret_cmd.append("--yeniden")
    calistir(uret_cmd)

    sorgu_dosyasi = os.path.join(BASE, "queries", f"{SEKTOR}.txt")
    if not os.path.exists(sorgu_dosyasi):
        print("İşlenecek görev yok, çıkılıyor.")
        return

    cikti_klasoru = os.path.join(BASE, "gmaps-output", SEKTOR)
    os.makedirs(cikti_klasoru, exist_ok=True)
    sonuc_csv = os.path.join(cikti_klasoru, "results.csv")
    if os.path.exists(sonuc_csv):
        os.remove(sonuc_csv)

    conn = psycopg2.connect(**DB)
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE scrape_gorevleri
               SET durum='calisiyor', baslangic=now(), bitis=NULL, hata_mesaji=NULL
               WHERE sektor=%s AND durum != 'tamam'""",
            (SEKTOR,),
        )
    conn.commit()

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT id, ilce, sorgu FROM scrape_gorevleri WHERE sektor=%s", (SEKTOR,))
        gorev_map = {r["id"]: (r["ilce"], r["sorgu"]) for r in cur.fetchall()}

    print(f"\n[2/3] {IMAJ} arka planda başlatılıyor ({SEKTOR}) ...")
    docker_cmd = [
        "docker", "run", "--rm", "--name", f"scrape_{SEKTOR}",
        "-v", f"{sorgu_dosyasi}:/queries.txt:ro",
        "-v", f"{cikti_klasoru}:/out",
        IMAJ,
        "-input", "/queries.txt",
        "-results", "/out/results.csv",
        "-depth", str(args.depth),
        "-exit-on-inactivity", args.exit_on_inactivity,
    ]
    print("  $", " ".join(docker_cmd))
    proc = subprocess.Popen(docker_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    print("Tarama arka planda çalışıyor. İlerlemeyi izlemek için ayrı bir terminalde:")
    print(f"    python scripts\\izle.py --sektor {SEKTOR}\n")

    okuyucu = CsvKuyrukOkuyucu(sonuc_csv)
    toplam_yuklenen = 0
    tum_gorevler = {}

    try:
        while proc.poll() is None:
            yeni = okuyucu.yeni_satirlari_al()
            if yeni:
                n, gorev_sayaci = satirlari_yukle(conn, SEKTOR, yeni, gorev_map)
                toplam_yuklenen += n
                for gid, s in gorev_sayaci.items():
                    tum_gorevler.setdefault(gid, {"toplam": 0, "yeni": 0})
                    tum_gorevler[gid]["toplam"] += s["toplam"]
                    tum_gorevler[gid]["yeni"] += s["yeni"]
                print(f"  [{time.strftime('%H:%M:%S')}] +{n} kayıt yüklendi (toplam {toplam_yuklenen})")
            time.sleep(OKUMA_ARALIGI_SN)
    except KeyboardInterrupt:
        print("\nDurduruluyor, container'ı da durduruyorum ...")
        subprocess.run(["docker", "stop", f"scrape_{SEKTOR}"], capture_output=True)
        proc.wait()

    yeni = okuyucu.yeni_satirlari_al()
    if yeni:
        n, gorev_sayaci = satirlari_yukle(conn, SEKTOR, yeni, gorev_map)
        toplam_yuklenen += n
        for gid, s in gorev_sayaci.items():
            tum_gorevler.setdefault(gid, {"toplam": 0, "yeni": 0})
            tum_gorevler[gid]["toplam"] += s["toplam"]
            tum_gorevler[gid]["yeni"] += s["yeni"]

    donus_kodu = proc.returncode
    with conn.cursor() as cur:
        for gid, s in tum_gorevler.items():
            cur.execute(
                "UPDATE scrape_gorevleri SET durum='tamam', cekilen_adet=%s, yeni_adet=%s, bitis=now() WHERE id=%s",
                (s["toplam"], s["yeni"], gid),
            )
        cur.execute(
            "UPDATE scrape_gorevleri SET durum='tamam', cekilen_adet=0, yeni_adet=0, bitis=now() WHERE sektor=%s AND durum='calisiyor'",
            (SEKTOR,),
        )
    conn.commit()

    cur = conn.cursor()
    cur.execute("SELECT fn_place_hex_guncelle()")
    eklenen = cur.fetchone()[0]
    conn.commit()
    conn.close()

    print(f"\n[3/3] Bitti (docker çıkış kodu: {donus_kodu}). Toplam {toplam_yuklenen} kayıt yüklendi.")
    print(f"place_hex güncellendi: {eklenen} yeni eşleme")
    if donus_kodu != 0:
        print("UYARI: docker container hata koduyla çıktı; yukarıdaki terminal çıktısını (docker logs) kontrol et.")
    print(f"Skorları üretmek için: python scripts\\hesapla_skor.py {SEKTOR}")


if __name__ == "__main__":
    main()
