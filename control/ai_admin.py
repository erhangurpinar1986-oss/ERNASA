"""CONTROL · AI Yönetimi (yalnız kurucu): sağlayıcı/model, kullanım, kota, maliyet, bağlantı testi, V10 ve ücretli kullanım.

Ayarların tek kaynağı ana uygulamadaki ai_providers ayar tablosudur; bu ekran onu okur/yazar. API anahtarları yalnız
sunucu ortam değişkenlerindedir; burada yalnız "tanımlı / tanımlı değil" bilgisi gösterilir."""
from __future__ import annotations

PURPOSE_LABELS = {"v10": "V10 aday görüşmesi", "connection_test": "Bağlantı testi", "selftest": "Sentetik öz-test"}
BASIS_LABELS = {"": "Kaydedilmedi", "kvkk_standart_sozlesme": "KVKK standart sözleşme (imzalı + 5 iş günü içinde Kurum'a bildirildi)",
                "acik_riza_arizi": "Arızi aktarım / açık rıza (hukuk onaylı)", "yeterlilik_karari": "Yeterlilik kararı"}


def _providers():
    import ai_providers
    return ai_providers


def _select(c, name, label, options, current):
    choices = "".join(f'<option value="{c.e(k)}"' + (" selected" if k == current else "") + f">{c.e(v)}</option>"
                      for k, v in options)
    return f'<label>{c.e(label)}<select name="{name}">{choices}</select></label>'


def _check(c, name, label, checked):
    return f'<label><input type="checkbox" name="{name}" value="1"' + (" checked" if checked else "") + f"> {c.e(label)}</label>"


def _number(c, name, label, value, maximum):
    return (f'<label>{c.e(label)}<input name="{name}" type="number" min="0" max="{maximum}" step="1" '
            f'value="{int(value)}"></label>')


def section(c, f):
    ap = _providers()
    data = ap.dashboard()
    s = data["settings"]
    out = []
    # 1) V10 durumu
    effective = "AÇIK" if data["v10_effective"] else "KAPALI"
    env_note = (f'<p role="status">Ortam değişkeni <code>ERNASA_ACADEMY_V10={c.e(data["env_override"])}</code> tanımlı; '
                'bu ekran ayarından önce gelir (acil anahtar).</p>') if data["env_override"] else ""
    readiness = ("Gerçek adaylar için onaylı bir diyalog sağlayıcısı var." if data["real_dialog_available"] else
                 "UYARI: Gerçek aday verisi için onaylı ve kullanılabilir diyalog sağlayıcısı yok. V10 açılsa da AI müşteri "
                 "görüşmesi başlatılamaz; doğrulama soruları standart sorularla ilerler.")
    out.append(c.card("Akademi V10 — aday erişimi",
        f"<p>Durum: <strong>{effective}</strong> (varsayılan kapalı).</p>{env_note}<p role=\"status\">{c.e(readiness)}</p>"
        + f("ai_v10", _select(c, "state", "V10 aday özelliği", (("off", "Kapalı"), ("on", "Açık")),
                               "on" if s["v10_enabled"] else "off")
            + '<label>Açmak için onay metni: V10 AÇ<input name="confirm" maxlength="12" autocomplete="off"></label>',
            "V10 durumunu kaydet")))
    # 2) Sağlayıcılar
    tests = {}
    for row in ap.last_tests():
        tests[row["provider"]] = row
    quota = {(q["provider"], q["model"]): q for q in data["quota"]}
    rows = []
    for p in data["providers"]:
        q = [v for (prov, _), v in quota.items() if prov == p["id"]]
        if q and q[0].get("remaining_requests") is not None:
            remaining = f'{q[0]["remaining_requests"]} / {q[0]["limit_requests"] or "?"} (sağlayıcı bildirdi)'
        elif q and q[0].get("blocked_until"):
            remaining = f'Kota doldu — {c.e(q[0]["blocked_until"][:16])} UTC’ye kadar beklemede'
        elif p["id"] == "gemini":
            remaining = "Paylaşılmıyor · yerel sayaç (AI Studio’da görülür)"
        else:
            remaining = "Henüz çağrı yok"
        test = tests.get(p["id"])
        test_text = ("—" if not test else ("✓ " if test["status"] == "ok" else "✗ ") + c.e(test["created_at"][:16]) +
                     (f' ({c.e(test["error"])})' if test.get("error") else ""))
        rows.append([
            c.e(p["label"]), f'<code>{c.e(p["key_env"])}</code> · ' + ("tanımlı" if p["key_configured"] else "<strong>tanımlı değil</strong>"),
            f'{p["requests_today"]} / {p["daily_cap"]}' + (f' · ses {p["audio_seconds_today"]} sn' if p["id"] == "groq" else ""),
            remaining, "Onaylı" if p["real_data_allowed"] else "Hayır — " + c.e(p["dialog_ready_real"] or ""),
            test_text + f("ai_test", c.hidden("provider", p["id"]), "Test et"),
        ])
    out.append(c.card("Sağlayıcılar, kota ve bağlantı",
        "<p>Sıra: önce Google Gemini, sonra Groq; ses dökümü Groq Whisper. OpenAI isteğe bağlıdır ve varsayılan kapalıdır. "
        "Ücretsiz kota dolduğunda sistem <strong>ücretli kullanıma geçmez</strong>; sıradaki ücretsiz sağlayıcıyı dener, "
        "yoksa AI adımı bekletilir. Bağlantı testi yalnız sentetik bir cümle gönderir.</p>"
        + c.table(("Sağlayıcı", "API anahtarı (ortam değişkeni)", "Bugün istek / sınır", "Kalan kota", "Gerçek aday verisi",
                   "Bağlantı testi"), rows)))
    # 3) Model seçimi ve ücretli kullanım
    dialog_options = [(f"{p}|{m}", f"{ap.PROVIDERS[p]['label']} · {m}") for p in ("gemini", "groq") for m in ap.DIALOG_MODELS[p]]
    first = s["dialog"][0] if s["dialog"] else {}
    second = s["dialog"][1] if len(s["dialog"]) > 1 else {}
    stt = s["transcription"][0] if s["transcription"] else {}
    caps = s["daily_request_caps"]
    out.append(c.card("Model seçimi, günlük sınırlar ve ücretli kullanım",
        "<p>Günlük sınırlar sağlayıcı kotasının altında kalmak içindir (Groq ücretsiz katmanı 14.12.2026’dan itibaren model "
        "başına günde 100 istek ve günde 2 saat ses olarak bildirildi). Ücretli kullanım izni kapalıyken OpenAI hiçbir koşulda "
        "çağrılmaz.</p>"
        + f("ai_settings", c.hidden("group", "models")
            + _select(c, "dialog_primary", "Birincil diyalog modeli", dialog_options, f'{first.get("provider")}|{first.get("model")}')
            + _select(c, "dialog_secondary", "İkinci diyalog modeli", dialog_options, f'{second.get("provider")}|{second.get("model")}')
            + _select(c, "reasoning", "Düşünme düzeyi", (("minimal", "En az (hızlı)"), ("low", "Düşük"), ("medium", "Orta")),
                      first.get("reasoning", "low"))
            + _select(c, "transcription", "Türkçe ses dökümü", [(f"groq|{m}", f"Groq · {m}") for m in ap.STT_MODELS["groq"]],
                      f'{stt.get("provider")}|{stt.get("model")}')
            + _number(c, "cap_gemini", "Gemini günlük istek sınırı", caps.get("gemini", 0), 100000)
            + _number(c, "cap_groq", "Groq günlük istek sınırı", caps.get("groq", 0), 100000)
            + _number(c, "audio_cap", "Groq günlük ses sınırı (saniye)", s["daily_audio_seconds_cap"], 86400)
            + _check(c, "openai_enabled", "OpenAI’yi yedek sağlayıcı olarak etkinleştir (ücretli)", s["openai_enabled"])
            + _select(c, "openai_dialog_model", "OpenAI modeli", [(m, m) for m in ap.DIALOG_MODELS["openai"]], s["openai_dialog_model"])
            + _number(c, "cap_openai", "OpenAI günlük istek sınırı", caps.get("openai", 0), 100000)
            + _check(c, "paid_allowed", "Ücretli API kullanımına izin ver (varsayılan kapalı)", s["paid_allowed"]),
            "Model ve sınırları kaydet")))
    # 4) KVKK / gerçek veri
    out.append(c.card("Gerçek aday verisi — KVKK ve veri işleme onayları",
        "<p><strong>Google Gemini ücretsiz katmanına gerçek aday verisi gönderilmez</strong> (Google ücretsiz katman koşulları "
        "içeriğin ürün geliştirmede kullanılabileceğini ve kişisel veri gönderilmemesini belirtir). Bu kural bu ekrandan "
        "kapatılamaz; Gemini yalnız sentetik test ve bağlantı testinde kullanılır.</p>"
        "<p>Groq’a gerçek veri ancak (1) Groq konsolunda <em>Data Controls › Zero Data Retention</em> etkinleştirilmiş, "
        "(2) ABD’ye aktarım için KVKK m.9 dayanağı (ör. Kurul’un standart sözleşmesi imzalanıp 5 iş günü içinde Kurum’a "
        "bildirilmiş) hukuken doğrulanmış ve (3) bu üç onay kutusu kurucu tarafından işaretlenmişse gönderilir.</p>"
        + f("ai_settings", c.hidden("group", "data")
            + _check(c, "groq_zdr_confirmed", "Groq organizasyonunda Zero Data Retention etkin (konsolda kontrol ettim)", s["groq_zdr_confirmed"])
            + _select(c, "groq_transfer_basis", "Groq için KVKK yurt dışı aktarım dayanağı", list(BASIS_LABELS.items()), s["groq_transfer_basis"])
            + _check(c, "groq_real_data", "Groq’a gerçek aday verisi gönderilmesini onaylıyorum", s["groq_real_data"])
            + _check(c, "openai_real_data", "OpenAI’ye (açıksa) gerçek aday verisi gönderilmesini onaylıyorum", s["openai_real_data"]),
            "Veri işleme onaylarını kaydet")))
    # 5) Kullanım ve maliyet
    usage = [[c.e(r["day"]), c.e(r["provider"]), c.e(r["model"]), c.e(r["status"]), str(r["n"]),
              str(r["tin"] or 0), str(r["tout"] or 0), str(round(r["secs"] or 0, 1))] for r in data["usage"]]
    per_candidate = [[c.e(r["token_hash"]) + "…", str(r["n"]), str(r["tin"] or 0), str(r["tout"] or 0),
                      str(round(r["secs"] or 0, 1)), c.e(r["cost_usd"]), c.e(str(r["last"])[:16])] for r in data["candidates"]]
    out.append(c.card(f"Kullanım ve tahmini maliyet (son {data['days']} gün)",
        f"<p>Ücretli kullanım (gerçek maliyet): <strong>{c.e(data['paid_cost_usd'])} USD</strong> · Liste fiyatıyla eşdeğer "
        f"(ücretsiz katmanda ödenmez): {c.e(data['equivalent_cost_usd'])} USD · Fiyat tablosu tarihi {c.e(data['prices_as_of'])}. "
        "Fiyatı doğrulanmamış modeller (Groq sohbet modelleri) maliyete katılmaz.</p>"
        + c.table(("Gün", "Sağlayıcı", "Model", "Sonuç", "İstek", "Giriş token", "Çıkış token", "Ses (sn)"), usage)
        + "<h3>Aday başına kullanım</h3><p>Aday kimliği yerine eğitim bağlantısının özet kodu gösterilir.</p>"
        + c.table(("Aday (özet)", "Çağrı", "Giriş token", "Çıkış token", "Ses (sn)", "Eşdeğer maliyet (USD)", "Son çağrı"),
                  per_candidate)))
    return "".join(out)


def command(db, actor, data, sales):
    """CONTROL kurucu komutları; her değişiklik CONTROL denetim kaydına yazılır."""
    sales.admin(actor)
    ap = _providers()
    action = data.get("action")
    if action == "ai_test":
        provider = sales.text(data, "provider", 20)
        if provider not in ap.PROVIDERS:
            sales.fail("Sağlayıcı bulunamadı.", 404)
        result = ap.connection_test(provider)
        sales.audit(db, actor, "ai_connection_test", provider, "ok" if result["ok"] else result["detail"][:80])
        return result
    if action == "ai_v10":
        state = sales.text(data, "state", 3)
        if state not in ("on", "off"):
            sales.fail("Geçersiz durum.", 422)
        if state == "on" and str(data.get("confirm", "")).strip().upper() != "V10 AÇ":
            sales.fail("V10’u açmak için onay metnini (V10 AÇ) yazın.", 422)
        ap.save({"v10_enabled": state == "on"}, actor.id)
        sales.audit(db, actor, "ai_v10_enabled" if state == "on" else "ai_v10_disabled", "academy_v10")
        return {"v10_enabled": state == "on"}
    if action != "ai_settings":
        sales.fail("İşlem bulunamadı.", 404)
    group = data.get("group")
    flag = lambda name: str(data.get(name, "")) == "1"
    try:
        if group == "models":
            pair = lambda name: dict(zip(("provider", "model"), sales.text(data, name, 80).split("|", 1)))
            reasoning = sales.text(data, "reasoning", 10)
            update = {
                "dialog": [pair("dialog_primary") | {"reasoning": reasoning}, pair("dialog_secondary") | {"reasoning": reasoning}],
                "transcription": [pair("transcription")],
                "daily_request_caps": {"gemini": int(data.get("cap_gemini") or 0), "groq": int(data.get("cap_groq") or 0),
                                       "openai": int(data.get("cap_openai") or 0)},
                "daily_audio_seconds_cap": int(data.get("audio_cap") or 0),
                "openai_enabled": flag("openai_enabled"),
                "openai_dialog_model": sales.text(data, "openai_dialog_model", 40),
                "paid_allowed": flag("paid_allowed"),
            }
            if not update["openai_enabled"]:
                update["openai_real_data"] = False
        elif group == "data":
            update = {"groq_zdr_confirmed": flag("groq_zdr_confirmed"),
                      "groq_transfer_basis": str(data.get("groq_transfer_basis", "")),
                      "groq_real_data": flag("groq_real_data"), "openai_real_data": flag("openai_real_data")}
        else:
            sales.fail("Ayar grubu geçersiz.", 422)
        changed = ap.save(update, actor.id)
    except (ValueError, KeyError) as error:
        sales.fail(str(error) or "Ayar geçersiz.", 422)
    sales.audit(db, actor, "ai_settings_changed", group, ",".join(changed)[:200])
    return {"changed": changed}
