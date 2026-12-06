# ShiftRelay

ShiftRelay, bir gönüllü ekibinin farklı programlarını ve vardiyalarını tek panoda yönetmesi için geliştirilmiş bir web uygulamasıdır. Koordinatör ve gönüllü aynı kayıtları kendi rollerine uygun ekranlardan görür. Uygulama verileri SQLite’ta saklar ve dış servise ihtiyaç duymaz.

## Demo

Python 3.10 veya daha yeni bir sürümle:

```bash
python3 app.py --demo
```

Tarayıcıda **http://127.0.0.1:8000** adresini aç. Terminalde örnek koordinatör ve üç gönüllü için ayrı giriş kodları gösterilir. **Gıda paketi hazırlığı** vardiyasında iki onaylı ve bir bekleyen gönüllü bulunur. Onaylı bir gönüllünün kaydını geri çekip sıradaki gönüllünün durumunun değiştiğini görebilirsin. Panodaki **Yenile** düğmesi diğer oturumlardaki değişiklikleri getirir. Demo kapandığında geçici veriler silinir.

Kalıcı yerel çalışma alanı için `python3 app.py` çalıştır. İlk başlangıçta terminalde gösterilen koordinatör kodunu sakla. Uygulama `data/shiftrelay.sqlite3` dosyasını kullanır. Başka bir dosya veya port seçmek için `--db` ve `--port` seçeneklerini kullan. Uygulama bu sürümde sadece çalıştığı bilgisayardan erişilebilir.

## Koordinatör

1. Program ve konum oluştur.
2. Bir veya 12 haftaya kadar tekrarlayan vardiyalar aç. Saatleri cihazının saat diliminde gir.
3. Gönüllü için giriş kodu üret. Kod ilk oluşturulduğunda görünür.
4. Boş yerleri, onaylı kayıtları ve bekleyenleri izle. Vardiyanın kontenjanını güncelle veya vardiyayı iptal et.
5. Vardiya başladıktan sonra katılımı işaretle. Raporu CSV olarak indir.

## Gönüllü

Vardiyaları program ve duruma göre filtrele, uygun olana katıl veya doluysa bekleme listesine gir. Bir yer boşalınca sırası en önde olan ve saati başka bir onaylı vardiyayla çakışmayan gönüllü onaylanır. Kendi kayıtlarını **Vardiyalarım** ekranında ve onaylı kayıtlarını takvim dosyasında görebilirsin. Vardiya değişiklikleri **Hareketler** ekranında görünür. Bu sürüm e-posta veya SMS göndermez.

## Araştırma

- [Reddit · Haftalık gönüllü planının Excel’de saatler aldığına dair koordinatör paylaşımı](https://www.reddit.com/r/volunteer/comments/1yb2qsv/volunteer_coordination_and_scheduling_advice/)
- [Reddit · Uygun maliyetli bir gönüllü kaydı ve çizelgeleme aracı arayan ekip](https://www.reddit.com/r/nonprofit/comments/1bpdb3k/volunteer_management_and_scheduling_software/)
- [X · Filipinler DSWD’nin gıda paketi hazırlamak için ek gönüllü çağrısı](https://x.com/dswdserves/status/1955464842959262029)
- [AmeriCorps ve ABD Nüfus Bürosu · ABD’de resmî gönüllülük araştırması](https://americorps.gov/sites/default/files/document/CEV2023_HeadlineReport_11052024_final_508.pdf)
- [JustSignup · Bekleme listesi sunan mevcut bir araç](https://justsignup.io/)

Bu ilk sürüm haftalık vardiya planlama, iptal sonrası yer doldurma ve programlar arası saat çakışmalarını kapsar. Karmaşık görev bağımlılıklarını otomatik planlamaz. Gönüllü başka bir gönüllünün adı veya yoklama geçmişini göremez.

## Test

```bash
python3 -m unittest -v
node --check web/ui.js
```

Python testleri gerçek SQLite veritabanında çalışır ve WSGI uygulamasını HTTP istekleriyle doğrudan çağırır. Eşzamanlı son yer kaydı, bekleme sırası, çakışma, toplu oluşturma, rol yetkileri, yoklama ve dışa aktarma akışlarını test eder.
