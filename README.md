# Nerede Açmalı? — İstanbul İşletme Yer Seçimi Analizi

İstanbul'da yeni bir işletme açmak için **hangi bölge daha uygun?** sorusuna mekânsal
analizle cevap arayan bir çalışma. 53.905 altıgen hücrenin her biri için dört katmanlı
bir skorlama üretiyor ve sonucu hem interaktif web haritası hem de QGIS/GeoServer
katmanları olarak sunuyor.

Şu an dört iş kolu için hesaplanmış durumda: **kafe/restoran, diş kliniği,
güzellik salonu/kuaför, kırtasiye**. Her iş kolunun kendi mekânsal davranışı olduğu
için parametreleri de ayrı — aşağıda anlatılıyor.

### 🗺️ [Canlı harita → ulukanyigit.github.io/nerede-acmali](https://ulukanyigit.github.io/nerede-acmali/)

Ağırlık kaydırıcılarını oynatarak skorların nasıl değiştiğini anında görebilirsiniz.

---

## Neden dört katman?

Yer seçimi tek bir değişkene indirgenemiyor. "Nüfusun çok olduğu yer iyidir" demek
yetersiz, çünkü nüfusun çok olduğu yerde rakip de çoktur. Bu çalışma dört ayrı sinyali
ayrıştırıp ağırlıklı olarak birleştiriyor:

| Katman | Ne ölçüyor | Nasıl hesaplanıyor |
|---|---|---|
| **Rekabet yoğunluğu** | Çevrede kaç rakip var | Komşu hex'lerdeki işletme sayısı, üstel azalım: `100·e^(−n/k)` |
| **Rekabet kalitesi** | Rakipler ne kadar zayıf | 1-yıldız oranı + `(5−ort_puan)·ln(1+yorum)` — doygun ama kötü hizmet = fırsat |
| **Talep** | Müşteri potansiyeli | Kategori ağırlıklı POI (%65) + mahalle nüfus payı (%35), percentile normalize |
| **Erişilebilirlik** | Ulaşım bağlantısı | En yakın raylı sistem istasyonuna mesafe, `100·e^(−m/ölçek)` |

Bileşik skor bu dördünün ağırlıklı toplamı. **Ağırlıklar iş koluna göre değişiyor** ve
web arayüzünde canlı olarak değiştirilebiliyor.

### İş kollarının farkı

Parametreler keyfi değil, her iş kolunun müşteri davranışından türetildi:

| | Kafe/Restoran | Diş Kliniği | Kuaför | Kırtasiye |
|---|---|---|---|---|
| Komşuluk mesafesi | 400 m | **600 m** | **300 m** | **300 m** |
| Talep yarıçapı | 500 m | **1200 m** | 400 m | 600 m |
| Rekabet ölçeği (k) | 10 | **6** | **15** | 8 |
| Yoğunluk ağırlığı | %20 | %15 | %25 | %20 |
| Kalite ağırlığı | %20 | **%30** | %25 | %15 |
| Talep ağırlığı | %35 | %40 | %40 | **%65** |
| Erişim ağırlığı | %25 | %15 | %10 | **%0** |

Öne çıkan tercihler:

- **Diş kliniği** geniş çekim alanına sahip (randevulu hizmet, hasta uzaktan gelir),
  bu yüzden talep yarıçapı 1200 m. Az sayıda rakip bile doygunluk yarattığı için
  rekabet ölçeği düşük (k=6). Güven kritik olduğundan kalite ağırlığı en yüksek.
- **Kuaför** tam tersi: müşteri yürüme mesafesindekini seçer, 300 m ötesi rakip
  sayılmaz. Çok salon olması normal olduğundan doygunluk geç başlar (k=15).
- **Kırtasiye**'de erişim tamamen devre dışı (%0) — müşteri lokal, raylı sistem
  belirleyici değil. Talep ağırlığı %65 çünkü okul yakınlığı her şeyi belirliyor.
  POI ağırlıklarında ilkokul/ortaokul ×3, lise/üniversite ×2, AVM sadece ×0,5
  (AVM içindeki zincirler çekim değil rakip).

---

## Veri

| Katman | Kaynak | Adet |
|---|---|---|
| İşletmeler (4 sektör) | Google Maps | 20.880 |
| Talep POI'leri | Google Maps | 11.530 |
| — okullar (ilk/orta/lise/anaokulu) | | 4.281 |
| — AVM, iş merkezi, üniversite, hastane, otel, spor salonu | | 7.249 |
| Raylı sistem durakları | OpenStreetMap | 389 |
| Raylı sistem hatları | OpenStreetMap | 54 |
| Mahalleler + nüfus | OSM + TÜİK ADNKS 2025 | 967 |
| Analiz ızgarası | 200 m kenarlı altıgen | 53.905 |

Veri toplama [gosom/google-maps-scraper](https://github.com/gosom/google-maps-scraper)
ile yapıldı. Tüm veri `veri/` klasöründe JSON olarak yayınlanıyor (aşağıda).

**Veri kalitesi notu:** Google Maps aramaları ilçe başına sınırlı sonuç döndürüyor.
İlçe başına ortalama kayıt sayısı sektöre göre değişiyor: kafe/restoran 369,
güzellik salonu 83, kırtasiye 51, diş kliniği 33. Bu fark gerçek yoğunluk farkından
çok tarama derinliğinden kaynaklanıyor (kafe/restoran daha kapsamlı toplandı),
dolayısıyla **sektörler arası mutlak sayı karşılaştırması yanıltıcı olur**.
Sektör içinde rekabet yoğunluğu göreli olarak doğru — yoğun ilçeler yoğun görünüyor —
ancak sonuçlar "yoğunluk endeksi" olarak okunmalı, gerçek işletme sayımı olarak değil.

---

## Teknik yapı

```
Google Maps ──scraper──► PostGIS ──┬──► QGIS (analiz + kartografya)
   (Docker)                        │
                                   ├──► FastAPI + Leaflet (web haritası)
                                   │      └─ ST_AsMVT vektör tile
                                   │
                                   ├──► GeoServer (WMS/WFS)
                                   │
                                   └──► GeoPackage (3B, CAD için)
```

**Veritabanı:** PostgreSQL 16 + PostGIS 3.4. Skorlama tek bir PL/pgSQL fonksiyonunda
(`fn_hesapla_skor`) toplanıyor; sektör parametreleri `sektorler` tablosunda veri olarak
tutuluyor, yani yeni bir iş kolu eklemek kod değişikliği gerektirmiyor.

**Performans:** Tüm mekânsal join'ler önceden hesaplanmış hex centroid'leri
(`hex_centroids`) ve GiST indeksleri üzerinden gidiyor. 53.905 hex için dört katmanlı
skorlama ~4 saniyede tamamlanıyor.

**Web arayüzü:** Bileşen skorları vektör tile içinde ayrı ayrı taşınıyor, bileşik skor
tarayıcıda hesaplanıyor. Bu sayede ağırlık kaydırıcıları sunucuya gitmeden haritayı
anında yeniden boyuyor.

`docs/` altındaki statik sürüm (GitHub Pages'te yayınlanan) aynı mantığı backend'siz
çalıştırır ve **hücrelerin tamamını** gösterir. Boyutu makul tutmak için iki teknik
kullanıldı: hücreler poligon yerine merkez noktası olarak gönderilip altıgen köşeleri
tarayıcıda üretiliyor, ve öznitelikler JSON nesnesi yerine düz dizi olarak paketleniyor
(anahtar tekrarı yok). Sonuç: 52.567 hücre sektör başına 2,7 MB — GitHub Pages'in gzip
sıkıştırmasıyla ağ üzerinden ~0,4 MB. Çizim tek bir canvas katmanında yapılıyor, bu
sayede 52 bin hücre ağırlık kaydırıcısı oynatıldıkça akıcı şekilde yeniden boyanabiliyor.

FastAPI sürümü ek olarak rakip/POI detaylarını, mahalle sınırlarını ve mekân kartlarını
sunar (çalışma saatleri, puan dağılımı, popüler saatler).

---

## Kurulum

### Gereksinimler

- PostgreSQL 16 + PostGIS 3.4 (Docker önerilir)
- Python 3.10+
- Docker (veri toplama için)
- QGIS 3.x (opsiyonel, kartografya için)

### Veritabanı kurulumu

```bash
# PostGIS'i Docker ile ayağa kaldır
docker run -d --name siteselect-db -p 5435:5432 \
  -e POSTGRES_USER=gis -e POSTGRES_PASSWORD=gis123 \
  -e POSTGRES_DB=istanbul_siteselect postgis/postgis:16-3.4

# şemayı kur (tablolar + skorlama fonksiyonu)
psql -h localhost -p 5435 -U gis -d istanbul_siteselect -f sql/sema.sql
```

`sql/sema.sql` tabloları ve skorlama fonksiyonunu (`fn_hesapla_skor`) içerir.
Coğrafi altlıklar (hex ızgarası, mahalle sınırları, raylı sistem) ayrıca yüklenmelidir.

### Web arayüzünü çalıştırma

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
# http://localhost:8000
```

Veritabanı bağlantısı ortam değişkenleriyle özelleştirilebilir:
`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASS`.

### Yeni bir iş kolu eklemek

```bash
python scripts/sektor_ekle.py --liste           # tanımlı sektörleri gör
python scripts/sektor_ekle.py veteriner         # parametreleri + görev kuyruğunu kur
docker pull gosom/google-maps-scraper:latest-rod
python scripts/scrape_sektor.py veteriner --depth 5
python scripts/hesapla_skor.py veteriner
```

Yeni sektör tanımlamak için `scripts/sektor_ekle.py` içindeki `SEKTOR_TANIMLARI`
sözlüğüne bir kayıt eklemek yeterli.

### Diğer scriptler

| Script | İşlev |
|---|---|
| `sektor_ekle.py` | Sektör parametrelerini ve görev kuyruğunu tanımlar |
| `scrape_sektor.py` | İşletme verisi toplar (tarama sürerken DB'ye yazar) |
| `scrape_poi.py` | Talep POI'si toplar (okul, hastane vb.) |
| `hesapla_skor.py` | Bir sektörün skorlarını hesaplar |
| `izle.py` | Canlı tarama takip paneli |
| `veri_disa_aktar.py` | Tüm veriyi JSON/GeoJSON olarak dışa aktarır |
| `uret_3d.py` | 3B GeoPackage üretir (Z = skor) |
| `geoserver_yayinla.py` | Katmanları GeoServer'a WMS/WFS olarak yayınlar |
| `geoserver_yenile.py` | GeoServer bbox'larını tazeler |

---

## Veri arşivi

Toplanan veri **bu depoda yayınlanmıyor** — Google Maps kaynaklı olduğu için lisans
açısından paylaşıma uygun değil. Bunun yerine veriyi kendi kurulumunuzda üretmek için
gereken her şey burada: scraper, sektör tanımları, skorlama fonksiyonu.

Veriyi topladıktan sonra JSON arşivi üretmek için:

```bash
python scripts/veri_disa_aktar.py
```

Bu, `veri/` klasörü altında üç formatta çıktı oluşturur (`.gitignore`'da hariç tutulmuştur):

```
veri/
├── ham/        Tam kayıtlar (.json.gz) — çalışma saatleri, popüler saatler,
│               puan dağılımı, olanaklar dahil
├── analiz/     Hafif sürüm — skorlama alanları, sektör parametreleri,
│               ilçe özetleri
└── geojson/    Harita yazılımlarında doğrudan açılabilir (.geojson)
```

Referans olması için: dört sektör + talep POI'leri ile arşiv toplam ~50 MB
(ham 9 MB, analiz 10 MB, GeoJSON 31 MB).

---

## Sınırlamalar

- **Kira verisi yok.** Skorlama talep ve rekabeti ölçüyor, maliyeti değil. Yüksek skorlu
  bir bölge aynı zamanda pahalı olabilir.
- **Google Maps kapsama sınırı.** Yukarıda anlatıldığı gibi, işletme sayıları eksiksiz
  bir sayım değil.
- **Yaya trafiği verisi yok.** Erişilebilirlik yalnızca raylı sistem mesafesiyle
  ölçülüyor; otobüs hatları, cadde hiyerarşisi, yaya sayımı dahil değil.
- **Zamansal boyut yok.** Skorlar tek bir anın fotoğrafı; sezonluk dalgalanma
  (kırtasiyede Eylül, kafede yaz) modellenmiyor.
- **Regülasyon dahil değil.** Örneğin eczanelerde geçerli olan nüfus kotası ve
  eczaneler arası minimum mesafe kuralı gibi kısıtlar modele girmiyor.

---

## Lisans

Kod MIT lisanslı (bkz. [LICENSE](LICENSE)).

Veri Google Maps'ten toplandığı için Google'ın kullanım şartlarına tabidir; akademik
ve araştırma amaçlı paylaşılmıştır, ticari kullanım için Google Places API kullanılmalıdır.
OpenStreetMap kaynaklı katmanlar ODbL lisanslıdır.
