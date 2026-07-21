"""
gosom/google-maps-scraper'ın CSV çıktısını `places` tablosuna yükleyen ortak mantık.
Hem tek seferlik toplu yükleme hem de tarama devam ederken artımlı (incremental)
okuma için kullanılır (bkz. scrape_dis_klinigi_docker.py).
"""
import csv
import io
import json
import os

import psycopg2.extras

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


def _json_alan(deger):
    """CSV hucresindeki metni jsonb'ye cevirir; bos/gecersizse None."""
    if not deger:
        return None
    try:
        json.loads(deger)  # sadece gecerliligini dogrula
        return deger
    except (json.JSONDecodeError, TypeError):
        return None


def _sayi(deger):
    try:
        return float(deger) if deger not in (None, "") else None
    except ValueError:
        return None


def satiri_esle(row: dict, sektor: str, ilce: str | None, input_query: str) -> dict | None:
    lat, lng = _sayi(row.get("latitude")), _sayi(row.get("longitude"))
    place_id = row.get("place_id")
    if lat is None or lng is None or not place_id:
        return None

    kategori = row.get("category") or None
    return dict(
        place_id=place_id,
        cid=row.get("cid") or None,
        title=row.get("title") or "",
        category=kategori,
        categories=json.dumps([kategori] if kategori else []),
        address=row.get("complete_address") or row.get("address"),
        district=ilce,
        phone=row.get("phone") or None,
        website=row.get("website") or None,
        review_rating=_sayi(row.get("review_rating")),
        review_count=int(_sayi(row.get("review_count")) or 0),
        reviews_per_rating=_json_alan(row.get("reviews_per_rating")),
        price_range=row.get("price_range") or None,
        status=row.get("status") or None,
        open_hours=_json_alan(row.get("open_hours")),
        popular_times=_json_alan(row.get("popular_times")),
        about=_json_alan(row.get("about")),
        latitude=lat,
        longitude=lng,
        input_query=input_query,
        sektor=sektor,
    )


def satirlari_yukle(conn, sektor: str, satirlar: list[dict], gorev_map: dict) -> tuple[int, dict]:
    """satirlar: csv.DictReader'dan gelen ham kayit listesi.
    gorev_map: {gorev_id: (ilce, sorgu)} -- scrape_gorevleri onbellegi.
    Donus: (yuklenen_tekil_mekan_sayisi, {gorev_id: {"toplam":n,"yeni":n}})"""
    gorev_sayaci: dict[int, dict] = {}
    yuklenen = 0
    with conn.cursor() as cur:
        for row in satirlar:
            gorev_id = None
            if row.get("input_id"):
                try:
                    gorev_id = int(row["input_id"])
                except (ValueError, TypeError):
                    gorev_id = None
            ilce, sorgu = gorev_map.get(gorev_id, (None, None))
            tam_sorgu = f"{sorgu} {ilce} İstanbul" if sorgu else row.get("input_id", "")

            satir = satiri_esle(row, sektor, ilce, tam_sorgu)
            if not satir:
                continue
            cur.execute(UPSERT_SQL, satir)
            yuklenen += 1
            if gorev_id is not None:
                s = gorev_sayaci.setdefault(gorev_id, {"toplam": 0, "yeni": 0})
                s["toplam"] += 1
                if cur.rowcount:
                    s["yeni"] += 1
    conn.commit()
    return yuklenen, gorev_sayaci


class CsvKuyrukOkuyucu:
    """Bir CSV dosyasini, disaridan (baska bir process tarafindan) satir satir
    yazilirken guvenle takip eder: sadece tam yazilmis (satir sonu gormus) kayitlari
    dondurur, yarim kalan son satiri bir sonraki okumaya birakir."""

    def __init__(self, yol: str):
        self.yol = yol
        self.offset = 0
        self.basliklar: list[str] | None = None

    def yeni_satirlari_al(self) -> list[dict]:
        if not os.path.exists(self.yol):
            return []
        with open(self.yol, "r", encoding="utf-8", newline="") as f:
            f.seek(self.offset)
            icerik = f.read()
        if not icerik:
            return []

        son_tam_satir = icerik.rfind("\n")
        if son_tam_satir == -1:
            return []  # henuz tam bir satir yok, bekle
        tamamlanan = icerik[: son_tam_satir + 1]
        self.offset += len(tamamlanan.encode("utf-8"))

        if self.basliklar is None:
            # ilk okuma: ilk satir basliktir
            gecici = io.StringIO(tamamlanan)
            reader = csv.reader(gecici)
            self.basliklar = next(reader, None)
            if self.basliklar is None:
                return []
            kalan_satirlar = tamamlanan.split("\n", 1)
            gecici2 = io.StringIO(kalan_satirlar[1] if len(kalan_satirlar) > 1 else "")
            dict_reader = csv.DictReader(gecici2, fieldnames=self.basliklar)
            return [r for r in dict_reader if any(r.values())]
        else:
            gecici = io.StringIO(tamamlanan)
            dict_reader = csv.DictReader(gecici, fieldnames=self.basliklar)
            return [r for r in dict_reader if any(r.values())]
