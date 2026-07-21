-- Nerede Açmalı? — veritabanı şeması
-- Kurulum:  psql -h localhost -p 5435 -U gis -d istanbul_siteselect -f sql/sema.sql

CREATE EXTENSION IF NOT EXISTS postgis;

-- ============================================================
-- İŞLETMELER (rakipler)
-- ============================================================
CREATE TABLE IF NOT EXISTS places (
  place_id     text PRIMARY KEY,
  cid          text,
  title        text,
  category     text,
  categories   jsonb,
  address      text,
  borough      text,
  district     text,
  postal_code  text,
  phone        text,
  website      text,
  review_rating   numeric,
  review_count    integer,
  reviews_per_rating jsonb,
  price_range  text,
  status       text,
  open_hours   jsonb,
  popular_times jsonb,
  about        jsonb,
  latitude     double precision,
  longitude    double precision,
  geom         geometry(Point, 4326),
  geom_tm30    geometry(Point, 5254),
  input_query  text,
  scraped_at   timestamptz,
  sektor       text NOT NULL DEFAULT 'kafe_restoran'
);
CREATE INDEX IF NOT EXISTS idx_places_geom      ON places USING gist(geom);
CREATE INDEX IF NOT EXISTS idx_places_tm30      ON places USING gist(geom_tm30);
CREATE INDEX IF NOT EXISTS idx_places_sektor    ON places(sektor);

-- ============================================================
-- TALEP POI'LERİ (okul, hastane, AVM, ...)
-- ============================================================
CREATE TABLE IF NOT EXISTS demand_pois (
  place_id     text PRIMARY KEY,
  name         text,
  category     text,      -- ilkokul, lise, avm, hastane, ...
  raw_category text,
  query        text,
  address      text,
  district     text,
  review_count    integer,
  review_rating   numeric,
  geom         geometry(Point, 4326),
  geom_tm30    geometry(Point, 5254)
);
CREATE INDEX IF NOT EXISTS demand_pois_geom_tm30_idx ON demand_pois USING gist(geom_tm30);
CREATE INDEX IF NOT EXISTS demand_pois_cat_idx       ON demand_pois(category);

-- ============================================================
-- SEKTÖR PARAMETRELERİ — metodolojinin kendisi veri olarak tutulur
-- ============================================================
CREATE TABLE IF NOT EXISTS sektorler (
  sektor   text PRIMARY KEY,
  ad       text NOT NULL,
  place_kategori_regex text NOT NULL,
  poi_agirlik      jsonb   NOT NULL,   -- {"ilkokul": 3.0, "avm": 0.5, ...}
  komsu_mesafe_m   integer NOT NULL DEFAULT 400,   -- rekabet komşuluğu
  talep_yaricap_m  integer NOT NULL DEFAULT 500,   -- talep POI tamponu
  erisim_olcek_m   integer NOT NULL DEFAULT 1000,  -- erişim üstel azalım ölçeği
  rekabet_olcek    integer NOT NULL DEFAULT 10,    -- yoğunluk üstel azalım ölçeği
  w_yogunluk numeric NOT NULL DEFAULT 0.20,
  w_kalite   numeric NOT NULL DEFAULT 0.20,
  w_talep    numeric NOT NULL DEFAULT 0.35,
  w_erisim   numeric NOT NULL DEFAULT 0.25,
  poi_boyut_agirlikli boolean NOT NULL DEFAULT false
);

-- ============================================================
-- SKOR SONUÇLARI
-- ============================================================
CREATE TABLE IF NOT EXISTS score_grid (
  sektor   text NOT NULL,
  hex_id   bigint NOT NULL,
  ilce     text,
  mahalle  text,
  yerel_mekan  integer,
  yerel_ort_puan     numeric,
  yerel_1yildiz_pct  numeric,
  yerel_yorum  bigint,
  poi_sayisi   integer,
  poi_agirlik  numeric,
  hex_nufus    numeric,
  istasyon_m   numeric,
  istasyon_tipi text,
  s_rekabet_yogunluk numeric,
  s_rekabet_kalite   numeric,
  s_talep    numeric,
  s_erisim   numeric,
  toplam_skor numeric,
  PRIMARY KEY (sektor, hex_id)
);
CREATE INDEX IF NOT EXISTS idx_scoregrid_sektor_skor ON score_grid(sektor, toplam_skor DESC);

-- ============================================================
-- YARDIMCI TABLOLAR
-- ============================================================
-- her mekânı içinde bulunduğu hex'e bağlar (sektörden bağımsız)
CREATE TABLE IF NOT EXISTS place_hex (
  place_id text,
  sektor   text,
  hex_id   bigint,
  review_rating numeric,
  review_count  integer,
  reviews_per_rating jsonb
);
CREATE INDEX IF NOT EXISTS idx_placehex_sektor_hex ON place_hex(sektor, hex_id);

-- hex merkezleri: tüm mekânsal join'ler bunun üzerinden gider (performans)
CREATE TABLE IF NOT EXISTS hex_centroids (
  hex_id  bigint PRIMARY KEY,
  ilce    text,
  mahalle text,
  cent    geometry(Point, 5254)
);
CREATE INDEX IF NOT EXISTS idx_hexcent_cent ON hex_centroids USING gist(cent);

-- veri toplama görev kuyruğu (yarıda kesilirse kaldığı yerden devam)
CREATE TABLE IF NOT EXISTS scrape_gorevleri (
  id serial PRIMARY KEY,
  sektor text NOT NULL,
  ilce   text NOT NULL,
  sorgu  text NOT NULL,
  durum  text NOT NULL DEFAULT 'bekliyor',  -- bekliyor | calisiyor | tamam | hata
  cekilen_adet integer,
  yeni_adet    integer,
  hata_mesaji  text,
  baslangic timestamptz,
  bitis     timestamptz,
  UNIQUE (sektor, ilce, sorgu)
);

-- GeoServer'ın view'larda birincil anahtar tanıması için (WFS feature ID)
CREATE TABLE IF NOT EXISTS gt_pk_metadata (
  table_schema  varchar(32) NOT NULL,
  table_name    varchar(32) NOT NULL,
  pk_column     varchar(32) NOT NULL,
  pk_column_idx integer,
  pk_policy     varchar(32),
  pk_sequence   varchar(64),
  UNIQUE (table_schema, table_name, pk_column),
  CHECK (pk_policy IN ('assigned','sequence','autogenerated'))
);

-- NOT: hex_grid, neighborhoods, districts, transit_stops, transit_lines
-- tabloları dış veriden (OSM / TÜİK / üretilen ızgara) yüklenir.

-- ============================================================
-- FONKSİYONLAR
-- ============================================================

CREATE OR REPLACE FUNCTION public.fn_place_hex_guncelle()
 RETURNS integer
 LANGUAGE plpgsql
AS $function$
DECLARE n int;
BEGIN
  INSERT INTO place_hex (place_id, sektor, hex_id, review_rating, review_count, reviews_per_rating)
  SELECT p.place_id, p.sektor, g.hex_id, p.review_rating, p.review_count, p.reviews_per_rating
  FROM places p
  JOIN hex_grid g ON ST_Contains(g.geom_tm30, p.geom_tm30)
  WHERE NOT EXISTS (SELECT 1 FROM place_hex ph WHERE ph.place_id = p.place_id);
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END; $function$
;

CREATE OR REPLACE FUNCTION public.fn_hesapla_skor(p_sektor text)
 RETURNS integer
 LANGUAGE plpgsql
AS $function$
DECLARE
  cfg sektorler%ROWTYPE;
  n int;
  poi_ifade text;
BEGIN
  SELECT * INTO cfg FROM sektorler WHERE sektor = p_sektor;
  IF NOT FOUND THEN RAISE EXCEPTION 'sektorler tablosunda % tanimli degil', p_sektor; END IF;

  PERFORM fn_place_hex_guncelle();
  DELETE FROM score_grid WHERE sektor = p_sektor;

  -- POI agirlik ifadesi: sektor boyut-agirliklandirma istiyorsa yorum sayisini carpan olarak kullan
  IF cfg.poi_boyut_agirlikli THEN
    poi_ifade := format(
      'COALESCE((%L::jsonb ->> d.category)::numeric, 1.0) * '
      'LEAST(2.5, GREATEST(0.5, 1 + ln(1 + COALESCE(d.review_count,0)) / 6.0))',
      cfg.poi_agirlik::text);
  ELSE
    poi_ifade := format('COALESCE((%L::jsonb ->> d.category)::numeric, 1.0)', cfg.poi_agirlik::text);
  END IF;

  EXECUTE format($f$
    INSERT INTO score_grid
    WITH
    hexmah AS (
      SELECT hc.hex_id, m.gid, m.nufus FROM hex_centroids hc
      LEFT JOIN LATERAL (SELECT n.gid, n.nufus FROM neighborhoods n
        WHERE ST_Intersects(n.geom_tm30, hc.cent) LIMIT 1) m ON true
    ),
    mahcnt AS (SELECT gid, count(*) c FROM hexmah WHERE gid IS NOT NULL GROUP BY gid),
    pop AS (SELECT h.hex_id, COALESCE(h.nufus::float / NULLIF(mc.c,0), 0) AS hex_nufus
      FROM hexmah h LEFT JOIN mahcnt mc USING (gid)),
    komsu AS (SELECT a.hex_id AS merkez_hex, b.hex_id AS komsu_hex
      FROM hex_centroids a JOIN hex_centroids b ON ST_DWithin(a.cent, b.cent, %L)),
    lokal AS (
      SELECT k.merkez_hex AS hex_id,
        COALESCE(count(ph.place_id),0)::int AS yerel_mekan,
        avg(CASE WHEN ph.review_count>0 THEN (COALESCE((ph.reviews_per_rating->>'1')::numeric,0)/ph.review_count*100) END) AS w_1yildiz,
        avg(ph.review_rating) AS w_puan,
        COALESCE(sum(ph.review_count),0)::bigint AS yerel_yorum
      FROM komsu k LEFT JOIN place_hex ph ON ph.hex_id = k.komsu_hex AND ph.sektor = %L
      GROUP BY k.merkez_hex
    ),
    poi AS (
      SELECT hc.hex_id, COALESCE(SUM(%s),0) AS poi_w, COUNT(d.category)::int AS poi_sayisi
      FROM hex_centroids hc
      LEFT JOIN demand_pois d ON ST_DWithin(hc.cent, d.geom_tm30, %L)
      GROUP BY hc.hex_id
    ),
    er AS (
      SELECT hc.hex_id, s.d AS istasyon_m, s.st AS istasyon_tipi FROM hex_centroids hc
      CROSS JOIN LATERAL (SELECT ST_Distance(hc.cent, t.geom_tm30) AS d, t.stop_type AS st
        FROM transit_stops t ORDER BY t.geom_tm30 <-> hc.cent LIMIT 1) s
    ),
    raw AS (
      SELECT l.hex_id, l.yerel_mekan, l.w_1yildiz, l.w_puan, l.yerel_yorum,
             p.poi_w, p.poi_sayisi, pp.hex_nufus, e.istasyon_m, e.istasyon_tipi
      FROM lokal l JOIN poi p USING (hex_id) JOIN er e USING (hex_id) JOIN pop pp USING (hex_id)
    ),
    sc AS (
      SELECT r.*,
        ROUND((100*exp(-yerel_mekan::numeric/%L))::numeric,1) AS s_rekabet_yogunluk,
        ROUND((100*exp(-istasyon_m/%L))::numeric,1) AS s_erisim,
        ROUND((100*(0.65*percent_rank() OVER (ORDER BY poi_w) + 0.35*percent_rank() OVER (ORDER BY hex_nufus)))::numeric,1) AS s_talep,
        CASE WHEN yerel_mekan > 0 THEN
          ROUND((100*(0.5*percent_rank() OVER (PARTITION BY (yerel_mekan>0) ORDER BY COALESCE(w_1yildiz,0))
                    + 0.5*percent_rank() OVER (PARTITION BY (yerel_mekan>0) ORDER BY COALESCE((5-w_puan)*ln(1+yerel_yorum),0))))::numeric,1)
        ELSE 50.0 END AS s_rekabet_kalite
      FROM raw r
    )
    SELECT %L, s.hex_id, hc.ilce, hc.mahalle,
      s.yerel_mekan, ROUND(s.w_puan::numeric,2), ROUND(s.w_1yildiz::numeric,1), s.yerel_yorum,
      s.poi_sayisi, ROUND(s.poi_w::numeric,1), ROUND(s.hex_nufus::numeric,0),
      ROUND(s.istasyon_m::numeric,0), s.istasyon_tipi,
      s.s_rekabet_yogunluk, s.s_rekabet_kalite, s.s_talep, s.s_erisim,
      ROUND((%L*s.s_rekabet_yogunluk + %L*s.s_rekabet_kalite + %L*s.s_talep + %L*s.s_erisim)::numeric,1)
    FROM sc s JOIN hex_centroids hc USING (hex_id)
  $f$,
  cfg.komsu_mesafe_m, p_sektor, poi_ifade, cfg.talep_yaricap_m,
  cfg.rekabet_olcek, cfg.erisim_olcek_m, p_sektor,
  cfg.w_yogunluk, cfg.w_kalite, cfg.w_talep, cfg.w_erisim);

  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$function$
;
