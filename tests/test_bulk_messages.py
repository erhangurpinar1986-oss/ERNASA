"""Toplu Aday İletişim Modülü — sentetik veriyle uçtan uca testler (SQLite + PostgreSQL).

Gerçek adaylara e-posta GÖNDERİLMEZ: sağlayıcı her testte sahte (mock) gönderici ile değiştirilir ve
gerçek ağ çağrısı yapılırsa test başarısız olur. Tüm adresler example.test alan adındadır.
"""
import os
from contextlib import closing
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

import ats
import bulk_messages as bulk
import database
import recruitment
from services import invite_email

pytestmark = pytest.mark.parametrize("env", ["sqlite", "postgres"], indirect=True)


def _all(sql, params=()):
    with closing(database.get_connection()) as db:
        cursor = db.cursor()
        cursor.execute(sql, params)
        return [dict(r) for r in cursor.fetchall()]


def _one(sql, params=()):
    rows = _all(sql, params)
    return rows[0] if rows else None


def _exec(sql, params=()):
    with closing(database.get_connection()) as db:
        cursor = db.cursor()
        cursor.execute(sql, params)
        db.commit()


class FakeProvider:
    """Mock e-posta servisi: her çağrı TEK alıcıya tek iletidir; CC/BCC parametresi yoktur."""

    def __init__(self):
        self.calls, self.fail = [], []

    def __call__(self, recipient, subject, body, *, idempotency_key):
        assert isinstance(recipient, str) and "," not in recipient and ";" not in recipient
        assert recipient.endswith(".test"), "Testte gerçek alan adına gönderim yapılamaz"
        if self.fail:
            raise self.fail.pop(0)
        self.calls.append({"to": recipient, "subject": subject, "body": body, "key": idempotency_key})
        return "<synthetic-%s@brevo.invalid>" % uuid4().hex[:10]


def _drain(provider):
    while bulk.process_one(provider):
        pass


@pytest.fixture
def env(tmp_path, monkeypatch, request):
    dsn = None
    if request.param == "postgres":
        dsn = os.getenv("HR_FLOW_TEST_POSTGRES_DSN")
        if not dsn:
            pytest.skip("Isolated PostgreSQL DSN required")
        import psycopg2
        from psycopg2.extensions import make_dsn
        schema = "bulk_test_" + uuid4().hex
        with closing(psycopg2.connect(dsn)) as connection, connection:
            connection.cursor().execute("CREATE SCHEMA " + schema)
        dsn = make_dsn(dsn, options="-csearch_path=" + schema)
    monkeypatch.setattr(database, "DATABASE_URL", dsn)
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "bulk.db")
    monkeypatch.delenv("ERNASA_EMAIL_SANDBOX_DIR", raising=False)
    monkeypatch.delenv("ERNASA_BULK_EMAIL_MAX_RECIPIENTS", raising=False)

    def network_forbidden(*args, **kwargs):
        raise AssertionError("Testlerde gerçek e-posta sağlayıcısı çağrılamaz")
    monkeypatch.setattr(invite_email, "urlopen", network_forbidden)
    database.initialize_database()
    bulk.initialize_schema()
    bulk.THROTTLE.sent.clear()
    bulk.THROTTLE.paused_until = 0.0

    def manager_of(company_id, user_id, name):
        return SimpleNamespace(company_id=company_id, user_id=user_id, role="hr_manager", products=("ats",),
                               company_name=name, user_name="Yönetici " + str(user_id), permissions=())

    a = manager_of(5101, 31, "Anka Lojistik A.Ş.")
    b = manager_of(5202, 41, "Başka Firma Ltd.")
    positions = {}
    for actor, names in ((a, ("Depo Sorumlusu", "Satış Temsilcisi")), (b, ("Muhasebe Uzmanı",))):
        dept = recruitment.add_department(actor, "Operasyon")
        for name in names:
            positions[(actor.company_id, name)] = recruitment.save_position(
                actor, recruitment.Position(name=name, department_id=dept["id"]))["id"]

    def apply(actor, name, email, position):
        return ats.create_application(actor, ats.ApplicationCreate(
            name=name, email=email, position_id=positions[(actor.company_id, position)]))["id"]

    apps = {
        "ayse": apply(a, "Ayşe Nur Sentetik", "ayse@example.test", "Depo Sorumlusu"),
        "burak": apply(a, "Burak Örnek", "burak@example.test", "Depo Sorumlusu"),
        "cem": apply(a, "Cem Deneme", "cem@example.test", "Satış Temsilcisi"),
        "other": apply(b, "Deniz Başka", "deniz@example.test", "Muhasebe Uzmanı"),
    }
    staff = SimpleNamespace(company_id=a.company_id, user_id=77, role="hr_staff", products=("ats",),
                            company_name=a.company_name, user_name="Personel", permissions=())
    return SimpleNamespace(a=a, b=b, staff=staff, apps=apps, positions=positions, apply=apply)


def _request(ids, subject="{{company_name}} | {{position}}", body="Merhaba {{first_name}} {{last_name}},\n"
             "{{full_name}} için {{position}} bilgilendirmesi.", key=None):
    return bulk.SendRequest(application_ids=list(ids), subject=subject, body=body, confirm=True,
                            idempotency_key=key or uuid4().hex)


def _snapshot():
    return {"applications": _all("SELECT id,stage,closure,revision,assigned_user_id FROM ats_applications ORDER BY id"),
            "candidates": _all("SELECT id,name,email FROM ats_candidates ORDER BY id")}


# ---------------------------------------------------------------------------------------------------- testler
def test_single_selection_personalized_message(env):
    before = _snapshot()
    preview = bulk.preview(env.a, bulk.Selection(application_ids=[env.apps["ayse"]],
                                                 subject="{{company_name}} | {{position}}",
                                                 body="Merhaba {{first_name}} ({{last_name}} / {{full_name}})"))
    assert preview["counts"] == {"total": 1, "sendable": 1, "invalid_email": 0, "duplicate": 0}
    sample = preview["samples"][0]
    assert sample["subject"] == "Anka Lojistik A.Ş. | Depo Sorumlusu"
    assert sample["body"].startswith("Merhaba Ayşe Nur (Sentetik / Ayşe Nur Sentetik)")
    assert not bulk.VARIABLE_PATTERN.search(sample["body"])
    provider = FakeProvider()
    # Önizleme ve kuyruğa alma e-posta göndermez
    result = bulk.send(env.a, _request([env.apps["ayse"]]))
    assert provider.calls == [] and result["summary"]["pending"] == 1
    _drain(provider)
    assert len(provider.calls) == 1
    call = provider.calls[0]
    assert call["to"] == "ayse@example.test" and call["key"].startswith("ernasa-bulk-")
    assert call["subject"] == "Anka Lojistik A.Ş. | Depo Sorumlusu"
    assert "Merhaba Ayşe Nur Sentetik" in call["body"] and "Ayşe Nur Sentetik için Depo Sorumlusu" in call["body"]
    summary = bulk.get_campaign(env.a, result["campaign"]["id"])["summary"]
    assert summary["success"] == 1 and summary["delivered"] == 0 and summary["pending"] == 0
    # Mesaj gönderimi işe alım kararını / aşamayı / aday kaydını değiştirmez
    assert _snapshot() == before
    assert _one("SELECT COUNT(*) AS n FROM recruitment_audit WHERE event='bulk_message_queued' AND target=?",
                (result["campaign"]["id"],))["n"] == 1


def test_multi_selection_sends_separate_private_emails(env):
    ids = [env.apps["ayse"], env.apps["burak"], env.apps["cem"]]
    provider = FakeProvider()
    result = bulk.send(env.a, _request(ids))
    assert result["summary"]["total"] == 3
    _drain(provider)
    assert sorted(c["to"] for c in provider.calls) == ["ayse@example.test", "burak@example.test", "cem@example.test"]
    for call in provider.calls:
        others = {"ayse@example.test", "burak@example.test", "cem@example.test"} - {call["to"]}
        assert not any(o in call["body"] or o in call["subject"] for o in others)
    by_to = {c["to"]: c for c in provider.calls}
    assert "Cem Deneme için Satış Temsilcisi" in by_to["cem@example.test"]["body"]
    assert "Burak Örnek için Depo Sorumlusu" in by_to["burak@example.test"]["body"]
    assert len({c["key"] for c in provider.calls}) == 3
    rows = _all("SELECT status,provider_message_id FROM bulk_message_recipients")
    assert all(r["status"] == "provider_accepted" and r["provider_message_id"] for r in rows)


def test_filtered_selection_uses_same_filters_and_cap(env, monkeypatch):
    depo = env.positions[(env.a.company_id, "Depo Sorumlusu")]
    data = bulk.filtered_ids(env.a, position_id=depo)
    assert sorted(data["application_ids"]) == sorted([env.apps["ayse"], env.apps["burak"]])
    assert data["total"] == 2 and not data["truncated"]
    assert bulk.filtered_ids(env.a, search="cem")["application_ids"] == [env.apps["cem"]]
    monkeypatch.setenv("ERNASA_BULK_EMAIL_MAX_RECIPIENTS", "2")
    capped = bulk.filtered_ids(env.a)
    assert len(capped["application_ids"]) == 2 and capped["truncated"] and capped["total"] == 3
    with pytest.raises(HTTPException) as error:
        bulk.send(env.a, _request([env.apps["ayse"], env.apps["burak"], env.apps["cem"]]))
    assert error.value.status_code == 422
    # Diğer firmanın adayları filtre sonucuna hiç girmez
    assert env.apps["other"] not in bulk.filtered_ids(env.a)["application_ids"]


def test_duplicate_sends_are_blocked(env):
    provider = FakeProvider()
    key = uuid4().hex
    first = bulk.send(env.a, _request([env.apps["ayse"], env.apps["ayse"]], key=key))
    assert first["summary"]["total"] == 1  # aynı başvuru iki kez seçilse de tek kayıt
    replay = bulk.send(env.a, _request([env.apps["ayse"]], key=key))  # çift tıklama / ağ tekrarı
    assert replay["replayed"] and replay["campaign"]["id"] == first["campaign"]["id"]
    _drain(provider)
    assert len(provider.calls) == 1
    # Aynı içerik 24 saat içinde aynı adaya tekrar gönderilmez
    again = bulk.send(env.a, _request([env.apps["ayse"], env.apps["burak"]]))
    statuses = {r["application_id"]: r["status"] for r in bulk.get_campaign(env.a, again["campaign"]["id"])["recipients"]}
    assert statuses == {env.apps["ayse"]: "duplicate", env.apps["burak"]: "queued"}
    # Aynı aday iki pozisyonda başvurmuşsa bir gönderimde yalnızca bir e-posta alır
    second_app = env.apply(env.a, "Burak Örnek", "burak@example.test", "Satış Temsilcisi")
    combo = bulk.preview(env.a, bulk.Selection(application_ids=[env.apps["burak"], second_app],
                                               subject="Farklı konu", body="Farklı içerik {{position}}"))
    assert [r["status"] for r in combo["recipients"]] == ["queued", "duplicate"]
    _drain(provider)
    assert [c["to"] for c in provider.calls] == ["ayse@example.test", "burak@example.test"]
    # Tümü mükerrer ise kampanya oluşturulmaz
    with pytest.raises(HTTPException) as error:
        bulk.send(env.a, _request([env.apps["ayse"]]))
    assert error.value.status_code == 422


def test_invalid_emails_are_detected_before_sending(env):
    _exec("UPDATE ats_candidates SET email=? WHERE email=?", ("burak@example.c", "burak@example.test"))
    _exec("UPDATE ats_candidates SET email=NULL WHERE email=?", ("cem@example.test",))
    selection = bulk.Selection(application_ids=[env.apps["ayse"], env.apps["burak"], env.apps["cem"]],
                               subject="Konu", body="Merhaba {{first_name}}")
    result = bulk.preview(env.a, selection)
    assert result["counts"] == {"total": 3, "sendable": 1, "invalid_email": 2, "duplicate": 0}
    reasons = {r["application_id"]: r["reason"] for r in result["recipients"]}
    assert "alan adı eksik" in reasons[env.apps["burak"]]
    assert "kayıtlı değil" in reasons[env.apps["cem"]]
    provider = FakeProvider()
    campaign = bulk.send(env.a, _request(selection.application_ids))
    _drain(provider)
    assert [c["to"] for c in provider.calls] == ["ayse@example.test"]
    summary = bulk.get_campaign(env.a, campaign["campaign"]["id"])["summary"]
    assert summary["total"] == 3 and summary["success"] == 1 and summary["failed"] == 2 and summary["pending"] == 0
    with pytest.raises(HTTPException) as error:
        bulk.send(env.a, _request([env.apps["burak"], env.apps["cem"]]))
    assert error.value.status_code == 422


def test_failed_send_is_retried_in_a_controlled_way(env, monkeypatch):
    provider = FakeProvider()
    provider.fail = [invite_email.EmailDeliveryError("Brevo HTTP 400 (invalid_parameter): Alıcı reddedildi.",
                                                     status=400, provider_code="invalid_parameter")]
    campaign = bulk.send(env.a, _request([env.apps["ayse"]]))["campaign"]["id"]
    _drain(provider)
    row = _one("SELECT status,attempts,http_status,error_message FROM bulk_message_recipients")
    assert row["status"] == "failed" and row["attempts"] == 1 and row["http_status"] == 400
    assert "Alıcı reddedildi" in row["error_message"] and provider.calls == []
    # Yeniden deneme yalnızca başarısız kayıtları kuyruğa alır; başarılı olanlar tekrar gönderilmez
    retried = bulk.retry(env.a, campaign, bulk.RetryRequest())
    assert retried["requeued"] == 1
    _drain(provider)
    assert len(provider.calls) == 1
    assert bulk.retry(env.a, campaign, bulk.RetryRequest())["requeued"] == 0
    _drain(provider)
    assert len(provider.calls) == 1
    # Geçici sağlayıcı hatası (5xx): otomatik yeniden deneme planlanır, hemen tekrar gönderilmez
    provider.fail = [invite_email.EmailDeliveryError("Brevo HTTP 503", retryable=True, status=503)]
    temp = bulk.send(env.a, _request([env.apps["burak"]]))["campaign"]["id"]
    _drain(provider)
    row = _one("SELECT status,next_attempt_at FROM bulk_message_recipients WHERE campaign_id=?", (temp,))
    assert row["status"] == "retry" and row["next_attempt_at"] > bulk.stamp()
    _exec("UPDATE bulk_message_recipients SET next_attempt_at=? WHERE campaign_id=?",
          (bulk.stamp(bulk.now_utc() - timedelta(seconds=1)), temp))
    _drain(provider)
    assert _one("SELECT status FROM bulk_message_recipients WHERE campaign_id=?", (temp,))["status"] == "provider_accepted"
    # Belirsiz sonuç (gönderim yarıda kaldı): otomatik tekrar yok; yalnızca yönetici açıkça isterse
    stale = bulk.send(env.a, _request([env.apps["cem"]]))["campaign"]["id"]
    _exec("UPDATE bulk_message_recipients SET status='sending',updated_at=? WHERE campaign_id=?",
          (bulk.stamp(bulk.now_utc() - timedelta(minutes=30)), stale))
    _drain(provider)
    assert _one("SELECT status FROM bulk_message_recipients WHERE campaign_id=?", (stale,))["status"] == "unconfirmed"
    assert bulk.retry(env.a, stale, bulk.RetryRequest())["requeued"] == 0
    sent_before = len(provider.calls)
    _exec("UPDATE ats_applications SET assigned_user_id=? WHERE id=?", (env.staff.user_id, env.apps["cem"]))
    with pytest.raises(HTTPException) as error:
        bulk.retry(env.staff, stale, bulk.RetryRequest(include_unconfirmed=True))
    assert error.value.status_code == 403
    assert bulk.retry(env.a, stale, bulk.RetryRequest(include_unconfirmed=True))["requeued"] == 1
    _drain(provider)
    assert len(provider.calls) == sent_before + 1


def test_company_isolation_and_staff_permissions(env):
    provider = FakeProvider()
    selection = bulk.Selection(application_ids=[env.apps["other"]], subject="Konu", body="Merhaba")
    for call in (lambda: bulk.preview(env.a, selection), lambda: bulk.send(env.a, _request([env.apps["other"]])),
                 lambda: bulk.communication_history(env.a, env.apps["other"])):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404
    # Karışık seçimde başka firmanın adayı varsa hiçbir şey kuyruğa alınmaz
    with pytest.raises(HTTPException):
        bulk.send(env.a, _request([env.apps["ayse"], env.apps["other"]]))
    assert _one("SELECT COUNT(*) AS n FROM bulk_message_recipients")["n"] == 0
    campaign = bulk.send(env.b, _request([env.apps["other"]]))["campaign"]["id"]
    _drain(provider)
    with pytest.raises(HTTPException) as error:
        bulk.get_campaign(env.a, campaign)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException):
        bulk.retry(env.a, campaign, bulk.RetryRequest())
    assert bulk.list_campaigns(env.a)["campaigns"] == []
    assert bulk.communication_history(env.b, env.apps["other"])["messages"][0]["recipient"] == "deniz@example.test"
    # Şirket B'nin şablon değişikliği Şirket A'yı etkilemez
    bulk.update_template(env.b, "default:general_info", bulk.TemplateBody(name="B özel", subject="B", body="B {{first_name}}"))
    names_a = [t["name"] for t in bulk.list_templates(env.a)["templates"]]
    assert "B özel" not in names_a and "Genel bilgilendirme" in names_a
    # İK personeli yalnızca kendisine atanmış / kendi oluşturduğu başvurulara gönderebilir
    with pytest.raises(HTTPException) as error:
        bulk.send(env.staff, _request([env.apps["ayse"]]))
    assert error.value.status_code == 404
    _exec("UPDATE ats_applications SET assigned_user_id=? WHERE id=?", (env.staff.user_id, env.apps["ayse"]))
    own = bulk.send(env.staff, _request([env.apps["ayse"]], subject="Personel konusu"))["campaign"]["id"]
    assert bulk.get_campaign(env.staff, own)["summary"]["total"] == 1
    assert [c["campaign"]["id"] for c in bulk.list_campaigns(env.staff)["campaigns"]] == [own]


def test_communication_history_records_details(env):
    provider = FakeProvider()
    provider.fail = [invite_email.EmailDeliveryError("Brevo HTTP 401: API anahtarı reddedildi.", status=401)]
    bulk.send(env.a, _request([env.apps["ayse"]], subject="İlk {{first_name}}"))
    _drain(provider)
    bulk.send(env.a, _request([env.apps["ayse"]], subject="İkinci {{first_name}}"))
    _drain(provider)
    history = bulk.communication_history(env.a, env.apps["ayse"])
    assert [m["subject"] for m in history["messages"]] == ["İkinci Ayşe Nur", "İlk Ayşe Nur"]
    latest, failed = history["messages"]
    assert latest["status"] == "provider_accepted" and latest["provider_message_id"].startswith("<synthetic-")
    assert latest["sent_by"] == env.a.user_id and latest["sender_name"] == "Yönetici 31"
    assert latest["sent_at"] and latest["created_at"] and "Merhaba Ayşe Nur Sentetik" in latest["body"]
    assert failed["status"] == "failed" and "API anahtarı" in failed["error_message"]
    assert failed["provider_message_id"] is None
    # "Teslim edildi" yalnızca sağlayıcı olayıyla gösterilir
    assert bulk.apply_provider_event({"event": "delivered", "message-id": "<bilinmeyen@brevo>"})["updated"] == 0
    assert bulk.apply_provider_event({"event": "delivered", "message-id": latest["provider_message_id"]})["updated"] == 1
    assert bulk.communication_history(env.a, env.apps["ayse"])["messages"][0]["status"] == "delivered"


def test_templates_defaults_editing_and_validation(env):
    data = bulk.list_templates(env.a)
    names = [t["name"] for t in data["templates"]]
    assert names == ["Genel bilgilendirme", "İkinci değerlendirme daveti", "Alternatif pozisyon değerlendirmesi",
                     "Eğitim daveti", "Mülakat hatırlatması", "İş geliştirme ve kurumsal temsil değerlendirmesi",
                     "Olumlu değerlendirme", "Olumsuz değerlendirme"]
    for template in data["templates"]:
        assert not bulk.unknown_variables(template["subject"], template["body"])
    edited = bulk.update_template(env.a, "default:interview_reminder",
                                  bulk.TemplateBody(name="Mülakat hatırlatması", subject="Hatırlatma {{position}}",
                                                    body="Sayın {{full_name}}, yarın görüşelim."))
    assert edited["default"] and not edited["id"].startswith("default:")
    assert next(t for t in bulk.list_templates(env.a)["templates"] if t["key"] == "interview_reminder")["subject"] == \
        "Hatırlatma {{position}}"
    custom = bulk.create_template(env.a, bulk.TemplateBody(name="Özel", subject="Özel {{company_name}}", body="Selam"))
    bulk.update_template(env.a, custom["id"], bulk.TemplateBody(name="Özel 2", subject="Özel", body="Selam 2"))
    assert any(t["name"] == "Özel 2" for t in bulk.list_templates(env.a)["templates"])
    bulk.delete_template(env.a, custom["id"])
    bulk.delete_template(env.a, "default:training_invite")
    remaining = [t["name"] for t in bulk.list_templates(env.a)["templates"]]
    assert "Özel 2" not in remaining and "Eğitim daveti" not in remaining and len(remaining) == 7
    with pytest.raises(HTTPException) as error:
        bulk.create_template(env.a, bulk.TemplateBody(name="Hatalı", subject="{{maas}}", body="x"))
    assert error.value.status_code == 422 and "{{maas}}" in error.value.detail
    with pytest.raises(HTTPException) as error:
        bulk.create_template(env.staff, bulk.TemplateBody(name="Yetkisiz", subject="x", body="y"))
    assert error.value.status_code == 403
    assert not bulk.list_templates(env.staff)["can_edit"]


def test_http_layer_enforces_session_origin_and_never_exposes_key(env, monkeypatch, tmp_path):
    import openai
    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: object())
    monkeypatch.setenv("ERNASA_IK_CONTROL_URL", "https://control.example.test")
    monkeypatch.setenv("ERNASA_BREVO_API_KEY", "xkeysib-synthetic-secret-never-in-client")
    from fastapi.testclient import TestClient
    from backend import main
    portal = main.portal_access.Portal("synthetic", "https://synthetic.ernasa.com")
    identity = {"company_id": env.a.company_id, "role": "hr_manager", "version": "rev-1",
                "company_name": env.a.company_name, "user_name": "Sentetik Yönetici", "products": ["ats"],
                "month_bounds": [], "interview_quota": None, "permissions": []}
    monkeypatch.setattr(main.portal_access, "control_call",
                        lambda portal, operation, **kw: dict(identity) if operation == "session" else {})
    token = main.portal_access.new_session(portal, {"company_id": env.a.company_id, "user_id": env.a.user_id,
                                                    "version": "rev-1"})
    client = TestClient(main.app, base_url=portal.origin,
                        headers={"Origin": portal.origin, "Cookie": "ernasa_company_session=" + token})
    body = {"application_ids": [env.apps["ayse"], env.apps["burak"]], "subject": "{{company_name}}",
            "body": "Merhaba {{first_name}}"}
    preview = client.post("/api/ik/ats/bulk-messages/preview", json=body)
    assert preview.status_code == 200, preview.text
    assert "xkeysib" not in preview.text
    templates = client.get("/api/ik/ats/message-templates")
    assert templates.status_code == 200 and len(templates.json()["templates"]) == 8
    # Onay olmadan gönderim yok
    assert client.post("/api/ik/ats/bulk-messages", json=body | {"confirm": False,
                       "idempotency_key": uuid4().hex}).status_code == 400
    # Farklı kaynaktan (CSRF) istek reddedilir
    foreign = client.post("/api/ik/ats/bulk-messages", json=body | {"confirm": True, "idempotency_key": uuid4().hex},
                          headers={"Origin": "https://evil.example"})
    assert foreign.status_code == 403
    sent = client.post("/api/ik/ats/bulk-messages", json=body | {"confirm": True, "idempotency_key": uuid4().hex})
    assert sent.status_code == 202, sent.text
    campaign = sent.json()["campaign"]["id"]
    provider = FakeProvider()
    _drain(provider)
    result = client.get("/api/ik/ats/bulk-messages/" + campaign).json()
    assert result["summary"]["success"] == 2 and "xkeysib" not in str(result)
    history = client.get("/api/ik/ats/applications/" + env.apps["ayse"] + "/communications")
    assert history.status_code == 200 and history.json()["messages"][0]["status"] == "provider_accepted"
    assert client.get("/api/ik/ats/applications/" + env.apps["other"] + "/communications").status_code == 404
    assert client.post("/api/ik/ats/bulk-messages/preview", json=body | {"application_ids": [env.apps["other"]]}
                       ).status_code == 404
    ids = client.get("/api/ik/ats/application-ids", params={"search": "burak"}).json()
    assert ids["application_ids"] == [env.apps["burak"]]
    # Oturumsuz istek reddedilir
    anonymous = TestClient(main.app, base_url=portal.origin, headers={"Origin": portal.origin})
    assert anonymous.post("/api/ik/ats/bulk-messages/preview", json=body).status_code == 401
    # Webhook: belirteç tanımlı değilse kapalı; tanımlıysa yalnızca doğru belirteçle çalışır
    event = {"event": "delivered", "message-id": "<x@brevo.invalid>"}
    assert anonymous.post("/api/webhooks/brevo/email-events", json=event).status_code == 404
    monkeypatch.setenv("ERNASA_BREVO_WEBHOOK_TOKEN", "synthetic-webhook-token-0123456789abcdef")
    assert anonymous.post("/api/webhooks/brevo/email-events", json=event,
                          headers={"Authorization": "Bearer wrong-token-value-000000000000"}).status_code == 404
    accepted = anonymous.post("/api/webhooks/brevo/email-events", json=event,
                              headers={"Authorization": "Bearer synthetic-webhook-token-0123456789abcdef"})
    assert accepted.status_code == 200 and accepted.json() == {"updated": 0}


def test_brevo_request_has_single_recipient_without_cc_or_bcc(env, monkeypatch):
    """Gerçek Brevo istek gövdesi (ağ çağrısı yapılmadan) tek 'to' alıcısı içerir; cc/bcc alanı yoktur."""
    import io
    import json
    captured = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(request, timeout=0):
        captured.append(json.loads(request.data))
        assert request.full_url == "https://api.brevo.com/v3/smtp/email"
        return Response(b'{"messageId":"<offline@brevo.invalid>"}')
    monkeypatch.setattr(invite_email, "urlopen", fake_urlopen)
    monkeypatch.setenv("ERNASA_EMAIL_PROVIDER", "brevo")
    monkeypatch.setenv("ERNASA_BREVO_API_KEY", "synthetic-offline-key")
    monkeypatch.setenv("ERNASA_EMAIL_FROM", "iletisim@ernasa.com")
    bulk.send(env.a, _request([env.apps["ayse"], env.apps["burak"]]))
    _drain(None)
    assert len(captured) == 2
    for payload in captured:
        assert len(payload["to"]) == 1 and "cc" not in payload and "bcc" not in payload
    assert sorted(p["to"][0]["email"] for p in captured) == ["ayse@example.test", "burak@example.test"]
    assert all(r["status"] == "provider_accepted" for r in _all("SELECT status FROM bulk_message_recipients"))
