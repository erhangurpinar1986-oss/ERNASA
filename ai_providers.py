"""ERNASA Akademi V10 — çoklu AI sağlayıcı katmanı (Gemini → Groq; OpenAI isteğe bağlı, varsayılan kapalı).

Kurallar (kurucu kararı 02.12.2026):
* Birincil sağlayıcı Google Gemini, ikincisi Groq; Türkçe ses dökümü Groq Whisper.
* OpenAI isteğe bağlıdır ve varsayılan olarak KAPALIDIR; ücretli kullanım izni (varsayılan kapalı) olmadan çağrılmaz.
* Ücretsiz kota dolduğunda otomatik ücretli kullanıma geçilmez: kota (429) → sağlayıcı o gün için beklemeye alınır,
  zincirdeki bir sonraki ÜCRETSİZ sağlayıcı denenir; hiçbiri yoksa işlem "AI şu an kullanılamıyor" olarak durur.
* Gerçek aday verisi:
  - Gemini ücretsiz katmanına HİÇBİR KOŞULDA gönderilmez (Google koşulları: ücretsiz katmanda içerik ürün geliştirmede
    kullanılabilir ve kişisel veri gönderilmemesi istenir). Bu kural CONTROL'den kapatılamaz.
  - Groq'a yalnız CONTROL'de kurucu tarafından ZDR (Zero Data Retention) etkinleştirildiği ve KVKK yurt dışı aktarım
    dayanağı kaydedildiği onaylanınca gönderilir.
  - OpenAI (mevcut V9 altyapısı) yalnız CONTROL'de açılırsa ve ücretli kullanım izni verilmişse kullanılır.
* API anahtarları yalnız sunucu ortam değişkenlerindedir; ekranda ve kayıtlarda anahtar değeri hiçbir zaman yer almaz.
* Her çağrı kullanım defterine yazılır (sağlayıcı, model, amaç, aday özeti, token/ses süresi, tahmini maliyet, sonuç);
  aday metni defterde saklanmaz.
"""
from __future__ import annotations

import contextvars
import io
import json
import logging
import os
import threading
import time
import urllib.request
import wave
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from database import get_connection

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- sağlayıcılar ve modeller
PROVIDERS = {
    "gemini": {"label": "Google Gemini", "env": "GEMINI_API_KEY",
               "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "paid": False},
    "groq": {"label": "Groq", "env": "GROQ_API_KEY", "base_url": "https://api.groq.com/openai/v1", "paid": False},
    "openai": {"label": "OpenAI (isteğe bağlı, ücretli)", "env": "OPENAI_API_KEY", "base_url": None, "paid": True},
}
# Ücretsiz katmanda erişilebilir olduğu 02.12.2026'da sağlayıcı sayfalarından doğrulanan modeller.
DIALOG_MODELS = {
    "gemini": ("gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite"),
    "groq": ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"),
    "openai": ("gpt-5-mini", "gpt-5"),
}
STT_MODELS = {"groq": ("whisper-large-v3-turbo", "whisper-large-v3"), "openai": ("whisper-1",)}
SPEECH_SAMPLE_MODEL = "gemini-2.5-flash-preview-tts"  # yalnız sentetik öz-test sesi üretimi

# Liste fiyatları (USD) — 02.12.2026 sağlayıcı fiyat sayfaları. None: fiyat doğrulanmadı (maliyet "—" gösterilir).
# Ücretsiz katmandaki çağrılar ödenmez; tablo "ücretli olsaydı" eşdeğer maliyetini göstermek içindir.
PRICES_AS_OF = "2026-12-02"
TOKEN_PRICES = {  # (giriş, çıkış) / 1M token
    "gemini-3.1-flash-lite": (Decimal("0.25"), Decimal("1.50")),
    "gemini-3.5-flash": (Decimal("1.50"), Decimal("9.00")),
    "gemini-2.5-flash": (Decimal("0.30"), Decimal("2.50")),
    "gemini-2.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gpt-5-mini": (Decimal("0.25"), Decimal("2.00")),
}
AUDIO_HOUR_PRICES = {"whisper-large-v3-turbo": Decimal("0.04"), "whisper-large-v3": Decimal("0.111")}
GROQ_MIN_BILLED_SECONDS = 10

DEFAULTS = {
    "v10_enabled": False,
    "dialog": [{"provider": "gemini", "model": "gemini-3.1-flash-lite", "reasoning": "low"},
               {"provider": "groq", "model": "openai/gpt-oss-120b", "reasoning": "low"}],
    "transcription": [{"provider": "groq", "model": "whisper-large-v3-turbo"}],
    "openai_enabled": False,
    "openai_dialog_model": "gpt-5-mini",
    "paid_allowed": False,
    # Gerçek aday verisi onayları (KVKK/hukuki kontrol sonrası kurucu tarafından). Gemini ücretsiz: daima hayır.
    "groq_zdr_confirmed": False,
    "groq_transfer_basis": "",
    "groq_real_data": False,
    "openai_real_data": False,
    # Günlük yerel üst sınırlar (sağlayıcı kotasının altında kalmak için; 0 = kullanma)
    "daily_request_caps": {"gemini": 400, "groq": 90, "openai": 200},
    "daily_audio_seconds_cap": 6600,
}
SETTING_KEYS = tuple(DEFAULTS)
TRANSFER_BASES = ("", "kvkk_standart_sozlesme", "acik_riza_arizi", "yeterlilik_karari")


class AIUnavailable(RuntimeError):
    """Uygun (anahtarı olan, kotası kalan, veri sınıfına izinli, ücretsiz veya izinli) sağlayıcı yok."""


class QuotaExceeded(RuntimeError):
    pass


# --------------------------------------------------------------------------- şema
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS ernasa_ai_settings (
        key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT)""",
    """CREATE TABLE IF NOT EXISTS ernasa_ai_usage (
        id TEXT PRIMARY KEY, day TEXT NOT NULL, created_at TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
        purpose TEXT NOT NULL, token_hash TEXT, data_class TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
        input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
        audio_seconds REAL NOT NULL DEFAULT 0, cost_usd TEXT, paid INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER)""",
    "CREATE INDEX IF NOT EXISTS ernasa_ai_usage_day ON ernasa_ai_usage(day, provider)",
    "CREATE INDEX IF NOT EXISTS ernasa_ai_usage_token ON ernasa_ai_usage(token_hash)",
    """CREATE TABLE IF NOT EXISTS ernasa_ai_quota (
        provider TEXT NOT NULL, model TEXT NOT NULL, remaining_requests INTEGER, limit_requests INTEGER,
        remaining_tokens INTEGER, reset_requests TEXT, blocked_until TEXT, observed_at TEXT NOT NULL,
        PRIMARY KEY(provider, model))""",
)
_schema_lock = threading.Lock()
_schema_ready = None  # hangi veritabanı için şema doğrulandı


def initialize_schema():
    global _schema_ready
    with _schema_lock, closing(get_connection()) as db:
        c = db.cursor()
        for statement in SCHEMA:
            c.execute(statement)
        db.commit()
        _schema_ready = _db_key()


def _ensure():
    if _schema_ready != _db_key():
        initialize_schema()


def _now():
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- ayarlar (CONTROL)
_cache = {"at": 0.0, "value": None, "db": None}


def _db_key():
    import database
    return database.DATABASE_URL or str(getattr(database, "DATABASE_PATH", ""))


def settings(fresh=False):
    if (not fresh and _cache["value"] is not None and _cache["db"] == _db_key()
            and time.monotonic() - _cache["at"] < 15):
        return _cache["value"]
    _ensure()
    value = json.loads(json.dumps(DEFAULTS))
    with closing(get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT key,value_json FROM ernasa_ai_settings")
        for row in c.fetchall():
            if row["key"] in DEFAULTS:
                value[row["key"]] = json.loads(row["value_json"])
    _cache.update(at=time.monotonic(), value=value, db=_db_key())
    return value


def validate(update):
    """CONTROL'den gelen ayarları doğrular; bilinmeyen sağlayıcı/model ve anahtar değeri kabul edilmez."""
    current = settings(fresh=True)
    out = {}
    for key, value in update.items():
        if key not in DEFAULTS:
            raise ValueError(f"Bilinmeyen ayar: {key}")
        if key in ("dialog", "transcription"):
            # Birincil zincir yalnız ücretsiz sağlayıcılardan oluşur; OpenAI ayrı anahtarla (openai_enabled) eklenir.
            models = ({p: DIALOG_MODELS[p] for p in ("gemini", "groq")} if key == "dialog"
                      else {"groq": STT_MODELS["groq"]})
            if not isinstance(value, list) or not 1 <= len(value) <= 4:
                raise ValueError("Sağlayıcı sırası 1–4 öğe olmalı.")
            chain = []
            for item in value:
                provider, model = item.get("provider"), item.get("model")
                if provider not in models or model not in models[provider]:
                    raise ValueError(f"Desteklenmeyen sağlayıcı/model: {provider}/{model}")
                entry = {"provider": provider, "model": model}
                if key == "dialog" and item.get("reasoning") in ("minimal", "low", "medium"):
                    entry["reasoning"] = item["reasoning"]
                chain.append(entry)
            out[key] = chain
        elif key == "openai_dialog_model":
            if value not in DIALOG_MODELS["openai"]:
                raise ValueError("Desteklenmeyen OpenAI modeli.")
            out[key] = value
        elif key == "groq_transfer_basis":
            if value not in TRANSFER_BASES:
                raise ValueError("Geçersiz aktarım dayanağı.")
            out[key] = value
        elif key == "daily_request_caps":
            out[key] = {p: max(0, min(int(value.get(p, current[key].get(p, 0))), 100000)) for p in PROVIDERS}
        elif key == "daily_audio_seconds_cap":
            out[key] = max(0, min(int(value), 86400))
        else:
            out[key] = bool(value)
    merged = {**current, **out}
    if merged["groq_real_data"] and not (merged["groq_zdr_confirmed"] and merged["groq_transfer_basis"]):
        raise ValueError("Groq'a gerçek aday verisi için önce ZDR onayı ve KVKK yurt dışı aktarım dayanağı gerekir.")
    if merged["openai_real_data"] and not merged["openai_enabled"]:
        raise ValueError("OpenAI kapalıyken gerçek veri izni verilemez.")
    return out


def save(update, actor):
    """Kurucu (CONTROL) ayar değişikliği; değişen anahtarlar döndürülür."""
    clean = validate(update)
    stamp = _now().isoformat()
    with closing(get_connection()) as db:
        c = db.cursor()
        for key, value in clean.items():
            c.execute("DELETE FROM ernasa_ai_settings WHERE key=?", (key,))
            c.execute("INSERT INTO ernasa_ai_settings(key,value_json,updated_at,updated_by) VALUES(?,?,?,?)",
                      (key, json.dumps(value, ensure_ascii=False), stamp, str(actor)[:80]))
        db.commit()
    _cache["value"] = None
    return sorted(clean)


def v10_enabled():
    """V10 aday özelliği: ortam değişkeni acil anahtar (on/off); yoksa CONTROL ayarı (varsayılan kapalı)."""
    flag = os.getenv("ERNASA_ACADEMY_V10", "").strip().lower()
    if flag in ("1", "on", "true", "yes"):
        return True
    if flag in ("0", "off", "false", "no"):
        return False
    try:
        return bool(settings()["v10_enabled"])
    except Exception:  # ayar okunamazsa güvenli taraf: kapalı
        logger.warning("AI settings unavailable; V10 treated as disabled")
        return False


# --------------------------------------------------------------------------- uygunluk (veri sınıfı, ücret, kota)
def key_configured(provider):
    return bool(os.getenv(PROVIDERS[provider]["env"], "").strip())


def real_data_allowed(provider, config=None):
    config = config or settings()
    if provider == "gemini":
        return False  # ücretsiz katman: kişisel veri gönderilmez (kapatılamaz)
    if provider == "groq":
        return bool(config["groq_real_data"] and config["groq_zdr_confirmed"] and config["groq_transfer_basis"])
    if provider == "openai":
        return bool(config["openai_real_data"] and config["openai_enabled"])
    return False


def _day(moment=None):
    return (moment or _now()).date().isoformat()


def _usage_today(c, provider):
    c.execute("""SELECT COUNT(*) AS n, COALESCE(SUM(audio_seconds),0) AS s FROM ernasa_ai_usage
        WHERE day=? AND provider=? AND status IN ('ok','error')""", (_day(), provider))
    row = c.fetchone()
    return int(row["n"]), float(row["s"])


def _blocked(c, provider, model):
    c.execute("SELECT blocked_until FROM ernasa_ai_quota WHERE provider=? AND model=?", (provider, model))
    row = c.fetchone()
    return bool(row and row["blocked_until"] and row["blocked_until"] > _now().isoformat())


def eligibility(provider, model, data_class, config=None, audio_seconds=0.0):
    """None → kullanılabilir; aksi hâlde Türkçe gerekçe (CONTROL ekranında da gösterilir)."""
    config = config or settings()
    if provider == "openai" and not config["openai_enabled"]:
        return "OpenAI kapalı"
    if PROVIDERS[provider]["paid"] and not config["paid_allowed"]:
        return "ücretli kullanım izni yok"
    if not key_configured(provider):
        return "API anahtarı tanımlı değil"
    if data_class != "synthetic" and not real_data_allowed(provider, config):
        return "gerçek aday verisi için onaylı değil (KVKK/veri işleme)"
    cap = int(config["daily_request_caps"].get(provider, 0))
    _ensure()
    with closing(get_connection()) as db:
        c = db.cursor()
        used, seconds = _usage_today(c, provider)
        if used >= cap:
            return "günlük istek sınırına ulaşıldı"
        if audio_seconds and provider == "groq" and seconds + audio_seconds > config["daily_audio_seconds_cap"]:
            return "günlük ses süresi sınırına ulaşıldı"
        if _blocked(c, provider, model):
            return "sağlayıcı kotası doldu (sıfırlanma bekleniyor)"
    return None


# --------------------------------------------------------------------------- kullanım defteri
_context = contextvars.ContextVar("ernasa_ai_context", default={"token_hash": None, "data_class": "real", "purpose": "v10"})


@contextmanager
def context(token_hash=None, data_class="real", purpose="v10"):
    if data_class not in ("real", "synthetic"):
        raise ValueError("data_class")
    marker = _context.set({"token_hash": token_hash, "data_class": data_class, "purpose": purpose})
    try:
        yield
    finally:
        _context.reset(marker)


def estimate_cost(model, input_tokens=0, output_tokens=0, audio_seconds=0.0):
    if model in TOKEN_PRICES:
        price_in, price_out = TOKEN_PRICES[model]
        return ((Decimal(input_tokens) * price_in + Decimal(output_tokens) * price_out) / Decimal(1_000_000)).quantize(Decimal("0.000001"))
    if model in AUDIO_HOUR_PRICES:
        billed = max(Decimal(str(audio_seconds or 0)), Decimal(GROQ_MIN_BILLED_SECONDS))
        return (billed / Decimal(3600) * AUDIO_HOUR_PRICES[model]).quantize(Decimal("0.000001"))
    return None


def _record(provider, model, status, *, error=None, input_tokens=0, output_tokens=0, audio_seconds=0.0, latency_ms=None):
    ctx = _context.get()
    cost = estimate_cost(model, input_tokens, output_tokens, audio_seconds) if status == "ok" else None
    from uuid import uuid4
    try:
        with closing(get_connection()) as db:
            db.cursor().execute("""INSERT INTO ernasa_ai_usage(id,day,created_at,provider,model,purpose,token_hash,data_class,
                status,error,input_tokens,output_tokens,audio_seconds,cost_usd,paid,latency_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uuid4().hex, _day(), _now().isoformat(), provider, model, ctx["purpose"], ctx["token_hash"], ctx["data_class"],
                 status, (error or "")[:120] or None, int(input_tokens or 0), int(output_tokens or 0), float(audio_seconds or 0),
                 str(cost) if cost is not None else None, int(PROVIDERS[provider]["paid"]), latency_ms))
            db.commit()
    except Exception:
        logger.exception("AI usage ledger write failed")


def _observe_quota(provider, model, headers, blocked_seconds=None):
    """Groq x-ratelimit-* başlıklarından kalan kota; Gemini bu bilgiyi API'de paylaşmaz."""
    get = (lambda k: headers.get(k)) if headers is not None else (lambda k: None)
    as_int = lambda v: int(v) if v not in (None, "") and str(v).isdigit() else None
    blocked = (_now() + timedelta(seconds=blocked_seconds)).isoformat() if blocked_seconds else None
    remaining, limit = as_int(get("x-ratelimit-remaining-requests")), as_int(get("x-ratelimit-limit-requests"))
    if remaining is None and limit is None and blocked is None:
        return
    try:
        with closing(get_connection()) as db:
            c = db.cursor()
            c.execute("DELETE FROM ernasa_ai_quota WHERE provider=? AND model=?", (provider, model))
            c.execute("""INSERT INTO ernasa_ai_quota(provider,model,remaining_requests,limit_requests,remaining_tokens,
                reset_requests,blocked_until,observed_at) VALUES(?,?,?,?,?,?,?,?)""",
                (provider, model, remaining, limit, as_int(get("x-ratelimit-remaining-tokens")),
                 get("x-ratelimit-reset-requests"), blocked, _now().isoformat()))
            db.commit()
    except Exception:
        logger.exception("AI quota observation failed")


def _quota_block_seconds(error):
    """429: retry-after varsa o kadar, günlük kota iletisi varsa ertesi UTC gününe kadar beklemeye al."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    retry = headers.get("retry-after") if hasattr(headers, "get") else None
    text = str(error).lower()
    if "per day" in text or "requests per day" in text or "rpd" in text or "daily" in text:
        tomorrow = (_now() + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
        return int((tomorrow - _now()).total_seconds())
    try:
        return max(30, min(int(float(retry)), 6 * 3600)) if retry else 300
    except (TypeError, ValueError):
        return 300


def _status(error):
    return getattr(error, "status_code", None) or getattr(getattr(error, "response", None), "status_code", None)


# --------------------------------------------------------------------------- istemciler
_clients = {}
_client_lock = threading.Lock()


def _client(provider):
    from openai import OpenAI
    key = os.getenv(PROVIDERS[provider]["env"], "").strip()
    with _client_lock:
        cached = _clients.get(provider)
        if cached and cached[0] == key:
            return cached[1]
        kwargs = {"api_key": key, "max_retries": 0}
        if PROVIDERS[provider]["base_url"]:
            kwargs["base_url"] = PROVIDERS[provider]["base_url"]
        client = OpenAI(**kwargs)
        _clients[provider] = (key, client)
        return client


def _chain(kind, config):
    if kind == "dialog":
        chain = list(config["dialog"])
        if config["openai_enabled"]:
            chain.append({"provider": "openai", "model": config["openai_dialog_model"], "reasoning": "minimal"})
        return chain
    chain = list(config["transcription"])
    if config["openai_enabled"]:
        chain.append({"provider": "openai", "model": "whisper-1"})
    return chain


def available(kind="dialog", data_class=None):
    data_class = data_class or _context.get()["data_class"]
    config = settings()
    return any(eligibility(e["provider"], e["model"], data_class, config) is None for e in _chain(kind, config))


def chat(prompt, *, timeout=60):
    """Diyalog metni; zincirde ilk uygun sağlayıcı. Kota/hata → sıradaki ücretsiz sağlayıcı; ücretliye kendiliğinden geçmez."""
    ctx, config = _context.get(), settings()
    reasons = []
    for entry in _chain("dialog", config):
        provider, model = entry["provider"], entry["model"]
        why = eligibility(provider, model, ctx["data_class"], config)
        if why:
            reasons.append(f"{provider}/{model}: {why}")
            continue
        options = {"model": model, "messages": [{"role": "user", "content": prompt}]}
        if entry.get("reasoning"):
            options["reasoning_effort"] = entry["reasoning"]
        started = time.monotonic()
        try:
            raw = _client(provider).with_options(timeout=timeout).chat.completions.with_raw_response.create(**options)
            response = raw.parse()
            text = (response.choices[0].message.content or "").strip()
            if not text:
                raise ValueError("boş yanıt")
        except Exception as exc:
            status = _status(exc)
            if status == 429:
                _observe_quota(provider, model, None, _quota_block_seconds(exc))
                _record(provider, model, "quota", error="429")
                reasons.append(f"{provider}/{model}: kota doldu")
            else:
                _record(provider, model, "error", error=type(exc).__name__, latency_ms=int((time.monotonic() - started) * 1000))
                reasons.append(f"{provider}/{model}: {type(exc).__name__}")
            logger.warning("AI dialog %s/%s failed: %s", provider, model, type(exc).__name__)
            continue
        usage = getattr(response, "usage", None)
        _observe_quota(provider, model, getattr(raw, "headers", None))
        _record(provider, model, "ok", input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                output_tokens=getattr(usage, "completion_tokens", 0) or 0,
                latency_ms=int((time.monotonic() - started) * 1000))
        return text
    raise AIUnavailable("; ".join(reasons) or "sağlayıcı yok")


def transcribe(data, media_type, filename, *, seconds=None, timeout=120):
    """Türkçe ses dökümü (Groq Whisper; OpenAI yalnız açık ve ücretli izinliyse)."""
    ctx, config = _context.get(), settings()
    seconds = float(seconds or 0)
    reasons = []
    for entry in _chain("transcription", config):
        provider, model = entry["provider"], entry["model"]
        why = eligibility(provider, model, ctx["data_class"], config, audio_seconds=max(seconds, GROQ_MIN_BILLED_SECONDS))
        if why:
            reasons.append(f"{provider}/{model}: {why}")
            continue
        started = time.monotonic()
        try:
            raw = _client(provider).with_options(timeout=timeout).audio.transcriptions.with_raw_response.create(
                model=model, file=(filename, data, media_type), language="tr", response_format="json")
            text = (getattr(raw.parse(), "text", "") or "").strip()
            if not text:
                raise ValueError("boş döküm")
        except Exception as exc:
            if _status(exc) == 429:
                _observe_quota(provider, model, None, _quota_block_seconds(exc))
                _record(provider, model, "quota", error="429")
                reasons.append(f"{provider}/{model}: kota doldu")
            else:
                _record(provider, model, "error", error=type(exc).__name__)
                reasons.append(f"{provider}/{model}: {type(exc).__name__}")
            continue
        _observe_quota(provider, model, getattr(raw, "headers", None))
        _record(provider, model, "ok", audio_seconds=seconds, latency_ms=int((time.monotonic() - started) * 1000))
        return text
    raise AIUnavailable("; ".join(reasons) or "döküm sağlayıcısı yok")


def speech(text):
    """AI sorusunun seslendirilmesi: yalnız OpenAI açık ve ücretli izinliyse; aksi hâlde tarayıcı sesi kullanılır."""
    config = settings()
    if eligibility("openai", "gpt-4o-mini-tts", _context.get()["data_class"], config) is not None:
        raise AIUnavailable("sunucu seslendirmesi kapalı; tarayıcı sesi kullanılır")
    from services import ai_service
    data = ai_service.synthesize_speech(text)
    _record("openai", "gpt-4o-mini-tts", "ok")
    return data


def synthetic_speech_sample(text, *, timeout=60):
    """Yalnız sentetik öz-test: Gemini TTS (ücretsiz önizleme) ile Türkçe cümleyi WAV olarak üretir."""
    if _context.get()["data_class"] != "synthetic":
        raise PermissionError("Yalnız sentetik test verisiyle kullanılabilir.")
    why = eligibility("gemini", SPEECH_SAMPLE_MODEL, "synthetic")
    if why:
        raise AIUnavailable(why)
    body = json.dumps({"contents": [{"parts": [{"text": text}]}],
                       "generationConfig": {"responseModalities": ["AUDIO"],
                                            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Kore"}}}}}).encode()
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{SPEECH_SAMPLE_MODEL}:generateContent",
        data=body, method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": os.getenv("GEMINI_API_KEY", "").strip()})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except Exception as exc:
        _record("gemini", SPEECH_SAMPLE_MODEL, "error", error=type(exc).__name__)
        raise
    import base64
    pcm = base64.b64decode(payload["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
    _record("gemini", SPEECH_SAMPLE_MODEL, "ok")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(24000)
        out.writeframes(pcm)
    return buffer.getvalue()


def connection_test(provider):
    """CONTROL bağlantı testi: sentetik tek cümle; aday verisi gönderilmez."""
    config = settings(fresh=True)
    if provider not in PROVIDERS:
        raise ValueError("Bilinmeyen sağlayıcı.")
    model = {"gemini": config["dialog"][0]["model"] if config["dialog"][0]["provider"] == "gemini" else DIALOG_MODELS["gemini"][0],
             "groq": next((e["model"] for e in config["dialog"] if e["provider"] == "groq"), DIALOG_MODELS["groq"][0]),
             "openai": config["openai_dialog_model"]}[provider]
    why = eligibility(provider, model, "synthetic", config)
    if why:
        return {"provider": provider, "model": model, "ok": False, "detail": why}
    started = time.monotonic()
    with context(data_class="synthetic", purpose="connection_test"):
        try:
            raw = _client(provider).with_options(timeout=30).chat.completions.with_raw_response.create(
                model=model, messages=[{"role": "user", "content": "Yalnızca 'tamam' yaz."}])
            response = raw.parse()
            _observe_quota(provider, model, getattr(raw, "headers", None))
            usage = getattr(response, "usage", None)
            _record(provider, model, "ok", input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
                    output_tokens=getattr(usage, "completion_tokens", 0) or 0)
            text = (response.choices[0].message.content or "").strip()
            return {"provider": provider, "model": model, "ok": True, "detail": text[:40],
                    "latency_ms": int((time.monotonic() - started) * 1000)}
        except Exception as exc:
            status = _status(exc)
            _record(provider, model, "quota" if status == 429 else "error", error=str(status or type(exc).__name__))
            return {"provider": provider, "model": model, "ok": False,
                    "detail": "kota doldu" if status == 429 else f"hata: {status or type(exc).__name__}"}


def last_tests():
    """Her sağlayıcının son bağlantı testi (kullanım defterinden)."""
    _ensure()
    with closing(get_connection()) as db:
        c = db.cursor()
        c.execute("""SELECT provider,status,error,created_at FROM ernasa_ai_usage u WHERE purpose='connection_test'
            AND created_at=(SELECT MAX(created_at) FROM ernasa_ai_usage v WHERE v.purpose='connection_test'
            AND v.provider=u.provider)""")
        return [dict(r) for r in c.fetchall()]


# --------------------------------------------------------------------------- V10 için ai_service uyumlu ağ geçidi
class V10Gateway:
    """academy_v10'un beklediği arayüz (v10_dialog, transcribe_recording, synthesize_speech, ai_configured)."""

    def ai_configured(self):
        return available("dialog")

    def v10_dialog(self, prompt):
        return chat(prompt)

    def transcribe_recording(self, data, media_type, filename, seconds=None):
        return transcribe(data, media_type, filename, seconds=seconds)

    def synthesize_speech(self, text):
        return speech(text)

    def evaluate_training(self, prompt):  # nihai değerlendirme mevcut V9 altyapısında kalır
        from services import ai_service
        return ai_service.evaluate_training(prompt)


GATEWAY = V10Gateway()


# --------------------------------------------------------------------------- CONTROL ekranı verisi
def dashboard(days=7):
    _ensure()
    config = settings(fresh=True)
    today = _day()
    since = (_now() - timedelta(days=days - 1)).date().isoformat()
    with closing(get_connection()) as db:
        c = db.cursor()
        c.execute("""SELECT day,provider,model,status,COUNT(*) AS n,SUM(input_tokens) AS tin,SUM(output_tokens) AS tout,
            SUM(audio_seconds) AS secs FROM ernasa_ai_usage WHERE day>=? GROUP BY day,provider,model,status
            ORDER BY day DESC,provider,model""", (since,))
        rows = [dict(r) for r in c.fetchall()]
        c.execute("""SELECT token_hash,COUNT(*) AS n,SUM(input_tokens) AS tin,SUM(output_tokens) AS tout,
            SUM(audio_seconds) AS secs,MAX(created_at) AS last FROM ernasa_ai_usage
            WHERE token_hash IS NOT NULL AND day>=? AND status='ok' GROUP BY token_hash ORDER BY last DESC LIMIT 50""", (since,))
        candidates = [dict(r) for r in c.fetchall()]
        c.execute("""SELECT model,input_tokens,output_tokens,audio_seconds,cost_usd,paid,token_hash FROM ernasa_ai_usage
            WHERE day>=? AND status='ok'""", (since,))
        costs = c.fetchall()
        c.execute("SELECT * FROM ernasa_ai_quota ORDER BY provider,model")
        quota = [dict(r) for r in c.fetchall()]
        today_counts = {p: _usage_today(c, p) for p in PROVIDERS}
    equivalent, paid, per_candidate = Decimal(0), Decimal(0), {}
    for r in costs:
        value = Decimal(r["cost_usd"]) if r["cost_usd"] else Decimal(0)
        equivalent += value
        if r["paid"]:
            paid += value
        if r["token_hash"]:
            per_candidate[r["token_hash"]] = per_candidate.get(r["token_hash"], Decimal(0)) + value
    for item in candidates:
        item["cost_usd"] = str(per_candidate.get(item["token_hash"], Decimal(0)).quantize(Decimal("0.0001")))
        item["token_hash"] = item["token_hash"][:10]
    providers = []
    for name, meta in PROVIDERS.items():
        used, seconds = today_counts[name]
        providers.append({
            "id": name, "label": meta["label"], "key_env": meta["env"], "key_configured": key_configured(name),
            "paid": meta["paid"], "requests_today": used, "audio_seconds_today": round(seconds, 1),
            "daily_cap": config["daily_request_caps"].get(name, 0),
            "real_data_allowed": real_data_allowed(name, config),
            "dialog_ready_real": eligibility(name, (next((e["model"] for e in _chain("dialog", config) if e["provider"] == name), DIALOG_MODELS[name][0])), "real", config),
        })
    return {"settings": config, "providers": providers, "usage": rows, "candidates": candidates, "quota": quota,
            "equivalent_cost_usd": str(equivalent.quantize(Decimal("0.0001"))), "paid_cost_usd": str(paid.quantize(Decimal("0.0001"))),
            "prices_as_of": PRICES_AS_OF, "today": today, "days": days,
            "real_dialog_available": available("dialog", "real"), "real_transcription_available": available("transcription", "real"),
            "v10_effective": v10_enabled(), "env_override": os.getenv("ERNASA_ACADEMY_V10", "").strip().lower() or None}
