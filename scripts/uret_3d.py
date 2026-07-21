"""
Skor ve mekan verilerini 3B nokta katmanlari olarak disa aktarir (GeoPackage + Shapefile).

Z ekseni skoru temsil eder: yuksek skorlu bolgeler CAD ortaminda yukselir.
  - skor katmanlari : Z = toplam_skor * 30 m   (0-100 puan -> 0-3000 m)
  - mekan katmanlari: Z = review_rating * 200 m (0-5 yildiz -> 0-1000 m)
  - talep POI       : Z = 0 (zemin referansi)

Koordinat sistemi EPSG:5254 (TUREF/TM30) -- metrik, Netcad ile uyumlu.

GeoPackage onerilir: kolon adi limiti yok, tum oznitelikler korunur.
Shapefile'da kolon adlari 10 karaktere kisaltilir (asagidaki KISALT tablosuna gore).

Kullanim:
    python scripts/uret_3d.py                    # hepsini uret (gpkg + shp)
    python scripts/uret_3d.py --format gpkg      # sadece GeoPackage
    python scripts/uret_3d.py --sektor kirtasiye # tek sektor
"""
import argparse
import os
import subprocess
import sys

DB = "PG:host=localhost port=5435 dbname=istanbul_siteselect user=gis password=gis123"
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CIKTI = os.path.join(BASE, "cikti_3d")

SEKTORLER = {
    "kafe_restoran":   "Kafe & Restoran",
    "dis_klinigi":     "Diş Kliniği",
    "guzellik_salonu": "Güzellik / Kuaför",
    "kirtasiye":       "Kırtasiye",
}

# shapefile 10 karakter siniri icin kisaltmalar
KISALT = {
    "toplam_skor": "skor",
    "s_rekabet_yogunluk": "s_yogunluk",
    "s_rekabet_kalite": "s_kalite",
    "s_talep": "s_talep",
    "s_erisim": "s_erisim",
    "yerel_mekan": "rakip_say",
    "yerel_ort_puan": "rakip_puan",
    "poi_sayisi": "poi_say",
    "hex_nufus": "nufus",
    "istasyon_m": "istasyon_m",
    "review_rating": "puan",
    "review_count": "yorum_say",
    "price_range": "fiyat",
}


def ogr_var_mi():
    try:
        subprocess.run(["ogr2ogr", "--version"], capture_output=True, check=True)
        return True
    except (FileNotFoundError, subprocess.CalledProcessError):
        return False


def kisaltilmis_sql(view):
    """Shapefile icin kolon adlarini 10 karaktere kisaltan SELECT uretir."""
    import psycopg2
    conn = psycopg2.connect(host="localhost", port=5435, dbname="istanbul_siteselect",
                            user="gis", password="gis123")
    with conn.cursor() as cur:
        cur.execute("""SELECT column_name FROM information_schema.columns
                       WHERE table_name = %s ORDER BY ordinal_position""", (view,))
        kolonlar = [r[0] for r in cur.fetchall()]
    conn.close()
    parcalar = []
    for k in kolonlar:
        if k == "geom":
            parcalar.append("geom")
        elif k in KISALT:
            parcalar.append(f'"{k}" AS {KISALT[k]}')
        elif len(k) > 10:
            parcalar.append(f'"{k}" AS {k[:10]}')
        else:
            parcalar.append(f'"{k}"')
    return f"SELECT {', '.join(parcalar)} FROM {view}"


def aktar(view, cikti_yolu, bicim, katman_adi=None):
    """PostGIS view'ini 3B olarak disa aktarir."""
    if bicim == "gpkg":
        cmd = ["ogr2ogr", "-f", "GPKG"]
        if os.path.exists(cikti_yolu):
            cmd += ["-update"]          # mevcut dosyaya yeni katman ekle
        cmd += [cikti_yolu, DB, view,
                "-nln", katman_adi or view, "-dim", "XYZ", "-a_srs", "EPSG:5254"]
    else:
        cmd = ["ogr2ogr", "-f", "ESRI Shapefile", cikti_yolu, DB,
               "-sql", kisaltilmis_sql(view),
               "-nln", katman_adi or os.path.splitext(os.path.basename(cikti_yolu))[0],
               "-dim", "XYZ", "-a_srs", "EPSG:5254", "-lco", "ENCODING=UTF-8"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return f"HATA: {r.stderr.strip()[:200]}"
    return "tamam"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--format", choices=["gpkg", "shp", "both"], default="both")
    ap.add_argument("--sektor", default=None, help="Sadece bu sektoru uret")
    args = ap.parse_args()

    if not ogr_var_mi():
        sys.exit("HATA: ogr2ogr bulunamadi. QGIS kuruluysa 'OSGeo4W Shell' uzerinden calistir,\n"
                 "veya GDAL'i PATH'e ekle.")

    os.makedirs(CIKTI, exist_ok=True)
    sektorler = {args.sektor: SEKTORLER[args.sektor]} if args.sektor else SEKTORLER

    bicimler = ["gpkg", "shp"] if args.format == "both" else [args.format]

    for bicim in bicimler:
        print(f"\n=== {bicim.upper()} ===")
        if bicim == "gpkg":
            hedef = os.path.join(CIKTI, "nerede_acmali_3d.gpkg")
            if os.path.exists(hedef):
                os.remove(hedef)
            for sek in sektorler:
                for tur in ("skor", "mekan"):
                    view = f"v3d_{tur}_{sek}"
                    sonuc = aktar(view, hedef, "gpkg", f"{tur}_{sek}")
                    print(f"  {view:<28} {sonuc}")
            print(f"  {'v3d_talep_poi':<28} {aktar('v3d_talep_poi', hedef, 'gpkg', 'talep_poi')}")
            print(f"\n  -> {hedef}")
        else:
            shp_dir = os.path.join(CIKTI, "shapefile")
            os.makedirs(shp_dir, exist_ok=True)
            for sek in sektorler:
                for tur in ("skor", "mekan"):
                    view = f"v3d_{tur}_{sek}"
                    hedef = os.path.join(shp_dir, f"{tur}_{sek}.shp")
                    sonuc = aktar(view, hedef, "shp")
                    print(f"  {view:<28} {sonuc}")
            print(f"  {'v3d_talep_poi':<28} {aktar('v3d_talep_poi', os.path.join(shp_dir,'talep_poi.shp'), 'shp')}")
            print(f"\n  -> {shp_dir}")

    print("\nNetcad'de acarken: koordinat sistemi EPSG:5254 (TUREF/TM30)")
    print("Z degeri skoru temsil eder (skor x 30 m). 3B gorunum icin izometrik goruse gec.")


if __name__ == "__main__":
    main()
