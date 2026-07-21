"""
Yeni bir sektör (iş kolu) tanımlar: `sektorler` tablosuna konfigürasyonu yazar
ve `scrape_gorevleri` kuyruğuna 39 ilçe × sorgular kadar görev ekler.

Tanımlı sektörler aşağıdaki SEKTOR_TANIMLARI sözlüğünde tutulur; yeni bir iş
kolu eklemek için buraya bir kayıt eklemek yeterli.

Kullanım:
    python scripts/sektor_ekle.py guzellik_salonu
    python scripts/sektor_ekle.py --liste          # tanimli sektorleri goster
"""
import argparse
import json
import sys

import psycopg2

DB = dict(host="localhost", port=5435, dbname="istanbul_siteselect", user="gis", password="gis123")

SEKTOR_TANIMLARI = {
    "guzellik_salonu": dict(
        ad="Güzellik Salonu / Kuaför",
        regex="Kuaför|Güzellik|Berber|Saç|Coiffeur|Beauty",
        # yaya trafigi ureten yerler agirlikli: AVM ve is merkezi cok onemli
        # (ogle arasi / alisveris sonrasi ziyaret), universite genc musteri kitlesi,
        # otel turist talebi; hastane bu is kolu icin zayif sinyal
        poi_agirlik={"avm": 3.0, "is_merkezi": 2.5, "universite": 2.0,
                     "otel": 1.5, "spor_salonu": 1.5, "hastane": 0.5},
        komsu_mesafe_m=300,    # DAR: musteri yurume mesafesindeki salonu secer
        talep_yaricap_m=400,   # dar: yaya erisimi belirleyici
        erisim_olcek_m=800,    # durak yakinligi onemli ama kritik degil
        rekabet_olcek=15,      # YUKSEK: cok salon normal, doygunluk gec baslar
        w_yogunluk=0.25,       # rekabet cok yogun -> bos alan degerli
        w_kalite=0.25,
        w_talep=0.40,          # EN YUKSEK: mahalle nufusu + yaya trafigi belirleyici
        w_erisim=0.10,         # EN DUSUK: yaya musteri agirlikli        poi_boyut_agirlikli=False,

        sorgular=["Kuaför", "Güzellik Salonu", "Berber"],
    ),
    "kirtasiye": dict(
        ad="Kırtasiye",
        regex="Kırtasiye|Fotokopi|Stationery",
        # okul yakinligi belirleyici; ilk/ortaokul tuketim zirvesi, universite fotokopi segmenti.
        # AVM dusuk cunku icindeki zincirler cekim degil rakip.
        poi_agirlik={"ilkokul": 3.0, "ortaokul": 3.0, "lise": 2.0, "universite": 2.0,
                     "anaokulu": 1.0, "avm": 0.5, "is_merkezi": 0.5,
                     "hastane": 0.2, "otel": 0.1, "spor_salonu": 0.2},
        komsu_mesafe_m=300,    # veliler/ogrenciler okula en yakin kirtasiyeyi secer
        talep_yaricap_m=600,   # okul cevresi yaya mesafesi
        erisim_olcek_m=1000,   # agirligi 0, teknik varsayilan
        rekabet_olcek=8,
        w_yogunluk=0.20,
        w_kalite=0.15,
        w_talep=0.65,          # BASKIN: okul + nufus odagi
        w_erisim=0.00,         # DEVRE DISI: lokal musteri, rayli sistem onemsiz
        poi_boyut_agirlikli=True,   # okul buyuklugu yorum sayisiyla agirliklandirilir
        sorgular=["Kırtasiye", "Fotokopi", "Okul Kırtasiye"],
    ),
    "veteriner": dict(
        ad="Veteriner Kliniği",
        regex="Veteriner|Pet Klinik|Hayvan Hastanesi",
        poi_agirlik={"avm": 1.5, "is_merkezi": 1.0, "universite": 1.0,
                     "otel": 0.5, "spor_salonu": 1.0, "hastane": 0.5},
        komsu_mesafe_m=800,    # genis: sahipler klinige arac ile gelir
        talep_yaricap_m=1000,
        erisim_olcek_m=2000,
        rekabet_olcek=5,       # az sayida klinik bile doygunluk yaratir
        w_yogunluk=0.20,
        w_kalite=0.25,
        w_talep=0.45,          # nufus yogunlugu belirleyici (evcil hayvan sahipligi)
        w_erisim=0.10,        poi_boyut_agirlikli=False,

        sorgular=["Veteriner", "Veteriner Kliniği", "Hayvan Hastanesi"],
    ),
    "fitness": dict(
        ad="Fitness / Spor Salonu",
        regex="Spor Salonu|Fitness|Gym|Pilates|Crossfit",
        poi_agirlik={"is_merkezi": 3.0, "universite": 2.5, "avm": 2.0,
                     "otel": 1.0, "hastane": 0.5, "spor_salonu": 0.0},
        komsu_mesafe_m=600,
        talep_yaricap_m=800,
        erisim_olcek_m=1200,
        rekabet_olcek=8,
        w_yogunluk=0.25,
        w_kalite=0.20,
        w_talep=0.40,
        w_erisim=0.15,        poi_boyut_agirlikli=False,

        sorgular=["Spor Salonu", "Fitness Center", "Pilates Stüdyosu"],
    ),
}

UPSERT_SEKTOR = """
INSERT INTO sektorler (sektor, ad, place_kategori_regex, poi_agirlik, komsu_mesafe_m,
                       talep_yaricap_m, erisim_olcek_m, rekabet_olcek,
                       w_yogunluk, w_kalite, w_talep, w_erisim, poi_boyut_agirlikli)
VALUES (%(sektor)s, %(ad)s, %(regex)s, %(poi_agirlik)s::jsonb, %(komsu_mesafe_m)s,
        %(talep_yaricap_m)s, %(erisim_olcek_m)s, %(rekabet_olcek)s,
        %(w_yogunluk)s, %(w_kalite)s, %(w_talep)s, %(w_erisim)s, %(poi_boyut_agirlikli)s)
ON CONFLICT (sektor) DO UPDATE SET
  ad=EXCLUDED.ad, place_kategori_regex=EXCLUDED.place_kategori_regex,
  poi_agirlik=EXCLUDED.poi_agirlik, komsu_mesafe_m=EXCLUDED.komsu_mesafe_m,
  talep_yaricap_m=EXCLUDED.talep_yaricap_m, erisim_olcek_m=EXCLUDED.erisim_olcek_m,
  rekabet_olcek=EXCLUDED.rekabet_olcek, w_yogunluk=EXCLUDED.w_yogunluk,
  w_kalite=EXCLUDED.w_kalite, w_talep=EXCLUDED.w_talep, w_erisim=EXCLUDED.w_erisim,
  poi_boyut_agirlikli=EXCLUDED.poi_boyut_agirlikli
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sektor", nargs="?", help="Eklenecek sektör kodu")
    ap.add_argument("--liste", action="store_true", help="Tanımlı sektörleri listele")
    args = ap.parse_args()

    if args.liste or not args.sektor:
        print("Tanımlı sektörler:")
        for kod, t in SEKTOR_TANIMLARI.items():
            print(f"  {kod:<18} {t['ad']}  (sorgular: {', '.join(t['sorgular'])})")
        if not args.sektor:
            print("\nKullanım: python scripts/sektor_ekle.py <sektor_kodu>")
        return

    if args.sektor not in SEKTOR_TANIMLARI:
        sys.exit(f"'{args.sektor}' tanımlı değil. --liste ile mevcutları görebilirsin.")

    t = SEKTOR_TANIMLARI[args.sektor]
    conn = psycopg2.connect(**DB)
    cur = conn.cursor()

    cur.execute(UPSERT_SEKTOR, dict(
        sektor=args.sektor, ad=t["ad"], regex=t["regex"],
        poi_agirlik=json.dumps(t["poi_agirlik"]),
        komsu_mesafe_m=t["komsu_mesafe_m"], talep_yaricap_m=t["talep_yaricap_m"],
        erisim_olcek_m=t["erisim_olcek_m"], rekabet_olcek=t["rekabet_olcek"],
        w_yogunluk=t["w_yogunluk"], w_kalite=t["w_kalite"],
        w_talep=t["w_talep"], w_erisim=t["w_erisim"],
        poi_boyut_agirlikli=t.get("poi_boyut_agirlikli", False),
    ))
    print(f"Sektör tanımlandı: {t['ad']}")
    print(f"  ağırlıklar → yoğunluk {t['w_yogunluk']} · kalite {t['w_kalite']} · "
          f"talep {t['w_talep']} · erişim {t['w_erisim']}")
    print(f"  komşuluk {t['komsu_mesafe_m']}m · talep yarıçapı {t['talep_yaricap_m']}m · "
          f"rekabet ölçeği {t['rekabet_olcek']}")

    cur.execute("""
        INSERT INTO scrape_gorevleri (sektor, ilce, sorgu)
        SELECT %s, d.ilce, s.sorgu
        FROM (SELECT DISTINCT ilce FROM neighborhoods WHERE ilce IS NOT NULL) d
        CROSS JOIN unnest(%s::text[]) s(sorgu)
        ON CONFLICT (sektor, ilce, sorgu) DO NOTHING
    """, (args.sektor, t["sorgular"]))
    eklenen = cur.rowcount

    cur.execute("SELECT count(*) FROM scrape_gorevleri WHERE sektor=%s", (args.sektor,))
    toplam = cur.fetchone()[0]
    conn.commit()
    conn.close()

    print(f"\nGörev kuyruğu: {eklenen} yeni görev eklendi (toplam {toplam})")
    print(f"\nSıradaki adım:\n"
          f"    python scripts\\scrape_sektor.py {args.sektor}")


if __name__ == "__main__":
    main()
