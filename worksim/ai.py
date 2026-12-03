"""Yapay zekâ müşteri rolü: yalnız sözlendirme.

Müşterinin ne söyleyeceği (gizli bilgi, itiraz, ikna olup olmadığı) ``cases.py`` ve ``engine.py``
kurallarıyla belirlenir. Yapay zekâ bu çekirdek içeriği müşterinin ağzından doğal bir mesaja
çevirir. Eşdeğer zorluğu korumak için çıktı denetlenir: yeni rakam, yeni talep ya da aşırı uzun
cevap çıkarsa çekirdek metin aynen kullanılır. Yapılandırma yoksa veya hata olursa da şablon kullanılır.
"""
import json
import os
import re
import urllib.request

API_URL = "https://api.openai.com/v1/responses"
_NUM = re.compile(r"\d+")


def configured_mode():
    """Atama sırasında sabitlenen müşteri modu: 'ai' veya 'template'."""
    wanted = os.getenv("WORKSIM_AI_CUSTOMER", "auto").strip().lower()
    if wanted in ("off", "template", "0", "false"):
        return "template"
    return "ai" if os.getenv("OPENAI_API_KEY") else "template"


def _prompt(case, core, history):
    lines = "\n".join(f"{'Müşteri' if m['from'] == 'customer' else 'Temsilci'}: {m['text']}" for m in history[-4:])
    return (
        "Bir satış eğitim simülasyonunda B2B müşteri rolündesin. Türkçe, doğal ve kısa (en fazla 3 cümle) yaz.\n"
        f"Rolün: {case['contact']}, {case['role']}, {case['company']}. Kişilik: {case['persona']}\n"
        "KURALLAR: Aşağıdaki ÇEKİRDEK MESAJIN anlamını aynen ilet. Yeni bilgi, yeni rakam, yeni talep veya yeni itiraz "
        "ekleme; çekirdekte olmayan hiçbir sayı yazma. Temsilcinin son mesajına bir yarım cümleyle değinebilirsin. "
        "Bir yapay zekâ olduğunu söyleme.\n"
        f"Son yazışma:\n{lines}\n\nÇEKİRDEK MESAJ: {core}\n\nYalnız müşterinin mesajını yaz."
    )


def _guard(core, text):
    if not text or len(text) > max(420, int(len(core) * 1.8)):
        return False
    allowed = set(_NUM.findall(core))
    return set(_NUM.findall(text)) <= allowed


def _call_openai(prompt, timeout):
    body = {"model": os.getenv("WORKSIM_AI_MODEL", "gpt-5-mini"), "input": prompt,
            "reasoning": {"effort": "minimal"}}
    req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    if data.get("output_text"):
        return data["output_text"].strip()
    parts = [c.get("text", "") for item in data.get("output", []) for c in item.get("content", []) or []
             if c.get("type") in ("output_text", "text")]
    return " ".join(p for p in parts if p).strip()


def verbalize(mode, case, core, history, caller=None):
    """Döner: (metin, kullanılan_mod). ``caller`` testlerde ağ yerine kullanılır."""
    if mode != "ai":
        return core, "template"
    try:
        text = (caller or _call_openai)(_prompt(case, core, history), float(os.getenv("WORKSIM_AI_TIMEOUT", "20")))
    except Exception:
        return core, "template-fallback"
    text = (text or "").strip().strip('"')
    if not _guard(core, text):
        return core, "template-guard"
    return text, "ai"
