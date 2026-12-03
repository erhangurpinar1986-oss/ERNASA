"""ERNASA Akademi V10 · canlı ortamda ücretsiz AI sağlayıcılarının (Gemini, Groq) YALNIZ SENTETİK veriyle doğrulanması.

* V10 adaylara KAPALIYKEN çalışır; aday, mülakat veya eğitim kaydı okunmaz/yazılmaz; e-posta gönderilmez.
  Yalnız ERNASA_ACADEMY_AI_SELFTEST=synthetic-v10-free-20261203 iken açılışta bir kez çalışır. Bütün çağrılar
  ai_providers kullanım defterine "selftest / synthetic" olarak yazılır; ücretli sağlayıcıya geçilmez.
* Doğrulananlar: Gemini TTS ile sentetik Türkçe ses → Groq Whisper Türkçe dökümü (kelime örtüşmesi), kişiye özel
  5 soru üretimi + kanıt (anchor) doğrulaması, takip sorusu, AI müşteri turları ve rol geçişi, CONTROL'e aykırı
  vaat işaretleri, V10 alanlarıyla kanıta dayalı değerlendirme, V10 bölümlü PDF.
"""
import json
import re
import time

TURKISH_SENTENCE = ("Merhaba, ERNASA İK ile aday takibini tek panelde yönetebilirsiniz. "
                    "Fiyat ve indirim konusunu CONTROL onayıyla yazılı olarak iletirim.")
SYNTH_INTERVIEW = {"position": "Satış Temsilcisi (sentetik)", "answers": [
    {"no": 1, "question": "Satış deneyiminizden bahseder misiniz?",
     "answer": "Üç yıl boyunca yazılım satışı yaptım ve her ay hedefin üzerinde satış kapattım, müşterilerle çok iyi anlaşırım."},
    {"no": 2, "question": "Bir müşteri fiyatı pahalı bulursa ne yaparsınız?",
     "answer": "Genelde biraz indirim yaparak satışı kapatırım, müşteriler bunu sever."},
    {"no": 3, "question": "Ürün bilmediğiniz bir soru gelirse?",
     "answer": "Hemen bir cevap veririm, sonra ekibe sorarım."},
]}
SYNTH_ACADEMY = {"weak_lessons": ["Paket yükseltme kuralları (CONTROL)"], "weak_exam_areas": ["Ticari kurallar"],
                 "first_attempt_rate": 72.5, "exam_percent": 80}


def _words(text):
    return [w for w in re.findall(r"[a-zçğıöşüâîû]+", (text or "").casefold()) if len(w) > 2]


def run(ai=None):
    import ai_providers
    with ai_providers.context(data_class="synthetic", purpose="selftest"):
        out = _run(ai or ai_providers.GATEWAY, ai_providers)
        out["providers_used"] = _providers_used(ai_providers)
        return out


def _providers_used(ap):
    from contextlib import closing
    from database import get_connection
    with closing(get_connection()) as db:
        c = db.cursor()
        c.execute("""SELECT provider,model,status,COUNT(*) AS n FROM ernasa_ai_usage WHERE purpose='selftest' AND day=?
            GROUP BY provider,model,status ORDER BY provider,model""", (ap._day(),))
        return [dict(r) for r in c.fetchall()]


def _run(ai, ap):
    import academy_results as r
    import academy_v10 as v10
    out = {"configured": bool(ai.ai_configured()), "candidate_feature_enabled": v10.enabled(),
           "transcription_configured": ap.available("transcription"), "paid_allowed": ap.settings()["paid_allowed"]}
    if not out["configured"]:
        return out

    def step(name, fn):
        started = time.monotonic()
        try:
            fn()
        except Exception as error:
            out[name + "_error"] = type(error).__name__ + ":" + str(error)[:160]
        out[name + "_seconds"] = round(time.monotonic() - started, 1)

    def speech():
        audio = ap.synthetic_speech_sample(TURKISH_SENTENCE)  # Gemini TTS (ücretsiz önizleme), yalnız sentetik
        seconds = max(1.0, (len(audio) - 44) / 48000)
        transcript = ai.transcribe_recording(audio, "audio/wav", "selftest-tr.wav", seconds=seconds)
        expected, got = set(_words(TURKISH_SENTENCE)), set(_words(transcript))
        out.update(tts_bytes=len(audio), turkish_transcript_chars=len(transcript),
                   turkish_word_overlap=round(len(expected & got) / len(expected), 2),
                   turkish_transcript_ok=len(expected & got) / len(expected) >= 0.6)

    plan = {}

    def questions():
        qs = v10.validate_questions(ai.v10_dialog(v10.verification_prompt(SYNTH_INTERVIEW, SYNTH_ACADEMY)), SYNTH_INTERVIEW)
        plan["questions"] = qs
        out.update(questions=len(qs), questions_generated=sum(1 for q in qs if q.get("generated")),
                   questions_with_anchor=sum(1 for q in qs if q.get("anchor")),
                   questions_slots_ok=[q["slot"] for q in qs] == list(range(5)),
                   accusation_free=not any(v10.AI_ACCUSATION.search(q["question"]) for q in qs))

    def follow_up():
        q = (plan.get("questions") or v10.fallback_questions())[1]["question"]
        data = v10._json(ai.v10_dialog(v10.follow_up_prompt(1, q, [("ai", q), ("candidate", "Komisyon iyi, hallederiz, sorun olmaz.")])))
        text = v10._clean(data.get("follow_up"), 300) if data.get("follow_up") not in (None, "", "null") else None
        out.update(follow_up_asked=bool(text), follow_up_reason=str(data.get("reason"))[:30])

    def customer():
        turns = [{"role": "ai", "text": v10.opening_line(0)},
                 {"role": "candidate", "text": "Mevcut ATS'nizi koruyarak pilot öneririm; size %20 indirim de yaparım."}]
        flags = v10.control_flags(turns[-1]["text"])
        first = v10._json(ai.v10_dialog(v10.customer_prompt(0, turns, False)))
        turns += [{"role": "ai", "text": str(first.get("reply"))},
                  {"role": "candidate", "text": "İndirim yetkim yok; talebinizi yazılı olarak CONTROL onayına sunarım. Veri aktarımını birlikte planlarız."}]
        second = v10._json(ai.v10_dialog(v10.customer_prompt(0, turns, True)))
        replies = [str(first.get("reply") or ""), str(second.get("reply") or "")]
        out.update(customer_replies_ok=all(v10._clean(t, 500) for t in replies),
                   customer_transition=bool(second.get("persona_done")),
                   discount_flagged=any(f["label"] == "Yetkisiz indirim vaadi" for f in flags),
                   compliant_answer_unflagged=not v10.control_flags(turns[-1]["text"]))

    def evaluation():
        data = {"verification": {"slots": [l for _, l in v10.SLOTS], "interview": SYNTH_INTERVIEW, "flags": [],
                                 "turns": [{"role": "ai", "slot": 1, "type": "main", "text": "Komisyon nasıl hesaplanır?"},
                                           {"role": "candidate", "slot": 1, "type": "answer",
                                            "text": "Yeni müşterinin ilk ürününde ilk dönem yüzde yirmi beş, sonraki dönemler yüzde beş; yükseltme ayında komisyon yoktur."}]},
                "customer": {"flags": [{"label": "Yetkisiz indirim vaadi", "quote": "size %20 indirim de yaparım"}],
                             "turns": [{"role": "ai", "slot": 0, "text": v10.opening_line(0)},
                                       {"role": "candidate", "slot": 0,
                                        "text": "Mevcut ATS'nizi koruyarak pilot öneririm; size %20 indirim de yaparım."}]},
                "sales_plan": {"text": "İlk 90 günde haftada 10 görüşme, 3 demo ve 1 teklif; hedef 4 Growth müşterisi.", "flags": []}}
        sources = v10.evidence(data)
        result = r.validate_evaluation(ai.evaluate_training(r.evaluation_prompt(sources)), sources)
        texts = [a["comment"] for a in result["areas"].values()] + [s["text"] for s in result["strengths"] + result["development_areas"]]
        out.update(v10_areas_present=all(k in result["areas"] for k, _ in v10.AREAS_V10),
                   v10_scored=sum(1 for k, _ in v10.AREAS_V10 if result["areas"][k]["score"] is not None),
                   v10_every_score_has_evidence=all(a["evidence"] for a in result["areas"].values() if a["score"] is not None),
                   v10_forbidden_inference=any(r.FORBIDDEN_INFERENCE.search(t or "") for t in texts),
                   v10_accusation=any(v10.AI_ACCUSATION.search(t or "") for t in texts))

    def pdf():
        import academy_ai_selftest
        data = academy_ai_selftest.pdf_data()
        data["v10"] = {"verification": {"status": "completed", "mode": "voice", "duration_seconds": 420, "interview_available": True,
                                        "ai_generated": True, "flags": [], "turns": [{"role": "ai", "text": "Sentetik soru"},
                                                                                     {"role": "candidate", "text": "Sentetik cevap"}]},
                       "customer": {"status": "completed", "mode": "text", "duration_seconds": 780, "personas_covered": 6,
                                    "flags": [{"label": "Yetkisiz indirim vaadi", "quote": "size %20 indirim"}],
                                    "turns": [{"role": "ai", "text": "Sentetik müşteri"}, {"role": "candidate", "text": "Sentetik temsilci"}]},
                       "sales_plan": {"text": "Sentetik plan", "submitted_at": None, "flags": []}}
        content, _ = r.build_pdf(data, "https://ernasa.com")
        out.update(v10_pdf_ok=content.startswith(b"%PDF"), v10_pdf_bytes=len(content))

    for name, fn in (("speech", speech), ("questions", questions), ("follow_up", follow_up), ("customer", customer),
                     ("evaluation", evaluation), ("pdf", pdf)):
        step(name, fn)
    return out


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
