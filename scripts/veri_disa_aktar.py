"""
Toplanan tüm veriyi JSON olarak `veri/` klasörüne aktarır (GitHub'da yayınlamak için).

İki katman üretir:
  veri/ham/        — tam kayıtlar (popular_times, about, open_hours dahil), .json.gz
  veri/analiz/     — hafif sürüm (skorlama için gereken alanlar), düz .json
  veri/geojson/    — harita üzerinde doğrudan açılabilir GeoJSON'lar

Ham veri sıkıştırılır çünkü `about` ve `popular_times` alanları çok yer kaplar
(tek başına ~25 MB); analiz sürümü bunları dışarıda bırakır.

Kullanım:
    python scripts/veri_disa_aktar.py
    python scripts/veri_disa_aktar.py --sadece analiz
"""
import argparse
import gzip
import json
import os
from datetime import datetime, date
from decimal import Decimal

import psycopg2
import psycopg2.extras

DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERI = os.path.join(BASE, "veri")

SEKTORLER = ["kafe_restoran", "dis_klinigi", "guzellik_salonu", "kirtasiye"]


def json_donustur(o):
    """Decimal / datetime gibi tipleri JSON'a çevirir."""
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    raise TypeError(f"JSON'a çevrilemeyen tip: {type(o)}")


def yaz(veri, yol, sikistir=False):
    """JSON yazar. sikistir=True ise .gz olarak. Buyuk dosyalarda okunabilirlik
    yerine boyut tercih edilir (bosluksuz ayirici)."""
    os.makedirs(os.path.dirname(yol), exist_ok=True)
    # 5000+ kayitli dosyalarda girinti boyutu 20 katina cikarabiliyor
    kompakt = sikistir or len(veri) > 5000
    metin = json.dumps(veri, ensure_ascii=False, default=json_donustur,
                       separators=(",", ":") if kompakt else None,
                       indent=None if kompakt else 1)
    if sikistir:
        with gzip.open(yol, "wt", encoding="utf-8") as f:
            f.write(metin)
    else:
        with open(yol, "w", encoding="utf-8") as f:
            f.write(metin)
    mb = os.path.getsize(yol) / 1024 / 1024
    print(f"  {os.path.relpath(yol, BASE):<52} {len(veri):>6} kayıt  {mb:.1f} MB")


def sorgula(cur, sql, params=None):
    cur.execute(sql, params or ())
    return [dict(r) for r in cur.fetchall()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sadece", choices=["ham", "analiz", "geojson"], default=None)
    args = ap.parse_args()

    conn = psycopg2.connect(**DB)
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    hepsi = args.sadece is None

    # ---------------- HAM VERİ (sıkıştırılmış) ----------------
    if hepsi or args.sadece == "ham":
        print("\n=== HAM VERİ (.json.gz) ===")
        for sek in SEKTORLER:
            kayitlar = sorgula(cur, """
                SELECT place_id, cid, title, category, categories, address, district,
                       postal_code, phone, website, review_rating, review_count,
                       reviews_per_rating, price_range, status, open_hours, popular_times,
                       about, latitude, longitude, input_query, scraped_at
                FROM places WHERE sektor = %s ORDER BY place_id""", (sek,))
            yaz(kayitlar, os.path.join(VERI, "ham", f"isletmeler_{sek}.json.gz"), sikistir=True)

        poiler = sorgula(cur, """
            SELECT place_id, name, category, raw_category, query, address, district,
                   review_rating, review_count,
                   ST_Y(geom) AS latitude, ST_X(geom) AS longitude
            FROM demand_pois ORDER BY category, place_id""")
        yaz(poiler, os.path.join(VERI, "ham", "talep_poi.json.gz"), sikistir=True)

    # ---------------- ANALİZ VERİSİ (hafif) ----------------
    if hepsi or args.sadece == "analiz":
        print("\n=== ANALİZ VERİSİ (.json) ===")
        for sek in SEKTORLER:
            kayitlar = sorgula(cur, """
                SELECT place_id, title, category, district, review_rating, review_count,
                       price_range, latitude, longitude
                FROM places WHERE sektor = %s ORDER BY place_id""", (sek,))
            yaz(kayitlar, os.path.join(VERI, "analiz", f"isletmeler_{sek}.json"))

            skorlar = sorgula(cur, """
                SELECT hex_id, ilce, mahalle, toplam_skor,
                       s_rekabet_yogunluk, s_rekabet_kalite, s_talep, s_erisim,
                       yerel_mekan, poi_sayisi, hex_nufus, istasyon_m, istasyon_tipi
                FROM score_grid WHERE sektor = %s AND toplam_skor > 0
                ORDER BY toplam_skor DESC""", (sek,))
            yaz(skorlar, os.path.join(VERI, "analiz", f"skorlar_{sek}.json.gz"), sikistir=True)

        poiler = sorgula(cur, """
            SELECT place_id, name, category, district, review_rating, review_count,
                   ST_Y(geom) AS latitude, ST_X(geom) AS longitude
            FROM demand_pois ORDER BY category, place_id""")
        yaz(poiler, os.path.join(VERI, "analiz", "talep_poi.json"))

        # sektör parametreleri: metodolojinin kendisi
        sektorler = sorgula(cur, "SELECT * FROM sektorler ORDER BY sektor")
        yaz(sektorler, os.path.join(VERI, "analiz", "sektor_parametreleri.json"))

        # ilçe özetleri
        ozet = sorgula(cur, """
            SELECT sektor, ilce,
                   round(avg(toplam_skor), 1) AS ortalama_skor,
                   max(toplam_skor) AS en_yuksek_skor,
                   count(*) FILTER (WHERE toplam_skor >= 70) AS yuksek_skorlu_hex,
                   sum(yerel_mekan) AS toplam_rakip
            FROM score_grid GROUP BY sektor, ilce ORDER BY sektor, ortalama_skor DESC""")
        yaz(ozet, os.path.join(VERI, "analiz", "ilce_ozetleri.json"))

    # ---------------- GEOJSON ----------------
    if hepsi or args.sadece == "geojson":
        print("\n=== GEOJSON ===")
        for sek in SEKTORLER:
            satirlar = sorgula(cur, """
                SELECT ST_AsGeoJSON(geom) AS g,
                       json_build_object('place_id', place_id, 'title', title,
                         'category', category, 'district', district,
                         'review_rating', review_rating, 'review_count', review_count)::text AS p
                FROM places WHERE sektor = %s""", (sek,))
            fc = {"type": "FeatureCollection", "features": [
                {"type": "Feature", "geometry": json.loads(r["g"]), "properties": json.loads(r["p"])}
                for r in satirlar]}
            yol = os.path.join(VERI, "geojson", f"isletmeler_{sek}.geojson")
            os.makedirs(os.path.dirname(yol), exist_ok=True)
            with open(yol, "w", encoding="utf-8") as f:
                json.dump(fc, f, ensure_ascii=False, separators=(",", ":"))
            print(f"  {os.path.relpath(yol, BASE):<52} {len(fc['features']):>6} kayıt  "
                  f"{os.path.getsize(yol)/1024/1024:.1f} MB")

            # skor hex'leri: sadece anlamlı olanlar (p75 üstü), yoksa dosya çok büyür
            satirlar = sorgula(cur, """
                SELECT ST_AsGeoJSON(g.geom) AS g,
                       json_build_object('hex_id', s.hex_id, 'ilce', s.ilce, 'mahalle', s.mahalle,
                         'skor', s.toplam_skor, 'rekabet_yogunluk', s.s_rekabet_yogunluk,
                         'rekabet_kalite', s.s_rekabet_kalite, 'talep', s.s_talep,
                         'erisim', s.s_erisim, 'rakip_sayisi', s.yerel_mekan)::text AS p
                FROM score_grid s JOIN hex_grid g USING (hex_id)
                WHERE s.sektor = %s AND s.toplam_skor >= (
                    SELECT percentile_cont(0.75) WITHIN GROUP (ORDER BY toplam_skor)
                    FROM score_grid WHERE sektor = %s)""", (sek, sek))
            fc = {"type": "FeatureCollection", "features": [
                {"type": "Feature", "geometry": json.loads(r["g"]), "properties": json.loads(r["p"])}
                for r in satirlar]}
            yol = os.path.join(VERI, "geojson", f"firsat_hex_{sek}.geojson")
            with open(yol, "w", encoding="utf-8") as f:
                json.dump(fc, f, ensure_ascii=False, separators=(",", ":"))
            print(f"  {os.path.relpath(yol, BASE):<52} {len(fc['features']):>6} kayıt  "
                  f"{os.path.getsize(yol)/1024/1024:.1f} MB")

    conn.close()

    # klasör toplamları
    print("\n=== TOPLAM ===")
    for alt in ("ham", "analiz", "geojson"):
        d = os.path.join(VERI, alt)
        if not os.path.isdir(d):
            continue
        toplam = sum(os.path.getsize(os.path.join(d, f)) for f in os.listdir(d))
        print(f"  veri/{alt:<10} {toplam/1024/1024:>7.1f} MB")


if __name__ == "__main__":
    main()
