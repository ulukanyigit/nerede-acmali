"""
Nerede Açmalı? — İstanbul kafe/restoran yer seçimi API
MVT tile servisi (score_grid ⋈ hex_grid) + skor/detay endpoint'leri
"""
import json
import os
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

DB = dict(
    host=os.getenv("DB_HOST", "localhost"),
    port=int(os.getenv("DB_PORT", "5435")),
    database=os.getenv("DB_NAME", "istanbul_siteselect"),
    user=os.getenv("DB_USER", "gis"),
    password=os.getenv("DB_PASS", "gis123"),
)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
pool: asyncpg.Pool | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global pool
    pool = await asyncpg.create_pool(**DB, min_size=1, max_size=8)
    async with pool.acquire() as c:
        # tile ve rakip sorguları için indeksler (varsa atlar)
        await c.execute("CREATE INDEX IF NOT EXISTS idx_hexgrid_geom ON hex_grid USING gist(geom)")
        await c.execute("CREATE INDEX IF NOT EXISTS idx_places_tm30 ON places USING gist(geom_tm30)")
    yield
    await pool.close()


app = FastAPI(title="Nerede Açmalı? API", lifespan=lifespan)


def _weights(wy: float, wk: float, wt: float, we: float) -> tuple[float, float, float, float]:
    s = wy + wk + wt + we
    if s <= 0:
        raise HTTPException(400, "Ağırlıkların toplamı sıfır olamaz")
    return wy / s, wk / s, wt / s, we / s


# ---------------------------------------------------------------- MVT tiles
MVT_SQL = """
WITH b AS (SELECT ST_TileEnvelope($1,$2,$3) AS e),
t AS (
  SELECT s.hex_id, s.ilce, s.mahalle, s.yerel_mekan,
         s.yerel_ort_puan::float  AS yerel_ort_puan,
         s.yerel_1yildiz_pct::float AS yerel_1yildiz_pct,
         s.yerel_yorum, s.poi_sayisi,
         s.hex_nufus::int AS hex_nufus,
         s.istasyon_m::int AS istasyon_m, s.istasyon_tipi,
         s.s_rekabet_yogunluk::float AS s_yog,
         s.s_rekabet_kalite::float   AS s_kal,
         s.s_talep::float            AS s_tal,
         s.s_erisim::float           AS s_eri,
         s.toplam_skor::float        AS skor,
         ST_AsMVTGeom(ST_Transform(g.geom,3857), b.e, 4096, 64, true) AS geom
  FROM score_grid s
  JOIN hex_grid g USING (hex_id), b
  WHERE g.geom && ST_Transform(b.e, 4326)
    AND s.sektor = $5
    AND s.toplam_skor >= $4
)
SELECT ST_AsMVT(t, 'skor', 4096, 'geom') FROM t
"""


@app.get("/tiles/{z}/{x}/{y}.pbf")
async def tiles(z: int, x: int, y: int, sektor: str = "kafe_restoran"):
    if not (0 <= z <= 22):
        raise HTTPException(400, "Geçersiz zoom")
    # düşük zoom'da tile'ı hafifletmek için düşük skorlu (çoğu boş) hex'leri ele
    esik = 45 if z <= 10 else (35 if z == 11 else 0)
    async with pool.acquire() as c:
        row = await c.fetchval(MVT_SQL, z, x, y, esik, sektor)
    return Response(
        content=bytes(row) if row else b"",
        media_type="application/vnd.mapbox-vector-tile",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/sektorler")
async def sektorler():
    """Seçilebilir iş türleri (frontend'deki iş türü seçici için)."""
    async with pool.acquire() as c:
        rows = await c.fetch("""
            SELECT s.sektor, s.ad, s.w_yogunluk, s.w_kalite, s.w_talep, s.w_erisim,
                   count(sg.hex_id) FILTER (WHERE sg.hex_id IS NOT NULL) AS hex_var_mi
            FROM sektorler s
            LEFT JOIN score_grid sg ON sg.sektor = s.sektor
            GROUP BY s.sektor, s.ad, s.w_yogunluk, s.w_kalite, s.w_talep, s.w_erisim
            ORDER BY s.sektor""")
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- API
@app.get("/api/esik")
async def esik(sektor: str = "kafe_restoran"):
    """Sektörün skor dağılımına göre haritada makul bir alt eşik önerir.

    75. persentil: çeperdeki boş/düşük skorlu hex'ler elenir, anlamlı alanlar
    görünür kalır. Dar dağılımlarda (skorların birkaç puanlık bantta toplandığı
    sektörlerde) renk ayrımı, eşiği yükselterek değil renk skalasını görünür
    banda gererek sağlanır -- bkz. frontend'deki renkAraligiAyarla()."""
    async with pool.acquire() as c:
        row = await c.fetchrow("""
            SELECT
              percentile_cont(0.75) WITHIN GROUP (ORDER BY toplam_skor) AS p75,
              min(toplam_skor) AS en_dusuk,
              max(toplam_skor) AS en_yuksek
            FROM score_grid WHERE sektor = $1""", sektor)
    if not row or row["p75"] is None:
        return {"onerilen": 40, "en_dusuk": 0, "en_yuksek": 100}
    return {
        "onerilen": int(round(float(row["p75"]))),
        "en_dusuk": int(round(float(row["en_dusuk"]))),
        "en_yuksek": int(round(float(row["en_yuksek"]))),
    }


@app.get("/api/mahalle")
async def mahalle_sinir(ilce: str, mahalle: str):
    """Mahalle sınırını GeoJSON olarak döner (haritada vurgulamak için)."""
    async with pool.acquire() as c:
        row = await c.fetchrow("""
            SELECT ST_AsGeoJSON(geom) AS g, mahalle, ilce, nufus,
                   round((ST_Area(geom_tm30)/1000000)::numeric, 2) AS alan_km2
            FROM neighborhoods WHERE ilce = $1 AND mahalle = $2 LIMIT 1""", ilce, mahalle)
    if not row:
        raise HTTPException(404, "Mahalle bulunamadı")
    return {
        "type": "Feature",
        "geometry": json.loads(row["g"]),
        "properties": {
            "mahalle": row["mahalle"], "ilce": row["ilce"],
            "nufus": row["nufus"], "alan_km2": float(row["alan_km2"]) if row["alan_km2"] else None,
        },
    }


@app.get("/api/hex/{hex_id}/cevre")
async def hex_cevre(hex_id: int, sektor: str = "kafe_restoran", yaricap: int = 500):
    """Hex çevresindeki rakipler ve talep POI'leri (haritada göstermek için)."""
    async with pool.acquire() as c:
        merkez = await c.fetchrow(
            "SELECT ST_Y(ST_Transform(cent,4326)) lat, ST_X(ST_Transform(cent,4326)) lng FROM hex_centroids WHERE hex_id=$1",
            hex_id)
        if not merkez:
            raise HTTPException(404, "Hex bulunamadı")

        rakipler = await c.fetch("""
            SELECT p.place_id, p.title, p.category, p.review_rating, p.review_count,
                   p.latitude AS lat, p.longitude AS lng,
                   round(ST_Distance(p.geom_tm30, hc.cent)::numeric) AS mesafe_m
            FROM hex_centroids hc
            JOIN places p ON ST_DWithin(p.geom_tm30, hc.cent, $3) AND p.sektor = $2
            WHERE hc.hex_id = $1
            ORDER BY mesafe_m""", hex_id, sektor, yaricap)

        poiler = await c.fetch("""
            SELECT d.place_id, d.name, d.category, d.review_rating, d.review_count,
                   ST_Y(d.geom) AS lat, ST_X(d.geom) AS lng,
                   round(ST_Distance(d.geom_tm30, hc.cent)::numeric) AS mesafe_m
            FROM hex_centroids hc
            JOIN demand_pois d ON ST_DWithin(d.geom_tm30, hc.cent, $2)
            WHERE hc.hex_id = $1
            ORDER BY mesafe_m""", hex_id, yaricap)

        poi_ozet = await c.fetch("""
            SELECT d.category, count(*) AS adet
            FROM hex_centroids hc
            JOIN demand_pois d ON ST_DWithin(d.geom_tm30, hc.cent, $2)
            WHERE hc.hex_id = $1
            GROUP BY d.category ORDER BY adet DESC""", hex_id, yaricap)

    def temizle(rows):
        return [{k: (float(v) if hasattr(v, "quantize") else v) for k, v in dict(r).items()} for r in rows]

    return {
        "merkez": {"lat": merkez["lat"], "lng": merkez["lng"]},
        "yaricap": yaricap,
        "rakipler": temizle(rakipler),
        "poiler": temizle(poiler),
        "poi_ozet": [dict(r) for r in poi_ozet],
    }


@app.get("/api/mekan/{place_id}")
async def mekan_detay(place_id: str):
    """Bir işletmenin tüm detayları: puan dağılımı, çalışma saatleri, olanaklar, yoğunluk."""
    async with pool.acquire() as c:
        row = await c.fetchrow("""
            SELECT place_id, cid, title, category, categories, address, district, phone, website,
                   review_rating, review_count, reviews_per_rating, price_range, status,
                   open_hours, popular_times, about, latitude, longitude, sektor, scraped_at
            FROM places WHERE place_id = $1""", place_id)
    if not row:
        raise HTTPException(404, "Mekan bulunamadı")
    d = {}
    for k, v in dict(row).items():
        if hasattr(v, "quantize"):
            d[k] = float(v)
        elif hasattr(v, "isoformat"):
            d[k] = v.isoformat()
        elif isinstance(v, str) and k in ("categories", "reviews_per_rating", "open_hours", "popular_times", "about"):
            try:
                d[k] = json.loads(v)
            except (json.JSONDecodeError, TypeError):
                d[k] = v
        else:
            d[k] = v
    return d


@app.get("/api/poi/{place_id}")
async def poi_detay(place_id: str):
    """Talep POI'sinin detayları (demand_pois tablosunda daha az alan var)."""
    async with pool.acquire() as c:
        row = await c.fetchrow("""
            SELECT place_id, name, category, raw_category, address, district,
                   review_rating, review_count, ST_Y(geom) AS lat, ST_X(geom) AS lng
            FROM demand_pois WHERE place_id = $1""", place_id)
    if not row:
        raise HTTPException(404, "POI bulunamadı")
    return {k: (float(v) if hasattr(v, "quantize") else v) for k, v in dict(row).items()}


@app.get("/api/ozet")
async def ozet(sektor: str = "kafe_restoran"):
    async with pool.acquire() as c:
        sehir = await c.fetchrow("""
            SELECT count(*) AS hex,
                   round(avg(toplam_skor),1) AS ort,
                   count(*) FILTER (WHERE toplam_skor >= 70) AS yuksek
            FROM score_grid WHERE sektor = $1""", sektor)
        ilceler = await c.fetch("""
            SELECT ilce, round(avg(toplam_skor),1) AS ort,
                   count(*) FILTER (WHERE toplam_skor >= 70) AS yuksek_hex,
                   sum(yerel_mekan) AS mekan
            FROM score_grid WHERE sektor = $1 GROUP BY ilce ORDER BY ort DESC""", sektor)
    return {"sehir": dict(sehir), "ilceler": [dict(r) for r in ilceler]}


@app.get("/api/top")
async def top(
    limit: int = Query(10, ge=1, le=50),
    ilce: str | None = None,
    sektor: str = "kafe_restoran",
    wy: float = 0.20, wk: float = 0.20, wt: float = 0.35, we: float = 0.25,
):
    """Kullanıcı ağırlıklarıyla yeniden hesaplanmış en iyi hex'ler (seçili iş türü için)."""
    a, b, t, e = _weights(wy, wk, wt, we)
    q = """
        SELECT s.hex_id, s.ilce, s.mahalle, s.yerel_mekan, s.istasyon_m::int AS istasyon_m,
               round(($1*s.s_rekabet_yogunluk + $2*s.s_rekabet_kalite
                     + $3*s.s_talep + $4*s.s_erisim)::numeric, 1) AS skor,
               ST_Y(ST_Transform(hc.cent,4326)) AS lat,
               ST_X(ST_Transform(hc.cent,4326)) AS lng
        FROM score_grid s JOIN hex_centroids hc USING (hex_id)
        WHERE s.sektor = $7 AND ($5::text IS NULL OR s.ilce = $5)
        ORDER BY skor DESC LIMIT $6"""
    async with pool.acquire() as c:
        rows = await c.fetch(q, a, b, t, e, ilce, limit, sektor)
    return [dict(r) for r in rows]


@app.get("/api/hex/{hex_id}")
async def hex_detay(hex_id: int, sektor: str = "kafe_restoran"):
    async with pool.acquire() as c:
        h = await c.fetchrow("SELECT * FROM score_grid WHERE hex_id = $1 AND sektor = $2", hex_id, sektor)
        if not h:
            raise HTTPException(404, "Hex bulunamadı")
        rakipler = await c.fetch("""
            SELECT p.title, p.category, p.review_rating, p.review_count,
                   round(ST_Distance(p.geom_tm30, hc.cent)::numeric, 0) AS mesafe_m
            FROM hex_centroids hc
            JOIN places p ON ST_DWithin(p.geom_tm30, hc.cent, 400) AND p.sektor = $2
            WHERE hc.hex_id = $1
            ORDER BY p.review_count DESC NULLS LAST LIMIT 8""", hex_id, sektor)
    d = {k: (float(v) if hasattr(v, "quantize") else v) for k, v in dict(h).items()}
    return {"hex": d, "rakipler": [dict(r) for r in rakipler]}


@app.get("/api/hatlar")
async def hatlar():
    """transit_lines → GeoJSON (şemadan bağımsız: geom dışındaki tüm kolonlar property)."""
    async with pool.acquire() as c:
        rows = await c.fetch("""
            SELECT ST_AsGeoJSON(geom) AS g,
                   (to_jsonb(t) - 'geom' - 'geom_tm30')::text AS p
            FROM transit_lines t""")

    ozellikler = []
    for r in rows:
        try:
            geom = json.loads(r["g"]) if r["g"] else None
            props = json.loads(r["p"]) if r["p"] else {}
        except (json.JSONDecodeError, TypeError):
            continue
        if geom:
            ozellikler.append({"type": "Feature", "geometry": geom, "properties": props})

    return JSONResponse({"type": "FeatureCollection", "features": ozellikler})


# ---------------------------------------------------------------- statik
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
