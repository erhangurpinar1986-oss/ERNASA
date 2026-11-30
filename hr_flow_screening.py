"""ERNASA HR FLOW: one-click, evidence-based ATS pre-screen and human approval.

No CV is automatically rejected. Scores are meaningful only with explicitly
configured job criteria; missing evidence never becomes a fabricated zero.
All queries are tenant/role scoped. Sending email or minting interview links is
out of scope for screening and permission requests.
"""
import asyncio
import hashlib
import json
import logging
from contextlib import closing
from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

import ats
import ats_matching
import recruitment
from database import get_connection
from recruitment import write


def now():
    return datetime.now(timezone.utc).isoformat()


# Toplu ATS güvenilirliği: her aday bağımsız bir kuyruk işidir.
LEASE = timedelta(minutes=10)        # işlenen iş, çöken/yeniden başlayan işçiden sonra yeniden alınabilir
MAX_ATTEMPTS = 5                     # geçici hatalarda en fazla deneme
BATCH_BUDGET_SECONDS = 25            # toplu istekte senkron analiz bütçesi (HTTP zaman aşımı öncesi)
TECHNICAL_REASONS = ("Belge analizi başarısız; manuel kontrol gerekiyor.",
                     "CV incelenemedi; manuel kontrol gerekiyor.")
FINAL_TECHNICAL_REASON = ("ATS değerlendirmesi teknik nedenlerle {n} denemede tamamlanamadı; "
                          "manuel kontrol gerekiyor. Aday otomatik reddedilmedi.")


class TransientScreeningError(RuntimeError):
    """Geçici hata (servis meşgul, zaman aşımı, bellek, eşzamanlı değişiklik): kalıcı sonuç yazılmaz."""


def _later(delta):
    return (datetime.now(timezone.utc) + delta).isoformat()


def reusable(existing, position_id, digest, criteria_digest):
    """Önbellekteki sonuç yalnızca gerçek bir değerlendirme ise yeniden kullanılır.

    Teknik hata sonuçları (eski sürümlerde kalıcı yazılmış olanlar dahil) ve metni okunamamış
    belgeler kuyruk işiyle yeniden değerlendirilir; geçici bir hata adayı kalıcı puansız bırakmaz.
    """
    if not existing or existing["position_id"] != position_id or existing["cv_digest"] != digest \
            or existing["criteria_digest"] != criteria_digest:
        return False
    try:
        details = json.loads(existing["details_json"] or "{}")
    except (ValueError, TypeError):
        return False
    return not needs_reanalysis(details)


def needs_reanalysis(details):
    """Yalnızca bu sürümden ÖNCE kalıcı yazılmış teknik hata / okunamadı sonuçları (final işareti
    olmayan) bir kez yeniden değerlendirilir. Yeni analizlerin sonuçları 'final' işaretlidir;
    gerçekten okunamayan veya kalıcı hatalı belge sonsuz döngüye girmez."""
    if details.get("final"):
        return False
    return details.get("reason") in TECHNICAL_REASONS or details.get("text_extraction_status") in (
        "unreadable", "technical_failure")


def initialize_schema():
    with closing(get_connection()) as db:
        c=db.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS flow_interview_permissions (
            id TEXT PRIMARY KEY, company_id BIGINT NOT NULL,
            application_id TEXT NOT NULL, document_id TEXT NOT NULL,
            requested_by BIGINT NOT NULL, requested_at TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending','approved','declined')),
            decided_by BIGINT, decided_at TEXT, decision_note TEXT,
            UNIQUE(company_id,application_id)
        )""")
        c.execute("""CREATE INDEX IF NOT EXISTS flow_interview_permissions_scope
            ON flow_interview_permissions(company_id,status,requested_at)""")
        db.commit()


def _job_criteria(c,tenant,position_id,actor=None):
    # Match the Position menu's permission model. Staff cannot discover
    # another department's vacancy or the screening criteria attached to it.
    if actor is not None and actor.role == "hr_staff":
        c.execute("""SELECT 1 FROM ats_position_members
            WHERE company_id=? AND position_id=? AND user_id=?""",
            (tenant,position_id,actor.user_id))
        if not c.fetchone():
            raise HTTPException(404,"Pozisyon bulunamadı.")
    c.execute("""SELECT p.id,p.name,f.fields FROM company_positions p
        LEFT JOIN ats_position_profiles f ON f.position_id=p.id AND f.company_id=p.company_id
        WHERE p.company_id=? AND p.id=?""",(tenant,position_id))
    row=c.fetchone()
    if not row:
        raise HTTPException(404,"Pozisyon bulunamadı.")
    try:
        fields=json.loads(row["fields"] or "{}")
    except (ValueError,TypeError):
        fields={}
    criteria=str(fields.get("matching_criteria") or "")
    digest=hashlib.sha256(criteria.encode("utf-8")).hexdigest()
    return row["name"],criteria,digest


def _result_row(c,tenant,application_id,document_id):
    c.execute("""SELECT * FROM flow_screening_results
        WHERE company_id=? AND application_id=? AND document_id=?""",
        (tenant,application_id,document_id))
    row=c.fetchone()
    return dict(row) if row else None


def interview_permission(c,tenant,application_id):
    c.execute("""SELECT p.id,p.status,p.requested_at,p.decided_at,b.status AS booking_status,
            s.starts_at AS booked_at
        FROM flow_interview_permissions p
        LEFT JOIN flow_booking_jobs b ON b.application_id=p.application_id AND b.company_id=p.company_id
        LEFT JOIN ats_schedules s ON s.id=b.schedule_id AND s.company_id=p.company_id
        WHERE p.company_id=? AND p.application_id=?""",(tenant,application_id))
    row=c.fetchone()
    return dict(row) if row else None


def _screen_document(actor, position_id, cv_root, app_id, doc, criteria, criteria_digest, existing,
                     *, force=False):
    if not force and existing and reusable(existing, position_id, doc["digest"], criteria_digest):
        data=json.loads(existing["details_json"])
    else:
        try:
            data=ats_matching.evidence_match(cv_root,actor,app_id,doc["id"])
        except HTTPException as exc:
            # Access restriction and corrupted archives are not hidden.
            if exc.status_code==403:
                raise
            if exc.status_code==429 or exc.status_code>=500 or exc.status_code==409:
                raise TransientScreeningError(f"HTTP {exc.status_code}") from None
            data={"match_score":None,"evidence_coverage":None,
                  "requirements":[],
                  "reason":"Belge analizi başarısız; manuel kontrol gerekiyor.",
                  "text_extraction_status":"technical_failure","final":True,
                  "error_status":exc.status_code}
        except (OSError,MemoryError,TimeoutError) as exc:
            raise TransientScreeningError(type(exc).__name__) from None
        except (ValueError,RuntimeError):
            data={"match_score":None,"evidence_coverage":None,
                  "requirements":[],"reason":"CV incelenemedi; manuel kontrol gerekiyor.",
                  "text_extraction_status":"technical_failure","final":True}
        data["final"] = True  # bu sürümde üretilen analiz sonucu (atomik CV okuma ile)
        if not criteria:
            state="criteria_missing"
        elif data.get("match_score") is None:
            state="review_required"
        else:
            state="analyzed"
        # Save observed analysis, never invent absent scores.
        with write(actor.company_id) as c:
            application = ats.application(c, actor, app_id)
            _, _, current_digest = _job_criteria(c, actor.company_id, position_id)
            if application["position_id"] != position_id or current_digest != criteria_digest:
                raise TransientScreeningError("criteria_changed")
            c.execute("""INSERT INTO flow_screening_results
                (company_id,application_id,position_id,document_id,cv_digest,
                 criteria_digest,analysis_state,match_score,coverage,details_json,analyzed_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(company_id,application_id,document_id) DO UPDATE SET
                    position_id=excluded.position_id,cv_digest=excluded.cv_digest,
                    criteria_digest=excluded.criteria_digest,
                    analysis_state=excluded.analysis_state,match_score=excluded.match_score,
                    coverage=excluded.coverage,details_json=excluded.details_json,
                    analyzed_at=excluded.analyzed_at""",
                (actor.company_id,app_id,position_id,doc["id"],doc["digest"],
                 criteria_digest,state,data.get("match_score"),
                 data.get("evidence_coverage"),
                 json.dumps(data,ensure_ascii=False,default=str),now()))
        existing={"analysis_state":state}
    return existing, data


def record_attempt(c, kind, job_id, tenant, application_id, error):
    """Deneme sayacı (ek tablo). Dönüş: bu işin toplam deneme sayısı."""
    c.execute("""INSERT INTO flow_job_attempts(kind,job_id,company_id,application_id,attempts,last_error,updated_at)
        VALUES(?,?,?,?,1,?,?) ON CONFLICT(kind,job_id) DO UPDATE SET
        attempts=flow_job_attempts.attempts+1,last_error=excluded.last_error,updated_at=excluded.updated_at""",
        (kind, job_id, tenant, application_id, str(error)[:80], now()))
    c.execute("SELECT attempts FROM flow_job_attempts WHERE kind=? AND job_id=?", (kind, job_id))
    return c.fetchone()["attempts"]


def _attempt(c, tenant, doc_id, error, application_id=""):
    return record_attempt(c, "screening", doc_id, tenant, application_id, error)


def _store_final_failure(actor, position_id, app_id, doc, criteria_digest, attempts):
    data={"match_score":None,"evidence_coverage":None,"requirements":[],
          "reason":FINAL_TECHNICAL_REASON.format(n=attempts),
          "text_extraction_status":"technical_failure","final":True,"attempts":attempts}
    with write(actor.company_id) as c:
        c.execute("""INSERT INTO flow_screening_results
            (company_id,application_id,position_id,document_id,cv_digest,
             criteria_digest,analysis_state,match_score,coverage,details_json,analyzed_at)
            VALUES(?,?,?,?,?,?,'review_required',NULL,NULL,?,?)
            ON CONFLICT(company_id,application_id,document_id) DO UPDATE SET
                analysis_state=excluded.analysis_state,match_score=NULL,coverage=NULL,
                details_json=excluded.details_json,analyzed_at=excluded.analyzed_at,
                cv_digest=excluded.cv_digest,criteria_digest=excluded.criteria_digest,
                position_id=excluded.position_id""",
            (actor.company_id,app_id,position_id,doc["id"],doc["digest"],criteria_digest,
             json.dumps(data,ensure_ascii=False),now()))


def process_one(cv_root, *, on_screened=None):
    """Kuyruktaki tek bir adayı işler. Adaylar birbirinden bağımsızdır: birinin hatası diğerini durdurmaz.

    - İş önce kiralanır (available_at = şimdi + LEASE); eşzamanlı ikinci işçi aynı belgeyi almaz,
      çöken işçinin işi kira bitince yeniden alınır.
    - Geçici hatalar artan bekleme ile en fazla MAX_ATTEMPTS kez denenir; sonra nihai
      'teknik inceleme' sonucu yazılır ve İK inceleme kuyruğuna düşer (otomatik ret yok).
    """
    stamp = now()
    with closing(get_connection()) as db:
        c = db.cursor()
        c.execute("""SELECT q.company_id,q.application_id,q.document_id,q.available_at,a.position_id,d.digest
            FROM flow_screening_jobs q
            JOIN ats_applications a ON a.id=q.application_id AND a.company_id=q.company_id
            JOIN ats_document_digests d ON d.document_id=q.document_id
                AND d.company_id=q.company_id AND d.application_id=q.application_id
            WHERE q.available_at<=? ORDER BY q.available_at,q.document_id LIMIT 1""", (stamp,))
        job = c.fetchone()
        if job is None:
            return False
        job = dict(job)
    tenant, app_id, doc_id = job["company_id"], job["application_id"], job["document_id"]
    position_id = job["position_id"]
    with write(tenant) as c:
        c.execute("""UPDATE flow_screening_jobs SET available_at=?
            WHERE document_id=? AND company_id=? AND available_at=?""",
            (_later(LEASE), doc_id, tenant, job["available_at"]))
        if c.rowcount != 1:
            return True  # başka bir işçi aldı
    # This internal actor can only process the tenant and document in a committed job.
    actor = SimpleNamespace(company_id=tenant, role="hr_manager", user_id=None)
    doc = {"id":doc_id, "digest":job["digest"]}
    try:
        with closing(get_connection()) as db:
            c = db.cursor()
            _, criteria, criteria_digest = _job_criteria(c, tenant, position_id)
            existing = _result_row(c, tenant, app_id, doc_id)
        _screen_document(actor, position_id, cv_root, app_id, doc, criteria, criteria_digest, existing)
    except Exception as error:
        reason = getattr(error, "args", [""])[0] if isinstance(error, TransientScreeningError) else type(error).__name__
        logging.getLogger(__name__).warning("ATS screening job deferred (%s)", reason or type(error).__name__)
        with write(tenant) as c:
            attempts = _attempt(c, tenant, doc_id, str(reason or type(error).__name__), app_id)
            if attempts < MAX_ATTEMPTS:
                c.execute("""UPDATE flow_screening_jobs SET available_at=?
                    WHERE company_id=? AND application_id=? AND document_id=?""",
                    (_later(timedelta(minutes=2 ** (attempts - 1))), tenant, app_id, doc_id))
                return True
        try:
            _store_final_failure(actor, position_id, app_id, doc, criteria_digest, attempts)
        except Exception as final_error:  # pozisyon silinmiş vb.: işi bir sonraki taramaya bırak
            logging.getLogger(__name__).warning("ATS screening final state deferred (%s)",
                                                type(final_error).__name__)
            return True
    with write(tenant) as c:
        c.execute("""DELETE FROM flow_screening_jobs
            WHERE company_id=? AND application_id=? AND document_id=?""",
            (tenant, app_id, doc_id))
        c.execute("DELETE FROM flow_job_attempts WHERE kind='screening' AND job_id=?", (doc_id,))
    # Issue #65: pozisyonda otomasyon açıksa aday bazında İK onayı istenmeden davet akışı başlar.
    import hr_flow_automation
    try:
        (on_screened or hr_flow_automation.on_screened)(tenant, app_id, doc_id)
    except Exception as error:
        logging.getLogger(__name__).warning("FLOW automation needs review (%s)", type(error).__name__)
        try:
            with write(tenant) as c:
                hr_flow_automation._review(c, tenant, app_id, "automation_error")
        except Exception:
            pass
    return True


def reconcile(*, limit=20, days=30, now_value=None):
    """Yarım kalan aday süreçlerini güvenli ve idempotent şekilde tamamlar.

    1) Geçici teknik hatayla (eski sürümde kalıcı yazılmış) puansız kalan belgeler kuyruğa alınır.
    2) Otomasyonu açık pozisyonda puanlanmış ama davet akışına hiç girmemiş (izin/davet/elle
       ilerletme kaydı olmayan) adaylar on_screened ile akışa alınır.
    Hiçbir kayıt silinmez; elle ilerletilmiş adaylara e-posta gönderilmez.
    """
    current = now_value or datetime.now(timezone.utc)
    since = (current - timedelta(days=days)).isoformat()
    queued, advanced = 0, 0
    with closing(get_connection()) as db:
        c = db.cursor()
        c.execute("""SELECT s.company_id,s.application_id,s.document_id,s.position_id,s.cv_digest,
                s.criteria_digest,s.details_json,a.position_id AS current_position
            FROM flow_screening_results s
            JOIN ats_applications a ON a.id=s.application_id AND a.company_id=s.company_id
            JOIN ats_document_digests d ON d.document_id=s.document_id AND d.company_id=s.company_id
            LEFT JOIN flow_screening_jobs q ON q.document_id=s.document_id
            WHERE s.analysis_state='review_required' AND a.closure IS NULL AND q.document_id IS NULL
                AND s.analyzed_at>=? ORDER BY s.analyzed_at LIMIT ?""", (since, limit * 5))
        candidates = [dict(row) for row in c.fetchall()]
        c.execute("""SELECT s.company_id,s.application_id,s.document_id
            FROM flow_screening_results s
            JOIN ats_applications a ON a.id=s.application_id AND a.company_id=s.company_id
                AND a.position_id=s.position_id
            JOIN flow_position_automation pa ON pa.company_id=a.company_id AND pa.position_id=a.position_id
                AND pa.enabled=1
            LEFT JOIN flow_interview_permissions p ON p.company_id=a.company_id AND p.application_id=a.id
            LEFT JOIN flow_screening_jobs q ON q.document_id=s.document_id
            WHERE s.analysis_state='analyzed' AND a.closure IS NULL AND p.id IS NULL
                AND q.document_id IS NULL AND a.created_at>=?
            ORDER BY s.analyzed_at LIMIT ?""", (since, limit))
        unadvanced = [dict(row) for row in c.fetchall()]
    for row in candidates:
        if queued >= limit:
            break
        try:
            details = json.loads(row["details_json"] or "{}")
        except (ValueError, TypeError):
            details = {}
        if not needs_reanalysis(details):
            continue
        import hr_flow_automation
        with write(row["company_id"]) as c:
            # İK'nın elle ilerlettiği (izin/davet/mülakat/karar kaydı olan) adayın mevcut ATS kaydı
            # değiştirilmez; yalnızca hiç ilerletilmemiş ve teknik hatayla kalmış adaylar onarılır.
            if interview_permission(c, row["company_id"], row["application_id"]) or \
                    hr_flow_automation.manually_progressed(c, row["company_id"], row["application_id"]):
                continue
            c.execute("""INSERT INTO flow_screening_jobs(document_id,company_id,application_id,available_at)
                VALUES(?,?,?,?) ON CONFLICT(document_id) DO NOTHING""",
                (row["document_id"], row["company_id"], row["application_id"], now()))
            queued += c.rowcount
    import hr_flow_automation
    for row in unadvanced:
        try:
            if hr_flow_automation.on_screened(row["company_id"], row["application_id"], row["document_id"]) == "invited":
                advanced += 1
        except Exception as error:
            logging.getLogger(__name__).warning("FLOW reconcile needs review (%s)", type(error).__name__)
    return {"requeued": queued, "advanced": advanced}


async def worker(cv_root, stop):
    while not stop.is_set():
        try:
            if await asyncio.to_thread(process_one, cv_root):
                continue
        except Exception as error:
            logging.getLogger(__name__).warning("ATS screening queue unavailable (%s)", type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=1)
        except TimeoutError:
            pass


def screen_position(actor,position_id,cv_root,limit=20,offset=0):
    """One action analyzes only the HR user's accessible applications.

    Paginate 20 per batch and reuse matching results when document AND
    job criteria have not changed; 10MB document limit enforced by ATS.
    """
    if "ats" not in actor.products or not actor.company_id:
        raise HTTPException(403,"ATS yetkisi gerekli.")
    if limit!=20 or not 0<=offset<=10000 or offset%20:
        raise HTTPException(422,"Geçersiz sayfalama.")
    with closing(get_connection()) as db:
        c=db.cursor()
        position,criteria,criteria_digest=_job_criteria(c,actor.company_id,position_id,actor)
    rows=ats.list_applications(actor,position_id=position_id,limit=20,offset=offset)
    deadline=monotonic()+BATCH_BUDGET_SECONDS
    output=[]
    for applicant in rows["applications"]:
        doc=None
        try:
            app_id=applicant["id"]
            with closing(get_connection()) as db:
                c=db.cursor()
                c.execute("""SELECT d.id,d.filename,dg.digest FROM ats_documents d
                    LEFT JOIN ats_document_digests dg ON dg.company_id=d.company_id
                     AND dg.application_id=d.application_id AND dg.document_id=d.id
                    WHERE d.company_id=? AND d.application_id=?
                    ORDER BY d.created_at DESC,d.id DESC LIMIT 1""",
                    (actor.company_id,app_id))
                doc=c.fetchone()
                doc=dict(doc) if doc else None
                existing=_result_row(c,actor.company_id,app_id,doc["id"]) if doc else None
                permission=interview_permission(c,actor.company_id,app_id)
            record={"application_id":app_id,"candidate":applicant["name"],
                    "position":position,"source":applicant["source"],
                    "has_cv":bool(doc),"permission":permission,
                    "analysis_state":"cv_missing","match_score":None,
                    "coverage":None,"evidence":[],"note":"CV dosyası eklenmemiş."}
            if not doc:
                output.append(record)
                continue
            if not doc["digest"]:
                record.update(analysis_state="document_unverified",
                              note="Belge bütünlük kanıtı yok; manuel inceleyin.")
                output.append(record)
                continue
            if not reusable(existing, position_id, doc["digest"], criteria_digest):
                # Her aday bağımsız kuyruk işidir. Süre bütçesi içinde ve iş kiralanabiliyorsa
                # (arka plan işçisi aynı belgeyi işlemiyorsa) burada analiz edilir; aksi halde
                # kuyrukta kalır ve işçi otomatik tamamlar. Bir adayın hatası partiyi durdurmaz.
                claimed = False
                with write(actor.company_id) as c:
                    ats.queue_screening(c, actor, app_id, doc["id"])
                    if monotonic() < deadline:
                        c.execute("""UPDATE flow_screening_jobs SET available_at=?
                            WHERE document_id=? AND company_id=? AND available_at<=?""",
                            (_later(LEASE), doc["id"], actor.company_id, now()))
                        claimed = c.rowcount == 1
                if not claimed:
                    record.update(document_id=doc["id"], analysis_state="queued",
                                  note="ATS değerlendirmesi sıraya alındı; birkaç dakika içinde otomatik tamamlanır. "
                                       "Sonucu görmek için listeyi yenileyin.")
                    output.append(record)
                    continue
                try:
                    existing, data = _screen_document(
                        actor, position_id, cv_root, app_id, doc, criteria, criteria_digest, existing, force=True)
                except TransientScreeningError:
                    with write(actor.company_id) as c:
                        _attempt(c, actor.company_id, doc["id"], "batch_transient", app_id)
                        c.execute("UPDATE flow_screening_jobs SET available_at=? WHERE document_id=?",
                                  (_later(timedelta(minutes=1)), doc["id"]))
                    raise
                with write(actor.company_id) as c:
                    c.execute("DELETE FROM flow_screening_jobs WHERE document_id=? AND company_id=?",
                              (doc["id"], actor.company_id))
                    c.execute("DELETE FROM flow_job_attempts WHERE kind='screening' AND job_id=?", (doc["id"],))
            else:
                existing, data = _screen_document(
                    actor, position_id, cv_root, app_id, doc, criteria, criteria_digest, existing)
            # Önceden puanlanmış ama otomatik akışa hiç girmemiş aday: idempotent geçiş
            # (mevcut izin, davet veya elle ilerletilmiş süreç varsa hiçbir şey yapılmaz).
            try:
                import hr_flow_automation
                hr_flow_automation.on_screened(actor.company_id, app_id, doc["id"])
            except Exception as error:
                logging.getLogger(__name__).warning("FLOW automation needs review (%s)", type(error).__name__)
            record.update(document_id=doc["id"],
                          analysis_state=existing["analysis_state"],
                          match_score=data.get("match_score"),
                          coverage=data.get("evidence_coverage"),
                          evidence=[{"requirement":i.get("requirement"),"status":i.get("status")}
                                    for i in data.get("requirements",[])][:15],
                          note=data.get("reason") or "ATS karşılaştırması işlendi; nihai karar İK'ya aittir.")
            output.append(record)
        except HTTPException as error:
            if error.status_code == 403:
                raise
            output.append({"application_id":applicant["id"],"candidate":applicant["name"],
                           "position":position,"source":applicant["source"],"has_cv":True,
                           "permission":None,"analysis_state":"error","match_score":None,
                           "coverage":None,"evidence":[],
                           "note":"Bu aday işlenemedi (" + str(error.detail)[:120] + "). Diğer adaylar etkilenmedi."})
        except Exception as error:
            logging.getLogger(__name__).warning("ATS batch candidate deferred (%s)", type(error).__name__)
            try:
                with write(actor.company_id) as c:
                    if doc and doc.get("digest"):
                        ats.queue_screening(c, actor, applicant["id"], doc["id"])
            except Exception:
                pass
            output.append({"application_id":applicant["id"],"candidate":applicant["name"],
                           "position":position,"source":applicant["source"],"has_cv":True,
                           "permission":None,"analysis_state":"queued","match_score":None,
                           "coverage":None,"evidence":[],
                           "note":"Geçici bir hata nedeniyle değerlendirme sıraya alındı; otomatik yeniden denenecek."})
    return {"position":position,"total":rows["total"],"limit":20,"offset":offset,
            "candidates":output,
            "note":"Puan yalnızca kanıt bulunan kriterlerden hesaplanır. Kapsam düşükse yanıltıcı olabilir; otomatik ret uygulanmaz."}


def request_permission(actor,application_id,document_id):
    """HR staff proposes an interview; never sends or schedules an invite."""
    if "ats" not in actor.products or actor.user_id is None:
        raise HTTPException(403,"ATS İK yetkisi gerekiyor.")
    with write(actor.company_id) as c:
        app=ats.application(c,actor,application_id)
        if app["closure"]:
            raise HTTPException(409,"Kapanmış başvuruda mülakat izni istenemez.")
        c.execute("""SELECT 1 FROM ats_documents
            WHERE company_id=? AND application_id=? AND id=?""",
            (actor.company_id,application_id,document_id))
        if not c.fetchone():
            raise HTTPException(404,"Bu adaya ait CV bulunamadı.")
        # A successful or pending screening record is required before request.
        row=_result_row(c,actor.company_id,application_id,document_id)
        if not row:
            raise HTTPException(409,"Önce ATS ön değerlendirmesi yapılmalıdır.")
        # Missing evidence is not a rejection. Allow human review after a
        # recorded screening attempt, while retaining CV/criteria integrity checks.
        if row["analysis_state"] not in ("analyzed", "review_required", "criteria_missing"):
            raise HTTPException(409,"ATS ön değerlendirmesi henüz tamamlanmadı.")
        if row["position_id"]!=app["position_id"]:
            raise HTTPException(409,"Analiz farklı pozisyona ait; yeniden değerlendirin.")
        c.execute("""SELECT digest FROM ats_document_digests
            WHERE company_id=? AND application_id=? AND document_id=?""",
            (actor.company_id,application_id,document_id))
        digest=c.fetchone()
        if not digest or digest["digest"]!=row["cv_digest"]:
            raise HTTPException(409,"CV değişmiş; ATS analizini yenileyin.")
        _,_,current_criteria=_job_criteria(c,actor.company_id,app["position_id"],actor)
        if current_criteria!=row["criteria_digest"]:
            raise HTTPException(409,"Pozisyon kriterleri değişmiş; ATS analizini yenileyin.")
        previous=interview_permission(c,actor.company_id,application_id)
        if previous:
            return previous
        request_id=uuid4().hex
        when=now()
        c.execute("""INSERT INTO flow_interview_permissions
            (id,company_id,application_id,document_id,requested_by,requested_at,status)
            VALUES(?,?,?,?,?,?,'pending')""",
            (request_id,actor.company_id,application_id,document_id,actor.user_id,when))
    return {"id":request_id,"status":"pending","requested_at":when,"decided_at":None}


def decide_permission(actor,request_id,decision, *, on_approved=None):
    """Manager approves the HR request, NOT an unscheduled email or hiring."""
    if actor.role not in recruitment.MANAGERS or "ats" not in actor.products:
        raise HTTPException(403,"İK yönetici yetkisi gerekli.")
    if decision not in ("approved","declined"):
        raise HTTPException(422,"Geçersiz karar.")
    with write(actor.company_id) as c:
        c.execute("""SELECT * FROM flow_interview_permissions
            WHERE id=? AND company_id=?""",(request_id,actor.company_id))
        row=c.fetchone()
        if not row:
            raise HTTPException(404,"İzin talebi bulunamadı.")
        if row["status"]!="pending":
            raise HTTPException(409,"Talep daha önce sonuçlandırıldı.")
        c.execute("""UPDATE flow_interview_permissions
            SET status=?,decided_by=?,decided_at=?
            WHERE id=? AND company_id=? AND status='pending'""",
            (decision,actor.user_id,now(),request_id,actor.company_id))
        if c.rowcount!=1:
            raise HTTPException(409,"Talep eşzamanlı sonuçlandırıldı.")
        if decision == "approved" and on_approved is not None:
            on_approved(c, actor, row)
    return {"id":request_id,"status":decision,
            "notice":"Bu karar adaya davet göndermez. Aday bilgilendirmesi ve müsaitlik teyidi ayrıca gereklidir."}
