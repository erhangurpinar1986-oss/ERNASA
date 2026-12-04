"""ERNASA HR FLOW + ATS · Toplu Aday İletişim Modülü (Bulk Candidate Communication).

İlkeler
* Yeni e-posta sağlayıcısı yoktur: gönderim ``services.invite_email.send_notice`` üzerinden mevcut
  yapılandırmayla (ERNASA_EMAIL_PROVIDER=brevo) yapılır. API anahtarı istemciye hiç taşınmaz.
* Her adaya ayrı, kişiselleştirilmiş e-posta gider; her istekte tek alıcı (``to``) vardır. CC / BCC yoktur.
* Gönderim veritabanı kuyruğundadır; arka plan işçisi tarayıcı oturumundan bağımsız çalışır.
* Sağlayıcı kabulü "Sağlayıcıya iletildi"dir. "Teslim edildi" yalnızca sağlayıcının imzalı/yetkili
  webhook olayıyla (Brevo ``delivered``) gösterilir.
* Firma izolasyonu: her sorgu ``company_id`` ile sınırlıdır; İK personeli yalnızca kendi oluşturduğu
  veya kendisine atanmış başvurulara (``ats.author_clause``) mesaj gönderebilir.
* Mesaj gönderimi başvurunun aşamasını, kapanışını veya değerlendirme durumunu DEĞİŞTİRMEZ.
* Yalnızca ek tablolar (CREATE TABLE IF NOT EXISTS); mevcut tablolara dokunulmaz.
"""
import asyncio
import hashlib
import hmac
import logging
import os
import re
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

import ats
import ats_schema
import recruitment
from database import get_connection
from recruitment import write

LOG = logging.getLogger(__name__)

SUBJECT_MAX = 200
BODY_MAX = 10000
STALE_SENDING = timedelta(minutes=10)
DUPLICATE_WINDOW = timedelta(hours=24)
MAX_AUTO_ATTEMPTS = 4

VARIABLES = {
    "first_name": "Aday adı",
    "last_name": "Aday soyadı",
    "full_name": "Aday adı ve soyadı",
    "position": "Başvurulan pozisyon",
    "company_name": "Şirket adı",
}
VARIABLE_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")

STATUS_LABELS = {
    "queued": "Kuyrukta",
    "sending": "Gönderiliyor",
    "retry": "Yeniden denenecek",
    "provider_accepted": "Sağlayıcıya iletildi",
    "delivered": "Teslim edildi (sağlayıcı doğruladı)",
    "bounced": "Teslim edilemedi (sağlayıcı bildirdi)",
    "failed": "Gönderilemedi",
    "unconfirmed": "Sonuç doğrulanamadı",
    "invalid_email": "Geçersiz e-posta · gönderilmedi",
    "duplicate": "Mükerrer · gönderilmedi",
    "cancelled": "İptal edildi",
}
PENDING = ("queued", "sending", "retry")
SUCCESS = ("provider_accepted", "delivered")
FAILED = ("failed", "bounced", "unconfirmed", "invalid_email")
SKIPPED = ("duplicate", "cancelled")

FOOTER = ("\n\n—\nBu e-posta {company} İK ekibi tarafından ERNASA İK platformu üzerinden size özel olarak "
          "gönderilmiştir. Başvurunuzla ilgili sorularınız için bu iletiyi yanıtlamak yerine "
          "iletisim@ernasa.com adresine yazabilirsiniz.")

# Başlangıç şablonları. Firma bir şablonu düzenlediğinde kendi kopyası kaydedilir (template_key aynı kalır).
DEFAULT_TEMPLATES = (
    ("general_info", "Genel bilgilendirme",
     "{{company_name}} | {{position}} başvurunuz hakkında",
     "Merhaba {{first_name}},\n\n{{company_name}} bünyesindeki {{position}} pozisyonuna gösterdiğiniz ilgi için "
     "teşekkür ederiz. Başvurunuz değerlendirme sürecinde yer almaktadır. Süreçle ilgili gelişmeleri "
     "sizinle paylaşmaya devam edeceğiz.\n\nİyi günler dileriz,\n{{company_name}} İnsan Kaynakları"),
    ("second_interview", "İkinci değerlendirme daveti",
     "{{company_name}} | {{position}} · İkinci değerlendirme görüşmesi",
     "Merhaba {{first_name}},\n\n{{position}} pozisyonuna yönelik başvurunuz kapsamında sizinle ikinci bir "
     "değerlendirme görüşmesi yapmak istiyoruz. Görüşmenin tarih, saat ve katılım bilgileri ayrıca "
     "paylaşılacaktır. Uygunluğunuzu bu e-postaya ek olarak İK ekibimize iletmeniz süreci hızlandıracaktır.\n\n"
     "Teşekkür ederiz,\n{{company_name}} İnsan Kaynakları"),
    ("alternative_position", "Alternatif pozisyon değerlendirmesi",
     "{{company_name}} | Alternatif pozisyon değerlendirmesi",
     "Merhaba {{full_name}},\n\n{{position}} pozisyonu için yaptığınız başvuruyu incelerken, deneyim ve "
     "yetkinliklerinizin şirketimizdeki farklı bir pozisyonla da uyumlu olabileceğini değerlendirdik. "
     "Uygun görmeniz hâlinde başvurunuzu alternatif pozisyon için de değerlendirmek isteriz. Bu konudaki "
     "görüşünüzü bizimle paylaşmanızı rica ederiz.\n\nSaygılarımızla,\n{{company_name}} İnsan Kaynakları"),
    ("training_invite", "Eğitim daveti",
     "{{company_name}} | Eğitim programına davet",
     "Merhaba {{first_name}},\n\n{{position}} pozisyonuna yönelik süreciniz kapsamında sizi bir eğitim "
     "programına davet etmek istiyoruz. Eğitimin içeriği, tarihi ve katılım bağlantısı ayrı bir bilgilendirme "
     "ile iletilecektir.\n\nİlginiz için teşekkür ederiz,\n{{company_name}} İnsan Kaynakları"),
    ("interview_reminder", "Mülakat hatırlatması",
     "{{company_name}} | {{position}} · Mülakat hatırlatması",
     "Merhaba {{first_name}},\n\n{{position}} pozisyonu için planlanan mülakatınızı hatırlatmak isteriz. "
     "Mülakat erişim bilgileriniz size daha önce iletilen davet e-postasında yer almaktadır. Herhangi bir "
     "teknik sorun yaşamanız hâlinde bizimle iletişime geçebilirsiniz.\n\nBaşarılar dileriz,\n"
     "{{company_name}} İnsan Kaynakları"),
    ("business_development", "İş geliştirme ve kurumsal temsil değerlendirmesi",
     "{{company_name}} | İş geliştirme ve kurumsal temsil değerlendirmesi",
     "Merhaba {{full_name}},\n\nBaşvurunuz ve profiliniz doğrultusunda sizi iş geliştirme ve kurumsal "
     "temsil alanındaki rollerimiz için de değerlendirmek istiyoruz. Bu alandaki ilginizi ve "
     "uygunluğunuzu bizimle paylaşmanız hâlinde süreç hakkında ayrıntılı bilgi vereceğiz.\n\n"
     "Saygılarımızla,\n{{company_name}} İnsan Kaynakları"),
    ("positive_result", "Olumlu değerlendirme",
     "{{company_name}} | {{position}} başvurunuz hakkında olumlu gelişme",
     "Merhaba {{first_name}},\n\n{{position}} pozisyonuna yönelik değerlendirme sürecinizin olumlu ilerlediğini "
     "paylaşmaktan memnuniyet duyarız. Sonraki adımlar ve ayrıntılar İK ekibimiz tarafından ayrıca "
     "iletilecektir. Bu bilgilendirme tek başına bir iş teklifi niteliği taşımaz.\n\nTebrik eder, iyi günler "
     "dileriz,\n{{company_name}} İnsan Kaynakları"),
    ("negative_result", "Olumsuz değerlendirme",
     "{{company_name}} | {{position}} başvurunuz hakkında",
     "Merhaba {{first_name}},\n\n{{position}} pozisyonuna gösterdiğiniz ilgi ve ayırdığınız zaman için teşekkür "
     "ederiz. Yapılan değerlendirme sonucunda bu pozisyon için sürecinizi ilerletemiyoruz. Bilgileriniz, "
     "uygun görülmesi hâlinde ve yasal saklama süreleri içinde gelecekteki pozisyonlar için dikkate "
     "alınabilir.\n\nKariyerinizde başarılar dileriz,\n{{company_name}} İnsan Kaynakları"),
)
DEFAULT_KEYS = {key for key, *_ in DEFAULT_TEMPLATES}

DDL = ats_schema.BULK_MESSAGE_DDL


def now_utc():
    return datetime.now(timezone.utc)


def stamp(value=None):
    return (value or now_utc()).isoformat()


def initialize_schema():
    with closing(get_connection()) as db:
        cursor = db.cursor()
        for statement in DDL:
            cursor.execute(statement)
        db.commit()


def max_recipients():
    try:
        value = int(os.getenv("ERNASA_BULK_EMAIL_MAX_RECIPIENTS", "300"))
    except ValueError:
        value = 300
    return max(1, min(value, 1000))


def rate_per_minute():
    try:
        value = int(os.getenv("ERNASA_BULK_EMAIL_PER_MINUTE", "60"))
    except ValueError:
        value = 60
    return max(1, min(value, 600))


# ---------------------------------------------------------------- istek modelleri
class TemplateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    subject: str = Field(min_length=1, max_length=SUBJECT_MAX)
    body: str = Field(min_length=1, max_length=BODY_MAX)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_ids: list[str] = Field(min_length=1, max_length=1000)
    subject: str = Field(min_length=1, max_length=SUBJECT_MAX)
    body: str = Field(min_length=1, max_length=BODY_MAX)


class SendRequest(Selection):
    template_id: str | None = Field(default=None, max_length=80)
    idempotency_key: str = Field(min_length=16, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    confirm: bool


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include_unconfirmed: bool = False


# ---------------------------------------------------------------- kişiselleştirme
def _clean(value, limit=160):
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())[:limit]


def split_name(full_name):
    parts = _clean(full_name).split(" ")
    parts = [p for p in parts if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return " ".join(parts[:-1]), parts[-1]


def unknown_variables(*texts):
    found = set()
    for text in texts:
        found.update(m.group(1) for m in VARIABLE_PATTERN.finditer(text or ""))
    return sorted(found - set(VARIABLES))


def validate_content(subject, body):
    subject = (subject or "").strip()
    body = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not subject or not body:
        raise HTTPException(422, "E-posta konusu ve mesaj içeriği zorunludur.")
    if "\n" in subject:
        raise HTTPException(422, "E-posta konusu tek satır olmalıdır.")
    if len(subject) > SUBJECT_MAX or len(body) > BODY_MAX:
        raise HTTPException(422, "E-posta konusu veya içeriği çok uzun.")
    unknown = unknown_variables(subject, body)
    if unknown:
        raise HTTPException(422, "Tanımsız kişiselleştirme değişkeni: " +
                            ", ".join("{{" + name + "}}" for name in unknown) +
                            ". Kullanılabilir: " + ", ".join("{{" + n + "}}" for n in VARIABLES) + ".")
    return subject, body


def company_label(actor):
    return _clean(getattr(actor, "company_name", None) or "", 120) or "ERNASA"


def values_for(row, company_name):
    first, last = split_name(row.get("name"))
    return {
        "first_name": first or "Aday",
        "last_name": last,
        "full_name": _clean(row.get("name")) or "Aday",
        "position": _clean(row.get("position")) or "ilgili pozisyon",
        "company_name": company_name,
    }


def render(template, values):
    return VARIABLE_PATTERN.sub(lambda m: values.get(m.group(1), ""), template)


def compose(subject, body, row, company_name):
    values = values_for(row, company_name)
    rendered_subject = _clean(render(subject, values), SUBJECT_MAX)
    rendered_body = render(body, values) + FOOTER.format(company=company_name)
    return rendered_subject, rendered_body


def content_hash(subject, body):
    normalized = _clean(subject, SUBJECT_MAX).lower() + "\x1f" + " ".join(body.split()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def email_problem(value):
    from services import invite_email
    return invite_email.recipient_problem((value or "").strip())


# ---------------------------------------------------------------- yetki ve seçim
def _visible_rows(cursor, actor, application_ids):
    """Yalnızca işlemi yapan kullanıcının görebildiği, kendi firmasına ait başvurular."""
    ids = list(dict.fromkeys(i for i in application_ids if isinstance(i, str) and 0 < len(i) <= 64))
    if not ids:
        return [], []
    staff, params = ats.author_clause(actor)
    rows = {}
    for start in range(0, len(ids), 200):
        chunk = ids[start:start + 200]
        marks = ",".join("?" for _ in chunk)
        cursor.execute(f"""SELECT a.id AS application_id, a.candidate_id, a.stage, a.closure,
                c.name, c.email, p.name AS position, e.reported_email AS identity_conflict_email
            FROM ats_applications a
            JOIN ats_candidates c ON c.id=a.candidate_id AND c.company_id=a.company_id
            JOIN company_positions p ON p.id=a.position_id AND p.company_id=a.company_id
            LEFT JOIN ats_candidate_email_conflicts e ON e.candidate_id=c.id AND e.company_id=c.company_id
            WHERE a.company_id=? AND a.id IN ({marks}) {staff}""", (actor.company_id, *chunk, *params))
        for row in cursor.fetchall():
            rows[row["application_id"]] = dict(row)
    missing = [i for i in ids if i not in rows]
    return [rows[i] for i in ids if i in rows], missing


def _require_ats_actor(actor):
    if getattr(actor, "company_id", None) is None or getattr(actor, "user_id", None) is None:
        raise HTTPException(403, "Firma portalı oturumu gerekiyor.")


def _recent_duplicate(cursor, company_id, recipient, digest):
    cursor.execute("""SELECT 1 FROM bulk_message_recipients WHERE company_id=? AND recipient=? AND content_hash=?
        AND status IN ('queued','sending','retry','provider_accepted','delivered','unconfirmed')
        AND created_at>=? LIMIT 1""", (company_id, recipient, digest, stamp(now_utc() - DUPLICATE_WINDOW)))
    return cursor.fetchone() is not None


def plan(cursor, actor, application_ids, subject, body):
    """Gönderim planı: her başvuru için durum (gönderilecek / geçersiz / mükerrer) ve kişisel içerik."""
    _require_ats_actor(actor)
    subject, body = validate_content(subject, body)
    if len(set(application_ids)) > max_recipients():
        raise HTTPException(422, f"Tek seferde en fazla {max_recipients()} adaya mesaj gönderilebilir.")
    rows, missing = _visible_rows(cursor, actor, application_ids)
    if missing:
        raise HTTPException(404, "Seçilen adaylardan bazıları bulunamadı veya bu adaylar için yetkiniz yok.")
    company_name = company_label(actor)
    seen_candidates, seen_emails, planned = set(), set(), []
    for row in rows:
        email = (row.get("email") or "").strip().lower()
        rendered_subject, rendered_body = compose(subject, body, row, company_name)
        digest = content_hash(rendered_subject, rendered_body)
        item = {"application_id": row["application_id"], "candidate_id": row["candidate_id"],
                "name": row["name"], "position": row["position"], "email": email or None,
                "subject": rendered_subject, "body": rendered_body, "content_hash": digest,
                "status": "queued", "reason": None}
        problem = None
        if row.get("identity_conflict_email") and not email:
            problem = "Adayın e-posta adresi İK doğrulaması bekliyor."
        if not problem:
            problem = email_problem(email)
        if problem:
            item.update(status="invalid_email", reason=problem)
        elif row["candidate_id"] in seen_candidates or email in seen_emails:
            item.update(status="duplicate", reason="Aynı aday bu gönderimde zaten yer alıyor.")
        elif _recent_duplicate(cursor, actor.company_id, email, digest):
            item.update(status="duplicate", reason="Aynı içerik son 24 saatte bu adaya gönderildi.")
        if item["status"] == "queued":
            seen_candidates.add(row["candidate_id"])
            seen_emails.add(email)
        planned.append(item)
    return subject, body, planned


def _counts(items):
    counts = {"total": len(items), "sendable": 0, "invalid_email": 0, "duplicate": 0}
    for item in items:
        key = "sendable" if item["status"] == "queued" else item["status"]
        counts[key] = counts.get(key, 0) + 1
    return counts


def preview(actor, selection: Selection):
    with closing(get_connection()) as db:
        _subject, _body, items = plan(db.cursor(), actor, selection.application_ids, selection.subject,
                                      selection.body)
    samples = [{"application_id": i["application_id"], "name": i["name"], "email": i["email"],
                "subject": i["subject"], "body": i["body"]} for i in items if i["status"] == "queued"][:3]
    return {"counts": _counts(items), "samples": samples,
            "recipients": [{k: i[k] for k in ("application_id", "name", "email", "position", "status", "reason")}
                           for i in items],
            "max_recipients": max_recipients(), "variables": VARIABLES}


def send(actor, request: SendRequest):
    """Onaylı gönderimi kuyruğa alır. Hiçbir e-posta bu istekte gönderilmez; işçi gönderir."""
    _require_ats_actor(actor)
    if request.confirm is not True:
        raise HTTPException(400, "Gönderim onayı gerekli.")
    with write(actor.company_id) as cursor:
        cursor.execute("SELECT id FROM bulk_message_campaigns WHERE company_id=? AND idempotency_key=?",
                       (actor.company_id, request.idempotency_key))
        existing = cursor.fetchone()
        if existing:
            return campaign_summary(cursor, actor, existing["id"]) | {"replayed": True}
        subject, body, items = plan(cursor, actor, request.application_ids, request.subject, request.body)
        if not any(i["status"] == "queued" for i in items):
            raise HTTPException(422, "Gönderilebilecek geçerli alıcı yok. Geçersiz veya mükerrer adresleri kontrol edin.")
        template_id = request.template_id
        if template_id and not template_id.startswith("default:"):
            cursor.execute("SELECT 1 FROM bulk_message_templates WHERE id=? AND company_id=?",
                           (template_id, actor.company_id))
            if not cursor.fetchone():
                template_id = None
        campaign_id = uuid4().hex
        created = stamp()
        cursor.execute("""INSERT INTO bulk_message_campaigns
            (id,company_id,created_by,sender_name,template_id,subject,body,total,idempotency_key,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (campaign_id, actor.company_id, actor.user_id, _clean(getattr(actor, "user_name", None), 120) or None,
             template_id, subject, body, len(items), request.idempotency_key, created))
        for item in items:
            cursor.execute("""INSERT INTO bulk_message_recipients
                (id,campaign_id,company_id,application_id,candidate_id,recipient,subject,body,content_hash,status,
                 attempts,next_attempt_at,sent_by,created_at,updated_at,error_code,error_message)
                VALUES(?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?)""",
                (uuid4().hex, campaign_id, actor.company_id, item["application_id"], item["candidate_id"],
                 item["email"], item["subject"], item["body"], item["content_hash"], item["status"],
                 created, actor.user_id, created, created,
                 None if item["status"] == "queued" else item["status"], item["reason"]))
        recruitment.record(cursor, actor, "bulk_message_queued", campaign_id)
        return campaign_summary(cursor, actor, campaign_id) | {"replayed": False}


# ---------------------------------------------------------------- sonuçlar ve geçmiş
def _campaign_row(cursor, actor, campaign_id):
    staff = " AND created_by=?" if actor.role == "hr_staff" else ""
    params = (actor.user_id,) if staff else ()
    cursor.execute(f"SELECT * FROM bulk_message_campaigns WHERE company_id=? AND id=?{staff}",
                   (actor.company_id, campaign_id, *params))
    row = cursor.fetchone()
    if row is None:
        raise HTTPException(404, "Toplu gönderim bulunamadı.")
    return dict(row)


def summarize(statuses):
    counts = {status: 0 for status in STATUS_LABELS}
    for status in statuses:
        counts[status] = counts.get(status, 0) + 1
    return {"total": len(statuses), "success": sum(counts[s] for s in SUCCESS),
            "failed": sum(counts[s] for s in FAILED), "pending": sum(counts[s] for s in PENDING),
            "skipped": sum(counts[s] for s in SKIPPED), "delivered": counts["delivered"], "by_status": counts}


def campaign_summary(cursor, actor, campaign_id, with_recipients=True):
    campaign = _campaign_row(cursor, actor, campaign_id)
    cursor.execute("""SELECT r.id,r.application_id,r.recipient,r.status,r.attempts,r.http_status,r.error_code,
            r.error_message,r.sent_at,r.delivered_at,r.updated_at,c.name
        FROM bulk_message_recipients r
        LEFT JOIN ats_candidates c ON c.id=r.candidate_id AND c.company_id=r.company_id
        WHERE r.company_id=? AND r.campaign_id=? ORDER BY r.created_at,r.id""", (actor.company_id, campaign_id))
    rows = [dict(r) for r in cursor.fetchall()]
    result = {"campaign": {k: campaign[k] for k in ("id", "subject", "body", "total", "created_at", "created_by",
                                                     "sender_name", "template_id")},
              "summary": summarize([r["status"] for r in rows])}
    if with_recipients:
        result["recipients"] = [r | {"status_label": STATUS_LABELS.get(r["status"], r["status"]),
                                     "retryable": r["status"] == "failed"} for r in rows]
    return result


def get_campaign(actor, campaign_id):
    _require_ats_actor(actor)
    with closing(get_connection()) as db:
        return campaign_summary(db.cursor(), actor, campaign_id)


def list_campaigns(actor, limit=20):
    _require_ats_actor(actor)
    staff = " AND created_by=?" if actor.role == "hr_staff" else ""
    params = (actor.user_id,) if staff else ()
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute(f"""SELECT id FROM bulk_message_campaigns WHERE company_id=?{staff}
            ORDER BY created_at DESC LIMIT ?""", (actor.company_id, *params, limit))
        ids = [r["id"] for r in cursor.fetchall()]
        return {"campaigns": [campaign_summary(cursor, actor, i, with_recipients=False) for i in ids]}


def retry(actor, campaign_id, request: RetryRequest):
    """Başarısız gönderimleri kontrollü olarak yeniden kuyruğa alır.

    * Geçersiz / mükerrer / iptal kayıtları ve sağlayıcıya iletilmiş iletiler yeniden gönderilmez.
    * "Sonuç doğrulanamadı" (ileti gitmiş olabilir) yalnızca yönetici açıkça isterse yeniden denenir.
    """
    _require_ats_actor(actor)
    states = ["failed"]
    if request.include_unconfirmed:
        if actor.role not in recruitment.MANAGERS:
            raise HTTPException(403, "Doğrulanamayan gönderimleri yalnızca İK yöneticisi yeniden deneyebilir.")
        states.append("unconfirmed")
    with write(actor.company_id) as cursor:
        _campaign_row(cursor, actor, campaign_id)
        marks = ",".join("?" for _ in states)
        cursor.execute(f"""SELECT r.id,r.application_id FROM bulk_message_recipients r
            WHERE r.company_id=? AND r.campaign_id=? AND r.status IN ({marks})""",
            (actor.company_id, campaign_id, *states))
        rows = [dict(r) for r in cursor.fetchall()]
        visible, _missing = _visible_rows(cursor, actor, [r["application_id"] for r in rows])
        allowed = {r["application_id"] for r in visible}
        requeued = 0
        for row in rows:
            if row["application_id"] not in allowed:
                continue
            cursor.execute(f"""UPDATE bulk_message_recipients SET status='queued',attempts=0,next_attempt_at=?,
                claim_id=NULL,error_code=NULL,error_message=NULL,http_status=NULL,updated_at=?
                WHERE id=? AND company_id=? AND status IN ({marks})""",
                (stamp(), stamp(), row["id"], actor.company_id, *states))
            requeued += cursor.rowcount
        if requeued:
            recruitment.record(cursor, actor, "bulk_message_retried", campaign_id)
        return campaign_summary(cursor, actor, campaign_id) | {"requeued": requeued}


def communication_history(actor, application_id):
    """Adayın İletişim Geçmişi: toplu mesajlar + mevcut otomatik aday bildirimleri (salt okunur)."""
    _require_ats_actor(actor)
    with closing(get_connection()) as db:
        cursor = db.cursor()
        ats.application(cursor, actor, application_id)  # firma + İK personeli görünürlük kontrolü (404)
        cursor.execute("""SELECT r.id,r.campaign_id,r.recipient,r.subject,r.body,r.status,r.attempts,
                r.provider_message_id,r.http_status,r.error_code,r.error_message,r.created_at,r.sent_at,
                r.delivered_at,r.updated_at,r.sent_by,k.sender_name
            FROM bulk_message_recipients r
            JOIN bulk_message_campaigns k ON k.id=r.campaign_id AND k.company_id=r.company_id
            WHERE r.company_id=? AND r.application_id=? ORDER BY r.created_at DESC""",
            (actor.company_id, application_id))
        messages = [dict(r) | {"kind": "bulk", "status_label": STATUS_LABELS.get(r["status"], r["status"])}
                    for r in cursor.fetchall()]
        automated = []
        try:
            cursor.execute("SAVEPOINT bulk_history_notices")
            cursor.execute("""SELECT id,event,status,attempts,provider_message_id,error_code,created_at,updated_at
                FROM flow_candidate_notices WHERE company_id=? AND application_id=? ORDER BY created_at DESC""",
                (actor.company_id, application_id))
            import flow_candidate_notifications as planner
            for r in cursor.fetchall():
                r = dict(r)
                automated.append({"kind": "automated", "id": r["id"],
                                  "subject": planner.EVENTS.get(r["event"], (r["event"],))[0],
                                  "status": r["status"], "status_label": STATUS_LABELS.get(r["status"], r["status"]),
                                  "attempts": r["attempts"], "provider_message_id": r["provider_message_id"],
                                  "error_code": r["error_code"], "created_at": r["created_at"],
                                  "updated_at": r["updated_at"]})
            cursor.execute("RELEASE SAVEPOINT bulk_history_notices")
        except Exception:
            try:
                cursor.execute("ROLLBACK TO SAVEPOINT bulk_history_notices")
            except Exception:
                pass
            automated = []
    return {"messages": messages, "automated": automated,
            "note": "“Sağlayıcıya iletildi”, Brevo'nun iletiyi kabul ettiğini gösterir. “Teslim edildi” yalnızca "
                    "sağlayıcı teslimi doğruladığında gösterilir."}


def filtered_ids(actor, search="", position_id="", stage="", assignee="", classification=""):
    """"Filtrelenen tüm adayları seç": ekrandaki filtrelerle aynı sorgu, en fazla gönderim sınırı kadar."""
    _require_ats_actor(actor)
    cap = max_recipients()
    data = ats.list_applications(actor, search, position_id, stage, cap + 1, 0, assignee, "", classification)
    ids = [row["id"] for row in data["applications"]]
    return {"application_ids": ids[:cap], "total": data["total"], "truncated": data["total"] > cap,
            "max_recipients": cap}


# ---------------------------------------------------------------- şablonlar
def _template_out(row, default=False):
    return {"id": row["id"], "key": row["template_key"], "name": row["name"], "subject": row["subject"],
            "body": row["body"], "default": default, "updated_at": row.get("updated_at")}


def list_templates(actor):
    _require_ats_actor(actor)
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT * FROM bulk_message_templates WHERE company_id=? ORDER BY created_at,id""",
                       (actor.company_id,))
        stored = [dict(r) for r in cursor.fetchall()]
    by_key = {r["template_key"]: r for r in stored}
    templates = []
    for key, name, subject, body in DEFAULT_TEMPLATES:
        row = by_key.get(key)
        if row is None:
            templates.append(_template_out({"id": "default:" + key, "template_key": key, "name": name,
                                            "subject": subject, "body": body}, default=True))
        elif not row["archived_at"]:
            templates.append(_template_out(row, default=True))
    templates += [_template_out(r) for r in stored if r["template_key"] not in DEFAULT_KEYS and not r["archived_at"]]
    return {"templates": templates, "variables": VARIABLES, "can_edit": actor.role in recruitment.MANAGERS}


def _require_template_editor(actor):
    _require_ats_actor(actor)
    if actor.role not in recruitment.MANAGERS:
        raise HTTPException(403, "Mesaj şablonlarını yalnızca İK yöneticisi düzenleyebilir.")


def create_template(actor, fields: TemplateBody):
    _require_template_editor(actor)
    subject, body = validate_content(fields.subject, fields.body)
    created = stamp()
    with write(actor.company_id) as cursor:
        template_id = uuid4().hex
        cursor.execute("""INSERT INTO bulk_message_templates
            (id,company_id,template_key,name,subject,body,created_by,updated_by,created_at,updated_at,archived_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,NULL)""",
            (template_id, actor.company_id, "custom-" + template_id, _clean(fields.name, 120), subject, body,
             actor.user_id, actor.user_id, created, created))
        recruitment.record(cursor, actor, "bulk_template_created", template_id)
        cursor.execute("SELECT * FROM bulk_message_templates WHERE id=?", (template_id,))
        return _template_out(dict(cursor.fetchone()))


def _stored_template(cursor, actor, template_id):
    if template_id.startswith("default:"):
        key = template_id.split(":", 1)[1]
        if key not in DEFAULT_KEYS:
            raise HTTPException(404, "Şablon bulunamadı.")
        cursor.execute("SELECT * FROM bulk_message_templates WHERE company_id=? AND template_key=?",
                       (actor.company_id, key))
        row = cursor.fetchone()
        return key, dict(row) if row else None
    cursor.execute("SELECT * FROM bulk_message_templates WHERE company_id=? AND id=?", (actor.company_id, template_id))
    row = cursor.fetchone()
    if row is None or row["archived_at"]:
        raise HTTPException(404, "Şablon bulunamadı.")
    return row["template_key"], dict(row)


def update_template(actor, template_id, fields: TemplateBody):
    _require_template_editor(actor)
    subject, body = validate_content(fields.subject, fields.body)
    with write(actor.company_id) as cursor:
        key, row = _stored_template(cursor, actor, template_id)
        changed = stamp()
        if row is None:  # varsayılan şablonun firmaya özel ilk kopyası
            row_id = uuid4().hex
            cursor.execute("""INSERT INTO bulk_message_templates
                (id,company_id,template_key,name,subject,body,created_by,updated_by,created_at,updated_at,archived_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,NULL)""",
                (row_id, actor.company_id, key, _clean(fields.name, 120), subject, body, actor.user_id,
                 actor.user_id, changed, changed))
        else:
            row_id = row["id"]
            cursor.execute("""UPDATE bulk_message_templates SET name=?,subject=?,body=?,updated_by=?,updated_at=?,
                archived_at=NULL WHERE id=? AND company_id=?""",
                (_clean(fields.name, 120), subject, body, actor.user_id, changed, row_id, actor.company_id))
        recruitment.record(cursor, actor, "bulk_template_updated", row_id)
        cursor.execute("SELECT * FROM bulk_message_templates WHERE id=?", (row_id,))
        return _template_out(dict(cursor.fetchone()), default=key in DEFAULT_KEYS)


def delete_template(actor, template_id):
    """Şablon arşivlenir (geçmiş gönderimler etkilenmez)."""
    _require_template_editor(actor)
    with write(actor.company_id) as cursor:
        key, row = _stored_template(cursor, actor, template_id)
        changed = stamp()
        if row is None:
            default = next(t for t in DEFAULT_TEMPLATES if t[0] == key)
            row_id = uuid4().hex
            cursor.execute("""INSERT INTO bulk_message_templates
                (id,company_id,template_key,name,subject,body,created_by,updated_by,created_at,updated_at,archived_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (row_id, actor.company_id, key, default[1], default[2], default[3], actor.user_id, actor.user_id,
                 changed, changed, changed))
        else:
            row_id = row["id"]
            cursor.execute("UPDATE bulk_message_templates SET archived_at=?,updated_by=?,updated_at=? WHERE id=? "
                           "AND company_id=?", (changed, actor.user_id, changed, row_id, actor.company_id))
        recruitment.record(cursor, actor, "bulk_template_archived", row_id)
    return {"archived": True}


# ---------------------------------------------------------------- gönderim kuyruğu (arka plan)
class _Throttle:
    """Süreç içi gönderim hızı sınırı + 429 sonrası genel bekleme (Brevo hesap limitlerine saygı)."""

    def __init__(self):
        self.sent = []
        self.paused_until = 0.0

    def wait_seconds(self, now=None):
        now = time.monotonic() if now is None else now
        if now < self.paused_until:
            return self.paused_until - now
        window = 60.0
        self.sent = [t for t in self.sent if now - t < window]
        if len(self.sent) >= rate_per_minute():
            return window - (now - self.sent[0])
        return 0.0

    def mark(self, now=None):
        self.sent.append(time.monotonic() if now is None else now)

    def pause(self, seconds):
        self.paused_until = max(self.paused_until, time.monotonic() + seconds)


THROTTLE = _Throttle()


def _release_stale(cursor):
    cursor.execute("""UPDATE bulk_message_recipients SET status='unconfirmed',error_code='send_unconfirmed',
        error_message=?,updated_at=? WHERE status='sending' AND updated_at<?""",
        ("Gönderim sonucu doğrulanamadı; ileti sağlayıcıya ulaşmış olabilir. Tekrar göndermeden önce kontrol edin.",
         stamp(), stamp(now_utc() - STALE_SENDING)))


def process_one(send=None):
    """Kuyruktaki bir iletiyi gönderir. True: bir kayıt işlendi; False: işlenecek kayıt yok."""
    from services import invite_email
    send = send or invite_email.send_notice
    with closing(get_connection()) as db:
        cursor = db.cursor()
        _release_stale(cursor)
        db.commit()
        cursor.execute("""SELECT id,company_id FROM bulk_message_recipients WHERE status IN ('queued','retry')
            AND next_attempt_at<=? ORDER BY next_attempt_at,created_at,id LIMIT 1""", (stamp(),))
        row = cursor.fetchone()
    if not row:
        return False
    tenant, recipient_id, claim = row["company_id"], row["id"], uuid4().hex
    with write(tenant) as cursor:
        cursor.execute("""UPDATE bulk_message_recipients SET status='sending',claim_id=?,updated_at=?
            WHERE id=? AND company_id=? AND status IN ('queued','retry')""", (claim, stamp(), recipient_id, tenant))
        if cursor.rowcount != 1:
            return True  # başka işçi aldı
        cursor.execute("""SELECT r.*, c.email AS current_email FROM bulk_message_recipients r
            LEFT JOIN ats_applications a ON a.id=r.application_id AND a.company_id=r.company_id
            LEFT JOIN ats_candidates c ON c.id=a.candidate_id AND c.company_id=a.company_id
            WHERE r.id=? AND r.company_id=?""", (recipient_id, tenant))
        item = dict(cursor.fetchone())
        current = (item.get("current_email") or "").strip().lower()
        if not current and item.get("current_email") is None:
            cursor.execute("""SELECT 1 FROM ats_applications WHERE id=? AND company_id=?""",
                           (item["application_id"], tenant))
            if not cursor.fetchone():  # başvuru silinmiş (KVKK): gönderilmez
                cursor.execute("""UPDATE bulk_message_recipients SET status='cancelled',error_code='application_removed',
                    error_message=?,updated_at=? WHERE id=?""",
                    ("Başvuru kaydı artık bulunmadığı için gönderilmedi.", stamp(), recipient_id))
                return True
        problem = email_problem(current)
        if problem:
            cursor.execute("""UPDATE bulk_message_recipients SET status='invalid_email',error_code='invalid_email',
                error_message=?,updated_at=? WHERE id=?""", (problem, stamp(), recipient_id))
            return True
        if current != item["recipient"]:  # İK adresi düzeltmişse güncel adrese gönderilir
            cursor.execute("UPDATE bulk_message_recipients SET recipient=? WHERE id=?", (current, recipient_id))
    try:
        provider_id = send(current, item["subject"], item["body"],
                           idempotency_key="ernasa-bulk-" + recipient_id[:48])
    except Exception as error:
        attempts = item["attempts"] + 1
        retryable = bool(getattr(error, "retryable", False))
        status = "retry" if retryable and attempts < MAX_AUTO_ATTEMPTS else "failed"
        http_status = getattr(error, "status", None)
        if http_status == 429:
            THROTTLE.pause(60)
        message = _safe_error(error)
        LOG.warning("BULK message deferred (%s; HTTP %s; %s)", type(error).__name__, http_status or "-",
                    getattr(error, "provider_code", "") or "-")
        with write(tenant) as cursor:
            cursor.execute("""UPDATE bulk_message_recipients SET status=?,attempts=?,next_attempt_at=?,http_status=?,
                error_code=?,error_message=?,updated_at=? WHERE id=? AND claim_id=?""",
                (status, attempts, stamp(now_utc() + timedelta(minutes=2 ** attempts)), http_status,
                 (getattr(error, "provider_code", "") or type(error).__name__)[:60], message, stamp(),
                 recipient_id, claim))
        return True
    with write(tenant) as cursor:
        cursor.execute("""UPDATE bulk_message_recipients SET status='provider_accepted',attempts=attempts+1,
            provider_message_id=?,http_status=NULL,error_code=NULL,error_message=NULL,sent_at=?,updated_at=?
            WHERE id=? AND claim_id=?""", (str(provider_id)[:200], stamp(), stamp(), recipient_id, claim))
    return True


def _safe_error(error):
    if isinstance(error, ValueError):
        return str(error)[:300] or "Adayın e-posta adresi geçersiz."
    if type(error).__name__ in ("EmailDeliveryError", "EmailConfigurationError"):
        return str(error)[:300] or "E-posta sağlayıcısı gönderimi reddetti."
    return "Beklenmeyen gönderim hatası (" + type(error).__name__ + ")."


async def worker(stop):
    while not stop.is_set():
        delay = 2.0
        try:
            wait = THROTTLE.wait_seconds()
            if wait <= 0:
                if await asyncio.to_thread(process_one):
                    THROTTLE.mark()
                    continue
            else:
                delay = min(max(wait, 0.2), 30.0)
        except Exception as error:
            LOG.warning("BULK message worker unavailable (%s)", type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass


# ---------------------------------------------------------------- Brevo teslim webhook'u (isteğe bağlı)
WEBHOOK_EVENTS = {"delivered": "delivered", "hard_bounce": "bounced", "invalid_email": "bounced",
                  "blocked": "bounced", "error": "bounced"}


def webhook_token_valid(presented):
    expected = os.getenv("ERNASA_BREVO_WEBHOOK_TOKEN", "").strip()
    if len(expected) < 24 or not presented:
        return False
    return hmac.compare_digest(expected.encode(), presented.strip().encode())


def apply_provider_event(payload):
    """Brevo transactional webhook olayını işler. Yalnızca bilinen ileti kimlikleri güncellenir;
    gövde saklanmaz, alıcı adresi loglanmaz."""
    events = payload if isinstance(payload, list) else [payload]
    updated = 0
    for event in events[:100]:
        if not isinstance(event, dict):
            continue
        kind = WEBHOOK_EVENTS.get(str(event.get("event") or "").lower())
        message_id = str(event.get("message-id") or event.get("message_id") or "")[:200]
        if not kind or not message_id:
            continue
        with closing(get_connection()) as db:
            cursor = db.cursor()
            if kind == "delivered":
                cursor.execute("""UPDATE bulk_message_recipients SET status='delivered',delivered_at=?,updated_at=?
                    WHERE provider_message_id=? AND status IN ('provider_accepted','unconfirmed')""",
                    (stamp(), stamp(), message_id))
            else:
                reason = _clean(event.get("reason") or "", 160)
                reason = re.sub(r"[^\s@'\"<>]+@[^\s@'\"<>]+", "[adres]", reason)
                cursor.execute("""UPDATE bulk_message_recipients SET status='bounced',error_code=?,error_message=?,
                    updated_at=? WHERE provider_message_id=? AND status IN ('provider_accepted','unconfirmed')""",
                    (str(event.get("event"))[:40], ("Sağlayıcı teslim edemedi. " + reason).strip()[:300], stamp(),
                     message_id))
            updated += cursor.rowcount or 0
            db.commit()
    return {"updated": updated}

