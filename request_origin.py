"""Aday tarafı yazma isteklerinde ortak kaynak (CSRF) doğrulaması.

Kabul edilen durumlar (hepsi tarayıcının kendisinin eklediği, sayfa betiğinin değiştiremeyeceği başlıklara dayanır):
1. Origin başlığı ERNASA alan adlarından biri (TRUSTED + ERNASA_TRUSTED_ORIGINS).
2. Origin başlığı isteğin gönderildiği sunucunun kendisi (şema + Host; Render'da şema X-Forwarded-Proto'dan).
   Böylece hizmet hangi alan adıyla açılırsa açılsın (ernasa.com, ernasa.onrender.com veya yeni bir özel alan adı)
   aynı sayfadan gelen gönderim kabul edilir; başka sitelerin Origin'i hiçbir zaman sunucunun Host'u olamaz.
3. Origin "null" veya hiç yoksa (ör. `Referrer-Policy: no-referrer` sayfalarında tarayıcılar POST isteğinde
   `Origin: null` gönderir) yalnızca `Sec-Fetch-Site: same-origin` varsa.
Başka sitelerden gelen istekler (cross-site / same-site farklı köken) reddedilir.
"""
import os

TRUSTED = ("https://ernasa.com", "https://www.ernasa.com", "https://ernasa.onrender.com")
LOCAL = ("http://localhost:8081", "http://127.0.0.1:8081")


def trusted_origins():
    allowed = set(TRUSTED)
    allowed.update(o.strip().rstrip("/") for o in os.getenv("ERNASA_TRUSTED_ORIGINS", "").split(",") if o.strip())
    if os.getenv("ERNASA_IK_LOCAL_PREVIEW") == "1":
        allowed.update(LOCAL)
    return allowed


def _own_origin(request):
    """İsteğin geldiği sunucunun kökeni: şema + Host (küçük harf). Host yoksa None."""
    host = (request.headers.get("host") or "").strip().lower()
    if not host or any(c in host for c in "/\\@ "):
        return None
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if proto not in ("http", "https"):
        url = getattr(request, "url", None)
        proto = getattr(url, "scheme", "") or "https"
    if proto == "https" and host.endswith(":443"):
        host = host[:-4]
    if proto == "http" and host.endswith(":80"):
        host = host[:-3]
    return f"{proto}://{host}"


def same_origin(request) -> bool:
    origin = (request.headers.get("origin") or "").strip()
    if origin and origin != "null":
        origin = origin.rstrip("/").lower()
        return origin in trusted_origins() or origin == _own_origin(request)
    return (request.headers.get("sec-fetch-site") or "").lower() == "same-origin"
