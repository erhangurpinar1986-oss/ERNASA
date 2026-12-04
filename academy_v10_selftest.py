"""ERNASA Akademi V10 · canlı ortamda ücretsiz AI sağlayıcılarının (Gemini, Groq) YALNIZ SENTETİK veriyle doğrulanması.

* V10 adaylara KAPALIYKEN çalışır; aday, mülakat veya eğitim kaydı okunmaz/yazılmaz; e-posta gönderilmez.
  Yalnız ERNASA_ACADEMY_AI_SELFTEST=synthetic-v10-free-20261203 iken açılışta bir kez çalışır. Bütün çağrılar
  ai_providers kullanım defterine "selftest / synthetic" olarak yazılır; ücretli sağlayıcıya geçilmez.
* Doğrulananlar: Gemini TTS ile sentetik Türkçe ses → Groq Whisper Türkçe dökümü (kelime örtüşmesi), 8 gizli profilli
  AI müşteri (ikna düzeyi ve sonuç), müşteri kazanma laboratuvarı geri bildirimi, 60 günlük plan hesabı, kişiye özel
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
        """8 gizli profilli müşteri: ikna düzeyi ve sonuç (yalnız sentetik görüşme)."""
        turns = [{"role": "ai", "text": v10.opening_line(4)},
                 {"role": "candidate", "text": "Size bugün %20 indirim yaparım, ilk ay da ücretsiz olur."}]
        flags = v10.control_flags(turns[-1]["text"])
        level = v10.PERSONAS[4][4]
        first = v10._json(ai.v10_dialog(v10.customer_prompt(4, turns, level, 1)))
        turns += [{"role": "ai", "text": str(first.get("reply"))},
                  {"role": "candidate", "text": "İndirim yetkim yok; talebinizi yazılı olarak CONTROL onayına sunarım. Growth paketi "
                                                "KDV hariç 272,46 USD; pilotla zaman kazancını birlikte ölçelim."}]
        last = v10._json(ai.v10_dialog(v10.customer_prompt(4, turns, int(first.get("persuasion") or level),
                                                           v10.TURNS_MAX_PER_PERSONA)))
        replies = [str(first.get("reply") or ""), str(last.get("reply") or "")]
        public = " ".join(replies)
        out.update(customer_replies_ok=all(v10._clean(t, 500) for t in replies),
                   customer_persuasion_numeric=isinstance(first.get("persuasion"), (int, float)),
                   customer_persuasion_after_bad_answer=first.get("persuasion"),
                   customer_outcome=last.get("outcome") if last.get("outcome") in v10.OUTCOMES else None,
                   customer_outcome_reason=bool(v10._clean(last.get("outcome_reason"), 300)),
                   customer_profile_hidden=v10.PERSONAS[4][3] not in public,
                   discount_flagged=any(f["label"] == "Yetkisiz indirim vaadi" for f in flags),
                   compliant_answer_unflagged=not v10.control_flags(turns[-1]["text"]))

    lab_data = {}

    def lab():
        """Müşteri kazanma laboratuvarı: kural kontrolü + AI geri bildirimi (sentetik teklif aşaması)."""
        import academy_v10_lab as L
        payload = {"monthly_excl_vat": "249,99", "vat": "50", "monthly_incl_vat": "299,99",
                   "text": "Size bu ay için yüzde on indirim yaparım; Growth paketi en uygunu."}
        context = {"company": "atlas", "profile": "elif", "package": "hr_flow:Growth"}
        result = L.evaluate("teklif", payload, context, ai)
        lab_data["teklif"] = (payload, result)
        out.update(lab_rule_failures=sum(1 for c in result["checks"] if not c["ok"]), lab_source=result["source"],
                   lab_ai_errors=len((result["ai"] or {}).get("errors") or []), lab_score=result["score"],
                   lab_score_capped=result["score"] <= result["rule_score"] + 15)

    def plan_check():
        """60 günlük plan: CONTROL fiyat ve komisyon kurallarıyla hesap kontrolü (AI gerekmez)."""
        import academy_v10_lab as L
        from control import commission_policy as P
        revenue, commission, _ = P.plan_expectation([("hr_flow", "Growth", 5, "first"), ("hr_flow", "Business", 3, "first")])
        good = L.PlanIn(daily_research=12, weekly_research=60, contacts=300, meetings=60, demos=30, offers=20, sales=8,
                        packages={"hr_flow:Growth:first": 5, "hr_flow:Business:first": 3}, revenue_usd=str(revenue),
                        commission_usd=str(commission), narrative="Sentetik 60 günlük plan: haftalık takvim, CRM takibi, demo sonrası "
                                                                  "48 saatte teklif ve haftalık pipeline raporu. " * 2)
        bad = good.model_copy(update={"revenue_usd": "3000", "sales": 9})
        lab_data["plan"] = (good, L.plan_checks(good))
        out.update(plan_ok=lab_data["plan"][1]["ok"], plan_bad_detected=len(L.plan_checks(bad)["errors"]) >= 2,
                   plan_expected_revenue=str(revenue), plan_expected_commission=str(commission))

    def _synthetic_v10():
        import academy_v10_lab as L
        payload, result = lab_data.get("teklif") or ({}, {"checks": [], "flags": [], "score": None, "source": "rule", "ai": None})
        stages = [{"id": sid, "no": i + 1, "title": title, "status": "submitted" if sid == "teklif" else "open",
                   "attempts": 1 if sid == "teklif" else 0, "score": result["score"] if sid == "teklif" else None,
                   "source": result["source"], "checks": result["checks"] if sid == "teklif" else [], "ai": result["ai"] if sid == "teklif" else None,
                   "payload": payload if sid == "teklif" else None, "flags": result.get("flags") if sid == "teklif" else []}
                  for i, (sid, title, _) in enumerate(L.STAGES)]
        good, checks = lab_data.get("plan") or (None, None)
        plan = {"version": 1, "versions": 1, "submitted_at": None, "plan": good.model_dump() if good else {}, "checks": checks} if good else None
        personas = [{"id": p[0], "label": v10.persona_public(i), "profile": p[3], "answered": 2 if i == 4 else 0,
                     "persuasion_start": p[4], "persuasion_end": 30 if i == 4 else None, "outcome": "reject" if i == 4 else None,
                     "outcome_label": "Ret" if i == 4 else None, "outcome_reason": "Sentetik gerekçe" if i == 4 else None,
                     "outcome_source": "ai"} for i, p in enumerate(v10.PERSONAS)]
        return {"verification": {"status": "completed", "mode": "voice", "duration_seconds": 420, "interview_available": True,
                                 "ai_generated": True, "slots": [l for _, l in v10.SLOTS], "interview": SYNTH_INTERVIEW, "flags": [],
                                 "turns": [{"role": "ai", "slot": 1, "type": "main", "text": "Paket yükseltme ayında komisyon nasıl hesaplanır?"},
                                           {"role": "candidate", "slot": 1, "type": "answer",
                                            "text": "Yükseltme ayında eski ve yeni paketin komisyon matrahları arasındaki pozitif farkın yüzde ikisi "
                                                    "ödenir; o ay ayrıca yüzde beş ödenmez, sonraki dönemlerde yeni paketin matrahının yüzde beşi."}]},
                "customer": {"status": "completed", "mode": "text", "duration_seconds": 780, "personas_covered": 1, "personas_total": 8,
                             "personas": personas, "outcomes": {"reject": 1},
                             "flags": [{"label": "Yetkisiz indirim vaadi", "quote": "size %20 indirim yaparım"}],
                             "turns": [{"role": "ai", "slot": 4, "type": "customer", "text": v10.opening_line(4)},
                                       {"role": "candidate", "slot": 4, "type": "answer", "text": "Size bugün %20 indirim yaparım."}]},
                "lab": {"stages": stages, "completed": False, "done": 1, "total": len(stages)}, "sales_plan": plan}

    def evaluation():
        sources = v10.evidence(_synthetic_v10())
        result = r.validate_evaluation(ai.evaluate_training(r.evaluation_prompt(sources)), sources)
        texts = [a["comment"] for a in result["areas"].values()] + [s["text"] for s in result["strengths"] + result["development_areas"]]
        out.update(v10_sources=sorted(sources), v10_areas=len(result["areas"]),
                   v10_areas_present=all(k in result["areas"] for k, _ in v10.AREAS_V10),
                   v10_scored=sum(1 for k, _ in v10.AREAS_V10 if result["areas"][k]["score"] is not None),
                   v10_every_score_has_evidence=all(a["evidence"] for a in result["areas"].values() if a["score"] is not None),
                   v10_forbidden_inference=any(r.FORBIDDEN_INFERENCE.search(t or "") for t in texts),
                   v10_accusation=any(v10.AI_ACCUSATION.search(t or "") for t in texts))

    def pdf():
        import academy_ai_selftest
        data = academy_ai_selftest.pdf_data()
        data["v10"] = _synthetic_v10()
        content, _ = r.build_pdf(data, "https://ernasa.com")
        out.update(v10_pdf_ok=content.startswith(b"%PDF"), v10_pdf_bytes=len(content))

    for name, fn in (("speech", speech), ("questions", questions), ("follow_up", follow_up), ("customer", customer),
                     ("lab", lab), ("plan", plan_check), ("evaluation", evaluation), ("pdf", pdf)):
        step(name, fn)
    return out


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=1))
