"""
scrape_gorevleri kuyruğundaki bekleyen görevlerden gosom/google-maps-scraper
için bir input dosyası üretir. Her satıra görevin id'sini özel input-id
olarak gömer (#!#123), böylece sonuç JSON'undaki input_id alanından hangi
(sektor, ilçe, sorgu) görevin sonucu olduğunu kesin olarak eşleyebiliriz.

Kullanım:
    python scripts/gorev_dosyasi_uret.py dis_klinigi
    python scripts/gorev_dosyasi_uret.py dis_klinigi --yeniden   # 'tamam' olanlari da dahil et
"""
import argparse
import os

import psycopg2

DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")
QUERIES_DIR = os.path.join(os.path.dirname(__file__), "..", "queries")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sektor")
    ap.add_argument("--yeniden", action="store_true", help="'tamam' gorevleri de dosyaya dahil et")
    args = ap.parse_args()

    conn = psycopg2.connect(**DB)
    cur = conn.cursor()
    durum_filtre = "TRUE" if args.yeniden else "durum != 'tamam'"
    cur.execute(f"""
        SELECT id, ilce, sorgu FROM scrape_gorevleri
        WHERE sektor=%s AND {durum_filtre} ORDER BY id""", (args.sektor,))
    gorevler = cur.fetchall()
    conn.close()

    if not gorevler:
        print("İşlenecek görev yok (hepsi 'tamam' olabilir; --yeniden ile tekrar üretebilirsin).")
        return

    os.makedirs(QUERIES_DIR, exist_ok=True)
    yol = os.path.join(QUERIES_DIR, f"{args.sektor}.txt")
    with open(yol, "w", encoding="utf-8") as f:
        for gorev_id, ilce, sorgu in gorevler:
            f.write(f"{sorgu} {ilce} İstanbul #!#{gorev_id}\n")

    print(f"{len(gorevler)} satır yazıldı: {yol}")


if __name__ == "__main__":
    main()
