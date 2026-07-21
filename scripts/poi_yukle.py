"""
Scraper CSV çıktısını `demand_pois` tablosuna yükler (places'e değil).

Talep POI'leri (okul, hastane, AVM vb.) rakip değil, çevredeki müşteri
potansiyelini besleyen tesislerdir; bu yüzden ayrı tabloda ve daha az alanla
tutulurlar.

Sorgu metnine göre kategori atanır (bkz. SORGU_KATEGORI).
"""
import csv
import io
import os

# hangi sorgu hangi demand_pois.category'sine yazilacak
SORGU_KATEGORI = {
    "İlkokul": "ilkokul",
    "Ortaokul": "ortaokul",
    "Lise": "lise",
    "Anaokulu": "anaokulu",
}

UPSERT_POI = """
INSERT INTO demand_pois (place_id, name, category, raw_category, query,
                         address, district, review_count, review_rating, geom, geom_tm30)
VALUES (%(place_id)s, %(name)s, %(category)s, %(raw_category)s, %(query)s,
        %(address)s, %(district)s, %(review_count)s, %(review_rating)s,
        ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326),
        ST_Transform(ST_SetSRID(ST_MakePoint(%(longitude)s, %(latitude)s), 4326), 5254))
ON CONFLICT (place_id) DO UPDATE SET
  review_rating = EXCLUDED.review_rating,
  review_count = EXCLUDED.review_count
"""


def _sayi(v):
    try:
        return float(v) if v not in (None, "") else None
    except (ValueError, TypeError):
        return None


def satiri_esle(row, kategori, ilce, sorgu):
    lat, lng = _sayi(row.get("latitude")), _sayi(row.get("longitude"))
    place_id = row.get("place_id")
    if lat is None or lng is None or not place_id:
        return None
    return dict(
        place_id=place_id,
        name=row.get("title") or "",
        category=kategori,
        raw_category=row.get("category") or None,
        query=sorgu,
        address=row.get("complete_address") or row.get("address") or None,
        district=ilce,
        review_count=int(_sayi(row.get("review_count")) or 0),
        review_rating=_sayi(row.get("review_rating")),
        latitude=lat,
        longitude=lng,
    )


def satirlari_yukle(conn, satirlar, gorev_map):
    """gorev_map: {gorev_id: (ilce, sorgu)}. Donus: (yuklenen, {gorev_id: {...}})"""
    gorev_sayaci = {}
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
            kategori = SORGU_KATEGORI.get(sorgu)
            if not kategori:
                continue  # taninmayan sorgu -> atla

            satir = satiri_esle(row, kategori, ilce, sorgu)
            if not satir:
                continue
            cur.execute(UPSERT_POI, satir)
            yuklenen += 1
            if gorev_id is not None:
                s = gorev_sayaci.setdefault(gorev_id, {"toplam": 0, "yeni": 0})
                s["toplam"] += 1
                if cur.rowcount:
                    s["yeni"] += 1
    conn.commit()
    return yuklenen, gorev_sayaci


class CsvKuyrukOkuyucu:
    """Disaridan satir satir yazilan CSV'yi guvenle takip eder: sadece tam
    yazilmis satirlari dondurur, yarim kalan son satiri sonraki okumaya birakir."""

    def __init__(self, yol):
        self.yol = yol
        self.offset = 0
        self.basliklar = None

    def yeni_satirlari_al(self):
        if not os.path.exists(self.yol):
            return []
        with open(self.yol, "r", encoding="utf-8", newline="") as f:
            f.seek(self.offset)
            icerik = f.read()
        if not icerik:
            return []
        son = icerik.rfind("\n")
        if son == -1:
            return []
        tam = icerik[: son + 1]
        self.offset += len(tam.encode("utf-8"))

        if self.basliklar is None:
            gecici = io.StringIO(tam)
            self.basliklar = next(csv.reader(gecici), None)
            if self.basliklar is None:
                return []
            kalan = tam.split("\n", 1)
            veri = kalan[1] if len(kalan) > 1 else ""
            return [r for r in csv.DictReader(io.StringIO(veri), fieldnames=self.basliklar) if any(r.values())]
        return [r for r in csv.DictReader(io.StringIO(tam), fieldnames=self.basliklar) if any(r.values())]
