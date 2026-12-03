"""Akademi V10 nihai kabul: müşteri kazanma laboratuvarı, 60 günlük plan, sonuçlandırma koşulları ve 11 yetkinlikli İK raporu.
Sentetik veri, sahte AI (ağ yok); SQLite + PostgreSQL."""
import json
from contextlib import closing
from decimal import Decimal

import pymupdf
import pytest

import academy_content_v9 as content
import academy_results
import academy_v10
import academy_v10_lab as lab_mod
import database
from control import billing_catalog, commission_policy as policy
from tests.test_academy_results import ORIGIN, academy, assign, complete_lesson, event, report  # noqa: F401
from tests.test_academy_v10 import FakeAI, answer, post, v10  # noqa: F401


def lab_post(client, token, stage, **data):
    return client.post(f"/api/egitim/{token}/v10/lab/{stage}", headers=ORIGIN, json=data)


LONG = " Somut bulgu: işe alım hacmi yüksek, ekip küçük, süreç e-posta ile yürüyor ve aday takibi zaman alıyor."
ANSWERS = {
    "hedef": {"text": "Lojistik ve perakende sektöründe 200+ çalışanlı, ayda 50'den fazla başvuru alan firmalar. Sorun: başvuru "
                      "takibinin e-posta ve Excel ile yapılması, işe alım süresinin uzaması ve İK ekibinin iş yükü."},
    "arastirma": {"company": "atlas", "text": "Atlas Lojistik 420 çalışanlı; ayda yaklaşık 85 başvuru alıyor; 2 açık pozisyon var. "
                                              "İki yeni depo açılışı ile 60 depo personeli alınacak." + LONG},
    "karar_verici": {"profile": "elif", "text": "İnsan Kaynakları Direktörü işe alım sürecinin ve bütçe önerisinin sahibi; ilk temas için doğru kişi."},
    "ilk_mesaj": {"text": "Merhaba Elif Hanım, Atlas Lojistik'in iki yeni depo için 60 personel alacağını gördüm. ERNASA HR FLOW ile "
                          "başvuruları tek panelde toplayıp ön değerlendirmeyi hızlandırabilirsiniz. Gelecek hafta 20 dakikalık bir "
                          "görüşme için uygun musunuz?"},
    "demo_randevu": {"text": "Demo için iki seçenek: Salı 10:00 veya Perşembe 14:30, 30 dakika. Gündem: başvuru toplama, aday "
                             "değerlendirme raporu, İK karar merkezi ve sorularınız."},
    "ihtiyac": {"text": "Ayda kaç başvuru alıyorsunuz? Hangi pozisyonlar için işe alım yapıyorsunuz? Şu an başvuruları nasıl "
                        "takip ediyorsunuz? Kaç İK kullanıcısı sistemi kullanacak? İşe alım süreniz ne kadar sürüyor? "
                        "Karar sürecinde kimler yer alıyor?"},
    "paket": {"package": "hr_flow:Growth", "text": "Aylık 85 CV, 2 açık pozisyon ve 3 İK kullanıcısı Growth limitleri içinde kalıyor."},
    "teklif": {"monthly_excl_vat": "272,46", "vat": "54,49", "monthly_incl_vat": "326,95",
               "text": "HR FLOW + ATS Growth aylık teklif; fiyat CONTROL kataloğundandır, KDV ayrıca uygulanır."},
    "itiraz": {"text": "Anlıyorum, bütçe dönemi önemli. Önerim: mevcut süreçteki zaman kaybını birlikte ölçelim ve bütçe "
                       "dönemine kadar karar kriterlerini netleştirelim; fiyat CONTROL kataloğundaki gibidir."},
    "takip": {"text": "Bugünkü demoyu özetliyorum: başvuruları tek panelde topladık, değerlendirme raporunu inceledik. Sonraki "
                      "adım: Perşembe 14:00'te teklif üzerinden konuşmak."},
    "kapanis": {"text": "Kararınızı bu hafta alabilirsek sözleşme ve onay sonrası ilk hafta kurulum ve ekip eğitimini planlayalım; "
                        "hesap açılışından ben, teknik kurulumdan ERNASA ekibi sorumlu olacak."},
}


def run_phone(client, token):
    for text in ("Merhaba, ERNASA'dan arıyorum; depo alımlarınız için bir öneri paylaşmak istiyorum.",
                 "Mevcut yönteminiz çalışıyor ama başvuru hacmi artınca süre uzuyor; bunu birlikte ölçebiliriz.",
                 "Gelecek hafta 30 dakikalık bir demo görüşmesi planlayalım mı?"):
        r = client.post(f"/api/egitim/{token}/v10/lab-telefon/tur", headers=ORIGIN, json={"text": text})
        assert r.status_code == 200, r.text
    return r.json()


def complete_lab(client, token):
    state = client.get(f"/api/egitim/{token}/v10/lab").json()
    for stage_id in lab_mod.STAGE_IDS:
        if stage_id == "telefon":
            run_phone(client, token)
            r = lab_post(client, token, "telefon")
        elif stage_id == "itiraz":
            client.get(f"/api/egitim/{token}/v10/lab")
            r = lab_post(client, token, "itiraz", **ANSWERS["itiraz"])
        else:
            r = lab_post(client, token, stage_id, **ANSWERS[stage_id])
        assert r.status_code == 200, (stage_id, r.text)
        state = r.json()
    return state


GOOD_PLAN = {"daily_research": 12, "weekly_research": 60, "contacts": 300, "meetings": 60, "demos": 30, "offers": 20, "sales": 8,
             "packages": {"hr_flow:Growth:first": 5, "hr_flow:Business:first": 3},
             "narrative": "Haftalık takvim: pazartesi araştırma, salı–perşembe arama ve LinkedIn mesajları, cuma takip. CRM'de her "
                          "aday müşteri için sonraki adım ve tarih tutulur; demo sonrası 48 saat içinde teklif gönderilir."}


def good_plan():
    revenue, commission, _ = policy.plan_expectation([("hr_flow", "Growth", 5, "first"), ("hr_flow", "Business", 3, "first")])
    return GOOD_PLAN | {"revenue_usd": str(revenue).replace(".", ","), "commission_usd": str(commission)}


# --------------------------------------------------------------------------- müşteri kazanma laboratuvarı
def test_customer_winning_lab_twelve_stages_rules_ai_feedback_retries_and_report(v10):
    client, fake = v10
    token, ref = assign(client)
    state = client.get(f"/api/egitim/{token}/v10/lab").json()
    assert state["total"] == 12 and [s["status"] for s in state["stages"]][:2] == ["open", "locked"]
    assert "sentetik" in state["scenario"]["notice"] and all("(sentetik)" in c["name"] for c in state["scenario"]["companies"])
    assert all("fit" not in c for c in state["scenario"]["companies"])            # doğru hedef adaya sızdırılmaz
    assert lab_post(client, token, "arastirma", **ANSWERS["arastirma"]).status_code == 409   # sıralı
    assert lab_post(client, token, "hedef", **ANSWERS["hedef"]).status_code == 200
    # Yanlış firma seçimi: kural kontrolü açıklar, CONTROL dışı ağır hata AI puanını sınırlar
    bad = lab_post(client, token, "arastirma", company="ege", text="Ege Yazılım 12 çalışanlı, yeni ürün lansmanı var, sadece 12 kişi."
                   + LONG).json()
    stage = next(s for s in bad["stages"] if s["id"] == "arastirma")
    assert any(not c["ok"] and "öncelikli hedef değil" in c["label"] for c in stage["checks"])
    rule = next(s for s in bad["stages"] if s["id"] == "arastirma")
    assert rule["score"] <= lab_mod.rule_score(rule["checks"]) + 15 and rule["ai"]["errors"] == ["Sentetik hata açıklaması"]
    # Yeniden deneme (en fazla 3) — bütün denemeler saklanır
    retry = lab_post(client, token, "arastirma", **ANSWERS["arastirma"]).json()
    assert next(s for s in retry["stages"] if s["id"] == "arastirma")["attempts"] == 2
    # Yanlış karar verici (stajyer) → açıklamalı kural hatası
    wrong = lab_post(client, token, "karar_verici", profile="deniz", text="Stajyer ile başlayıp üst yönetime ulaşmayı deneyeceğim.").json()
    assert any("Karar yetkisi olmayan" in c["label"] for c in next(s for s in wrong["stages"] if s["id"] == "karar_verici")["checks"])
    lab_post(client, token, "karar_verici", **ANSWERS["karar_verici"])
    for stage_id in ("ilk_mesaj",):
        assert lab_post(client, token, stage_id, **ANSWERS[stage_id]).status_code == 200
    # Telefon provası: dinamik sorular (AI), 3 cevap olmadan gönderilemez
    assert lab_post(client, token, "telefon").status_code == 409
    phone = run_phone(client, token)
    assert [t["source"] for t in phone["turns"] if t["role"] == "ai"] == ["standard", "ai", "ai"]
    assert lab_post(client, token, "telefon").status_code == 200
    for stage_id in ("demo_randevu", "ihtiyac"):
        assert lab_post(client, token, stage_id, **ANSWERS[stage_id]).status_code == 200
    # Paket: CONTROL limitlerine göre yetersiz paket yakalanır
    under = lab_post(client, token, "paket", package="hr_flow:Starter", text="Starter en uygun fiyatlı paket olduğu için öneriyorum.").json()
    labels = [c["label"] for c in next(s for s in under["stages"] if s["id"] == "paket")["checks"] if not c["ok"]]
    assert any("yetersiz" in l for l in labels) and any("Growth" in l for l in labels)
    lab_post(client, token, "paket", **ANSWERS["paket"])
    # Teklif: CONTROL fiyatı, KDV ve toplam kontrolü (Growth 272,46 + 54,49 = 326,95)
    wrong_offer = lab_post(client, token, "teklif", monthly_excl_vat="249,99", vat="50", monthly_incl_vat="299,99",
                           text="Size bu ay için yüzde on indirim yaparım.").json()
    checks = next(s for s in wrong_offer["stages"] if s["id"] == "teklif")["checks"]
    assert [c["ok"] for c in checks] == [False, False, False, False]
    ok_offer = lab_post(client, token, "teklif", **ANSWERS["teklif"]).json()
    assert all(c["ok"] for c in next(s for s in ok_offer["stages"] if s["id"] == "teklif")["checks"])
    assert lab_post(client, token, "teklif", **ANSWERS["teklif"]).status_code == 200     # 3. deneme
    assert lab_post(client, token, "teklif", **ANSWERS["teklif"]).status_code == 409     # 3 deneme sınırı
    # İtiraz: müşteri itirazı AI ile üretilir
    state = client.get(f"/api/egitim/{token}/v10/lab").json()
    assert state["objection"]["objection"].startswith("Sentetik itiraz") and state["objection"]["source"] == "ai"
    for stage_id in ("itiraz", "takip", "kapanis"):
        state = lab_post(client, token, stage_id, **ANSWERS[stage_id]).json()
    assert state["completed"] and state["done"] == 12
    data = report(client, ref).json()["v10"]["lab"]
    teklif = next(s for s in data["stages"] if s["id"] == "teklif")
    assert teklif["attempts"] == 3 and [h["attempt"] for h in teklif["history"]] == [1, 2, 3]
    # 1. denemedeki yetkisiz indirim vaadi, sonraki doğru denemelere rağmen İK raporunda kalır
    assert any(f["label"] == "Yetkisiz indirim vaadi" and f["attempt"] == 1 for f in teklif["flags"])
    durum = client.get(f"/api/egitim/{token}/v10/durum").json()
    assert durum["lab"] == {"status": "completed", "done": 12, "total": 12}


def test_lab_without_ai_is_rule_based_and_labelled(v10, monkeypatch):
    client, fake = v10
    token, ref = assign(client)
    monkeypatch.setattr(fake, "ai_configured", lambda: False)
    state = lab_post(client, token, "hedef", **ANSWERS["hedef"]).json()
    first = state["stages"][0]
    assert first["source"] == "rule" and first["ai"] is None and first["score"] == lab_mod.rule_score(first["checks"])
    state = client.get(f"/api/egitim/{token}/v10/lab").json()
    assert state["stages"][1]["status"] == "open"


def test_recommended_package_comes_from_control_limits():
    assert lab_mod.recommended_plan(lab_mod._company("atlas")).name == "Growth"
    assert lab_mod.recommended_plan(lab_mod._company("kuzey")).name == "Business"
    assert lab_mod.recommended_plan(lab_mod._company("mavi")).name == "Starter"
    assert lab_mod.recommended_plan(lab_mod._company("ege")) is None


# --------------------------------------------------------------------------- 60 günlük plan
def test_sixty_day_plan_checks_calculations_consistency_and_monthly_success_bonus(v10):
    client, _ = v10
    token, ref = assign(client)
    plan = good_plan()
    revenue, commission, _ = policy.plan_expectation([("hr_flow", "Growth", 5, "first"), ("hr_flow", "Business", 3, "first")])
    assert revenue == Decimal("2997.12") and commission == Decimal("687.50")
    ok = client.post(f"/api/egitim/{token}/v10/plan/kontrol", headers=ORIGIN, json=plan).json()
    assert ok["ok"] and ok["errors"] == [] and "01.01.2027" in ok["success_bonus"] and "kapalıdır" in ok["success_bonus"]
    assert "campaign" not in ok
    bad = dict(plan, weekly_research=20, meetings=400, sales=9, revenue_usd="3000", commission_usd="749.25")
    checks = client.post(f"/api/egitim/{token}/v10/plan/kontrol", headers=ORIGIN, json=bad).json()
    text = " ".join(checks["errors"])
    assert not checks["ok"] and "Haftalık araştırma" in text and "Görüşme sayısı (400)" in text and "paket satırlarının toplamına" in text
    assert "Toplam satış geliri" in text and "Beklenen komisyon" in text
    assert "2997.12" not in json.dumps(checks) and "687.50" not in json.dumps(checks)   # doğru tutar adaya verilmez
    sent = client.post(f"/api/egitim/{token}/v10/plan", headers=ORIGIN, json=bad).json()
    assert sent["version"] == 1 and not sent["ok"]
    assert "60 günlük satış faaliyet planı (hesap/tutarlılık hataları düzeltilmeli)" in client.get(f"/api/egitim/{token}/v9/durum").json()["missing"]
    sent = client.post(f"/api/egitim/{token}/v10/plan", headers=ORIGIN, json=plan).json()
    assert sent["version"] == 2 and sent["ok"]
    hr = report(client, ref).json()["v10"]["sales_plan"]
    assert hr["versions"] == 2 and hr["checks"]["expected_revenue_usd"] == "2997.12" and hr["checks"]["expected_commission_usd"] == "687.50"
    bonus = hr["checks"]["success_bonus"]           # 5 × Growth 249,99 + 3 × Business 499,99 = 2.749,92 → aylık 1.374,96
    assert (bonus["plan_basis_usd"], bonus["monthly_average_basis_usd"], bonus["monthly_bonus_usd"], bonus["estimate_60_days_usd"]) == \
        ("2749.92", "1374.96", "50.00", "100.00")
    assert "campaign" not in hr["checks"]
    big = dict(plan, sales=8, packages={"hr_flow:Enterprise:first": 5, "hr_flow:Business:first": 3},
               revenue_usd=str(policy.plan_expectation([("hr_flow", "Enterprise", 5, "first"), ("hr_flow", "Business", 3, "first")])[0]),
               commission_usd=str(policy.plan_expectation([("hr_flow", "Enterprise", 5, "first"), ("hr_flow", "Business", 3, "first")])[1]))
    assert lab_mod.plan_checks(lab_mod.PlanIn(**big))["success_bonus"]["monthly_bonus_usd"] == "150.00"   # 6.499,92 / 2 = 3.249,96
    second = dict(plan, sales=9, packages={**plan["packages"], "education:Starter:second": 1},
                  revenue_usd=str(revenue + Decimal("81.74")), commission_usd=str(commission + Decimal("3.75")))
    assert client.post(f"/api/egitim/{token}/v10/plan/kontrol", headers=ORIGIN, json=second).json()["ok"]   # ikinci ürün %5
    assert client.post(f"/api/egitim/{token}/v10/plan/kontrol", headers=ORIGIN,
                       json=dict(plan, packages={"hr_flow:PRO:first": 1})).status_code == 422


# --------------------------------------------------------------------------- sonuçlandırma koşulları ve İK raporu
def test_finalize_blocked_until_every_mandatory_activity_then_eleven_competency_report(v10):
    client, fake = v10
    token, ref = assign(client, modules=("ernasa", "demo"), video=False)
    blocked = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    assert blocked.status_code == 409
    for item in ("Kişiye özel yetkinlik doğrulaması", "AI müşteri görüşmesi", "Müşteri kazanma laboratuvarı",
                 "60 günlük satış faaliyet planı", "Genel yeterlilik sınavı"):
        assert item in blocked.json()["detail"], item
    for module in ("ernasa", "demo"):
        complete_lesson(client, token, module)
    bank = content.exam_questions()
    assert client.post(f"/api/egitim/{token}/v9/sinav", headers=ORIGIN,
                       json={"answers": {q["id"]: q["right"] for q in bank}, "duration_seconds": 600}).status_code == 200
    event(client, token, "written_presentation", "submitted", "Sunumum: ERNASA HR FLOW başvuruları tek panelde toplar. " * 8)
    assert event(client, token, "iklab", "completed", payload={"stage": 6}).status_code == 200
    assert event(client, token, "saleslab", "completed", "Müşteriye Growth paketi sunuldu.",
                 payload={"customer": True, "offer": True, "offerPresented": True}).status_code == 200
    roles = academy_results.curriculum()["roles"]
    for level, items in enumerate(roles):
        for index, _ in enumerate(items):
            assert event(client, token, f"roleplay:{level}:{index}", "saved",
                         "İtirazı dinler, ihtiyacı sorar ve CONTROL kurallarına uygun yanıt veririm.").status_code == 200
    post(client, token, "verification/basla", mode="text")
    state = None
    for _ in range(20):
        state = answer(client, token, "verification", "Somut cevabım: haftada 12 görüşme, 4 demo; indirim talebini CONTROL onayına sunarım.").json()
        if state["status"] == "completed":
            break
    post(client, token, "customer/basla", mode="text")
    for _ in range(60):
        state = answer(client, token, "customer", "Yazılı teyit ve CONTROL onayıyla ilerleriz; pilot planını paylaşırım.").json()
        if state["status"] == "completed":
            break
    complete_lab(client, token)
    client.post(f"/api/egitim/{token}/v10/plan", headers=ORIGIN, json=good_plan())
    remaining = client.get(f"/api/egitim/{token}/v9/durum").json()["missing"]
    assert remaining == [], remaining
    done = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    assert done.status_code == 200, done.text
    # 11 yetkinlik, kanıta dayalı (0-100)
    base, attempts, events, media, _ = academy_results._load(database.get_connection().cursor(), ref)
    sources = academy_results.evidence_sources(base, attempts, events, media)[0]
    assert {"L:1", "L:12", "H", "G:1", "D:1", "K"} <= set(sources)
    areas = academy_results.areas_for(sources)
    assert [k for k, _ in areas] == [k for k, _ in academy_v10.AREAS_V10] and len(areas) == 11
    prompt = academy_results.evaluation_prompt(sources)
    for _, label in academy_v10.AREAS_V10:
        assert label in prompt
    raw = json.dumps({"areas": {k: {"score": 70, "comment": "Kanıta dayalı yorum",
                                    "evidence": [{"source": "L:9", "quote": sources["L:9"][20:60]}]} for k, _ in areas},
                      "strengths": [], "development_areas": [], "recommended_trainings": [], "summary": "Sentetik özet"})
    result = academy_results.validate_evaluation(raw, sources)
    assert len(result["areas"]) == 11 and all(a["score"] == 70 for a in result["areas"].values())
    # PDF: laboratuvar, müşteri sonuçları, plan, tam döküm
    pdf = client.get(f"/api/egitim/ik/sonuc/{ref}/pdf", headers={"X-Company": "1001"})
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        text = " ".join(page.get_text() for page in doc).replace("\n", " ")
    for expected in ("Müşteri kazanma laboratuvarı — aşama sonuçları", "AI müşteri görüşmeleri — sonuçlar",
                     "60 günlük satış faaliyet planı", "Aylık başarı primi (tahmini)", "tam konuşma dökümü", "Soru ve cevap geçmişi",
                     "Teklif hazırlama", "Fiyat odaklıdır"):
        assert expected in text, expected
    # Sonuçlandırma sonrası V10 faaliyetleri kilitli
    assert lab_post(client, token, "hedef", **ANSWERS["hedef"]).status_code == 409
    assert client.post(f"/api/egitim/{token}/v10/plan", headers=ORIGIN, json=good_plan()).status_code == 409


def test_v9_finalize_without_v10_is_unchanged(academy, monkeypatch):
    monkeypatch.delenv("ERNASA_ACADEMY_V10", raising=False)
    client = academy
    token, ref = assign(client)
    result = client.post(f"/api/egitim/{token}/v9/sonuclandir", headers=ORIGIN, json={})
    assert result.status_code == 200 and result.json()["summary"]["missing"]   # V9: eksikler raporda gösterilir


def test_v10_selftest_runs_every_step_with_current_rules_and_synthetic_data_only(v10, monkeypatch):
    """Canlı öz-testin bütün adımları güncel kurallarla çalışır (ağ yok; sahte AI; yalnız sentetik veri)."""
    import ai_providers
    import academy_v10_selftest as selftest
    client, fake = v10
    contexts = []
    monkeypatch.setattr(ai_providers, "synthetic_speech_sample",
                        lambda text: contexts.append(ai_providers._context.get()["data_class"]) or b"RIFF" + b"\x00" * 48000)
    monkeypatch.setattr(fake, "transcribe_recording", lambda data, media_type, filename, seconds=None: selftest.TURKISH_SENTENCE)
    out = selftest.run(fake)
    errors = {k: v for k, v in out.items() if k.endswith("_error")}
    assert errors == {}, errors
    assert contexts == ["synthetic"]
    assert out["turkish_transcript_ok"] and out["questions_slots_ok"] and out["accusation_free"]
    assert out["customer_replies_ok"] and out["customer_persuasion_numeric"] and out["customer_outcome"] in academy_v10.OUTCOMES
    assert out["customer_profile_hidden"] and out["discount_flagged"] and out["compliant_answer_unflagged"]
    assert out["lab_rule_failures"] == 4 and out["lab_source"] == "ai" and out["lab_score_capped"]
    assert out["plan_ok"] and out["plan_bad_detected"] and out["plan_expected_revenue"] == "2997.12"
    assert out["v10_areas"] == 11 and {"L:9", "H", "G:5", "D:2", "K"} <= set(out["v10_sources"])
    assert out["v10_pdf_ok"]
    source = open(selftest.__file__, encoding="utf-8").read()
    for stale in ("90 gün", "komisyon yoktur", "personas_covered\": 6", "yükseltme ayı %0"):
        assert stale not in source, stale
