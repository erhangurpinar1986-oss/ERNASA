"""ERNASA Akademi V9 · canlı ortamda gerçek AI servislerinin SENTETİK veriyle doğrulanması.

* Hiçbir gerçek aday verisi kullanılmaz; veritabanına hiçbir şey yazılmaz; e-posta gönderilmez.
* Yalnızca ERNASA_ACADEMY_AI_SELFTEST ortam değişkeni ayarlıysa açılışta bir kez (arka planda) çalışır.
* Doğrulananlar: konuşma dökümü servisi (sentetik, sentezlenmiş İngilizce ses), eğitim değerlendirme
  servisi + kanıt doğrulaması, Türkçe karakterli A4 PDF üretimi (font ve logo canlı kapsayıcıda).
"""
import time
from pathlib import Path

AUDIO = Path(__file__).resolve().parent / "assets_selftest" / "academy_selftest_synthetic.webm"
SOURCES = {
    "S1": "Ders sonu testleri: 4/4 soru yanıtlandı; ilk denemede doğru 3 soru (%75.0), nihai doğru 4 soru (%100.0).",
    "P:ernasa": ("Ders: ERNASA nedir, neden kuruldu?\nGörev: 60 saniyelik ERNASA tanıtımını yaz.\n"
                 "Adayın yazılı yanıtı: ERNASA İK, işe alım sürecinde aday takibini ve mülakat raporlamasını "
                 "düzenleyen bir karar destek sistemidir. Nihai kararı her zaman yetkili İK uzmanı verir."),
    "R:2:0": ("Müşteri sorusu: Yapay zekâ adayı yanlış puanlarsa sorumluluk kime ait?\nAdayın yanıtı: Rapor karar "
              "desteğidir; kanıtları İK ekibi inceler ve nihai kararı kurumunuz verir. Sorumluluğu sözleşmede netleştiririz."),
    "W": ("Yazılı sunum metni: Sayın İK Müdürü, ERNASA İK başvuruları tek panelde toplar, CV kanıtlarını gösterir ve "
          "mülakat raporu hazırlar. Fiyat itirazınızda ölçülebilir zaman kazancını birlikte hesaplayalım."),
}


def _pdf_check():
    import academy_results as r
    content, _ = r.build_pdf(pdf_data(), "https://ernasa.com")
    return {"pdf_bytes": len(content), "pdf_ok": content.startswith(b"%PDF"),
            "logo_embedded": b"/Subtype /Image" in content}


def pdf_data():
    return {
        "general": {"candidate": "Sentetik Çağrı Şükrü Öğüt", "program_title": "ERNASA Akademi V9 — öz-test",
                    "started_at": None, "ended_at": None, "active_seconds": 0, "assigned_lessons": 1,
                    "verified_lessons": 1, "progress_percent": 100, "questions_answered": 2, "questions_total": 2,
                    "first_attempt_rate": 50.0, "final_rate": 100.0, "history_available": True,
                    "legacy_lessons_without_history": 0},
        "result": {"report_no": "ERN-AKD-SELFTEST", "version": 1, "ai_status": "pending"},
        "competencies": [{"area": "ticari", "label": "Ticari kurallar", "questions": 2, "answered": 2,
                          "first_rate": 50.0, "final_rate": 100.0, "exam_percent": 75, "exam_correct": "3/4",
                          "evidence": []}],
        "lessons": [], "activities": [], "questions": [], "reviews": [], "ai": None,
        "notice": "Öz-test: sentetik veri.",
    }


def run(ai=None):
    if ai is None:
        from services import ai_service as ai
    import academy_results as r
    outcome = {"configured": bool(ai.ai_configured())}
    try:
        outcome.update(_pdf_check())
    except Exception as error:
        outcome["pdf_error"] = type(error).__name__
    if not outcome["configured"]:
        return outcome
    start = time.monotonic()
    try:
        transcript = ai.transcribe_recording(AUDIO.read_bytes(), "audio/webm", "selftest.webm")
        outcome.update(transcript_ok=bool(transcript.strip()), transcript_chars=len(transcript),
                       transcript_mentions_ernasa="ernasa" in transcript.casefold() or "arnasa" in transcript.casefold())
    except Exception as error:
        outcome["transcript_error"] = type(error).__name__ + ":" + str(error)[:160]
    outcome["transcribe_seconds"] = round(time.monotonic() - start, 1)
    start = time.monotonic()
    try:
        evaluation = r.validate_evaluation(ai.evaluate_training(r.evaluation_prompt(SOURCES)), SOURCES)
        texts = [a["comment"] for a in evaluation["areas"].values()] + [s["text"] for s in evaluation["strengths"]]
        outcome.update(
            evaluation_ok=True,
            scored_areas=sum(1 for a in evaluation["areas"].values() if a["score"] is not None),
            areas_without_evidence=sum(1 for a in evaluation["areas"].values() if a["score"] is None),
            strengths=len(evaluation["strengths"]), development_areas=len(evaluation["development_areas"]),
            recommended=len(evaluation["recommended_trainings"]), dropped=evaluation["dropped"],
            forbidden_inference_present=any(r.FORBIDDEN_INFERENCE.search(t or "") for t in texts),
            every_score_has_evidence=all(a["evidence"] for a in evaluation["areas"].values() if a["score"] is not None))
    except Exception as error:
        outcome["evaluation_error"] = type(error).__name__ + ":" + str(error)[:160]
    outcome["evaluate_seconds"] = round(time.monotonic() - start, 1)
    return outcome
