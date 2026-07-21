"""
Verilen sektör için score_grid'i (yeniden) hesaplar.
Kullanım: python scripts/hesapla_skor.py dis_klinigi
"""
import sys
import time

import psycopg2

DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Kullanım: python scripts/hesapla_skor.py <sektor_kodu>")
    sektor = sys.argv[1]

    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    cur = conn.cursor()
    t0 = time.time()
    cur.execute("SELECT fn_hesapla_skor(%s)", (sektor,))
    n = cur.fetchone()[0]
    cur.execute(
        "SELECT count(*), round(avg(toplam_skor),1), max(toplam_skor) FROM score_grid WHERE sektor=%s",
        (sektor,),
    )
    ozet = cur.fetchone()
    print(f"{sektor}: {n} hex hesaplandı ({time.time()-t0:.1f}s)")
    print(f"  toplam hex={ozet[0]} · ortalama skor={ozet[1]} · en yüksek={ozet[2]}")
    conn.close()
