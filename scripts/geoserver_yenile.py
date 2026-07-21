"""
GeoServer'daki katmanlarin sinir kutularini (bounding box) yeniden hesaplar.

Veri degistiginde (kayit silme/ekleme) GeoServer eski bbox'i onbellekte tutar;
bu, istemcilerin (Netcad/QGIS) yanlis alana zoom yapmasina veya katmani
bulamamasina yol acar. Bu script tum katmanlarin bbox'ini tazeler.

Kullanim:
    python scripts/geoserver_yenile.py
    python scripts/geoserver_yenile.py --user admin --sifre geoserver
"""
import argparse
import sys

import requests
from requests.auth import HTTPBasicAuth

WORKSPACE = "nerede_acmali"
STORE = "istanbul_siteselect"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080/geoserver")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--sifre", default="geoserver")
    args = ap.parse_args()

    auth = HTTPBasicAuth(args.user, args.sifre)
    base = args.url.rstrip("/")

    # katman listesini al
    r = requests.get(f"{base}/rest/workspaces/{WORKSPACE}/datastores/{STORE}/featuretypes.json",
                     auth=auth, timeout=30)
    if r.status_code != 200:
        sys.exit(f"HATA: katman listesi alinamadi ({r.status_code}) — {r.text[:200]}")

    try:
        katmanlar = [f["name"] for f in r.json()["featureTypes"]["featureType"]]
    except (KeyError, TypeError):
        sys.exit("HATA: workspace'te katman bulunamadi. Once geoserver_yayinla.py calistir.")

    print(f"{len(katmanlar)} katmanin sinir kutusu yenileniyor ...\n")
    basarili = 0
    for kat in katmanlar:
        # recalculate=nativebbox,latlonbbox -> her iki bbox'i da veriden yeniden hesapla
        u = (f"{base}/rest/workspaces/{WORKSPACE}/datastores/{STORE}/featuretypes/{kat}"
             f"?recalculate=nativebbox,latlonbbox")
        rr = requests.put(u, auth=auth, headers={"Content-Type": "application/xml"},
                          data=f"<featureType><name>{kat}</name><enabled>true</enabled></featureType>",
                          timeout=120)
        if rr.status_code == 200:
            basarili += 1
            # yeni bbox'i goster
            d = requests.get(f"{base}/rest/workspaces/{WORKSPACE}/datastores/{STORE}/featuretypes/{kat}.json",
                             auth=auth, timeout=30)
            try:
                b = d.json()["featureType"]["latLonBoundingBox"]
                print(f"  {kat:<32} lon {b['minx']:.3f}–{b['maxx']:.3f}  lat {b['miny']:.3f}–{b['maxy']:.3f}")
            except Exception:
                print(f"  {kat:<32} yenilendi")
        else:
            print(f"  {kat:<32} HATA {rr.status_code}: {rr.text[:120]}")

    print(f"\n{basarili}/{len(katmanlar)} katman yenilendi.")
    print("\nNetcad/QGIS'te katmanlari yeniden yukle (baglantiyi kapatip acmak yeterli).")


if __name__ == "__main__":
    main()
