"""Çoklu AI sağlayıcı katmanı — sahte istemcilerle (ağ yok), SQLite + PostgreSQL.

Gemini → Groq sırası, ücretsiz kota dolunca ücretliye geçmeme, gerçek aday verisi kuralları (Gemini ücretsiz: asla;
Groq: ZDR + KVKK dayanağı + kurucu onayı), günlük sınırlar, kalan kota başlıkları, kullanım defteri, maliyet tahmini,
V10 açma/kapama önceliği ve CONTROL AI Yönetimi ekranı."""
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

import ai_providers as ap
import database
from tests.test_academy_results import academy  # noqa: F401


class RateLimited(Exception):
    status_code = 429


class Raw:
    def __init__(self, parsed, headers=None):
        self._parsed, self.headers = parsed, headers or {}

    def parse(self):
        return self._parsed


class FakeClient:
    def __init__(self, name, log, behaviour):
        self.name, self.log, self.behaviour = name, log, behaviour
        outer = self

        class Completions:
            class with_raw_response:
                @staticmethod
                def create(**options):
                    outer.log.append((outer.name, "chat", options))
                    result = outer.behaviour.get("chat", "Sentetik yanıt")
                    if isinstance(result, Exception):
                        raise result
                    usage = SimpleNamespace(prompt_tokens=1000, completion_tokens=200)
                    return Raw(SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=result))], usage=usage),
                               outer.behaviour.get("headers"))

        class Transcriptions:
            class with_raw_response:
                @staticmethod
                def create(**options):
                    outer.log.append((outer.name, "stt", options))
                    result = outer.behaviour.get("stt", "Merhaba bu sentetik bir Türkçe cümledir")
                    if isinstance(result, Exception):
                        raise result
                    return Raw(SimpleNamespace(text=result), outer.behaviour.get("headers"))

        self.chat = SimpleNamespace(completions=Completions)
        self.audio = SimpleNamespace(transcriptions=Transcriptions)

    def with_options(self, **_):
        return self


@pytest.fixture
def providers(academy, monkeypatch):
    for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(key, "test-" + key.lower())
    monkeypatch.delenv("ERNASA_ACADEMY_V10", raising=False)
    ap.initialize_schema()
    with closing(database.get_connection()) as db:
        for table in ("ernasa_ai_settings", "ernasa_ai_usage", "ernasa_ai_quota"):
            db.cursor().execute(f"DELETE FROM {table}")
        db.commit()
    ap._cache["value"] = None
    log, behaviour = [], {"gemini": {}, "groq": {}, "openai": {}}
    monkeypatch.setattr(ap, "_client", lambda name: FakeClient(name, log, behaviour[name]))
    return log, behaviour


def ledger():
    with closing(database.get_connection()) as db:
        c = db.cursor()
        c.execute("SELECT * FROM ernasa_ai_usage ORDER BY created_at")
        return [dict(r) for r in c.fetchall()]


@pytest.mark.parametrize("academy", ["sqlite", "postgres"], indirect=True)
def test_defaults_are_free_first_v10_off_and_no_real_data_to_any_provider(providers):
    log, _ = providers
    config = ap.settings(fresh=True)
    assert config["v10_enabled"] is False and config["paid_allowed"] is False and config["openai_enabled"] is False
    assert [e["provider"] for e in config["dialog"]] == ["gemini", "groq"]
    assert config["transcription"][0] == {"provider": "groq", "model": "whisper-large-v3-turbo"}
    assert ap.v10_enabled() is False
    assert not ap.available("dialog", "real") and not ap.available("transcription", "real")
    with ap.context(token_hash="a" * 64, data_class="real"):
        with pytest.raises(ap.AIUnavailable) as error:
            ap.chat("Gerçek aday cevabı")
    assert "gemini" in str(error.value) and "KVKK" in str(error.value) and log == []
    with ap.context(data_class="synthetic", purpose="selftest"):
        assert ap.chat("Sentetik soru") == "Sentetik yanıt"
    assert log[-1][0] == "gemini" and log[-1][2]["model"] == "gemini-3.1-flash-lite"
    assert log[-1][2]["reasoning_effort"] == "low"


@pytest.mark.parametrize("academy", ["sqlite", "postgres"], indirect=True)
def test_quota_falls_back_to_next_free_provider_and_never_to_paid(providers):
    log, behaviour = providers
    behaviour["gemini"]["chat"] = RateLimited("429 Too Many Requests: requests per day exceeded")
    behaviour["groq"]["headers"] = {"x-ratelimit-remaining-requests": "87", "x-ratelimit-limit-requests": "100"}
    ap.save({"openai_enabled": True}, "founder")  # OpenAI açık ama ücretli izin YOK
    with ap.context(data_class="synthetic"):
        assert ap.chat("Sentetik") == "Sentetik yanıt"
        assert [x[0] for x in log] == ["gemini", "groq"]
        assert ap.chat("Sentetik 2") == "Sentetik yanıt"
        assert [x[0] for x in log] == ["gemini", "groq", "groq"]  # Gemini kota beklemesinde, tekrar denenmez
        behaviour["groq"]["chat"] = RateLimited("429")
        with pytest.raises(ap.AIUnavailable) as error:
            ap.chat("Sentetik 3")
    assert "ücretli kullanım izni yok" in str(error.value)
    assert not any(x[0] == "openai" for x in log)  # ücretsiz kota dolunca ücretliye otomatik geçilmez
    statuses = [(r["provider"], r["status"]) for r in ledger()]
    assert ("gemini", "quota") in statuses and ("groq", "ok") in statuses
    quota = {q["provider"]: q for q in ap.dashboard()["quota"]}
    assert quota["gemini"]["blocked_until"] > ap._now().isoformat()
    # Ücretli izin verilirse (kurucu kararı) ancak o zaman OpenAI kullanılır
    ap.save({"paid_allowed": True}, "founder")
    with ap.context(data_class="synthetic"):
        assert ap.chat("Sentetik 4") == "Sentetik yanıt"
    assert log[-1][0] == "openai" and log[-1][2]["model"] == "gpt-5-mini"
    assert [r for r in ledger() if r["provider"] == "openai"][0]["paid"] == 1


@pytest.mark.parametrize("academy", ["sqlite", "postgres"], indirect=True)
def test_real_candidate_data_rules_gemini_never_groq_only_after_zdr_and_kvkk(providers):
    log, _ = providers
    assert ap.real_data_allowed("gemini") is False
    with pytest.raises(ValueError):
        ap.save({"groq_real_data": True}, "founder")  # ZDR + aktarım dayanağı olmadan onay verilemez
    with pytest.raises(ValueError):
        ap.save({"groq_real_data": True, "groq_zdr_confirmed": True}, "founder")
    with pytest.raises(ValueError):
        ap.save({"gemini_real_data": True}, "founder")  # böyle bir ayar yok: Gemini ücretsiz katmanı kapatılamaz
    ap.save({"groq_zdr_confirmed": True, "groq_transfer_basis": "kvkk_standart_sozlesme", "groq_real_data": True}, "founder")
    digest = "b" * 64
    with ap.context(token_hash=digest, data_class="real"):
        assert ap.chat("GİZLİ-ADAY-CEVABI") == "Sentetik yanıt"
        assert ap.transcribe(b"RIFF....", "audio/webm", "cevap.webm", seconds=4) .startswith("Merhaba")
    assert [x[0] for x in log] == ["groq", "groq"]  # Gemini atlandı
    assert log[1][2]["language"] == "tr" and log[1][2]["model"] == "whisper-large-v3-turbo"
    rows = ledger()
    assert all(r["token_hash"] == digest and r["data_class"] == "real" for r in rows)
    assert "GİZLİ-ADAY-CEVABI" not in json.dumps(rows, default=str)  # defter aday metnini saklamaz
    stt = next(r for r in rows if r["model"] == "whisper-large-v3-turbo")
    assert float(stt["audio_seconds"]) == 4.0 and stt["cost_usd"] == "0.000111"  # en az 10 sn faturalanır
    data = ap.dashboard()
    assert data["candidates"][0]["token_hash"] == digest[:10] and data["candidates"][0]["n"] == 2
    assert not any("test-" in json.dumps(p) for p in data["providers"])  # anahtar değeri asla gösterilmez


@pytest.mark.parametrize("academy", ["sqlite", "postgres"], indirect=True)
def test_daily_caps_audio_cap_missing_key_and_connection_test(providers, monkeypatch):
    log, _ = providers
    ap.save({"daily_request_caps": {"gemini": 1, "groq": 1, "openai": 0}, "daily_audio_seconds_cap": 20}, "founder")
    with ap.context(data_class="synthetic"):
        ap.chat("1")
        ap.chat("2")
        with pytest.raises(ap.AIUnavailable) as error:
            ap.chat("3")
    assert "günlük istek sınırına ulaşıldı" in str(error.value) and len(log) == 2
    ap.save({"daily_request_caps": {"gemini": 5, "groq": 5, "openai": 0}}, "founder")
    with ap.context(data_class="synthetic"), pytest.raises(ap.AIUnavailable) as error:
        ap.transcribe(b"x" * 200, "audio/webm", "a.webm", seconds=30)
    assert "ses süresi" in str(error.value)
    monkeypatch.delenv("GROQ_API_KEY")
    assert ap.connection_test("groq") == {"provider": "groq", "model": "openai/gpt-oss-120b", "ok": False,
                                          "detail": "API anahtarı tanımlı değil"}
    result = ap.connection_test("gemini")
    assert result["ok"] and log[-1][2]["messages"][0]["content"] == "Yalnızca 'tamam' yaz."
    assert ap.last_tests()[0]["provider"] == "gemini"


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_v10_switch_env_overrides_control_and_gateway_matches_v10_interface(providers, monkeypatch):
    assert ap.v10_enabled() is False
    ap.save({"v10_enabled": True}, "founder")
    assert ap.v10_enabled() is True
    monkeypatch.setenv("ERNASA_ACADEMY_V10", "off")
    assert ap.v10_enabled() is False  # acil kapatma anahtarı
    monkeypatch.setenv("ERNASA_ACADEMY_V10", "on")
    ap.save({"v10_enabled": False}, "founder")
    assert ap.v10_enabled() is True
    with ap.context(data_class="synthetic"):
        assert ap.GATEWAY.ai_configured() and ap.GATEWAY.v10_dialog("x") == "Sentetik yanıt"
        with pytest.raises(ap.AIUnavailable):
            ap.GATEWAY.synthesize_speech("Merhaba")  # sunucu seslendirmesi yalnız OpenAI + ücretli izinle
    with pytest.raises(PermissionError):
        ap.synthetic_speech_sample("Gerçek veri bağlamında kullanılamaz")
    with pytest.raises(ValueError):
        ap.save({"dialog": [{"provider": "openai", "model": "gpt-5"}]}, "founder")  # birincil zincir yalnız ücretsizler
    with pytest.raises(ValueError):
        ap.save({"api_key": "x"}, "founder")


def test_cost_estimates_use_dated_list_prices():
    from decimal import Decimal
    assert ap.estimate_cost("gemini-3.1-flash-lite", 1_000_000, 1_000_000) == Decimal("1.750000")
    assert ap.estimate_cost("whisper-large-v3-turbo", audio_seconds=3600) == Decimal("0.040000")
    assert ap.estimate_cost("openai/gpt-oss-120b", 1000, 1000) is None  # doğrulanmamış fiyat tahmine katılmaz


# --------------------------------------------------------------------------- CONTROL · AI Yönetimi ekranı
from tests.test_sales_hub import http, sign_in, store, web  # noqa: E402,F401

FOUNDER = "control_session=founder-cookie"


def control_post(web, data, cookie=FOUNDER, csrf="founder-csrf", path="/satis?tab=ai"):
    return http(web, path, "POST", data, cookie, csrf=csrf)


@pytest.mark.parametrize("academy", ["sqlite"], indirect=True)
def test_control_ai_management_screen_and_founder_only_commands(providers, web, store):
    log, behaviour = providers
    behaviour["groq"]["headers"] = {"x-ratelimit-remaining-requests": "99", "x-ratelimit-limit-requests": "100"}
    status, _, page = http(web, "/satis?tab=ai", cookie=FOUNDER)
    text = page.decode()
    assert status == 200 and 'aria-current="page">AI Yönetimi' in text
    for expected in ("Akademi V10 — aday erişimi", "Durum: <strong>KAPALI</strong>", "GEMINI_API_KEY", "GROQ_API_KEY",
                     "OPENAI_API_KEY", "Ücretli API kullanımına izin ver", "Test et", "Gerçek aday verisi için onaylı ve kullanılabilir diyalog sağlayıcısı yok",
                     "Google Gemini ücretsiz katmanına gerçek aday verisi gönderilmez", "Aday başına kullanım", "Bağlantı testi"):
        assert expected in text, expected
    assert "test-gemini_api_key" not in text and "test-groq_api_key" not in text  # anahtar değerleri gösterilmez
    # Bağlantı testi (sentetik) ve kalan kota
    assert control_post(web, {"action": "ai_test", "provider": "groq"})[0] == 303
    assert log[-1][0] == "groq" and log[-1][2]["messages"][0]["content"] == "Yalnızca 'tamam' yaz."
    text = http(web, "/satis?tab=ai", cookie=FOUNDER)[2].decode()
    assert "99 / 100 (sağlayıcı bildirdi" in text and "✓" in text
    # Model ve sınırlar
    status, _, body = control_post(web, {"action": "ai_settings", "group": "models",
        "dialog_primary": "groq|openai/gpt-oss-20b", "dialog_secondary": "gemini|gemini-2.5-flash-lite", "reasoning": "minimal",
        "transcription": "groq|whisper-large-v3", "cap_gemini": "300", "cap_groq": "80", "cap_openai": "0", "audio_cap": "3600",
        "openai_dialog_model": "gpt-5-mini"})
    assert status == 303, body
    config = ap.settings(fresh=True)
    assert config["dialog"][0] == {"provider": "groq", "model": "openai/gpt-oss-20b", "reasoning": "minimal"}
    assert config["transcription"][0]["model"] == "whisper-large-v3" and config["paid_allowed"] is False
    assert config["daily_request_caps"] == {"gemini": 300, "groq": 80, "openai": 0}
    bad = control_post(web, {"action": "ai_settings", "group": "models", "dialog_primary": "openai|gpt-5",
                             "dialog_secondary": "groq|openai/gpt-oss-20b", "reasoning": "low",
                             "transcription": "groq|whisper-large-v3", "openai_dialog_model": "gpt-5-mini"})
    assert bad[0] == 422
    # KVKK onayları: dayanak olmadan Groq gerçek veri onayı reddedilir
    assert control_post(web, {"action": "ai_settings", "group": "data", "groq_real_data": "1"})[0] == 422
    assert control_post(web, {"action": "ai_settings", "group": "data", "groq_zdr_confirmed": "1",
                              "groq_transfer_basis": "kvkk_standart_sozlesme", "groq_real_data": "1"})[0] == 303
    assert ap.real_data_allowed("groq") and not ap.real_data_allowed("gemini")
    # V10 açma: onay metni zorunlu
    assert control_post(web, {"action": "ai_v10", "state": "on"})[0] == 422
    assert ap.v10_enabled() is False
    assert control_post(web, {"action": "ai_v10", "state": "on", "confirm": "V10 AÇ"})[0] == 303
    assert ap.v10_enabled() is True
    assert control_post(web, {"action": "ai_v10", "state": "off"})[0] == 303 and ap.v10_enabled() is False
    # Satış temsilcisi AI ayarlarını göremez ve değiştiremez
    cookie, csrf = sign_in(web)
    assert http(web, "/sales?tab=ai", cookie=cookie)[0] == 404
    assert control_post(web, {"action": "ai_v10", "state": "on", "confirm": "V10 AÇ"}, cookie, csrf, "/sales")[0] == 403
    assert ap.v10_enabled() is False
    db, _ = store
    events = [r[0] for r in db.execute("SELECT event FROM sales_audit WHERE event LIKE 'ai_%' ORDER BY rowid").fetchall()]
    assert events == ["ai_connection_test", "ai_settings_changed", "ai_settings_changed", "ai_v10_enabled", "ai_v10_disabled"]
