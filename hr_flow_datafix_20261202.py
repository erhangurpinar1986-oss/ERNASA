"""ERNASA HR FLOW · 02.12.2026 canlı veri düzeltmesi (idempotent, silme yapmaz).

1) Geçmiş aday randevu iptalleri (bu sürümden önce süreç geçmişine yazılmayan): iptal kaydı oluşturulur,
   İK panel içi bildirimi eklenir (geçmiş olay olduğu için e-posta gönderilmez). Aday henüz yeni saat
   seçmediyse iptal edilen randevunun başlamamış mülakat bağlantısı geçersiz kılınır; yeni saat seçtiyse
   geçerli bağlantısına DOKUNULMAZ.
2) Kaan Sert (firma 2): aday, randevu iptaline ek olarak adaylık sürecine devam etmek istemediğini bildirdi.
   Başvuru 'Aday çekildi' olarak kapatılır; CV, ATS ve mülakat geçmişi korunur; adaya e-posta gönderilmez.
"""
from contextlib import closing

import hr_flow_cancellations
import recruitment
from database import get_connection

KAAN = {"company_id": 2, "application_id": "2d70bfdd458741388c496f23bbfb9628", "name": "Kaan Sert"}
KAAN_REASON = ("Aday 01.12.2026 tarihinde mülakat randevusunu iptal etti ve adaylık sürecine devam etmek "
               "istemediğini ayrıca bildirdi (kurucu talebiyle 02.12.2026 tarihinde kaydedildi).")


def backfill_cancellations():
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT s.company_id,s.application_id,s.id AS schedule_id,b.schedule_id AS current_schedule,
                b.status AS booking_status,
                (SELECT MAX(n.created_at) FROM flow_candidate_notices n WHERE n.company_id=s.company_id
                    AND n.application_id=s.application_id AND n.event='appointment_cancelled') AS cancelled_at
            FROM ats_schedules s JOIN flow_booking_jobs b ON b.company_id=s.company_id AND b.application_id=s.application_id
            WHERE s.status='cancelled' AND NOT EXISTS (SELECT 1 FROM flow_appointment_cancellations c
                WHERE c.company_id=s.company_id AND c.application_id=s.application_id AND c.schedule_id=s.id)""")
        rows = [dict(r) for r in cursor.fetchall()]
    done = []
    for row in rows:
        if not row["cancelled_at"]:
            continue  # aday iptali değil (ör. İK/yenileme kaynaklı takvim değişikliği)
        reselected = row["booking_status"] != "waiting" or row["current_schedule"] is not None
        with recruitment.write(row["company_id"]) as cursor:
            created = hr_flow_cancellations.record_cancellation(
                cursor, row["company_id"], row["application_id"], row["schedule_id"], source="backfill",
                cancelled_at=row["cancelled_at"], email=False, invalidate=not reselected)
        if created:
            done.append({"application": row["application_id"][:8], "links_invalidated": not reselected})
    return done


def kaan_withdrawal():
    with closing(get_connection()) as db:
        cursor = db.cursor()
        cursor.execute("""SELECT a.closure,c.name FROM ats_applications a JOIN ats_candidates c
            ON c.id=a.candidate_id AND c.company_id=a.company_id WHERE a.company_id=? AND a.id=?""",
            (KAAN["company_id"], KAAN["application_id"]))
        row = cursor.fetchone()
        if not row or row["name"] != KAAN["name"]:
            return "not_found"
        cursor.execute("SELECT 1 FROM flow_candidate_withdrawals WHERE company_id=? AND application_id=?",
                       (KAAN["company_id"], KAAN["application_id"]))
        if cursor.fetchone():
            return "already_recorded"
        if row["closure"] and row["closure"] != "withdrawn":
            return "closed_otherwise"
    return hr_flow_cancellations.withdraw(KAAN["company_id"], KAAN["application_id"], source="hr",
                                          reason=KAAN_REASON, email_hr=False)["status"]


def apply():
    outcome = {}
    for name, step in (("cancellations", backfill_cancellations), ("kaan_withdrawal", kaan_withdrawal)):
        try:
            outcome[name] = step()
        except Exception as error:  # açılışı asla engellemez
            outcome[name] = "error:" + type(error).__name__
    return outcome
