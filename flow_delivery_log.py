"""HR FLOW: başarısız aday e-postalarının gerçek nedenini saklar ve İK paneline sunar.

Sağlayıcı gövdesi saklanmaz; yalnızca EmailDeliveryError'ın arındırılmış Türkçe açıklaması,
HTTP durumu ve sağlayıcı makine kodu (ör. Brevo 'invalid_parameter') tutulur."""
import logging
from datetime import datetime, timezone
from uuid import uuid4

LOG = logging.getLogger(__name__)
KINDS = ("availability", "notice", "invitation")
LABELS = {"availability": "Gün/saat seçimi (uygunluk) e-postası", "notice": "Aday bilgilendirme e-postası",
          "invitation": "Mülakat daveti e-postası"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def describe(error):
    """İK'ya gösterilecek güvenli açıklama."""
    if isinstance(error, ValueError):
        return str(error)[:300] or "Adayın e-posta adresi geçersiz."
    if type(error).__name__ == "EmailDeliveryError":
        return str(error)[:300] or "E-posta sağlayıcısı gönderimi reddetti."
    return "Beklenmeyen gönderim hatası (" + type(error).__name__ + ")."


def record(cursor, company_id, application_id, kind, error, recipient=None, ref=None):
    """Açık işlem içinde, savepoint ile en iyi çabayla kaydeder; asıl işlemi asla bozmaz."""
    if kind not in KINDS or not application_id:
        return False
    try:
        cursor.execute("SAVEPOINT flow_delivery_error")
    except Exception:
        return False
    try:
        cursor.execute("""INSERT INTO flow_delivery_errors
            (id,company_id,application_id,kind,ref,recipient,http_status,provider_code,message,created_at,resolved_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,NULL)""",
            (uuid4().hex, company_id, application_id, kind, (ref or "")[:64] or None,
             (recipient or "")[:254] or None, getattr(error, "status", None),
             (getattr(error, "provider_code", "") or "")[:40] or None, describe(error), _now()))
        cursor.execute("RELEASE SAVEPOINT flow_delivery_error")
        return True
    except Exception as failure:
        LOG.warning("FLOW delivery error not recorded (%s)", type(failure).__name__)
        try:
            cursor.execute("ROLLBACK TO SAVEPOINT flow_delivery_error")
            cursor.execute("RELEASE SAVEPOINT flow_delivery_error")
        except Exception:
            pass
        return False


def resolve(cursor, company_id, application_id, kind):
    """Aynı türde başarılı gönderim olduğunda açık hataları kapatır (kayıt silinmez)."""
    try:
        cursor.execute("SAVEPOINT flow_delivery_resolve")
        cursor.execute("""UPDATE flow_delivery_errors SET resolved_at=? WHERE company_id=? AND application_id=?
            AND kind=? AND resolved_at IS NULL""", (_now(), company_id, application_id, kind))
        cursor.execute("RELEASE SAVEPOINT flow_delivery_resolve")
    except Exception:
        try:
            cursor.execute("ROLLBACK TO SAVEPOINT flow_delivery_resolve")
            cursor.execute("RELEASE SAVEPOINT flow_delivery_resolve")
        except Exception:
            pass


def for_application(cursor, company_id, application_id):
    try:
        cursor.execute("""SELECT kind,recipient,http_status,provider_code,message,created_at,resolved_at
            FROM flow_delivery_errors WHERE company_id=? AND application_id=? ORDER BY created_at DESC LIMIT 20""",
            (company_id, application_id))
        rows = [dict(r) for r in cursor.fetchall()]
    except Exception:
        return []
    return [r | {"label": LABELS.get(r["kind"], r["kind"])} for r in rows]
