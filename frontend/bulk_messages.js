"use strict";
/* ERNASA HR FLOW + ATS · Toplu Aday İletişim Modülü (istemci).
 * - Aday listelerine seçim kutusu, tümünü seç / filtrelenenlerin tamamını seç, seçili sayı ve "Toplu Mesaj Gönder".
 * - Mesaj oluşturma: şablonlar, kişiselleştirme değişkenleri, ön izleme, açık onay.
 * - Gönderim sunucudaki kuyrukta sürer; pencere kapansa da devam eder. API anahtarı istemcide bulunmaz.
 * - Tüm metinler textContent ile yazılır (aday verisi HTML olarak yorumlanmaz).
 */
(function () {
    const API = "/api/ik/";
    const VARIABLES = [["first_name", "Ad"], ["last_name", "Soyad"], ["full_name", "Ad Soyad"],
        ["position", "Pozisyon"], ["company_name", "Şirket"]];
    const TONE = {provider_accepted: "ok", delivered: "ok", queued: "wait", sending: "wait", retry: "wait",
        failed: "fail", bounced: "fail", unconfirmed: "warn", invalid_email: "fail", duplicate: "muted", cancelled: "muted"};

    function el(tag, attrs = {}, ...children) {
        const node = document.createElement(tag);
        for (const [key, value] of Object.entries(attrs || {})) {
            if (value === null || value === undefined || value === false) continue;
            if (key === "class") node.className = value;
            else if (key === "text") node.textContent = value;
            else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
            else node.setAttribute(key, value === true ? "" : value);
        }
        for (const child of children.flat()) {
            if (child === null || child === undefined || child === false) continue;
            node.append(child instanceof Node ? child : document.createTextNode(String(child)));
        }
        return node;
    }
    // replaceChildren(null) "null" metni ekler; boş öğeler her zaman ayıklanır.
    const fill = (node, ...items) => node.replaceChildren(...items.flat().filter(x => x !== null && x !== undefined && x !== false));
    const when = value => value ? new Date(value).toLocaleString("tr-TR", {timeZone: "Europe/Istanbul",
        day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit"}) : "—";
    const newKey = () => (window.crypto?.randomUUID ? crypto.randomUUID().replace(/-/g, "")
        : Date.now().toString(36) + Math.random().toString(36).slice(2) + Math.random().toString(36).slice(2));

    async function request(path, method = "GET", data) {
        const options = {method, cache: "no-store", credentials: "same-origin"};
        if (data !== undefined) {
            options.headers = {"Content-Type": "application/json"};
            options.body = JSON.stringify(data);
        }
        if (typeof window.portalJson === "function")
            return window.portalJson(API + path, options, "İşlem tamamlanamadı. Lütfen tekrar deneyin.");
        const response = await fetch(API + path, options);
        const body = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "İşlem tamamlanamadı.");
        return body;
    }

    function injectStyle() {
        if (document.getElementById("ernasa-bulk-style")) return;
        const style = el("style", {id: "ernasa-bulk-style"});
        style.textContent = `
.ebm-bar{display:flex;flex-wrap:wrap;align-items:center;gap:8px;padding:10px 12px;margin:10px 0;border:1px solid #d7e3f2;border-radius:10px;background:#f6f9fe;font-size:13px}
.ebm-bar strong{color:#173b68}
.ebm-bar button,.ebm-btn{border:1px solid #c8d8ee;background:#fff;color:#16467d;border-radius:8px;padding:7px 12px;font-size:13px;font-weight:600;cursor:pointer;min-height:34px}
.ebm-bar button:disabled,.ebm-btn:disabled{opacity:.55;cursor:not-allowed}
.ebm-primary{background:#123968!important;color:#fff!important;border-color:#123968!important}
.ebm-danger{color:#a32323!important;border-color:#efb4b4!important;background:#fff6f6!important}
.ebm-check{width:18px;height:18px;margin:0;cursor:pointer;accent-color:#123968}
.ebm-cell{width:34px;text-align:center}
.ebm-overlay{position:fixed;inset:0;z-index:2147483100;background:rgba(9,22,40,.58);display:flex;align-items:center;justify-content:center;padding:14px}
.ebm-dialog{background:#fff;color:#18212f;width:min(920px,100%);max-height:94vh;overflow:auto;border-radius:14px;box-shadow:0 18px 60px rgba(0,0,0,.35);display:flex;flex-direction:column}
.ebm-head{position:sticky;top:0;z-index:2;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:14px 18px;background:#fff;border-bottom:1px solid #e3eaf4}
.ebm-head h2{font-size:18px;margin:0;color:#123765}
.ebm-body{padding:16px 18px;display:grid;gap:14px}
.ebm-body label{display:grid;gap:5px;font-size:13px;font-weight:600;color:#28496e}
.ebm-body input[type=text],.ebm-body select,.ebm-body textarea{width:100%;box-sizing:border-box;border:1px solid #cfdcec;border-radius:9px;padding:9px 10px;font:inherit;font-weight:400;color:#18212f}
.ebm-body textarea{min-height:190px;resize:vertical;line-height:1.5}
.ebm-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.ebm-chips{display:flex;flex-wrap:wrap;gap:6px;max-height:110px;overflow:auto}
.ebm-chip{background:#eef4fc;border:1px solid #d7e3f2;border-radius:999px;padding:3px 10px;font-size:12px;color:#20426b}
.ebm-vars button{font-family:ui-monospace,Consolas,monospace;font-size:12px}
.ebm-note{font-size:12px;color:#5b6f86;margin:0}
.ebm-error{color:#a32323;font-weight:600}
.ebm-stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(110px,1fr));gap:8px}
.ebm-stat{border:1px solid #e0e8f3;border-radius:10px;padding:10px;text-align:center;background:#fbfdff}
.ebm-stat b{display:block;font-size:22px;color:#173b68}
.ebm-stat span{font-size:12px;color:#5b6f86}
.ebm-table-wrap{overflow-x:auto;border:1px solid #e4ebf5;border-radius:10px}
.ebm-table{width:100%;border-collapse:collapse;font-size:13px}
.ebm-table th,.ebm-table td{padding:7px 9px;border-bottom:1px solid #edf1f7;text-align:left;vertical-align:top;overflow-wrap:anywhere}
.ebm-table th{background:#f6f9fe;color:#365575;font-weight:700}
.ebm-pill{display:inline-block;border-radius:999px;padding:2px 8px;font-size:12px;font-weight:600;background:#eef2f7;color:#3c5269}
.ebm-pill.ok{background:#e5f6ec;color:#17673a}.ebm-pill.fail{background:#fdeaea;color:#a32323}
.ebm-pill.wait{background:#fff6dd;color:#7a5900}.ebm-pill.warn{background:#fff0e0;color:#8a4b00}
.ebm-preview{border:1px solid #e0e8f3;border-radius:10px;background:#fbfdff;padding:12px;white-space:pre-wrap;font-size:13px;line-height:1.5}
.ebm-preview h4{margin:0 0 8px;white-space:normal;color:#123765}
.ebm-foot{position:sticky;bottom:0;display:flex;flex-wrap:wrap;justify-content:flex-end;gap:8px;padding:12px 18px;background:#fff;border-top:1px solid #e3eaf4}
.ebm-history details{border-top:1px solid #edf1f7;padding:6px 0}
.ebm-history summary{cursor:pointer;font-size:13px}
.ebm-pick{display:flex;align-items:stretch}
.ebm-pick>.ebm-pick-box{display:flex;align-items:center;padding:0 6px 0 8px;border-bottom:1px solid var(--hdc-line,#edf1f7);background:#fff}
.ebm-pick>button{flex:1 1 auto;min-width:0}
.hdc-list-tools .ebm-bar{margin:4px 0 0;padding:8px;gap:6px}.hdc-list-tools .ebm-bar button{padding:5px 9px;font-size:12px;min-height:30px}
@media(max-width:640px){.ebm-overlay{padding:0;align-items:stretch}.ebm-dialog{max-height:100vh;height:100%;border-radius:0}
 .ebm-foot button{flex:1 1 auto}.ebm-bar{gap:6px}.ebm-bar button{flex:1 1 auto}}
`;
        document.head.append(style);
    }

    function pill(status, label) {
        return el("span", {class: "ebm-pill " + (TONE[status] || ""), text: label || status});
    }

    function table(head, rows) {
        if (!rows.length) return el("p", {class: "ebm-note", text: "Kayıt yok."});
        return el("div", {class: "ebm-table-wrap"}, el("table", {class: "ebm-table"},
            el("thead", {}, el("tr", {}, head.map(h => el("th", {scope: "col", text: h})))),
            el("tbody", {}, rows.map(r => el("tr", {}, r.map(c => el("td", {}, c instanceof Node ? c : (c ?? "—"))))))));
    }

    // ------------------------------------------------------------------ seçim
    /** options.fetchFiltered(): Promise<{application_ids,total,truncated,max_recipients}> | null
     *  options.filteredLabel: düğme metni. Seçim, sayfa değişse de korunur. */
    function selection(options = {}) {
        injectStyle();
        const chosen = new Map();   // id -> ad
        let visible = [];
        const listeners = new Set();
        const count = el("strong", {"aria-live": "polite", text: "0 aday seçildi"});
        const sendButton = el("button", {type: "button", class: "ebm-primary", disabled: true,
            onclick: () => openComposer([...chosen.keys()], {names: Object.fromEntries(chosen),
                onSent: () => { clear(); options.onSent?.(); }})}, "✉ Toplu Mesaj Gönder");
        const pageButton = el("button", {type: "button", onclick: () => setMany(visible, true)}, options.pageLabel || "Tümünü seç");
        const clearButton = el("button", {type: "button", onclick: () => clear()}, "Seçimi kaldır");
        const filteredButton = options.fetchFiltered ? el("button", {type: "button", onclick: async event => {
            const button = event.currentTarget;
            button.disabled = true;
            try {
                const data = await options.fetchFiltered();
                for (const id of data.application_ids) if (!chosen.has(id)) chosen.set(id, null);
                update();
                if (data.truncated) note.textContent = "Filtrede " + data.total + " aday var; tek gönderimde en fazla " +
                    data.max_recipients + " aday seçilebilir. İlk " + data.application_ids.length + " aday seçildi.";
                else note.textContent = "Filtrelenen " + data.total + " adayın tamamı seçildi.";
            } catch (error) { note.textContent = error.message; }
            finally { button.disabled = false; }
        }}, options.filteredLabel || "Filtrelenen tüm adayları seç") : null;
        const resultsButton = el("button", {type: "button", onclick: () => openCampaigns()}, "Gönderim sonuçları");
        const note = el("span", {class: "ebm-note", role: "status"});
        const bar = el("div", {class: "ebm-bar", role: "group", "aria-label": "Toplu aday seçimi"},
            count, pageButton, filteredButton, clearButton, sendButton, resultsButton, note);
        const header = el("input", {type: "checkbox", class: "ebm-check", "aria-label": "Bu listedeki tüm adayları seç",
            onchange: event => setMany(visible, event.currentTarget.checked)});

        function update() {
            const n = chosen.size;
            count.textContent = n + " aday seçildi";
            sendButton.disabled = n === 0;
            clearButton.disabled = n === 0;
            const shown = visible.filter(r => chosen.has(r.id)).length;
            header.checked = visible.length > 0 && shown === visible.length;
            header.indeterminate = shown > 0 && shown < visible.length;
            for (const box of document.querySelectorAll("input.ebm-row-check")) {
                if (box.dataset.ebmOwner === ownerId) box.checked = chosen.has(box.dataset.id);
            }
            listeners.forEach(fn => fn(n));
        }
        function setMany(rows, on) {
            for (const r of rows) on ? chosen.set(r.id, r.name ?? chosen.get(r.id) ?? null) : chosen.delete(r.id);
            if (!on) note.textContent = "";
            update();
        }
        function clear() { chosen.clear(); note.textContent = ""; update(); }
        const ownerId = Math.random().toString(36).slice(2);
        function checkbox(row) {
            const box = el("input", {type: "checkbox", class: "ebm-check ebm-row-check", "data-id": row.id,
                "data-ebm-owner": ownerId, "aria-label": (row.name || "Aday") + " adayını seç",
                onchange: event => { event.stopPropagation(); setMany([row], event.currentTarget.checked); },
                onclick: event => event.stopPropagation()});
            box.checked = chosen.has(row.id);
            return box;
        }
        return {
            bar, header, checkbox, clear, update,
            setVisible(rows) { visible = rows.map(r => ({id: r.id, name: r.name})); update(); },
            selected: () => [...chosen.keys()],
            onChange: fn => listeners.add(fn),
        };
    }

    // ------------------------------------------------------------------ modal
    function modal(title) {
        injectStyle();
        const previous = document.activeElement;
        const overlay = el("div", {class: "ebm-overlay", role: "dialog", "aria-modal": "true", "aria-label": title});
        const close = el("button", {type: "button", class: "ebm-btn", onclick: () => done()}, "Kapat");
        const heading = el("h2", {text: title, tabindex: "-1"});
        const body = el("div", {class: "ebm-body"});
        const foot = el("div", {class: "ebm-foot"});
        const dialog = el("div", {class: "ebm-dialog"}, el("div", {class: "ebm-head"}, heading, close), body, foot);
        overlay.append(dialog);
        const overflow = document.body.style.overflow;
        document.body.style.overflow = "hidden";
        document.body.append(overlay);
        const closers = [];
        function done() {
            closers.forEach(fn => fn());
            overlay.remove();
            document.body.style.overflow = overflow;
            previous?.focus?.();
        }
        overlay.addEventListener("keydown", event => { if (event.key === "Escape") { event.preventDefault(); done(); } });
        overlay.addEventListener("click", event => { if (event.target === overlay) done(); });
        heading.focus();
        return {overlay, body, foot, heading, close: done, onClose: fn => closers.push(fn),
            setTitle: text => { heading.textContent = text; overlay.setAttribute("aria-label", text); }};
    }

    // ------------------------------------------------------------------ mesaj oluşturma
    async function openComposer(ids, options = {}) {
        if (!ids.length) return;
        const m = modal("Toplu Mesaj Gönder");
        const status = el("p", {class: "ebm-note", role: "status"});
        let templates = [], canEdit = false, current = null;
        const names = options.names || {};
        const known = ids.map(id => names[id]).filter(Boolean);
        const chips = el("div", {class: "ebm-chips", "aria-label": "Seçilen adaylar"},
            known.slice(0, 40).map(n => el("span", {class: "ebm-chip", text: n})),
            ids.length > Math.min(known.length, 40) ? el("span", {class: "ebm-chip",
                text: known.length ? "+" + (ids.length - Math.min(known.length, 40)) + " aday" : ids.length + " aday"}) : null);
        const templateSelect = el("select", {name: "template", "aria-label": "Hazır mesaj şablonu"});
        const subject = el("input", {type: "text", name: "subject", maxlength: "200", required: true,
            placeholder: "Örn. {{company_name}} | {{position}} başvurunuz hakkında"});
        const body = el("textarea", {name: "body", maxlength: "10000", required: true,
            placeholder: "Merhaba {{first_name}}, …"});
        let lastFocus = body;
        subject.addEventListener("focus", () => { lastFocus = subject; });
        body.addEventListener("focus", () => { lastFocus = body; });
        const vars = el("div", {class: "ebm-row ebm-vars", role: "group", "aria-label": "Kişiselleştirme değişkenleri"},
            el("span", {class: "ebm-note", text: "Değişken ekle:"}),
            VARIABLES.map(([key, label]) => el("button", {type: "button", class: "ebm-btn", title: label,
                onclick: () => insert("{{" + key + "}}")}, "{{" + key + "}}")));
        function insert(text) {
            const target = lastFocus;
            const start = target.selectionStart ?? target.value.length, end = target.selectionEnd ?? start;
            target.value = target.value.slice(0, start) + text + target.value.slice(end);
            target.focus();
            target.setSelectionRange(start + text.length, start + text.length);
        }
        const templateTools = el("div", {class: "ebm-row"});
        function applyTemplate() {
            current = templates.find(t => t.id === templateSelect.value) || null;
            if (current) { subject.value = current.subject; body.value = current.body; }
            drawTemplateTools();
        }
        function drawTemplateTools() {
            templateTools.replaceChildren();
            if (!canEdit) return;
            fill(templateTools,
                el("button", {type: "button", class: "ebm-btn", onclick: () => saveTemplate(true)}, "Yeni şablon olarak kaydet"),
                current ? el("button", {type: "button", class: "ebm-btn", onclick: () => saveTemplate(false)}, "Şablonu güncelle") : null,
                current ? el("button", {type: "button", class: "ebm-btn ebm-danger", onclick: archiveTemplate}, "Şablonu kaldır") : null);
        }
        async function loadTemplates(selectId) {
            const data = await request("ats/message-templates");
            templates = data.templates;
            canEdit = data.can_edit;
            templateSelect.replaceChildren(el("option", {value: "", text: "Şablon seçin (isteğe bağlı)"}),
                ...templates.map(t => el("option", {value: t.id, text: t.name + (t.default ? "" : " · özel")})));
            if (selectId) templateSelect.value = selectId;
            current = templates.find(t => t.id === templateSelect.value) || null;
            drawTemplateTools();
        }
        async function saveTemplate(asNew) {
            const name = asNew ? (window.prompt("Şablon adı:", current ? current.name + " (kopya)" : "") || "").trim()
                : current.name;
            if (!name) return;
            try {
                const payload = {name, subject: subject.value, body: body.value};
                const saved = asNew ? await request("ats/message-templates", "POST", payload)
                    : await request("ats/message-templates/" + encodeURIComponent(current.id), "PUT", payload);
                await loadTemplates(saved.id);
                status.textContent = "Şablon kaydedildi.";
                status.classList.remove("ebm-error");
            } catch (error) { status.textContent = error.message; status.classList.add("ebm-error"); }
        }
        async function archiveTemplate() {
            if (!current || !window.confirm("“" + current.name + "” şablonu listeden kaldırılsın mı? Geçmiş gönderimler etkilenmez.")) return;
            try {
                await request("ats/message-templates/" + encodeURIComponent(current.id), "DELETE");
                await loadTemplates("");
                status.textContent = "Şablon kaldırıldı.";
            } catch (error) { status.textContent = error.message; status.classList.add("ebm-error"); }
        }
        templateSelect.addEventListener("change", applyTemplate);
        const previewButton = el("button", {type: "button", class: "ebm-btn ebm-primary"}, "Ön izle ve devam et");
        function compose() {
            m.setTitle("Toplu Mesaj Gönder");
            fill(m.body,
                el("div", {}, el("p", {class: "ebm-note", text: "Seçilen adaylar (" + ids.length + ")"}), chips),
                el("label", {}, "Hazır mesaj şablonu", templateSelect), templateTools,
                el("label", {}, "E-posta konusu", subject),
                el("label", {}, "Mesaj içeriği", body), vars,
                el("p", {class: "ebm-note", text: "Her adaya ayrı ve kişiselleştirilmiş e-posta gönderilir; adaylar birbirini görmez " +
                    "(CC/BCC kullanılmaz). Mesaj gönderimi adayın değerlendirme durumunu değiştirmez."}), status);
            m.foot.replaceChildren(el("button", {type: "button", class: "ebm-btn", onclick: () => m.close()}, "Vazgeç"), previewButton);
        }
        previewButton.addEventListener("click", async () => {
            if (!subject.value.trim() || !body.value.trim()) {
                status.textContent = "E-posta konusu ve mesaj içeriği zorunludur.";
                status.classList.add("ebm-error");
                (subject.value.trim() ? body : subject).focus();
                return;
            }
            previewButton.disabled = true;
            status.textContent = "Ön izleme hazırlanıyor…";
            status.classList.remove("ebm-error");
            try {
                const data = await request("ats/bulk-messages/preview", "POST",
                    {application_ids: ids, subject: subject.value, body: body.value});
                showPreview(data);
            } catch (error) { status.textContent = error.message; status.classList.add("ebm-error"); }
            finally { previewButton.disabled = false; }
        });

        let key = null, keyFor = "";
        function showPreview(data) {
            m.setTitle("Ön izleme ve gönderim onayı");
            const c = data.counts;
            const sampleBox = el("div");
            const samplePick = el("select", {"aria-label": "Ön izlenecek aday"},
                data.samples.map((s, i) => el("option", {value: String(i), text: s.name + " · " + (s.email || "")})));
            const drawSample = () => {
                const s = data.samples[Number(samplePick.value || 0)];
                sampleBox.replaceChildren(s ? el("div", {class: "ebm-preview"},
                    el("h4", {text: "Konu: " + s.subject}), el("p", {class: "ebm-note", text: "Alıcı: " + (s.email || "—")}),
                    document.createTextNode(s.body)) : el("p", {class: "ebm-note", text: "Gönderilebilecek aday yok."}));
            };
            samplePick.addEventListener("change", drawSample);
            drawSample();
            const confirmBox = el("input", {type: "checkbox", class: "ebm-check", id: "ebm-confirm"});
            const sendButton = el("button", {type: "button", class: "ebm-btn ebm-primary", disabled: true},
                c.sendable + " adaya gönder");
            confirmBox.addEventListener("change", () => { sendButton.disabled = !confirmBox.checked || !c.sendable; });
            const problems = data.recipients.filter(r => r.status !== "queued");
            const sendStatus = el("p", {class: "ebm-note", role: "status"});
            fill(m.body,
                el("div", {class: "ebm-stats"},
                    stat(c.total, "Seçilen"), stat(c.sendable, "Gönderilecek"),
                    stat(c.invalid_email, "Geçersiz e-posta"), stat(c.duplicate, "Mükerrer")),
                problems.length ? el("div", {}, el("h4", {text: "Gönderilmeyecek adaylar"}),
                    table(["Aday", "E-posta", "Durum", "Neden"], problems.map(r => [r.name, r.email || "—",
                        pill(r.status === "invalid_email" ? "invalid_email" : "duplicate",
                            r.status === "invalid_email" ? "Geçersiz e-posta" : "Mükerrer"), r.reason || "—"]))) : null,
                data.samples.length > 1 ? el("label", {}, "Kişiselleştirilmiş ön izleme", samplePick)
                    : el("h4", {text: "Kişiselleştirilmiş ön izleme"}),
                sampleBox,
                el("label", {class: "ebm-row", for: "ebm-confirm", style: "display:flex;font-weight:600"}, confirmBox,
                    " " + c.sendable + " adaya ayrı ayrı, kişiselleştirilmiş e-posta gönderilmesini onaylıyorum."),
                sendStatus);
            m.foot.replaceChildren(el("button", {type: "button", class: "ebm-btn", onclick: compose}, "← Düzenle"), sendButton);
            sendButton.addEventListener("click", async () => {
                sendButton.disabled = true;
                const fingerprint = JSON.stringify([ids, subject.value, body.value]);
                if (!key || keyFor !== fingerprint) { key = newKey(); keyFor = fingerprint; }
                sendStatus.textContent = "Gönderim kuyruğa alınıyor…";
                try {
                    const result = await request("ats/bulk-messages", "POST", {application_ids: ids, subject: subject.value,
                        body: body.value, template_id: current ? current.id : null, idempotency_key: key, confirm: true});
                    options.onSent?.(result);
                    showCampaign(m, result.campaign.id, result);
                } catch (error) {
                    sendStatus.textContent = error.message;
                    sendStatus.classList.add("ebm-error");
                    sendButton.disabled = !confirmBox.checked;
                }
            });
            m.heading.focus();
        }
        compose();
        try { await loadTemplates(""); }
        catch (error) { status.textContent = "Şablonlar yüklenemedi: " + error.message; status.classList.add("ebm-error"); }
        subject.focus();
    }

    function stat(value, label) {
        return el("div", {class: "ebm-stat"}, el("b", {text: String(value ?? 0)}), el("span", {text: label}));
    }

    // ------------------------------------------------------------------ gönderim sonuçları
    function showCampaign(m, campaignId, initial) {
        m.setTitle("Toplu gönderim sonucu");
        let timer = null, alive = true;
        m.onClose(() => { alive = false; clearTimeout(timer); });
        const box = el("div", {class: "ebm-body", style: "padding:0"});
        m.body.replaceChildren(box);
        m.foot.replaceChildren(el("button", {type: "button", class: "ebm-btn ebm-primary", onclick: () => m.close()}, "Kapat"));
        async function draw(data) {
            const s = data.summary;
            const failed = data.recipients.filter(r => r.status === "failed").length;
            const unconfirmed = data.recipients.filter(r => r.status === "unconfirmed").length;
            const actions = el("div", {class: "ebm-row"});
            const note = el("p", {class: "ebm-note", role: "status"});
            if (failed) actions.append(el("button", {type: "button", class: "ebm-btn", onclick: async e => {
                e.currentTarget.disabled = true;
                try { draw(await request("ats/bulk-messages/" + encodeURIComponent(campaignId) + "/retry", "POST", {})); }
                catch (error) { note.textContent = error.message; }
            }}, "Başarısız " + failed + " gönderimi yeniden dene"));
            if (unconfirmed) actions.append(el("button", {type: "button", class: "ebm-btn ebm-danger", onclick: async e => {
                if (!window.confirm("Bu iletiler adaya ulaşmış olabilir. Yeniden göndermek mükerrer e-postaya yol açabilir. Devam edilsin mi?")) return;
                e.currentTarget.disabled = true;
                try { draw(await request("ats/bulk-messages/" + encodeURIComponent(campaignId) + "/retry", "POST",
                    {include_unconfirmed: true})); }
                catch (error) { note.textContent = error.message; }
            }}, "Doğrulanamayan " + unconfirmed + " gönderimi yeniden dene"));
            fill(box,
                el("p", {class: "ebm-note", text: "Konu: " + data.campaign.subject + " · " + when(data.campaign.created_at)}),
                el("div", {class: "ebm-stats"}, stat(s.total, "Toplam aday"), stat(s.success, "Başarılı"),
                    stat(s.failed, "Başarısız"), stat(s.pending, "Bekleyen"), stat(s.skipped, "Atlanan (mükerrer)"),
                    stat(s.delivered, "Teslimi doğrulanan")),
                el("p", {class: "ebm-note", text: "“Başarılı”, Brevo'nun iletiyi kabul ettiğini gösterir. “Teslim edildi” yalnızca " +
                    "sağlayıcı teslimi doğruladığında görünür. Bu pencereyi kapatabilirsiniz; gönderim sunucuda devam eder."}),
                actions, note,
                table(["Aday", "E-posta", "Durum", "Açıklama", "Güncelleme"], data.recipients.map(r => [r.name || "—",
                    r.recipient || "—", pill(r.status, r.status_label), r.error_message || "—", when(r.updated_at)])));
            clearTimeout(timer);
            if (alive && s.pending > 0) timer = setTimeout(refresh, 3000);
        }
        async function refresh() {
            try { await draw(await request("ats/bulk-messages/" + encodeURIComponent(campaignId))); }
            catch (error) { box.prepend(el("p", {class: "ebm-error", text: error.message})); }
        }
        if (initial?.recipients) draw(initial); else refresh();
    }

    async function openCampaigns() {
        const m = modal("Toplu gönderim sonuçları");
        m.foot.replaceChildren(el("button", {type: "button", class: "ebm-btn ebm-primary", onclick: () => m.close()}, "Kapat"));
        m.body.replaceChildren(el("p", {class: "ebm-note", text: "Yükleniyor…"}));
        try {
            const data = await request("ats/bulk-messages");
            m.body.replaceChildren(data.campaigns.length ? table(["Tarih", "Gönderen", "Konu", "Toplam", "Başarılı",
                "Başarısız", "Bekleyen", ""], data.campaigns.map(c => [when(c.campaign.created_at),
                c.campaign.sender_name || "—", c.campaign.subject, String(c.summary.total), String(c.summary.success),
                String(c.summary.failed), String(c.summary.pending),
                el("button", {type: "button", class: "ebm-btn", onclick: () => showCampaign(m, c.campaign.id)}, "Ayrıntı")]))
                : el("p", {class: "ebm-note", text: "Henüz toplu gönderim yok."}));
        } catch (error) { m.body.replaceChildren(el("p", {class: "ebm-error", text: error.message})); }
    }

    // ------------------------------------------------------------------ iletişim geçmişi
    function historyCard(applicationId, options = {}) {
        injectStyle();
        const card = el("section", {class: (options.className || "saas-panel") + " ebm-history",
            "aria-label": "İletişim Geçmişi"});
        const load = async () => {
            card.replaceChildren(el("h4", {text: "İletişim Geçmişi"}), el("p", {class: "ebm-note", text: "Yükleniyor…"}));
            try {
                const data = await request("ats/applications/" + encodeURIComponent(applicationId) + "/communications");
                const items = data.messages.map(msg => el("details", {},
                    el("summary", {}, when(msg.created_at) + " · " + msg.subject + " · ", pill(msg.status, msg.status_label)),
                    table(["Gönderen İK kullanıcısı", "Gönderim", "Durum", "Brevo mesaj kimliği", "Hata"],
                        [[msg.sender_name || ("Kullanıcı #" + msg.sent_by), when(msg.sent_at || msg.created_at),
                          pill(msg.status, msg.status_label), msg.provider_message_id || "—", msg.error_message || "—"]]),
                    el("div", {class: "ebm-preview"}, el("h4", {text: "Konu: " + msg.subject}),
                        el("p", {class: "ebm-note", text: "Alıcı: " + (msg.recipient || "—")}), document.createTextNode(msg.body))));
                fill(card, el("h4", {text: "İletişim Geçmişi"}),
                    items.length ? el("div", {}, items) : el("p", {class: "ebm-note", text: "Bu adaya henüz toplu mesaj gönderilmedi."}),
                    data.automated.length ? el("div", {}, el("p", {class: "ebm-note", text: "Otomatik süreç bildirimleri"}),
                        table(["Bildirim", "Durum", "Deneme", "Tarih"], data.automated.map(a => [a.subject,
                            pill(a.status, a.status_label), String(a.attempts), when(a.created_at)]))) : null,
                    el("p", {class: "ebm-note", text: data.note}),
                    el("button", {type: "button", class: "ebm-btn", onclick: load}, "Yenile"));
            } catch (error) {
                card.replaceChildren(el("h4", {text: "İletişim Geçmişi"}), el("p", {class: "ebm-error", text: error.message}));
            }
        };
        load();
        return card;
    }

    window.ErnasaBulk = {selection, openComposer, historyCard, openCampaigns};
})();
