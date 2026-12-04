# ERNASA SIP köprüsü (aracı platformsuz LARA telefonu)

**Durum:** Kod yazıldı ve birim testleriyle sınandı (`tests/test_telephony_bridge.py`). Gerçek Netgsm hattı, Asterisk ve
OpenAI Realtime ile **uçtan uca sınanmadı**: hat satın alınmadı, ücretli abonelik başlatılmadı.

## Neden ayrı sunucu?
Render web servisleri yalnız HTTP(S) kabul eder; SIP (TCP/UDP 5060) ve RTP (UDP) trafiği alamaz. Telefon sesi bu yüzden
ana ERNASA sisteminden **yalıtılmış** küçük bir sunucuda işlenir. Köprü ERNASA veritabanına bağlanmaz; yalnız
`/control/nexus/hook/bridge` ucuna HMAC imzalı istek gönderir.

```
Netgsm 0850/0216 ─SIP(TCP)/RTP─▶ Asterisk (pjsip) ─AudioSocket─▶ bridge.py ─WSS─▶ OpenAI Realtime (audio/pcmu)
                                                                  └─HTTPS+HMAC─▶ CONTROL › NEXUS (LARA araçları)
```

## Kurulum özeti (kurucu onayından sonra)
1. Türkiye veya AB'de küçük bir Linux sunucu (2 vCPU / 2 GB yeterli). Yalnız resmî dağıtım paketleri:
   `apt install asterisk` (Debian/Ubuntu resmî deposu; AudioSocket ve func_curl modülleri dahil).
2. Güvenlik duvarı: SIP 5060/TCP ve RTP 10000–20000/UDP **yalnız Netgsm IP bloğuna** açık; köprü HTTP ucu yalnız
   ters vekil (TLS) arkasında; SSH anahtarla. AMI yalnız 127.0.0.1.
3. `asterisk/pjsip.conf` ve `asterisk/extensions.conf` şablonlarını kopyalayın; SIP kullanıcı adı/şifresi yalnız
   sunucudaki `pjsip_secrets.conf` dosyasına (izin 600) yazılır.
4. Netgsm Online İşlemler › Ses Hizmeti › Ayarlar › SIP Bilgileri: SIP Trunk = sunucu IP'si, port 5060, protokol TCP;
   arayan prefix `0`, aranan prefix `+90` (Netgsm bilgi bankası).
5. Köprü ortam değişkenleri: `OPENAI_API_KEY` (ayrı, limitli proje anahtarı), `ERNASA_NEXUS_BRIDGE_SECRET` (≥32,
   CONTROL ile aynı), `ERNASA_BRIDGE_CONTROL_HOOK=https://ernasa.com/control/nexus/hook/bridge`,
   `ERNASA_BRIDGE_AMI_USER/SECRET`, `ERNASA_BRIDGE_CALLER_ID=<ERNASA numarası>`.
6. CONTROL'de: `ERNASA_NEXUS_BRIDGE_URL=https://<köprü>` ve aynı `ERNASA_NEXUS_BRIDGE_SECRET`; NEXUS › Aramalar ›
   sağlayıcı "Netgsm SIP + ERNASA SIP köprüsü" → KAAN ön denetimi → kanal aç.
7. `python3 -m telephony_bridge.bridge` (systemd hizmeti; ayrı kullanıcı, yalnız bu klasöre erişim).

## Bilinen sınırlar
- Netgsm düz ses hizmeti TLS/SRTP desteklemiyor (Netgsm bilgi bankası); operatör bacağında ses şifresiz taşınır.
- OpenAI'nin doğrudan SIP (GPT-Live) uç noktası TLS + SRTP istediği için Netgsm doğrudan OpenAI'ye bağlanamaz;
  arada bu köprü (veya Vapi) gerekir.
- Gemini Live: değerlendirildi; bu sürümde uygulanmadı (bkz. NEXUS devir raporu, sağlayıcı karşılaştırması).
