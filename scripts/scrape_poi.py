"""
Talep POI'lerini (okul, hastane, AVM vb.) gosom/google-maps-scraper ile çeker ve
`demand_pois` tablosuna yükler. İşletme/rakip verisi için scrape_sektor.py kullanılır;
bu script talep tarafı içindir.

Görev kuyruğu `scrape_gorevleri` tablosunda sektor='poi_okul' gibi bir anahtarla tutulur.

Kullanım:
    python scripts/scrape_poi.py poi_okul
    python scripts/scrape_poi.py poi_okul --depth 5
"""
import argparse
import os
import subprocess
import sys
import time

import psycopg2
import psycopg2.extras

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from poi_yukle import CsvKuyrukOkuyucu, satirlari_yukle, SORGU_KATEGORI  # noqa: E402

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")
IMAJ = "gosom/google-maps-scraper:latest-rod"
OKUMA_ARALIGI_SN = 4
POI_ANAHTAR = None


def calistir(cmd, **kw):
    print("  $", " ".join(cmd))
    return subprocess.run(cmd, check=True, **kw)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("anahtar", help="POI görev anahtarı (örn. poi_okul)")
    ap.add_argument("--yeniden", action="store_true")
    ap.add_argument("--depth", type=int, default=5)
    ap.add_argument("--exit-on-inactivity", default="3m")
    args = ap.parse_args()

    global POI_ANAHTAR
    POI_ANAHTAR = args.anahtar

    conn = psycopg2.connect(**DB)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT count(*) n FROM scrape_gorevleri WHERE sektor=%s", (POI_ANAHTAR,))
        if cur.fetchone()["n"] == 0:
            conn.close()
            sys.exit(f"HATA: '{POI_ANAHTAR}' icin gorev kuyrugunda kayit yok.")
        cur.execute("SELECT count(*) n FROM scrape_gorevleri WHERE sektor=%s AND durum!='tamam'", (POI_ANAHTAR,))
        print(f"POI görevi: {POI_ANAHTAR} · bekleyen {cur.fetchone()['n']}")
        cur.execute("SELECT DISTINCT sorgu FROM scrape_gorevleri WHERE sektor=%s", (POI_ANAHTAR,))
        sorgular = [r["sorgu"] for r in cur.fetchall()]
        taninmayan = [s for s in sorgular if s not in SORGU_KATEGORI]
        if taninmayan:
            conn.close()
            sys.exit(f"HATA: poi_yukle.py > SORGU_KATEGORI icinde tanimsiz sorgular: {taninmayan}")

    # 1) sorgu dosyasi
    print(f"\n[1/3] Sorgu dosyası üretiliyor ({POI_ANAHTAR}) ...")
    uret_cmd = [sys.executable, os.path.join(BASE, "scripts", "gorev_dosyasi_uret.py"), POI_ANAHTAR]
    if args.yeniden:
        uret_cmd.append("--yeniden")
    calistir(uret_cmd)

    sorgu_dosyasi = os.path.join(BASE, "queries", f"{POI_ANAHTAR}.txt")
    if not os.path.exists(sorgu_dosyasi):
        print("İşlenecek görev yok, çıkılıyor.")
        conn.close()
        return

    cikti_klasoru = os.path.join(BASE, "gmaps-output", POI_ANAHTAR)
    os.makedirs(cikti_klasoru, exist_ok=True)
    sonuc_csv = os.path.join(cikti_klasoru, "results.csv")
    if os.path.exists(sonuc_csv):
        os.remove(sonuc_csv)

    with conn.cursor() as cur:
        cur.execute("""UPDATE scrape_gorevleri SET durum='calisiyor', baslangic=now(),
            bitis=NULL, hata_mesaji=NULL WHERE sektor=%s AND durum!='tamam'""", (POI_ANAHTAR,))
    conn.commit()

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT id, ilce, sorgu FROM scrape_gorevleri WHERE sektor=%s", (POI_ANAHTAR,))
        gorev_map = {r["id"]: (r["ilce"], r["sorgu"]) for r in cur.fetchall()}

    # 2) docker
    print(f"\n[2/3] {IMAJ} arka planda başlatılıyor ...")
    docker_cmd = [
        "docker", "run", "--rm", "--name", f"scrape_{POI_ANAHTAR}",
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
    print(f"\nTarama arka planda çalışıyor. İzlemek için ayrı terminalde:")
    print(f"    python scripts\\izle.py --sektor {POI_ANAHTAR}\n")

    okuyucu = CsvKuyrukOkuyucu(sonuc_csv)
    toplam = 0
    tum_gorevler = {}

    def yeni_oku():
        nonlocal toplam
        satirlar = okuyucu.yeni_satirlari_al()
        if not satirlar:
            return
        n, sayac = satirlari_yukle(conn, satirlar, gorev_map)
        toplam += n
        for gid, s in sayac.items():
            tum_gorevler.setdefault(gid, {"toplam": 0, "yeni": 0})
            tum_gorevler[gid]["toplam"] += s["toplam"]
            tum_gorevler[gid]["yeni"] += s["yeni"]
        if n:
            print(f"  [{time.strftime('%H:%M:%S')}] +{n} POI yüklendi (toplam {toplam})")

    try:
        while proc.poll() is None:
            yeni_oku()
            time.sleep(OKUMA_ARALIGI_SN)
    except KeyboardInterrupt:
        print("\nDurduruluyor ...")
        subprocess.run(["docker", "stop", f"scrape_{POI_ANAHTAR}"], capture_output=True)
        proc.wait()
    yeni_oku()

    with conn.cursor() as cur:
        for gid, s in tum_gorevler.items():
            cur.execute("""UPDATE scrape_gorevleri SET durum='tamam', cekilen_adet=%s,
                yeni_adet=%s, bitis=now() WHERE id=%s""", (s["toplam"], s["yeni"], gid))
        cur.execute("""UPDATE scrape_gorevleri SET durum='tamam', cekilen_adet=0, yeni_adet=0,
            bitis=now() WHERE sektor=%s AND durum='calisiyor'""", (POI_ANAHTAR,))
    conn.commit()

    with conn.cursor() as cur:
        cur.execute("SELECT category, count(*) FROM demand_pois GROUP BY category ORDER BY count(*) DESC")
        dagilim = cur.fetchall()
    conn.close()

    print(f"\n[3/3] Bitti (docker çıkış kodu: {proc.returncode}). Toplam {toplam} POI yüklendi.")
    print("\ndemand_pois kategori dağılımı:")
    for k, n in dagilim:
        print(f"  {k:<16}{n}")
    print("\nSkorları etkilemesi için ilgili sektörlerin skorunu yeniden hesapla:")
    print("    python scripts\\hesapla_skor.py <sektor>")


if __name__ == "__main__":
    main()
