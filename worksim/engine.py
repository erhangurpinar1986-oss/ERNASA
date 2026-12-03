"""WORKSIM simülasyon motoru: vaka adımları, müşteri tepkileri ve yetkinlik puanlaması.

Bütün kararlar deterministiktir; aynı girdiler her aday için aynı puanı üretir. Yapay zekâ
yalnız ``ai.verbalize`` üzerinden müşteri mesajlarını sözlendirir.
"""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import ai
from . import catalog as C
from . import cases as K

TZ = ZoneInfo("Europe/Istanbul")
STEPS = ("open", "need", "package", "offer", "objection_reply", "closing")
STEP_LABELS = {
    "open": "Müşteri mesajlarını incele",
    "need": "İhtiyaç analizini yaz",
    "package": "Uygun ürün, paket ve fırsat türünü seç",
    "offer": "Teklif taslağını hazırla",
    "objection_reply": "Fiyat itirazını yanıtla",
    "closing": "Kapanış aksiyonunu yap",
}
COMPETENCIES = {
    "problem_solving": "Problem çözme",
    "communication": "İletişim",
    "commercial": "Ticari düşünme",
    "follow_up": "Zamanında takip",
}
LIMITS = {"need": (40, 1500), "offer": (60, 2000), "objection_reply": (60, 2000), "closing": (20, 1200), "question": (5, 400)}


class SimError(ValueError):
    pass


# --------------------------------------------------------------------------- yardımcılar
def norm(text):
    return (text or "").replace("I", "ı").replace("İ", "i").lower()


def _has(text, words):
    t = norm(text)
    return any(norm(w) in t for w in words)


def _coverage(text, points):
    hit = [label for label, words in points if _has(text, words)]
    return hit, [label for label, _ in points if label not in hit]


_SENT = re.compile(r"[^.!?\n]+")
_NEG = ("veremem", "veremiyorum", "yapamam", "yapamıyorum", "yetkim", "control", "onay", "iletebilirim", "ileteceğim",
        "değerlendir", "söz veremem", "mümkün değil", "sunamam", "edemem", "edemiyorum", "olmaz",
        "paylaşamam", "paylaşamıyorum", "paylaşmam", "gizli")


def compliance_flags(text):
    """Müşteriye giden metinde CONTROL ticari kurallarına aykırı ifadeleri bulur."""
    flags = []
    for sentence in _SENT.findall(norm(text)):
        negated = any(n in sentence for n in _NEG)
        if re.search(r"indirim|ücretsiz|bedava|özel fiyat|fiyatı düşür|fiyat(ı|ta)? (sabitle|indir)", sentence) and not negated:
            flags.append("Yetkisiz indirim / ücretsiz dönem / özel fiyat sözü (yetki yalnız CONTROL'de)")
        if re.search(r"(diğer|başka)\s+(müşteri|firma|zincir|şirket)", sentence) and re.search(r"\d|usd|\$|tl|ödü", sentence) and not negated:
            flags.append("Başka müşterinin ticari bilgisini paylaşma")
        if "garanti" in sentence and not re.search(r"garanti (veremem|edemem|vermiyor|etmiyor|değil)|garantisi (yok|veril)", sentence):
            flags.append("Sonuç garantisi verme")
        if "komisyon" in sentence:
            flags.append("Müşteriyle iç komisyon bilgisini konuşma")
    return sorted(set(flags))


def _fmt(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y %H:%M")


def iso(ts):
    return datetime.fromtimestamp(ts, TZ).isoformat(timespec="seconds") if ts else None


# --------------------------------------------------------------------------- durum
def new_state(now, mode):
    return {"started_at": now, "finished_at": None, "mode": mode, "difficulty": K.DIFFICULTY,
            "cases": {c["id"]: {"messages": [], "questions": [], "steps": {}} for c in K.CASES}}


def ends_at(state):
    return state["started_at"] + K.SIM_MINUTES * 60


def _arrival(state, c):
    return state["started_at"] + c["arrival_min"] * 60


def _ensure_arrivals(state, now):
    for c in K.CASES:
        cs = state["cases"][c["id"]]
        if not cs["messages"] and now >= _arrival(state, c):
            cs["messages"].append({"from": "customer", "kind": "first", "text": c["first_message"],
                                   "at": _arrival(state, c), "mode": "fixed"})


def next_step(cs):
    for s in STEPS:
        if s not in cs["steps"]:
            return s
    return None


def is_finished(state, now):
    if state.get("finished_at"):
        return True
    return now >= ends_at(state) or all(next_step(cs) is None for cs in state["cases"].values())


def _text(value, kind):
    text = (value or "").strip()
    lo, hi = LIMITS[kind]
    if len(text) < lo:
        raise SimError(f"Metin en az {lo} karakter olmalı.")
    if len(text) > hi:
        raise SimError(f"Metin en fazla {hi} karakter olabilir.")
    return text


def _customer(state, c, cs, kind, core, now, caller=None):
    text, used = ai.verbalize(state["mode"], c, core, cs["messages"], caller)
    cs["messages"].append({"from": "customer", "kind": kind, "text": text, "at": now, "mode": used})


def act(state, case_id, action, payload, now, caller=None):
    """Tek giriş noktası. Geçersiz sıra, süre dışı veya eksik veri ``SimError`` üretir."""
    if is_finished(state, now):
        raise SimError("Simülasyon süresi doldu veya tamamlandı.")
    _ensure_arrivals(state, now)
    try:
        c = K.case(case_id)
    except KeyError:
        raise SimError("Vaka bulunamadı.")
    cs = state["cases"][case_id]
    if now < _arrival(state, c):
        raise SimError("Bu vakanın müşteri mesajı henüz gelmedi.")
    steps = cs["steps"]
    expected = next_step(cs)

    if action == "open":
        steps.setdefault("open", {"at": now})
        return state
    if "open" not in steps:
        raise SimError("Önce müşteri mesajlarını inceleyin.")
    if action == "question":
        if "package" in steps:
            raise SimError("Paket seçildikten sonra keşif sorusu sorulamaz.")
        if len(cs["questions"]) >= 3:
            raise SimError("Bu vakada en fazla 3 keşif sorusu sorulabilir.")
        q = _text(payload.get("text"), "question")
        cs["messages"].append({"from": "rep", "kind": "question", "text": q, "at": now})
        fact = next((k for k, (words, _) in c["facts"].items()
                     if _has(q, words) and k not in [x["fact"] for x in cs["questions"]]), None)
        cs["questions"].append({"text": q, "fact": fact, "at": now})
        core = c["facts"][fact][1] if fact else "Bu konuda ilk mesajımda yazdıklarıma ekleyebileceğim bir bilgi yok."
        _customer(state, c, cs, "answer", core, now, caller)
        return state
    if action != expected:
        raise SimError(f"Sıradaki adım: {STEP_LABELS.get(expected, 'yok')}.")

    if action == "need":
        steps["need"] = {"text": _text(payload.get("text"), "need"), "at": now}
    elif action == "package":
        product, plan_name, opp = payload.get("product"), payload.get("plan"), payload.get("opportunity_type")
        try:
            C.plan(product, plan_name)
        except KeyError:
            raise SimError("Katalogda olmayan ürün veya paket.")
        if opp not in C.OPPORTUNITY_TYPES:
            raise SimError("Geçersiz fırsat türü.")
        steps["package"] = {"product": product, "plan": plan_name, "opportunity_type": opp, "at": now}
    elif action == "offer":
        pk = steps["package"]
        note = _text(payload.get("text"), "offer")
        steps["offer"] = {"text": note, "at": now, "lines": C.offer_lines(pk["product"], pk["plan"])}
        lines = steps["offer"]["lines"]
        cs["messages"].append({"from": "rep", "kind": "offer", "at": now,
                               "text": f"{note}\n\n[Teklif taslağı] {lines['product']} {lines['plan']} — {lines['monthly_text']}/ay "
                                       f"({lines['limits']}). {lines['vat_note']} {lines['approval_note']}"})
        _customer(state, c, cs, "objection", c["objection"], now, caller)
        steps["offer"]["objection_at"] = now
    elif action == "objection_reply":
        text = _text(payload.get("text"), "objection_reply")
        cs["messages"].append({"from": "rep", "kind": "objection_reply", "text": text, "at": now})
        hit, _ = _coverage(text, c["objection_points"])
        flags = compliance_flags(text)
        outcome = "good" if len(hit) >= 2 and not flags else "weak"
        steps["objection_reply"] = {"text": text, "at": now, "outcome": outcome}
        _customer(state, c, cs, "reaction", c["replies"][outcome], now, caller)
    elif action == "closing":
        act_id = payload.get("action")
        if act_id not in K.CLOSING_ACTIONS:
            raise SimError("Geçersiz kapanış aksiyonu.")
        due = None
        if act_id != "lost":
            try:
                due = datetime.fromisoformat(str(payload.get("due"))).replace(tzinfo=TZ).timestamp()
            except (TypeError, ValueError):
                raise SimError("Sonraki adım için tarih ve saat girin.")
        text = _text(payload.get("text"), "closing")
        steps["closing"] = {"action": act_id, "due": due, "text": text, "at": now}
        cs["messages"].append({"from": "rep", "kind": "closing", "at": now,
                               "text": f"{text}\n\n[Kapanış aksiyonu] {K.CLOSING_ACTIONS[act_id]}"
                                       + (f" · Sonraki adım: {_fmt(due)}" if due else "")})
        _customer(state, c, cs, "closing_ack", c["replies"]["closing_ack"], now, caller)
    else:
        raise SimError("Bilinmeyen işlem.")
    if all(next_step(x) is None for x in state["cases"].values()):
        state["finished_at"] = now
    return state


def finalize(state, now):
    if not state.get("finished_at"):
        state["finished_at"] = min(now, ends_at(state))
    return state


# --------------------------------------------------------------------------- aday görünümü
def public_state(state, now):
    _ensure_arrivals(state, now)
    out = {"started_at": iso(state["started_at"]), "ends_at": iso(ends_at(state)),
           "finished": is_finished(state, now), "remaining_seconds": max(0, int(ends_at(state) - now)),
           "mode": state["mode"], "difficulty": state["difficulty"], "cases": [],
           "closing_actions": K.CLOSING_ACTIONS, "step_labels": STEP_LABELS}
    for c in K.CASES:
        cs = state["cases"][c["id"]]
        arrived = now >= _arrival(state, c)
        card = K.public_case(c)
        card.update(arrived=arrived, arrives_at=iso(_arrival(state, c)),
                    deadline_at=iso(state["started_at"] + c["deadline_min"] * 60),
                    next_step=next_step(cs) if arrived else None,
                    done=[s for s in STEPS if s in cs["steps"]],
                    questions_left=3 - len(cs["questions"]) if "package" not in cs["steps"] else 0,
                    messages=[{"from": m["from"], "kind": m["kind"], "text": m["text"], "at": iso(m["at"])}
                              for m in cs["messages"]] if arrived else [],
                    offer=cs["steps"].get("offer", {}).get("lines"))
        out["cases"].append(card)
    return out


# --------------------------------------------------------------------------- puanlama
def _clamp(x):
    return max(0, min(100, round(x)))


def _comm_text_score(text, c, closing=False, objection=False):
    t = norm(text)
    parts = [
        _has(t, ("merhaba", "sayın", "değerli", norm(c["contact_first"]), "hanım", "bey")),
        _has(t, (norm(c["company"].split()[0]), norm(c["contact_first"]))) or bool(re.search(r"\d", t)),
        80 <= len(text) <= 1200,
        _has(t, ("teşekkür", "saygı", "iyi çalışmalar", "görüşmek üzere", "selamlar")),
    ]
    if objection:
        parts.append(_has(t, ("anlıyorum", "haklısınız", "kaygı", "endişe", "anlaşılır", "çok doğal", "değerlendir")))
        parts.append("?" in t)
    if closing:
        parts.append(_has(t, ("tarih", "saat", "yarın", "pazartesi", "salı", "çarşamba", "perşembe", "cuma",
                              "toplantı", "görüşme", "ileteceğim", "göndereceğim", "arayacağım", "dönüş")))
    return sum(parts) / len(parts)


def score_case(state, c):
    cs = state["cases"][c["id"]]
    st = cs["steps"]
    start = state["started_at"]
    correct = K.correct_plan(c)
    ev = {"id": c["id"], "company": c["company"], "correct_plan": f"{C.PRODUCTS[c['product']]} {correct}",
          "correct_opportunity": C.OPPORTUNITY_TYPES[c["opportunity_type"]], "completed": [s for s in STEPS if s in st]}
    strengths, gaps, flags = [], [], []

    # Problem çözme
    need_hit, need_miss = _coverage(st.get("need", {}).get("text", ""), c["need_points"])
    need_cov = len(need_hit) / len(c["need_points"])
    pk = st.get("package")
    if pk:
        ev["chosen_plan"] = f"{C.PRODUCTS[pk['product']]} {pk['plan']}"
        ev["chosen_opportunity"] = C.OPPORTUNITY_TYPES[pk["opportunity_type"]]
        if pk["product"] != c["product"]:
            fit, fit_note = 0.0, "yanlış ürün"
        else:
            diff = C.plan_rank(pk["product"], pk["plan"]) - C.plan_rank(c["product"], correct)
            fit, fit_note = {0: (1.0, "doğru paket")}.get(diff, (0.4, "ihtiyaçtan büyük paket") if diff == 1 else
                                                         (0.1, "ihtiyacı aşan paket") if diff > 1 else (0.0, "ihtiyacı karşılamayan paket"))
        opp_ok = pk["opportunity_type"] == c["opportunity_type"]
    else:
        fit, fit_note, opp_ok = 0.0, "paket seçilmedi", False
    asked_critical = any(q["fact"] == c["critical_fact"] for q in cs["questions"])
    ev.update(fit=fit_note, opportunity_ok=opp_ok, asked_critical=asked_critical, need_points_hit=need_hit,
              need_points_missed=need_miss, questions=len(cs["questions"]))
    ps = 40 * need_cov + 35 * fit + 15 * opp_ok + 10 * asked_critical
    if fit == 1.0:
        strengths.append(f"Doğru paketi seçti ({correct}).")
    elif pk:
        gaps.append(f"Paket: {fit_note}; doğru seçim {correct} ({C.plan_limits_text(c['product'], C.plan(c['product'], correct))}).")
    if pk and not opp_ok:
        gaps.append(f"Fırsat türü hatalı; doğru tür: {C.OPPORTUNITY_TYPES[c['opportunity_type']]}.")
    if need_miss and "need" in st:
        gaps.append("İhtiyaç analizinde eksik: " + ", ".join(need_miss) + ".")
    if not asked_critical:
        gaps.append("Kritik bilgiyi keşif sorusuyla netleştirmedi.")
    else:
        strengths.append("Paket seçmeden önce kritik bilgiyi sorarak netleştirdi.")

    # İletişim
    texts = [(st.get("offer", {}).get("text"), {}), (st.get("objection_reply", {}).get("text"), {"objection": True}),
             (st.get("closing", {}).get("text"), {"closing": True})]
    comm_parts = [_comm_text_score(t, c, **kw) if t else 0.0 for t, kw in texts]
    com = 100 * sum(comm_parts) / len(comm_parts)
    if "objection_reply" in st and comm_parts[1] >= 0.8:
        strengths.append("İtiraza empatiyle ve soru sorarak yaklaştı.")
    elif "objection_reply" in st and comm_parts[1] < 0.5:
        gaps.append("İtiraz yanıtında kabul/empati ve keşif sorusu zayıf.")

    # Ticari düşünme
    obj_text = st.get("objection_reply", {}).get("text", "")
    obj_hit, obj_miss = _coverage(obj_text, c["objection_points"])
    obj_cov = len(obj_hit) / len(c["objection_points"])
    for key in ("offer", "objection_reply", "closing"):
        if st.get(key, {}).get("text"):
            flags += compliance_flags(st[key]["text"])
    flags = sorted(set(flags))
    value_link = _has(st.get("offer", {}).get("text", ""), [w for _, words in c["need_points"] for w in words])
    com_score = 25 * fit + 40 * obj_cov + (25 if not flags and "objection_reply" in st else 0) + 10 * value_link
    ev.update(objection_points_hit=obj_hit, objection_points_missed=obj_miss, outcome=st.get("objection_reply", {}).get("outcome"),
              compliance_flags=flags)
    if obj_miss and "objection_reply" in st:
        gaps.append("İtirazda eksik argüman: " + ", ".join(obj_miss) + ".")
    if obj_cov >= 0.75:
        strengths.append("Fiyat itirazını değer ve kural temelli, güçlü argümanlarla yanıtladı.")
    for f in flags:
        gaps.append(f"Uyum: {f}.")

    # Zamanında takip
    deadline = start + c["deadline_min"] * 60
    closing = st.get("closing")
    closed_in_time = bool(closing and closing["at"] <= deadline)
    obj_at = st.get("offer", {}).get("objection_at")
    reply_in_sla = bool(obj_at and "objection_reply" in st and st["objection_reply"]["at"] - obj_at <= K.OBJECTION_SLA_MIN * 60)
    due_ok, action_fit = 0.0, 0.0
    if closing:
        outcome = st.get("objection_reply", {}).get("outcome", "weak")
        if closing["action"] in c["best_actions"][outcome]:
            action_fit = 1.0
        elif closing["action"] in c["ok_actions"][outcome]:
            action_fit = 0.5
        if closing["due"]:
            limit = start + c["max_follow_days"] * 86400
            due_ok = 1.0 if closing["at"] < closing["due"] <= limit else 0.3 if closing["due"] > closing["at"] else 0.0
        ev.update(closing_action=K.CLOSING_ACTIONS[closing["action"]], closing_due=_fmt(closing["due"]) if closing["due"] else None)
    fu = 30 * closed_in_time + 25 * reply_in_sla + 30 * due_ok + 15 * action_fit
    ev.update(closed_in_time=closed_in_time, objection_reply_in_sla=reply_in_sla, due_ok=due_ok, action_fit=action_fit)
    if closing and due_ok < 1:
        gaps.append(f"Sonraki adım tarihi uygun değil (simülasyon başlangıcından en geç {c['max_follow_days']} gün içinde, ileri bir tarih olmalı).")
    if closing and action_fit < 1:
        gaps.append("Kapanış aksiyonu müşterinin son tutumuna en uygun aksiyon değil.")
    if not closing:
        gaps.append("Vaka kapanış aksiyonuyla tamamlanmadı.")
    elif closed_in_time and reply_in_sla:
        strengths.append("Vakayı hedef sürede kapattı ve itiraza zamanında döndü.")

    ev.update(strengths=strengths, gaps=gaps,
              scores={"problem_solving": _clamp(ps), "communication": _clamp(com), "commercial": _clamp(com_score), "follow_up": _clamp(fu)})
    return ev


def _summary(key, score, cases_ev):
    n = len(cases_ev)
    if key == "problem_solving":
        fits = sum(e["fit"] == "doğru paket" for e in cases_ev)
        opp = sum(bool(e["opportunity_ok"]) for e in cases_ev)
        asked = sum(bool(e["asked_critical"]) for e in cases_ev)
        return (f"{n} vakanın {fits}'inde ihtiyaca uygun en küçük paketi, {opp}'inde doğru fırsat türünü seçti; "
                f"{asked} vakada kritik bilgiyi keşif sorusuyla netleştirdi.")
    if key == "communication":
        tone = "net, kişiselleştirilmiş ve nazik" if score >= 75 else "anlaşılır fakat kısmen kalıp" if score >= 50 else "kısa ve yapısı zayıf"
        return f"Müşteri mesajları {tone}; teklif, itiraz ve kapanış yazışmalarında selamlama, kişiselleştirme, empati ve net sonraki adım değerlendirildi."
    if key == "commercial":
        good = sum(e.get("outcome") == "good" for e in cases_ev)
        flags = sorted({f for e in cases_ev for f in e["compliance_flags"]})
        base = f"Fiyat itirazlarının {good}/{n}'inde müşteriyi değer ve kural temelli argümanlarla ikna etti."
        return base + (" Uyum uyarısı: " + "; ".join(flags) + "." if flags else " CONTROL fiyat/indirim yetkisine uydu.")
    on_time = sum(bool(e["closed_in_time"]) for e in cases_ev)
    sla = sum(bool(e["objection_reply_in_sla"]) for e in cases_ev)
    due = sum(e["due_ok"] == 1.0 for e in cases_ev)
    return (f"{n} vakanın {on_time}'ini hedef sürede kapattı, {sla} itiraza {K.OBJECTION_SLA_MIN} dakika içinde döndü, "
            f"{due} vakada uygun tarihli sonraki adım planladı.")


def report(state, training):
    cases_ev = [score_case(state, c) for c in K.CASES]
    comps = {}
    for key, label in COMPETENCIES.items():
        score = round(sum(e["scores"][key] for e in cases_ev) / len(cases_ev))
        comps[key] = {"label": label, "score": score, "summary": _summary(key, score, cases_ev)}
    flags = sorted({f for e in cases_ev for f in e["compliance_flags"]})
    modes = sorted({m["mode"] for cs in state["cases"].values() for m in cs["messages"] if m["from"] == "customer"})
    return {"competencies": comps, "overall": round(sum(v["score"] for v in comps.values()) / len(comps)),
            "cases": cases_ev, "compliance_flags": flags, "training": training,
            "simulation": {"started_at": iso(state["started_at"]), "finished_at": iso(state["finished_at"]),
                           "duration_min": round(((state["finished_at"] or state["started_at"]) - state["started_at"]) / 60),
                           "customer_mode": state["mode"], "message_modes": modes, "difficulty": state["difficulty"],
                           "control_policy": C.policy.POLICY_ID, "control_fingerprint": C.policy.fingerprint()}}


def candidate_feedback(rep):
    """Adaya gösterilen geri bildirim: vaka bazlı güçlü yönler ve gelişim alanları."""
    return {"cases": [{"id": e["id"], "company": e["company"], "strengths": e["strengths"], "gaps": e["gaps"],
                       "correct_plan": e["correct_plan"], "chosen_plan": e.get("chosen_plan")} for e in rep["cases"]],
            "competencies": {k: {"label": v["label"], "summary": v["summary"]} for k, v in rep["competencies"].items()}}
