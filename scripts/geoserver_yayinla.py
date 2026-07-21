"""
PostGIS view'larini GeoServer'a REST API ile yayinlar (WMS + WFS birlikte).

GeoServer her katmani otomatik olarak hem WMS hem WFS uzerinden sunar;
ayri bir ayar gerekmez. Netcad'de:
  - WMS: hizli gorsel tarama (sunucuda cizilir, stil sunucuda)
  - WFS: sorgulanabilir/filtrelenebilir gercek geometri + oznitelik

Kurulum:
    pip install requests

Kullanim:
    python scripts/geoserver_yayinla.py
    python scripts/geoserver_yayinla.py --url http://localhost:8080/geoserver --user admin --sifre geoserver
    python scripts/geoserver_yayinla.py --sil     # workspace'i tamamen siler (bastan kurmak icin)
"""
import argparse
import sys
from xml.sax.saxutils import escape

import requests
from requests.auth import HTTPBasicAuth

WORKSPACE = "nerede_acmali"
STORE = "istanbul_siteselect"

DB = dict(host="host.docker.internal", port="5435", database="istanbul_siteselect",
          user="gis", passwd="gis123", schema="public")

# yayinlanacak view'lar: (view_adi, gosterim_adi, varsayilan_stil)
KATMANLAR = [
    ("v_skor_kafe_restoran",          "Skor · Kafe & Restoran",          "polygon"),
    ("v_skor_kafe_restoran_firsat",   "Fırsat · Kafe & Restoran",        "polygon"),
    ("v_skor_dis_klinigi",            "Skor · Diş Kliniği",              "polygon"),
    ("v_skor_dis_klinigi_firsat",     "Fırsat · Diş Kliniği",            "polygon"),
    ("v_skor_guzellik_salonu",        "Skor · Güzellik / Kuaför",        "polygon"),
    ("v_skor_guzellik_salonu_firsat", "Fırsat · Güzellik / Kuaför",      "polygon"),
    ("v_skor_kirtasiye",              "Skor · Kırtasiye",                "polygon"),
    ("v_skor_kirtasiye_firsat",       "Fırsat · Kırtasiye",              "polygon"),
    ("v_mekan_kafe_restoran",         "Mekan · Kafe & Restoran",         "point"),
    ("v_mekan_dis_klinigi",           "Mekan · Diş Kliniği",             "point"),
    ("v_mekan_guzellik_salonu",       "Mekan · Güzellik / Kuaför",       "point"),
    ("v_mekan_kirtasiye",             "Mekan · Kırtasiye",               "point"),
    ("v_okullar",                     "Talep · Okullar",                 "point"),
    ("v_talep_poi",                   "Talep · POI (AVM/hastane/vb.)",   "point"),
    # gercek tablolar
    ("transit_stops",                 "Ulaşım · Duraklar",               "point"),
    ("transit_lines",                 "Ulaşım · Hatlar",                 "line"),
    ("districts",                     "Sınır · İlçeler",                 "polygon"),
    ("neighborhoods",                 "Sınır · Mahalleler",              "polygon"),
]


class GeoServer:
    def __init__(self, url, user, sifre):
        self.url = url.rstrip("/")
        self.auth = HTTPBasicAuth(user, sifre)
        self.h_xml = {"Content-Type": "text/xml"}

    def _istek(self, yontem, yol, **kw):
        return requests.request(yontem, f"{self.url}/rest/{yol}", auth=self.auth, timeout=60, **kw)

    def baglanti_testi(self):
        r = self._istek("GET", "about/version.json")
        if r.status_code == 401:
            sys.exit("HATA: GeoServer kullanıcı adı/şifre yanlış.")
        if r.status_code != 200:
            sys.exit(f"HATA: GeoServer'a ulaşılamıyor ({self.url}) — HTTP {r.status_code}")
        try:
            v = r.json()["about"]["resource"][0]["Version"]
            print(f"GeoServer bağlantısı OK (sürüm {v})")
        except Exception:
            print("GeoServer bağlantısı OK")

    def workspace_sil(self):
        r = self._istek("DELETE", f"workspaces/{WORKSPACE}?recurse=true")
        print(f"workspace silindi ({r.status_code})" if r.status_code in (200, 404)
              else f"workspace silinemedi: {r.status_code} {r.text[:200]}")

    def workspace_olustur(self):
        if self._istek("GET", f"workspaces/{WORKSPACE}.json").status_code == 200:
            print(f"workspace '{WORKSPACE}' zaten var")
            return
        r = self._istek("POST", "workspaces",
                        headers=self.h_xml, data=f"<workspace><name>{WORKSPACE}</name></workspace>")
        print(f"workspace '{WORKSPACE}' oluşturuldu" if r.status_code == 201
              else f"workspace hatası: {r.status_code} {r.text[:200]}")

    def store_olustur(self):
        if self._istek("GET", f"workspaces/{WORKSPACE}/datastores/{STORE}.json").status_code == 200:
            print(f"store '{STORE}' zaten var")
            return
        xml = f"""<dataStore>
  <name>{STORE}</name>
  <connectionParameters>
    <entry key="host">{DB['host']}</entry>
    <entry key="port">{DB['port']}</entry>
    <entry key="database">{DB['database']}</entry>
    <entry key="schema">{DB['schema']}</entry>
    <entry key="user">{DB['user']}</entry>
    <entry key="passwd">{DB['passwd']}</entry>
    <entry key="dbtype">postgis</entry>
    <entry key="Expose primary keys">true</entry>
    <entry key="Loose bbox">true</entry>
    <entry key="preparedStatements">true</entry>
  </connectionParameters>
</dataStore>"""
        r = self._istek("POST", f"workspaces/{WORKSPACE}/datastores",
                        headers=self.h_xml, data=xml)
        print(f"store '{STORE}' oluşturuldu" if r.status_code == 201
              else f"store hatası: {r.status_code} {r.text[:300]}")

    def katman_yayinla(self, tablo, baslik, stil):
        var = self._istek("GET", f"workspaces/{WORKSPACE}/datastores/{STORE}/featuretypes/{tablo}.json")
        if var.status_code == 200:
            return "zaten var"
        xml = f"""<featureType>
  <name>{escape(tablo)}</name>
  <nativeName>{escape(tablo)}</nativeName>
  <title>{escape(baslik)}</title>
  <srs>EPSG:4326</srs>
  <enabled>true</enabled>
</featureType>"""
        r = self._istek("POST", f"workspaces/{WORKSPACE}/datastores/{STORE}/featuretypes",
                        headers=self.h_xml, data=xml.encode("utf-8"))
        if r.status_code != 201:
            return f"HATA {r.status_code}: {r.text[:150]}"
        # varsayilan stil ata
        s = self._istek("PUT", f"layers/{WORKSPACE}:{tablo}", headers=self.h_xml,
                        data=f"<layer><defaultStyle><name>{stil}</name></defaultStyle></layer>")
        return "yayınlandı" + ("" if s.status_code == 200 else f" (stil atanamadı: {s.status_code})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8080/geoserver")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--sifre", default="geoserver")
    ap.add_argument("--sil", action="store_true", help="Workspace'i silip cik (bastan kurmak icin)")
    ap.add_argument("--db-host", default=None,
                    help="GeoServer'dan PostGIS'e erisim adresi (docker'da host.docker.internal, "
                         "ayni makinede localhost)")
    args = ap.parse_args()

    if args.db_host:
        DB["host"] = args.db_host

    gs = GeoServer(args.url, args.user, args.sifre)
    gs.baglanti_testi()

    if args.sil:
        gs.workspace_sil()
        return

    gs.workspace_olustur()
    gs.store_olustur()

    print(f"\n{len(KATMANLAR)} katman yayınlanıyor ...")
    basarili = 0
    for tablo, baslik, stil in KATMANLAR:
        sonuc = gs.katman_yayinla(tablo, baslik, stil)
        print(f"  {tablo:<32} {sonuc}")
        if "HATA" not in sonuc:
            basarili += 1

    print(f"\n{basarili}/{len(KATMANLAR)} katman hazır.\n")
    print("Netcad / QGIS icin baglanti adresleri:")
    print(f"  WMS : {args.url}/{WORKSPACE}/wms?service=WMS&version=1.3.0&request=GetCapabilities")
    print(f"  WFS : {args.url}/{WORKSPACE}/wfs?service=WFS&version=2.0.0&request=GetCapabilities")
    print("\nNot: WFS'te 50 binden fazla hex agir olabilir; Netcad'de '_firsat' ile biten")
    print("katmanlari tercih et (sadece yuksek skorlu hex'ler, ~12-15 bin).")


if __name__ == "__main__":
    main()
