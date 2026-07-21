"""
gosom/google-maps-scraper'ın gerçek JSON Lines çıktısını (her satır bir JSON
nesnesi) `places` tablosuna yükler. Bu format resmi dokümandan biraz farklı:
  - adres bilgisi `complete_address` altında iç içe bir obje (borough/street/
    city/postal_code/state/country), düz metin değil
  - website alanı `web_site` olarak geçiyor (dokümanda `website`)
  - longitude alanı `longtitude` olarak geçiyor (kaynaktaki yazım hatası)

Kullanım:
    python scripts/yukle_json_lines.py dis_klinigi "C:\\yol\\results.json"
"""
import argparse
import json
import sys

import psycopg2
import psycopg2.extras

DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")

UPSERT_SQL = """
INSERT INTO places (
  place_id, cid, title, category, categories, address, district,
  phone, website, review_rating, review_count, reviews_per_rating, price_range,
  status, open_hours, popular_times, about, latitude, longitude,
  geom, geom_tm30, input_query, scraped_at, sektor
) VALUES (
  %(place_id)s, %(cid)s, %(title)s, %(category)s, %(categories)s::jsonb, %(address)s, %(district)s,
  %(phone)s, %(website)s, %(review_rating)s, %(review_count)s, %(reviews_per_rating)s::jsonb,
  %(price_range)s, %(status)s, %(open_hours)s::jsonb, %(popular_times)s::jsonb, %(about)s::jsonb,
  %(latitude)s, %(longitude)s,
  ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326),
  ST_Transform(ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326), 5254),
  %(input_query)s, now(), %(sektor)s
)
ON CONFLICT (place_id) DO UPDATE SET
  categories = (
    SELECT jsonb_agg(DISTINCT v) FROM jsonb_array_elements(
      COALESCE(places.categories, '[]'::jsonb) || COALESCE(EXCLUDED.categories, '[]'::jsonb)
    ) v
  ),
  review_rating = EXCLUDED.review_rating,
  review_count = EXCLUDED.review_count,
  reviews_per_rating = EXCLUDED.reviews_per_rating,
  status = EXCLUDED.status,
  scraped_at = EXCLUDED.scraped_at
"""


def adres_metni(adr):
    """complete_address ic ice objesini tek satir okunabilir adrese cevirir."""
    if not adr:
        return None
    if isinstance(adr, str):
        return adr or None
    parcalar = [adr.get("street"), adr.get("borough"), adr.get("city"),
                adr.get("state"), adr.get("country")]
    parcalar = [p for p in parcalar if p]
    return ", ".join(parcalar) if parcalar else None


def satiri_esle(raw, sektor, ilce_fallback, input_query):
    lat, lng = raw.get("latitude"), raw.get("longtitude")  # kaynakta 'longtitude' (typo)
    place_id = raw.get("place_id")
    if lat is None or lng is None or not place_id:
        return None

    kategori = raw.get("category") or None
    kategoriler = raw.get("categories") or ([kategori] if kategori else [])
    adr = raw.get("complete_address") or raw.get("address")
    gercek_ilce = adr.get("city") if isinstance(adr, dict) else None

    return dict(
        place_id=place_id,
        cid=raw.get("cid") or None,
        title=raw.get("title") or "",
        category=kategori,
        categories=json.dumps(kategoriler),
        address=adres_metni(adr),
        district=gercek_ilce or ilce_fallback,
        phone=raw.get("phone") or None,
        website=raw.get("web_site") or raw.get("website") or None,
        review_rating=raw.get("review_rating"),
        review_count=int(raw.get("review_count") or 0),
        reviews_per_rating=json.dumps(raw["reviews_per_rating"]) if raw.get("reviews_per_rating") else None,
        price_range=raw.get("price_range") or None,
        status=raw.get("status") or None,
        open_hours=json.dumps(raw["open_hours"]) if raw.get("open_hours") else None,
        popular_times=json.dumps(raw["popular_times"]) if raw.get("popular_times") else None,
        about=json.dumps(raw["about"]) if raw.get("about") else None,
        latitude=lat,
        longitude=lng,
        input_query=input_query,
        sektor=sektor,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sektor")
    ap.add_argument("dosya_yolu")
    args = ap.parse_args()

    conn = psycopg2.connect(**DB)
    cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cur.execute("SELECT id, ilce, sorgu FROM scrape_gorevleri WHERE sektor=%s", (args.sektor,))
    gorev_map = {r["id"]: (r["ilce"], r["sorgu"]) for r in cur.fetchall()}

    gorev_sayaci = {}
    esiz = set()
    okunan = 0

    with open(args.dosya_yolu, "r", encoding="utf-8") as f:
        for satir in f:
            satir = satir.strip()
            if not satir:
                continue
            okunan += 1
            raw = json.loads(satir)

            gorev_id = None
            if raw.get("input_id"):
                try:
                    gorev_id = int(raw["input_id"])
                except (ValueError, TypeError):
                    gorev_id = None
            ilce, sorgu = gorev_map.get(gorev_id, (None, None))
            tam_sorgu = f"{sorgu} {ilce} İstanbul" if sorgu else raw.get("input_id", "")

            row = satiri_esle(raw, args.sektor, ilce, tam_sorgu)
            if not row:
                continue
            cur.execute(UPSERT_SQL, row)
            esiz.add(row["place_id"])

            if gorev_id is not None:
                s = gorev_sayaci.setdefault(gorev_id, {"toplam": 0, "yeni": 0})
                s["toplam"] += 1
                if cur.rowcount:
                    s["yeni"] += 1

    for gorev_id, s in gorev_sayaci.items():
        cur.execute("""
            UPDATE scrape_gorevleri SET durum='tamam', cekilen_adet=%s, yeni_adet=%s, bitis=now()
            WHERE id=%s""", (s["toplam"], s["yeni"], gorev_id))

    conn.commit()
    print(f"{okunan} satır okundu, {len(esiz)} tekil mekan yüklendi, {len(gorev_sayaci)} görev 'tamam' işaretlendi")

    cur.execute("SELECT fn_place_hex_guncelle()")
    eklenen = cur.fetchone()["fn_place_hex_guncelle"]
    conn.commit()
    print(f"place_hex güncellendi: {eklenen} yeni eşleme")
    conn.close()


if __name__ == "__main__":
    main()
