"""Aday tarafı yazma isteklerinde ortak kaynak (CSRF) doğrulaması.

Kabul: Origin başlığı ERNASA alan adlarından biri ise; ya da tarayıcı Origin'i "null" gönderiyor veya hiç
göndermiyorsa (ör. Safari/WebKit, `Referrer-Policy: no-referrer` sayfalarında POST isteğinde Origin'i
"null" yazar) yalnızca tarayıcının kendisinin eklediği ve sayfa betiğinin değiştiremeyeceği
`Sec-Fetch-Site: same-origin` başlığı varsa. Başka sitelerden gelen istekler (cross-site) reddedilir.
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


def same_origin(request) -> bool:
    origin = (request.headers.get("origin") or "").strip()
    if origin and origin != "null":
        return origin.rstrip("/") in trusted_origins()
    return (request.headers.get("sec-fetch-site") or "").lower() == "same-origin"
