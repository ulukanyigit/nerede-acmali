"""
detay_disa_aktar.py — per-place JSON dump (mekan + POI)

Kullanim:
    python detay_disa_aktar.py mekan kafe_restoran
    python detay_disa_aktar.py mekan dis_klinigi
    python detay_disa_aktar.py mekan guzellik_salonu
    python detay_disa_aktar.py mekan kirtasiye
    python detay_disa_aktar.py poi

Cikti:
    docs/veri/detay/{sektor}/{id}.json     (mekanlar)
    docs/veri/detay/poi/{id}.json          (talep POI'leri)

BU SCRIPT KOLON ISIMLERINI OLDUGU GIBI VARSAYMIYOR — sadece bulabildigi
sutunlari JSON'a koyuyor. Senin `places` ve `poi` tablonda hangi kolonlarin
oldugunu gormek icin sonda `--tanit` bayragi var:
    python detay_disa_aktar.py mekan kafe_restoran --tanit

Bekledigi JSON sekli (frontend renderer bu anahtarlari okuyor):
    {
      "isim": "...",
      "kategori_ana": "...",          # opsiyonel
      "kategoriler": ["...", "..."],   # opsiyonel
      "ilce": "...",                   # opsiyonel
      "adres": "...",                  # opsiyonel
      "telefon": "...",                # opsiyonel (mekan)
      "web": "https://...",            # opsiyonel (mekan)
      "puan": 4.2,                     # opsiyonel
      "yorum": 3369,                   # opsiyonel
      "fiyat": "TL600-1.000",          # opsiyonel (mekan)
      "puan_dagilimi": {"5":1893,"4":860,"3":314,"2":104,"1":198},  # opsiyonel
      "saatler": {"pazartesi":"11:00-22:30", ...},                  # opsiyonel
      "populer_saatler": {"pazartesi":[0,0,0,5,10,...], ...},        # opsiyonel
      "olanaklar": {"Hizmet secenekleri":["Ac.hava","..."], ...}     # opsiyonel
    }

Yalnizca 'isim' zorunlu; digerleri eksikse gosterilmez.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

import psycopg2
import psycopg2.extras

DB = dict(host='localhost', port=5435, dbname='istanbul_siteselect',
          user='gis', password='gis123')

BURADA = Path(__file__).resolve().parent
CIKTI_KOK = BURADA.parent / 'docs' / 'veri' / 'detay'


# ---------- yardimcilar ----------

def slug(s: str, maks: int = 80) -> str:
    """Dosya adi icin guvenli slug."""
    s = (s or '').lower()
    s = re.sub(r'[^a-z0-9]+', '-', s).strip('-')
    return s[:maks] or 'yer'


def guvenli_id(satir: dict, i: int) -> str:
    """Tercihen 'place_id' veya benzeri, yoksa slug(isim)+index."""
    for k in ('place_id', 'google_id', 'id_google', 'ext_id', 'gm_id'):
        v = satir.get(k)
        if v:
            return re.sub(r'[^A-Za-z0-9_-]', '', str(v))[:80]
    isim = satir.get('isim') or satir.get('name') or satir.get('title') or ''
    return f'{slug(isim)}-{i}'


def kolonlar(cur, tablo: str) -> set:
    cur.execute("""SELECT column_name FROM information_schema.columns
                   WHERE table_name = %s""", (tablo,))
    return {r['column_name'] for r in cur.fetchall()}


def tablo_bul(cur, ipuclari: list) -> str | None:
    """Verilen ipuclarindan birini isminde iceren public tabloyu bul."""
    cur.execute("""SELECT table_name FROM information_schema.tables
                   WHERE table_schema='public' AND table_type='BASE TABLE'""")
    tablolar = [r['table_name'] for r in cur.fetchall()]
    # once tam eslesme
    for ad in ipuclari:
        if ad in tablolar: return ad
    # sonra icerme
    for ad in ipuclari:
        for t in tablolar:
            if ad in t.lower(): return t
    return None


def ilk_dolu(satir: dict, adaylar: list):
    for k in adaylar:
        v = satir.get(k)
        if v not in (None, '', [], {}):
            return v
    return None


def json_alan(v):
    """psycopg2 zaten jsonb'yi dict/list yapiyor; text ise parse et."""
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:
        return None


# ---------- mekan dump ----------

def mekan_dumpla(sektor: str, tanit: bool):
    kok = CIKTI_KOK / sektor
    kok.mkdir(parents=True, exist_ok=True)

    con = psycopg2.connect(**DB)
    cur = con.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    kols = kolonlar(cur, 'places')
    if tanit:
        print('places sütunları:', sorted(kols))
        return

    # sektor kolonu adini tespit et
    sektor_kol = 'sektor' if 'sektor' in kols else ('sector' if 'sector' in kols else None)
    if not sektor_kol:
        print("HATA: 'places' tablosunda sektor/sector kolonu yok.")
        sys.exit(1)

    cur.execute(f'SELECT * FROM places WHERE {sektor_kol} = %s', (sektor,))
    kayit_sayisi = 0
    features = []   # zenginlestirilmis geojson icin
    for i, r in enumerate(cur):
        r = dict(r)
        pid = guvenli_id(r, i)

        d = {}
        isim = ilk_dolu(r, ['isim', 'name', 'title'])
        if not isim:
            continue
        d['isim'] = isim

        # zenginlestirilmis geojson feature
        lon = ilk_dolu(r, ['lon', 'lng', 'longitude', 'x'])
        lat = ilk_dolu(r, ['lat', 'latitude', 'y'])
        puan_gj = None
        yorum_gj = None
        try:
            puan_gj = float(ilk_dolu(r, ['puan', 'rating', 'review_rating']) or 0) or None
        except (TypeError, ValueError): pass
        try:
            yorum_gj = int(ilk_dolu(r, ['yorum_sayisi', 'yorum', 'review_count', 'reviews']) or 0) or None
        except (TypeError, ValueError): pass
        if lon is not None and lat is not None:
            features.append({
                'type': 'Feature',
                'geometry': {'type': 'Point', 'coordinates': [float(lon), float(lat)]},
                'properties': {'n': isim, 'p': puan_gj, 'y': yorum_gj, 'id': pid}
            })

        ana = ilk_dolu(r, ['kategori', 'kategori_ana', 'main_category', 'category'])
        if ana: d['kategori_ana'] = ana

        katlar = json_alan(ilk_dolu(r, ['kategoriler', 'categories', 'category_list']))
        if isinstance(katlar, list) and katlar:
            d['kategoriler'] = [str(x) for x in katlar[:8]]

        ilce = ilk_dolu(r, ['ilce', 'district', 'admin1'])
        if ilce: d['ilce'] = ilce

        adres = ilk_dolu(r, ['adres', 'address', 'full_address', 'complete_address'])
        if adres: d['adres'] = adres

        tel = ilk_dolu(r, ['telefon', 'phone', 'phone_number'])
        if tel: d['telefon'] = tel

        web = ilk_dolu(r, ['web', 'website', 'url', 'site'])
        if web: d['web'] = web

        puan = ilk_dolu(r, ['puan', 'rating', 'review_rating', 'avg_rating'])
        if puan is not None:
            try: d['puan'] = round(float(puan), 1)
            except (TypeError, ValueError): pass

        yorum = ilk_dolu(r, ['yorum_sayisi', 'yorum', 'review_count', 'reviews_count', 'reviews'])
        if yorum is not None:
            try: d['yorum'] = int(yorum)
            except (TypeError, ValueError): pass

        fiyat = ilk_dolu(r, ['fiyat_araligi', 'fiyat', 'price_range', 'price'])
        if fiyat: d['fiyat'] = str(fiyat)

        dagilim = json_alan(ilk_dolu(r, ['puan_dagilimi', 'reviews_per_rating',
                                         'rating_distribution', 'review_distribution']))
        if isinstance(dagilim, dict) and dagilim:
            # anahtarlari string '1'..'5'e normalize et
            d['puan_dagilimi'] = {str(k).strip('★star_ '): v for k, v in dagilim.items()}
        elif isinstance(dagilim, list) and dagilim:
            # [{"stars":5,"value":1893}, ...] gibi bir sekil geldiyse
            tmp = {}
            for item in dagilim:
                if isinstance(item, dict):
                    s = item.get('stars') or item.get('star') or item.get('rating')
                    v = item.get('value') or item.get('count') or item.get('n')
                    if s is not None and v is not None:
                        tmp[str(s)] = v
            if tmp: d['puan_dagilimi'] = tmp

        saatler = json_alan(ilk_dolu(r, ['calisma_saatleri', 'saatler',
                                         'open_hours', 'opening_hours', 'hours']))
        if isinstance(saatler, dict) and saatler:
            d['saatler'] = _saatleri_normalize(saatler)

        pop = json_alan(ilk_dolu(r, ['populer_saatler', 'popular_times', 'popular_hours']))
        if pop:
            d['populer_saatler'] = _populer_normalize(pop)

        olanaklar = json_alan(ilk_dolu(r, ['olanaklar', 'about', 'amenities', 'features']))
        if isinstance(olanaklar, dict) and olanaklar:
            d['olanaklar'] = _olanaklar_normalize(olanaklar)

        with open(kok / f'{pid}.json', 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, separators=(',', ':'))
        kayit_sayisi += 1

    # zenginlestirilmis geojson (id icerir)
    gj_yolu = BURADA.parent / 'docs' / 'veri' / f'mekan_{sektor}.geojson.yeni'
    with open(gj_yolu, 'w', encoding='utf-8') as f:
        json.dump({'type': 'FeatureCollection', 'features': features},
                  f, ensure_ascii=False, separators=(',', ':'))

    cur.close(); con.close()
    print(f'{sektor}: {kayit_sayisi} per-place dosya  ->  {kok}')
    print(f'           {len(features)} noktali zenginlestirilmis geojson  ->  {gj_yolu}')
    print(f'           Kontrol et, sonra: mv mekan_{sektor}.geojson.yeni mekan_{sektor}.geojson')


# ---------- POI dump ----------

def poi_dumpla(tanit: bool):
    kok = CIKTI_KOK / 'poi'
    kok.mkdir(parents=True, exist_ok=True)

    con = psycopg2.connect(**DB)
    cur = con.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    tablo_adi = tablo_bul(cur, ['demand_pois', 'poi', 'talep_poi', 'poi_talep', 'demand_poi', 'talep'])
    if not tablo_adi:
        # butun tablolari listele ki kullanici gorsun
        cur.execute("""SELECT table_name FROM information_schema.tables
                       WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY 1""")
        adlar = [r['table_name'] for r in cur.fetchall()]
        print("HATA: talep POI tablosu bulunamadi.")
        print("Mevcut tablolar:", ', '.join(adlar))
        print("Dogru tablo adini scriptin poi_dumpla() fonksiyonundaki")
        print("tablo_bul(...) cagrisinin listesine ekle veya --tablo <ad> ile ver.")
        sys.exit(1)

    kols = kolonlar(cur, tablo_adi)
    if tanit:
        print(f'{tablo_adi} sütunları:', sorted(kols))
        return

    cur.execute(f'SELECT *, ST_X(geom) AS _lng, ST_Y(geom) AS _lat FROM {tablo_adi}')
    n = 0
    kategoriler_sirali = []   # top-level talep_poi.json icin sirali kategori listesi
    poi_dizisi = []
    for i, r in enumerate(cur):
        r = dict(r)
        pid = guvenli_id(r, i)
        isim = ilk_dolu(r, ['isim', 'name', 'title'])
        if not isim:
            continue
        d = {'isim': isim}
        kat = ilk_dolu(r, ['kategori', 'category', 'kat']) or ''
        kat = str(kat)
        if kat: d['kategori'] = kat
        ilce = ilk_dolu(r, ['ilce', 'district'])
        if ilce: d['ilce'] = ilce
        adres = ilk_dolu(r, ['adres', 'address'])
        if adres: d['adres'] = adres
        puan = ilk_dolu(r, ['puan', 'rating', 'review_rating'])
        if puan is not None:
            try: d['puan'] = round(float(puan), 1)
            except (TypeError, ValueError): pass
        yorum = ilk_dolu(r, ['yorum_sayisi', 'yorum', 'review_count'])
        if yorum is not None:
            try: d['yorum'] = int(yorum)
            except (TypeError, ValueError): pass

        with open(kok / f'{pid}.json', 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, separators=(',', ':'))
        n += 1

        # zenginlestirilmis talep_poi.json icin - koordinat ST_X/ST_Y'den
        lon = r.get('_lng'); lat = r.get('_lat')
        if lon is not None and lat is not None and kat:
            if kat not in kategoriler_sirali:
                kategoriler_sirali.append(kat)
            kat_idx = kategoriler_sirali.index(kat)
            poi_dizisi.append([float(lon), float(lat), kat_idx, isim, pid])

    # zenginlestirilmis top-level dosya (id icerir)
    tp_yolu = BURADA.parent / 'docs' / 'veri' / 'talep_poi.json.yeni'
    with open(tp_yolu, 'w', encoding='utf-8') as f:
        json.dump({'kategoriler': kategoriler_sirali, 'poi': poi_dizisi},
                  f, ensure_ascii=False, separators=(',', ':'))

    cur.close(); con.close()
    print(f'POI: {n} per-place dosya  ->  {kok}')
    print(f'     {len(poi_dizisi)} noktali zenginlestirilmis talep_poi  ->  {tp_yolu}')
    print(f'     Kontrol et, sonra: mv talep_poi.json.yeni talep_poi.json')


# ---------- alan normalizasyonlari ----------

_GUN_TR = {
    'monday': 'pazartesi', 'tuesday': 'sali', 'wednesday': 'carsamba',
    'thursday': 'persembe', 'friday': 'cuma', 'saturday': 'cumartesi', 'sunday': 'pazar',
    'pazartesi': 'pazartesi', 'salı': 'sali', 'sali': 'sali',
    'çarşamba': 'carsamba', 'carsamba': 'carsamba',
    'perşembe': 'persembe', 'persembe': 'persembe',
    'cuma': 'cuma', 'cumartesi': 'cumartesi', 'pazar': 'pazar',
}

def _saatleri_normalize(d: dict) -> dict:
    cikti = {}
    for k, v in d.items():
        tr = _GUN_TR.get(str(k).lower().strip())
        if not tr or not v:
            continue
        # gosom open_hours genelde gun -> ["09:30-21:00"] listesi, bazen birden fazla aralik
        if isinstance(v, list):
            v = ', '.join(str(x) for x in v if x)
        cikti[tr] = str(v).strip()
    return cikti


def _populer_normalize(d):
    """gosom 'popular_times' iki farkli sekilde gelebilir:
       (a) {gun: [24 int]}                                    -> liste
       (b) {gun: {"6": val, "7": val, ..., "23": val}}        -> saat->deger dict
    """
    if not isinstance(d, dict):
        return {}
    cikti = {}
    for k, v in d.items():
        tr = _GUN_TR.get(str(k).lower().strip())
        if not tr:
            continue
        if isinstance(v, dict):
            # saat_str -> deger; 24 slotlu listeye yay (eksik saatler 0)
            slot = [0] * 24
            for h, n in v.items():
                try:
                    hi = int(h)
                    if 0 <= hi < 24 and isinstance(n, (int, float)):
                        slot[hi] = int(n)
                except (TypeError, ValueError):
                    pass
            if any(slot):
                cikti[tr] = slot
        elif isinstance(v, list) and v:
            cikti[tr] = [int(x) if isinstance(x, (int, float)) else 0 for x in v[:24]]
    return cikti


def _olanaklar_normalize(d: dict) -> dict:
    """gosom 'about' formati: {'Service options': ['Curbside pickup', ...], ...}
    Turkce'ye map etme cabasi (tamamen degil, en yaygin olanlar):"""
    tr_map = {
        'Service options': 'Hizmet seçenekleri',
        'Highlights': 'Öne çıkanlar',
        'Popular for': 'Popüler olma nedeni',
        'Accessibility': 'Erişilebilirlik',
        'Offerings': 'Sunulanlar',
        'Dining options': 'Yemek seçenekleri',
        'Amenities': 'Olanaklar',
        'Atmosphere': 'Atmosfer',
        'Crowd': 'Kalabalık',
        'Planning': 'Planlama',
        'Payments': 'Ödemeler',
        'Children': 'Çocuklar',
        'Parking': 'Otopark',
        'Pets': 'Evcil hayvanlar',
    }
    cikti = {}
    for k, v in d.items():
        ad = tr_map.get(str(k), str(k))
        if isinstance(v, list):
            liste = [str(x) for x in v if x]
        elif isinstance(v, dict):
            liste = [str(kk) for kk, vv in v.items() if vv in (True, 'true', 1, '1')]
        else:
            liste = []
        if liste:
            cikti[ad] = liste[:20]
    return cikti


# ---------- CLI ----------

if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('tur', choices=['mekan', 'poi'])
    ap.add_argument('sektor', nargs='?', help="mekan için gerekli, POI için değil")
    ap.add_argument('--tanit', action='store_true',
                    help='tablo sütunlarını yazdır ve çık (kolon eşleme kontrolü)')
    args = ap.parse_args()

    if args.tur == 'mekan':
        if not args.sektor:
            ap.error("mekan icin sektor adı gerekli (örn. kafe_restoran)")
        mekan_dumpla(args.sektor, args.tanit)
    else:
        poi_dumpla(args.tanit)
