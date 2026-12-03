"""Durable AI assessment jobs for completed company interviews."""
import asyncio
import logging
import os
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException

from ats_matching import relevant_text
import database
from database import get_connection
from recruitment import record, write


logger = logging.getLogger(__name__)

# Rapor üretimi aday sonucu değildir: geçici AI/bağlantı hataları otomatik ve sınırlı sayıda yeniden denenir;
# deneme hakkı biterse durum "failed" olur ve yetkili İK kullanıcısı "Raporu Yeniden Oluştur" ile tekrar kuyruğa alır.
AUTO_ATTEMPTS = max(1, int(os.getenv("ERNASA_INTERVIEW_REPORT_ATTEMPTS", "3")))
BACKOFF_SECONDS = (60, 300, 900)
TRANSIENT_ERRORS = {"APITimeoutError", "APIConnectionError", "RateLimitError", "InternalServerError",
                    "ServiceUnavailableError", "TimeoutError", "ConnectionError", "AIBusyError"}
COLUMNS = {"attempts": "INTEGER NOT NULL DEFAULT 0", "last_error": "TEXT", "next_attempt_at": "TEXT"}


def report_timeout():
    return max(60, int(os.getenv("ERNASA_INTERVIEW_REPORT_TIMEOUT", "240")))


def lease_seconds():
    # Kira süresi AI zaman aşımı + yoğunluk bekleme süresinden uzun olmalı; yoksa aynı iş iki kez çalışabilir.
    return report_timeout() + 120


def initialize(cursor):
    """Yalnız ekleyen şema değişikliği: mevcut değerlendirme satırları korunur."""
    if database.DATABASE_URL:
        for column, definition in COLUMNS.items():
            cursor.execute(f"ALTER TABLE ik_interview_assessments ADD COLUMN IF NOT EXISTS {column} {definition}")
        return
    cursor.execute("PRAGMA table_info(ik_interview_assessments)")
    existing = {row[1] for row in cursor.fetchall()}
    for column, definition in COLUMNS.items():
        if column not in existing:
            cursor.execute(f"ALTER TABLE ik_interview_assessments ADD COLUMN {column} {definition}")


def transient(error):
    """Yeniden denemeye değer geçici hata mı? (Zaman aşımı, bağlantı, 429/5xx, AI yoğunluğu.)"""
    if type(error).__name__ in TRANSIENT_ERRORS:
        return True
    status = getattr(error, "status_code", None)
    return isinstance(status, int) and (status in (408, 409, 429) or status >= 500)


def enqueue(cursor, tenant, token):
    cursor.execute("""INSERT INTO ik_interview_assessments(token,company_id,status,updated_at)
        SELECT ?,?,'queued',? WHERE NOT EXISTS (SELECT 1 FROM ik_partner_interviews WHERE token=?)
        AND NOT EXISTS (SELECT 1 FROM interview_reports WHERE token=?)
        ON CONFLICT(token) DO NOTHING""", (token,tenant,datetime.now(timezone.utc).isoformat(),token,token))


def status(cursor, tenant, token, has_report=False):
    if has_report:
        return 'completed'
    cursor.execute('SELECT status FROM ik_interview_assessments WHERE token=? AND company_id=?',(token,tenant))
    row = cursor.fetchone()
    return row['status'] if row else 'not_started'


def retry(actor, token):
    """Yetkili kullanıcı isteğiyle mevcut cevaplardan raporu yeniden kuyruğa alır (aday tekrar mülakata alınmaz).

    Rapor zaten varsa veya iş sırada/çalışıyorsa yeni AI çağrısı yapılmaz (mükerrer rapor ve gereksiz tüketim yok)."""
    tenant = actor.company_id
    with write(tenant) as cursor:
        cursor.execute("""SELECT i.status, p.token AS partner, r.token AS report
            FROM interview_links i LEFT JOIN ik_partner_interviews p ON p.token=i.token AND p.company_id=i.company_id
            LEFT JOIN interview_reports r ON r.token=i.token
            WHERE i.token=? AND i.company_id=? AND i.status IS DISTINCT FROM 'new'""", (token,tenant))
        interview = cursor.fetchone()
        if not interview:
            raise HTTPException(404,'Mülakat bulunamadı.')
        if interview['status'] != 'completed' or interview['partner']:
            raise HTTPException(409,'Bu mülakatta değerlendirme bu ekrandan başlatılamaz.')
        previous = status(cursor,tenant,token,bool(interview['report']))
        if previous == 'not_started':
            enqueue(cursor,tenant,token)
        elif previous == 'failed':
            cursor.execute("""UPDATE ik_interview_assessments SET status='queued',updated_at=?,
                claim_id=NULL,lease_until=NULL,attempts=0,next_attempt_at=NULL,last_error=NULL
                WHERE company_id=? AND token=? AND status='failed'""",
                (datetime.now(timezone.utc).isoformat(),tenant,token))
        else:
            return previous
        record(cursor,actor,'interview_assessment_requested',token)
        return 'queued'


def detail(cursor, tenant, token):
    """İK ekranı için açıklayıcı durum; teknik hata aday başarısızlığı olarak gösterilmez."""
    cursor.execute("""SELECT status,attempts,last_error,next_attempt_at,updated_at FROM ik_interview_assessments
        WHERE token=? AND company_id=?""", (token,tenant))
    row = cursor.fetchone()
    return dict(row) if row else None


def claim():
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    due = "(status='queued' AND (next_attempt_at IS NULL OR next_attempt_at<=?))"
    expired = "(status='running' AND lease_until<=?)"
    available = f"({due} OR ({expired} AND attempts<?))"
    with closing(get_connection()) as connection:
        cursor = connection.cursor()
        # Kirası dolmuş ve deneme hakkı bitmiş işler sessizce takılı kalmaz: teknik hata olarak işaretlenir.
        cursor.execute(f"SELECT token,company_id FROM ik_interview_assessments WHERE {expired} AND attempts>=?",
                       (stamp, AUTO_ATTEMPTS))
        stuck = cursor.fetchall()
        cursor.execute(f"""SELECT token,company_id FROM ik_interview_assessments WHERE {available}
            ORDER BY updated_at,token LIMIT 1""",(stamp,stamp,AUTO_ATTEMPTS))
        row = cursor.fetchone()
    for item in stuck:
        with write(item['company_id']) as cursor:
            cursor.execute(f"""UPDATE ik_interview_assessments SET status='failed',claim_id=NULL,lease_until=NULL,
                last_error='LeaseExpired',updated_at=? WHERE token=? AND company_id=? AND {expired} AND attempts>=?""",
                (stamp,item['token'],item['company_id'],stamp,AUTO_ATTEMPTS))
    if not row:
        return None
    token, tenant, claim_id = row['token'], row['company_id'], uuid4().hex
    with write(tenant) as cursor:
        cursor.execute(f"""UPDATE ik_interview_assessments SET status='running',claim_id=?,lease_until=?,updated_at=?,
            attempts=attempts+1 WHERE token=? AND company_id=? AND {available}""",
            (claim_id,(now+timedelta(seconds=lease_seconds())).isoformat(),stamp,token,tenant,stamp,stamp,AUTO_ATTEMPTS))
        if not cursor.rowcount:
            return None
        cursor.execute("SELECT attempts FROM ik_interview_assessments WHERE token=? AND company_id=?", (token,tenant))
        attempts = cursor.fetchone()['attempts']
        return (token,tenant,claim_id,attempts)


INSUFFICIENT_EVIDENCE_REPORT = """MÜLAKAT SONUCU: DEĞERLENDİRİLEMEDİ — YETERLİ MÜLAKAT KANITI YOK

Genel Pozisyon Uyumu: Değerlendirilemedi
Mesleki Deneyim Uyumu: Değerlendirilemedi
Mesleki Bilgi / Uygulama: Değerlendirilemedi
Problem Çözme: Değerlendirilemedi
İletişim: Değerlendirilemedi
Takım Çalışması: Değerlendirilemedi

GÜÇLÜ YÖNLER:
Bu alanda doğrulanmış bulgu bulunmuyor.

ZAYIF YÖNLER:
Bu alanda doğrulanmış bulgu bulunmuyor.

GELİŞTİRİLMESİ GEREKEN YÖNLER:
Bu alanda doğrulanmış bulgu bulunmuyor.

DİKKAT EDİLMESİ GEREKENLER:
- Mülakat cevapları anlamlı bir değerlendirmeyi desteklemiyor; yetkinlik eksikliği çıkarımı yapılmadı.
- CV beyanları mülakat kanıtı olarak kullanılmadı.

GENEL İK DEĞERLENDİRME ÖZETİ:
Otomatik kabul veya ret kararı verilmedi. İK incelemesi ve gerekirse yeniden mülakat önerilir.
"""


def insufficient_answer_evidence(answers):
    """Fail closed on unmistakably unusable transcripts; never assign invented scores.

    This is a conservative preflight, not a semantic assessment or a hiring decision.
    Short legitimate answers can be flagged for human review, never auto-rejected.
    """
    texts = [str(row['answer'] or '').strip() for row in answers.values()]
    words = [re.findall(r"[^\W_]+", value, flags=re.UNICODE) for value in texts]
    total_words = sum(len(items) for items in words)
    nonempty = sum(bool(value) for value in texts)
    long_unbroken = sum(
        bool(re.search(r"[^\W_]{24,}", value, flags=re.UNICODE))
        for value in texts
    )
    if nonempty < 5 or total_words < 20:
        return True
    if long_unbroken >= 5:
        return True
    return False


def evaluate(token, tenant, generate):
    with closing(get_connection()) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT cv_text,position FROM interview_links WHERE token=? AND company_id=? AND status='completed'",
                       (token,tenant))
        interview = cursor.fetchone()
        if not interview:
            raise ValueError('Completed interview unavailable')
        cursor.execute("""SELECT question_number,question,answer FROM interview_answers
            WHERE token=? AND question_number BETWEEN 1 AND 10 ORDER BY question_number,id""",(token,))
        answers = {}
        for row in cursor.fetchall():
            answers.setdefault(row['question_number'],row)
    if len(answers) != 10:
        raise ValueError('Ten saved answers are required')
    if insufficient_answer_evidence(answers):
        return INSUFFICIENT_EVIDENCE_REPORT
    transcript = '\n\n'.join(f"Soru {n}: {row['question']}\nCevap: {row['answer']}" for n,row in answers.items())
    result = generate(cv_text=relevant_text(interview['cv_text'] or ''), position=interview['position'] or '',
                      interview_answers=relevant_text(transcript)).strip()
    if not result:
        raise ValueError('Empty assessment')
    return result


def _has_report(token):
    with closing(get_connection()) as connection:
        cursor = connection.cursor()
        cursor.execute("SELECT 1 FROM interview_reports WHERE token=?", (token,))
        return cursor.fetchone() is not None


def process_one(generate):
    job = claim()
    if not job:
        return False
    token, tenant, claim_id, attempts = job
    report, error = None, None
    try:
        if not _has_report(token):  # rapor zaten varsa AI çağrısı yapılmaz
            report = evaluate(token,tenant,generate)
    except Exception as exc:
        error = exc
        logger.warning('Interview assessment failed (%s); attempt %s/%s', type(exc).__name__, attempts, AUTO_ATTEMPTS)
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    with write(tenant) as cursor:
        if error is None:
            cursor.execute("""UPDATE ik_interview_assessments SET status='completed',updated_at=?,claim_id=NULL,
                lease_until=NULL,next_attempt_at=NULL,last_error=NULL WHERE token=? AND company_id=? AND claim_id=?""",
                (stamp,token,tenant,claim_id))
            if cursor.rowcount and report:
                cursor.execute("""INSERT INTO interview_reports(token,job_fit_analysis,created_at) VALUES (?,?,?)
                    ON CONFLICT(token) DO NOTHING""",(token,report,stamp))
        elif transient(error) and attempts < AUTO_ATTEMPTS:
            wait = BACKOFF_SECONDS[min(attempts-1, len(BACKOFF_SECONDS)-1)]
            cursor.execute("""UPDATE ik_interview_assessments SET status='queued',updated_at=?,claim_id=NULL,
                lease_until=NULL,next_attempt_at=?,last_error=? WHERE token=? AND company_id=? AND claim_id=?""",
                (stamp,(now+timedelta(seconds=wait)).isoformat(),type(error).__name__,token,tenant,claim_id))
        else:
            cursor.execute("""UPDATE ik_interview_assessments SET status='failed',updated_at=?,claim_id=NULL,
                lease_until=NULL,next_attempt_at=NULL,last_error=? WHERE token=? AND company_id=? AND claim_id=?""",
                (stamp,type(error).__name__,token,tenant,claim_id))
    return True


async def worker(generate, stop):
    while not stop.is_set():
        try:
            if await asyncio.to_thread(process_one,generate):
                continue
        except Exception as error:
            logger.warning('Interview assessment worker unavailable (%s)',type(error).__name__)
        try:
            await asyncio.wait_for(stop.wait(),timeout=0.5)
        except TimeoutError:
            pass
