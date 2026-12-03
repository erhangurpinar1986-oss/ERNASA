"""ERNASA Akademi V9 · son kalite kontrolü (02.12.2026) kabul testleri — sentetik veri, SQLite + PostgreSQL.

Ticari kurallar, sunucu doğrulamalı karışık seçenekler, özgün vaka soruları, genel yeterlilik sınavı,
yetkinlik alanları, güvenli ilerleme birleştirme ve sonuçlandırma kilidi."""
import collections
import json
import re
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4

import pymupdf

import academy_content_v9 as content
import academy_results
import database
from control.billing_catalog import EDUCATION, HR_FLOW
from tests.test_academy_results import ORIGIN, academy, assign, attempt, complete_lesson, event, report  # noqa: F401


def lessons_in(html):
    return content.read_lessons(html)


def usd(value):
    return f"{Decimal(value).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------- 1) ticari kurallar
def test_commission_content_follows_founder_rules_and_central_catalog():
    lessons = {l["id"]: l for l in academy_results.curriculum()["lessons"].values()}
    text = json.dumps([lessons[i] for i in ("komisyon-ilk", "komisyon-devam", "komisyon-sifir")], ensure_ascii=False)
    assert "%2" not in re.sub(r"%25", "", text)  # yükseltmede %2 kuralı kaldırıldı
    assert "Paket yükseltme ayında komisyon %0" in text
    assert "ikinci ürünün ilk abonelik döneminde komisyon %0" in text.lower()
    assert "WhatsApp API modülleri komisyon dışıdır" in text
    assert "PRO" not in text and "Enterprise" in text
    growth = next(p for p in HR_FLOW if p.name == "Growth").commission_usd
    enterprise = next(p for p in HR_FLOW if p.name == "PRO").commission_usd
    edu = next(p for p in EDUCATION if p.name == "Starter").monthly_usd
    q = {qq["prompt"]: qq for l in lessons.values() for qq in l["questions"]}
    first = q["Growth paketiyle başlayan yeni müşterinin ilk uygun dönem komisyonu nedir?"]
    assert first["answers"][first["right"]] == f"{usd(growth * Decimal('0.25'))} USD"
    upgrade = q["Starter’dan Enterprise’a yükseltme ayı komisyonu nedir?"] if "Starter’dan Enterprise’a yükseltme ayı komisyonu nedir?" in q else \
        q["Starter’dan Enterprise’a yükselten müşterinin yükseltme ayı komisyonu nedir?"]
    assert upgrade["answers"][upgrade["right"]].startswith("0,00 USD")
    after = q["Aynı müşterinin yükseltmeden sonraki ilk uygun dönemi tahsil edildi. Komisyon nedir?"]
    assert after["answers"][after["right"]] == f"{usd(enterprise * Decimal('0.05'))} USD"
    second = q["HR FLOW müşterisine ikinci ürün olarak Eğitim Platformu Starter satıldı. İlk abonelik döneminin komisyonu nedir?"]
    assert second["answers"][second["right"]] == "0,00 USD (%0)"
    later = q["Aynı ikinci ürünün üçüncü uygun dönemi tahsil edildi. Komisyon nedir?"]
    assert later["answers"][later["right"]] == f"{usd(edu * Decimal('0.05'))} USD"
    catalog = content.catalog()
    assert [p["name"] for p in catalog["hr_flow"]] == ["Starter", "Growth", "Business", "Enterprise"]
    rates = {r["id"]: r["rate"] for r in catalog["rules"]}
    assert rates == {"new_first": 25, "new_next": 5, "upgrade_month": 0, "upgrade_next": 5, "second_first": 0,
                     "second_next": 5, "resubscribe_rewon": 25, "resubscribe_same_month": 5, "whatsapp": None, "project": None}
    faq = " ".join(a for _, a in catalog["faq"])
    assert "%0" in faq and "WhatsApp API modülleri hiçbir dönemde" in faq and "%2" not in faq.replace("%25", "")
    for q in content.exam_questions():
        if q["area"] == "ticari":
            assert "%2 " not in q["answers"][q["right"]]
    # Çelişkiler raporlanır; ödeme motoru bu sürümde değiştirilmez
    assert len(content.CATALOG_CONFLICTS) >= 3


def test_page_on_disk_has_no_stale_commission_text():
    html = open(academy_results.academy_audio.ACADEMY_V9_HTML, encoding="utf-8").read()
    for stale in ("matrah farkı × %2", "matrah farkının %2", "ilk aydan itibaren %5", "PRO 999,99", "Starter → PRO"):
        assert stale not in html, stale
    assert content.render_page(html) == html  # dosya merkezi içerikle güncel (idempotent)


# ---------------------------------------------------------------- 2) soru bankası ve ölçme
def test_question_bank_has_no_repeated_templates_and_every_position_can_be_correct():
    lessons = list(academy_results.curriculum()["lessons"].values())
    assert len(lessons) == 53
    prompts = collections.Counter(q["prompt"] for l in lessons for q in l["questions"])
    assert prompts["Bu konuyu müşteriye anlatırken en doğru yaklaşım hangisi?"] == 0
    assert prompts["Uygulamada hangi davranış beklenir?"] == 0
    assert max(prompts.values()) == 1
    assert sum(prompts.values()) == 113
    # Adaya gösterilen konum: belirteçler arasında A, B ve C'nin hepsi doğru seçenek olabilir.
    positions = collections.Counter()
    for n in range(12):
        for lesson in content.candidate_lessons(lessons, f"token-{n}"):
            original = academy_results.curriculum()["lessons"][lesson["id"]]["questions"]
            for q, source in zip(lesson["questions"], original):
                assert sorted(q["order"]) == list(range(len(q["answers"])))
                positions[q["order"].index(source["right"])] += 1
    assert set(positions) == {0, 1, 2} and min(positions.values()) > 0.2 * sum(positions.values())


def test_served_page_hides_answers_shuffles_per_candidate_and_uses_live_wording(academy):
    client = academy
    first, _ = assign(client)
    second, _ = assign(client, name="İkinci Aday")
    a = client.get("/egitim/" + first).text
    b = client.get("/egitim/" + second).text
    assert '"right"' not in a and '"why"' not in a and '"right"' not in b
    la, lb = lessons_in(a), lessons_in(b)
    assert len(la) == 53 and all("order" in q for l in la for q in l["questions"])
    assert [q["order"] for l in la for q in l["questions"]] != [q["order"] for l in lb for q in l["questions"]]
    assert lessons_in(client.get("/egitim/" + first).text) == la  # aynı aday için kararlı
    assert first not in a.split("window.ERNASA_V9_CONTEXT=")[1].split("storage_id")[1][:80]
    context = json.loads(a.split("window.ERNASA_V9_CONTEXT=")[1].split(";</script>")[0])
    assert context["storage_id"] == content.storage_id(first) and first not in context["storage_id"]
    assert "ERNASA_ADAY_AKADEMI_V9_'+(window.ERNASA_V9_CONTEXT?.storage_id" in a
    for demo, live in content.LIVE_TEXT:
        assert demo not in a and live in a
    assert "Enterprise" in a and "const CATALOG={" in a and '"exam"' not in a
    exam = json.loads(a.split("const EXAM=")[1].split(";\n")[0])
    assert len(exam["questions"]) == 20 and all("right" not in q for q in exam["questions"])


def test_server_grades_and_keeps_first_and_final_results_separately(academy):
    client = academy
    token, ref = assign(client)
    q = academy_results.lesson_questions("kurulus")[1]
    wrong = (q["right"] + 1) % 3
    graded = attempt(client, token, "kurulus", 1, wrong).json()
    assert graded["results"][0]["is_correct"] is False and graded["results"][0]["why"]
    graded = attempt(client, token, "kurulus", 1, q["right"]).json()
    assert graded["results"][0]["is_correct"] is True
    assert attempt(client, token, "kurulus", 0, academy_results.lesson_questions("kurulus")[0]["right"]).json()["results"][0]["is_correct"]
    general = report(client, ref).json()["general"]
    assert general["first_attempt_rate"] == 50.0 and general["final_rate"] == 100.0 and general["attempts_total"] == 3


def test_attempts_on_replaced_questions_are_not_counted_as_current(academy):
    client = academy
    token, ref = assign(client)
    with closing(database.get_connection()) as db:
        db.cursor().execute("""INSERT INTO ernasa_training_answer_attempts
            (id,token_hash,client_event_id,module_id,question_index,question_id,question_text,options_json,selected_index,
             selected_text,correct_index,correct_text,is_correct,response_ms,client_answered_at,answered_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (uuid4().hex, ref, uuid4().hex, "kurulus", 1, "kurulus:1",
             "Bu konuyu müşteriye anlatırken en doğru yaklaşım hangisi?", "[]", 1, "eski", 1, "eski", 1, None, None,
             "2026-12-01T10:00:00+00:00"))
        db.commit()
    data = report(client, ref).json()
    assert data["general"]["previous_content_attempts"] == 1
    row = next(q for q in data["questions"] if q["module_id"] == "kurulus" and q["question_index"] == 1)
    assert row["attempt_count"] == 0


# ---------------------------------------------------------------- genel yeterlilik sınavı ve yetkinlik alanları
def test_general_exam_single_attempt_competencies_and_pdf(academy):
    client = academy
    token, ref = assign(client)
    complete_lesson(client, token, "ernasa")
    status = client.get(f"/api/egitim/{token}/v9/sinav").json()
    assert status == {"result": None, "finalized": False, "question_count": 20}
    bank = content.exam_questions()
    answers = {q["id"]: q["right"] for q in bank}
    for q in bank:
        if q["area"] == "ticari":
            answers[q["id"]] = (q["right"] + 1) % len(q["answers"])  # ticari alanda hepsi yanlış
    assert client.post(f"/api/egitim/{token}/v9/sinav", headers=ORIGIN, json={"answers": {"yok": 0}}).status_code == 422
    assert client.post(f"/api/egitim/{token}/v9/sinav", headers=ORIGIN,
                       json={"answers": {bank[0]["id"]: 7}}).status_code == 422
    assert client.post(f"/api/egitim/{token}/v9/sinav", json={"answers": answers}).status_code == 403  # kaynak kontrolü
    result = client.post(f"/api/egitim/{token}/v9/sinav", headers=ORIGIN, json={"answers": answers, "duration_seconds": 640})
    assert result.status_code == 200, result.text
    summary = result.json()
    assert summary["overall_percent"] == 80 and summary["correct"] == 16 and summary["criteria_met"] is False
    assert {a["area"]: a["percent"] for a in summary["areas"]} == {"urun": 100, "uygulama": 100, "ticari": 0,
                                                                     "iletisim": 100, "sunum": 100}
    assert "questions" not in summary  # adaya doğru cevaplar gönderilmez
    again = client.post(f"/api/egitim/{token}/v9/sinav", headers=ORIGIN, json={"answers": answers})
    assert again.status_code == 409
    durum = client.get(f"/api/egitim/{token}/v9/durum").json()
    assert durum["exam"]["overall_percent"] == 80 and "Genel yeterlilik sınavı" not in durum["missing"]
    data = report(client, ref).json()
    assert [c["area"] for c in data["competencies"]] == ["urun", "uygulama", "ticari", "iletisim", "sunum"]
    comp = {c["area"]: c for c in data["competencies"]}
    assert comp["ticari"]["exam_percent"] == 0 and comp["urun"]["first_rate"] == 100.0
    assert data["exam"]["questions"][0]["correct_text"]
    finalized = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={}).json()
    assert finalized["summary"]["exam"]["overall_percent"] == 80
    pdf = client.get(f"/api/egitim/ik/sonuc/{ref}/pdf", headers={"X-Company": "1001"})
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        text = " ".join(page.get_text() for page in doc).replace("\n", " ")
    for expected in ("Yetkinlik alanları", "Ticari kurallar", "Müşteri iletişimi", "Satış sunumu",
                     "Genel yeterlilik sınavı", "yeterlilik ölçütü karşılanmadı"):
        assert expected in text, expected
    # Sonuçlandırmadan sonra yeni cevap, faaliyet veya sınav kabul edilmez (mükerrer/sonradan değişen rapor yok)
    assert attempt(client, token, "kurulus", 0, 0).status_code == 409
    assert event(client, token, "practice:kurulus", "saved", "sonradan eklenen yanıt metni").status_code == 409
    other, _ = assign(client, name="Sınavsız Aday")
    client.post(f"/api/egitim/{other}/v9/sonuclandir", headers=ORIGIN, json={})
    assert client.post(f"/api/egitim/{other}/v9/sinav", headers=ORIGIN, json={"answers": answers}).status_code == 409
    erased = client.post(f"/api/egitim/ik/sonuc/{ref}/verileri-sil", headers=ORIGIN, json={"confirm": "SİL"})
    assert erased.json()["rows"]["ernasa_training_exam_results"] == 1


def test_written_presentation_is_an_equivalent_alternative(academy):
    client = academy
    token, ref = assign(client, video=True)
    text = "ERNASA İK, İK müdürünün aday takibini düzenler; yapay zekâ karar desteği verir, kararı insan verir. " * 2
    assert event(client, token, "written_presentation", "submitted", text).status_code == 200
    durum = client.get(f"/api/egitim/{token}/v9/durum").json()
    assert durum["presentation_requirement_met"] is True
    assert not any(m.startswith("Final sunumu") or m in ("Sesli sunum", "Görüntülü sunum") for m in durum["missing"])


# ---------------------------------------------------------------- 3) güvenilir ilerleme
def test_progress_merge_never_lets_stale_state_overwrite_newer(academy):
    client = academy
    token, _ = assign(client)
    url = f"/api/egitim/{token}/v9/ilerleme"
    new = client.post(url, json={"done": {"ernasa": True}, "answers": {"ernasa": {"0": 1, "1": 0}},
                                 "notes": {"ernasa": "Yeni ve uzun uygulama yanıtı"}, "notes_at": {"ernasa": 2000},
                                 "wrong": {"ernasa": 3}, "labs": {"ik": 5, "customer": True, "approval": "approved"},
                                 "role_replies": 4})
    assert new.status_code == 200 and new.json()["state"]["done"] == {"ernasa": True}
    stale = client.post(url, json={"done": {}, "answers": {}, "notes": {"ernasa": "Eski not"}, "notes_at": {"ernasa": 1000},
                                   "wrong": {"ernasa": 1}, "labs": {"ik": 2, "customer": False, "approval": "none"},
                                   "role_replies": 1})
    state = stale.json()["state"]
    assert state["done"] == {"ernasa": True} and state["answers"] == {"ernasa": {"0": 1, "1": 0}}
    assert state["notes"]["ernasa"] == "Yeni ve uzun uygulama yanıtı" and state["wrong"]["ernasa"] == 3
    assert state["labs"] == {"ik": 5, "customer": True, "approval": "approved"} and state["role_replies"] == 4
    newer = client.post(url, json={"notes": {"ernasa": "Daha yeni düzeltilmiş yanıt"}, "notes_at": {"ernasa": 3000}})
    assert newer.json()["state"]["notes"]["ernasa"] == "Daha yeni düzeltilmiş yanıt"
    assert client.get(url).json()["notes_at"] == {"ernasa": 3000}
    assert client.post(url, json={"notes_at": {"yok": 1}}).status_code == 422
