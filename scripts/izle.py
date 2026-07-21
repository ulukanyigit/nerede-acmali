"""
Scraping ilerlemesini terminalde canlı izleme paneli.

Kullanım:
    python scripts/izle.py                      # dis_klinigi, 5 sn'de bir yenile
    python scripts/izle.py --sektor dis_klinigi --aralik 10
    python scripts/izle.py --once                # tek seferlik, dongude kalmadan yazdir
"""
import argparse
import os
import subprocess
import time

import psycopg2
import psycopg2.extras

DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")


def temizle():
    os.system("cls" if os.name == "nt" else "clear")


def aktif_container(sektor: str) -> str:
    """docker ps ile calisan scrape container'ini ve suresini gosterir (yoksa bos donderir)."""
    try:
        cikti = subprocess.run(
            ["docker", "ps", "--filter", f"name=scrape_{sektor}", "--format", "{{.Names}}\t{{.Status}}"],
            capture_output=True, text=True, timeout=3,
        ).stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    return cikti


def poi_gorevi_mi(conn, sektor: str) -> bool:
    """Bu anahtar bir talep-POI toplama isi mi (demand_pois), yoksa isletme sektoru mu (places)?"""
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM sektorler WHERE sektor=%s", (sektor,))
        return cur.fetchone() is None


def panel_yazdir(conn, sektor: str):
    poi_modu = poi_gorevi_mi(conn, sektor)

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        if poi_modu:
            # POI toplama: demand_pois tablosuna yazilir, scraped_at kolonu yok
            cur.execute("""
                SELECT DISTINCT sorgu FROM scrape_gorevleri WHERE sektor=%s""", (sektor,))
            sorgular = [r["sorgu"] for r in cur.fetchall()]
            cur.execute("""
                SELECT d.district AS ilce, count(*) kayit
                FROM demand_pois d
                WHERE d.query = ANY(%s) AND d.district IS NOT NULL
                GROUP BY d.district ORDER BY d.district""", (sorgular,))
            ilceler = cur.fetchall()

            cur.execute("""
                SELECT category, count(*) n FROM demand_pois
                WHERE query = ANY(%s) GROUP BY category ORDER BY n DESC""", (sorgular,))
            kirilim = cur.fetchall()

            cur.execute("SELECT count(*) n FROM demand_pois WHERE query = ANY(%s)", (sorgular,))
            toplam = cur.fetchone()["n"]
        else:
            cur.execute("""
                SELECT district AS ilce, count(*) kayit, max(scraped_at) son
                FROM places WHERE sektor=%s AND district IS NOT NULL
                GROUP BY district ORDER BY district""", (sektor,))
            ilceler = cur.fetchall()
            kirilim = []
            cur.execute("SELECT count(*) n FROM places WHERE sektor=%s", (sektor,))
            toplam = cur.fetchone()["n"]

        cur.execute("""
            SELECT count(*) FILTER (WHERE durum='tamam') tamam, count(*) top
            FROM scrape_gorevleri WHERE sektor=%s""", (sektor,))
        gorev = cur.fetchone()

        cur.execute("""
            SELECT ilce, sorgu, hata_mesaji FROM scrape_gorevleri
            WHERE sektor=%s AND durum='hata' ORDER BY bitis DESC LIMIT 5""", (sektor,))
        hatalar = cur.fetchall()

    etiket = "POI" if poi_modu else "kayıt"
    print(f"═══ TARAMA DURUMU {time.strftime('%H:%M:%S')} ({sektor.upper()}) ═══\n")

    for r in ilceler:
        if poi_modu:
            print(f"{r['ilce']:<16}{r['kayit']:>5} {etiket}")
        else:
            son = r["son"].strftime("%H:%M:%S") if r["son"] else "-"
            print(f"{r['ilce']:<16}{r['kayit']:>5} {etiket}    ({son})")

    print("-" * 40)
    print(f"{'TOPLAM':<16}{toplam:>5} {etiket}")

    if kirilim:
        print("\nKategori kırılımı:")
        for k in kirilim:
            print(f"  {k['category']:<14}{k['n']:>5}")

    print(f"\nGörev: {gorev['tamam']}/{gorev['top']} tamam")

    if hatalar:
        print("\nSon hatalar:")
        for h in hatalar:
            print(f"  · {h['ilce']} / {h['sorgu']}: {(h['hata_mesaji'] or '')[:80]}")

    aktif = aktif_container(sektor)
    print(f"\nAktif: {aktif if aktif else '(çalışan container yok)'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sektor", default="dis_klinigi", help="Sektör veya POI görev anahtarı (örn. poi_okul)")
    ap.add_argument("--aralik", type=int, default=5, help="Yenileme aralığı (saniye)")
    ap.add_argument("--once", action="store_true", help="Tek seferlik yazdır, döngüye girme")
    args = ap.parse_args()

    conn = psycopg2.connect(**DB)
    try:
        if args.once:
            panel_yazdir(conn, args.sektor)
            return
        while True:
            temizle()
            panel_yazdir(conn, args.sektor)
            print(f"\n({args.aralik} sn'de bir yenilenir · çıkmak için Ctrl+C)")
            time.sleep(args.aralik)
    except KeyboardInterrupt:
        print("\nİzleme durduruldu.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
