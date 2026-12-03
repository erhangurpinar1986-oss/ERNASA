'use strict';
(() => {
  const token = location.pathname.split('/').filter(Boolean)[1];
  const api = `/api/aday/${token}`;
  const app = document.getElementById('app');
  let data = null, view = {name: 'panel'}, activeCase = 'A', timer = null, poll = null, notice = null;

  // ------------------------------------------------------------------ yardımcılar
  const show = (...nodes) => app.replaceChildren(...nodes.flat().filter(n => n !== null && n !== undefined && n !== false));
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'text') el.textContent = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return el;
  }
  const fmt = iso => iso ? new Date(iso).toLocaleString('tr-TR', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'}) : '';
  const mmss = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;

  async function call(path, body) {
    const opts = body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
    const res = await fetch(api + path, opts);
    const json = await res.json().catch(() => ({error: 'Sunucuya ulaşılamadı.'}));
    if (!res.ok) throw new Error(json.error || 'İşlem tamamlanamadı.');
    return json;
  }
  async function load() {
    try { data = await call('/durum'); render(); }
    catch (e) { show(h('div', {class: 'notice err', text: e.message})); }
  }
  function say(text, kind) { notice = {text, kind}; }
  function noticeEl() {
    if (!notice) return null;
    const el = h('div', {class: `notice ${notice.kind || ''}`, role: 'status', text: notice.text});
    notice = null; return el;
  }

  // ------------------------------------------------------------------ panel
  function render() {
    clearInterval(timer); timer = null;
    if (view.name === 'module') return renderModule();
    if (view.name === 'sim') return renderSim();
    renderPanel();
  }

  function renderPanel() {
    const done = data.modules.filter(m => m.completed).length;
    const sim = data.simulation;
    const pct = Math.round(100 * done / data.modules.length);
    const bar = h('div', {class: 'progress', role: 'progressbar', 'aria-valuenow': pct, 'aria-valuemin': 0, 'aria-valuemax': 100}, h('span'));
    bar.firstChild.style.width = pct + '%';
    const modules = h('div', {class: 'grid g4'}, data.modules.map((m, i) => h('div', {class: 'card'},
      h('div', {class: 'row'}, h('span', {class: `pill ${m.completed ? 'ok' : 'wait'}`, text: m.completed ? 'Tamamlandı' : 'Devam ediyor'})),
      h('h3', {text: `${i + 1}. ${m.title}`}),
      h('ul', {class: 'steps'},
        h('li', {class: m.listened ? 'done' : '', text: 'Sesli anlatım'}),
        h('li', {class: m.summary_read ? 'done' : '', text: 'Yazılı özet'}),
        h('li', {class: m.quiz_submitted ? 'done' : '', text: m.quiz_submitted ? `Mini sınav · ${m.quiz_score}/100` : 'Mini sınav'})),
      h('p', {}, h('button', {class: m.completed ? 'secondary' : '', onclick: () => { view = {name: 'module', id: m.id}; load(); }},
        m.completed ? 'Modülü incele' : 'Modüle git')))));

    let simCard;
    if (!data.training_complete) {
      simCard = h('div', {class: 'card'}, h('h2', {text: 'WORKSIM satış simülasyonu'}),
        h('p', {class: 'notice', text: `Kilitli: dört eğitim modülünü tamamladığınızda açılır (${done}/4 tamamlandı).`}));
    } else if (!sim) {
      simCard = h('div', {class: 'card'}, h('h2', {text: 'WORKSIM satış simülasyonu'}),
        h('p', {text: `Eğitim tamamlandı. Simülasyonda ${data.case_count} sanal müşteri vakası paralel olarak gelir. Toplam süre ${data.simulation_minutes} dakikadır ve başlatıldıktan sonra durdurulamaz.`}),
        h('ul', {class: 'tight'},
          h('li', {text: 'Her vakada: mesajları incele → ihtiyacı yaz → paketi seç → teklif hazırla → fiyat itirazını yanıtla → kapanış aksiyonu.'}),
          h('li', {text: 'Paket ve fiyatlar ERNASA CONTROL kataloğundan gelir; indirim veya özel fiyat yetkiniz yoktur.'}),
          h('li', {text: 'Vakaların hedef kapanış saatleri ve itirazlara dönüş süreniz değerlendirilir.'})),
        h('button', {onclick: startSim}, 'Simülasyonu başlat'));
    } else {
      simCard = h('div', {class: 'card'}, h('div', {class: 'case-head'}, h('h2', {text: 'WORKSIM görevleri'}),
        h('span', {class: `pill ${sim.finished ? 'ok' : 'warn'}`, text: sim.finished ? 'Tamamlandı' : `Devam ediyor · kalan ${mmss(sim.remaining_seconds)}`})),
        h('div', {class: 'grid g3'}, sim.cases.map(c => h('div', {},
          h('h3', {text: `Vaka ${c.id} · ${c.company}`}),
          h('ul', {class: 'steps'}, Object.entries(sim.step_labels).map(([k, label]) =>
            h('li', {class: c.done.includes(k) ? 'done' : (c.next_step === k ? 'now' : ''), text: label})))))),
        !sim.finished ? h('p', {}, h('button', {onclick: () => { view = {name: 'sim'}; render(); }}, 'Simülasyona dön')) : null);
    }

    const fb = data.feedback ? h('div', {class: 'card'}, h('h2', {text: 'Geri bildirim'}),
      h('div', {class: 'grid g4'}, Object.values(data.feedback.competencies).map(c => h('div', {}, h('h3', {text: c.label}), h('p', {class: 'small', text: c.summary})))),
      data.feedback.cases.map(c => h('div', {}, h('h3', {text: `Vaka ${c.id} · ${c.company}`}),
        h('p', {class: 'small muted', text: `Seçiminiz: ${c.chosen_plan || '—'} · Uygun paket: ${c.correct_plan}`}),
        c.strengths.length ? h('ul', {class: 'tight ok'}, c.strengths.map(s => h('li', {text: s}))) : null,
        c.gaps.length ? h('ul', {class: 'tight'}, c.gaps.map(s => h('li', {text: s}))) : null)))
      : h('div', {class: 'card'}, h('h2', {text: 'Geri bildirim'}), h('p', {class: 'muted', text: 'Sınav geri bildirimleri her modülün sonunda, simülasyon geri bildirimi simülasyon tamamlanınca burada görünür.'}));

    show(
      h('h1', {text: `Merhaba ${data.name}`}),
      h('p', {class: 'lead', text: `${data.cohort} · Eğitim ve WORKSIM kontrol paneliniz`}),
      noticeEl(),
      h('div', {class: 'card'}, h('div', {class: 'case-head'}, h('h2', {text: 'İlerleme durumu'}), h('strong', {text: `${done}/4 modül`})), bar,
        h('p', {class: 'small muted', text: 'Her modül: sesli anlatım → yazılı özet → mini sınav (tek deneme). Dört modül bitmeden WORKSIM açılmaz.'})),
      modules, simCard, fb);
    if (sim && !sim.finished) startTicker();
  }

  // ------------------------------------------------------------------ modül
  let speaking = false;
  async function renderModule() {
    const mod = await call(`/modul/${view.id}`).catch(e => { say(e.message, 'err'); view = {name: 'panel'}; render(); });
    if (!mod) return;
    const prog = data.modules.find(m => m.id === mod.id);
    const back = h('button', {class: 'secondary', onclick: () => { stopSpeech(); view = {name: 'panel'}; load(); }}, '← Panele dön');

    const transcript = h('details', {}, h('summary', {text: 'Anlatım metnini göster'}), h('p', {text: mod.narration}));
    const status = h('p', {class: 'small muted'});
    const voiceOk = 'speechSynthesis' in window;
    const play = h('button', {disabled: !voiceOk, onclick: () => speak(mod.narration, status, mod.id)}, '▶ Dinle');
    const stop = h('button', {class: 'secondary', disabled: !voiceOk, onclick: () => { stopSpeech(); status.textContent = 'Durduruldu.'; }}, '■ Durdur');
    const doneListen = h('button', {class: 'secondary', disabled: prog.listened, onclick: () => mark(mod.id, 'listened')},
      prog.listened ? '✓ Anlatım tamamlandı' : 'Anlatımı dinledim / okudum');
    if (!voiceOk) status.textContent = 'Tarayıcınız sesli okumayı desteklemiyor; anlatım metnini okuyup işaretleyin.';

    const summary = h('div', {class: 'card'}, h('h2', {text: 'Yazılı özet'}), h('ul', {}, mod.summary.map(s => h('li', {text: s}))),
      h('button', {class: 'secondary', disabled: !prog.listened || prog.summary_read, onclick: () => mark(mod.id, 'summary_read')},
        prog.summary_read ? '✓ Özet okundu' : 'Özeti okudum'));

    let quiz;
    if (prog.quiz_submitted) {
      const r = prog.quiz_result;
      quiz = h('div', {class: 'card'}, h('h2', {text: `Mini sınav sonucu: ${r.score}/100 (${r.correct}/${r.total})`}),
        r.detail.map(d => h('div', {class: 'small'}, h('p', {}, h('strong', {class: d.correct ? 'ok' : 'bad', text: d.correct ? '✓ ' : '✗ '}), d.text),
          !d.correct ? h('p', {class: 'muted', text: `Doğru cevap: ${d.answer}`}) : null, h('p', {class: 'muted', text: d.why}))));
    } else {
      const form = h('form', {class: 'quiz'}, mod.quiz.map((q, i) => h('fieldset', {},
        h('legend', {text: `${i + 1}. ${q.text}`}),
        q.options.map(o => h('label', {}, h('input', {type: 'radio', name: q.id, value: o.key, required: true}), o.text)))));
      const submit = h('button', {type: 'submit', disabled: !(prog.listened && prog.summary_read)}, 'Sınavı gönder (tek deneme)');
      form.append(submit);
      form.addEventListener('submit', async ev => {
        ev.preventDefault();
        const answers = {};
        for (const q of mod.quiz) { const c = form.querySelector(`input[name="${q.id}"]:checked`); if (c) answers[q.id] = Number(c.value); }
        if (Object.keys(answers).length < mod.quiz.length && !confirm('Boş bıraktığınız sorular yanlış sayılır. Göndermek istiyor musunuz?')) return;
        submit.disabled = true;
        try { const r = await call(`/modul/${mod.id}/sinav`, {answers}); say(`Sınav puanınız: ${r.score}/100`, 'good'); await load(); }
        catch (e) { say(e.message, 'err'); submit.disabled = false; render(); }
      });
      quiz = h('div', {class: 'card'}, h('h2', {text: `Mini sınav · ${mod.quiz.length} soru`}),
        !(prog.listened && prog.summary_read) ? h('p', {class: 'notice', text: 'Sınav, sesli anlatım ve özet tamamlandıktan sonra açılır.'}) : null, form);
    }
    show(back, h('h1', {text: mod.title}), h('p', {class: 'lead', text: `Yaklaşık ${mod.minutes} dakika`}), noticeEl(),
      h('div', {class: 'card'}, h('h2', {text: 'Sesli anlatım'}), h('div', {class: 'row'}, play, stop, doneListen), status, transcript),
      summary, quiz);
  }
  function stopSpeech() { if ('speechSynthesis' in window) speechSynthesis.cancel(); speaking = false; }
  function speak(text, status, moduleId) {
    stopSpeech();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'tr-TR'; u.rate = 1;
    const voice = speechSynthesis.getVoices().find(v => v.lang && v.lang.toLowerCase().startsWith('tr'));
    if (voice) u.voice = voice; else status.textContent = 'Türkçe ses bulunamadı; tarayıcının varsayılan sesi kullanılıyor. Metni de okuyabilirsiniz.';
    u.onstart = () => { speaking = true; if (voice) status.textContent = 'Anlatım oynatılıyor…'; };
    u.onend = () => { if (speaking) { speaking = false; status.textContent = 'Anlatım bitti.'; mark(moduleId, 'listened', true); } };
    speechSynthesis.speak(u);
  }
  async function mark(moduleId, what, quiet) {
    try { await call(`/modul/${moduleId}/isaret`, {what}); if (!quiet) say(what === 'listened' ? 'Anlatım tamamlandı olarak işaretlendi.' : 'Özet okundu olarak işaretlendi.', 'good'); await load(); }
    catch (e) { say(e.message, 'err'); render(); }
  }

  // ------------------------------------------------------------------ simülasyon
  async function startSim() {
    if (!confirm(`Simülasyon ${data.simulation_minutes} dakika sürer ve durdurulamaz. Başlatılsın mı?`)) return;
    try { data = await call('/simulasyon/baslat', {}); view = {name: 'sim'}; render(); }
    catch (e) { say(e.message, 'err'); render(); }
  }
  async function act(caseId, action, payload) {
    try { data = await call(`/simulasyon/${caseId}/${action}`, payload || {}); render(); return true; }
    catch (e) { say(e.message, 'err'); render(); return false; }
  }
  function startTicker() {
    const el = document.getElementById('clock');
    let left = data.simulation.remaining_seconds;
    timer = setInterval(() => {
      left = Math.max(0, left - 1);
      if (el) el.textContent = mmss(left);
      if (left === 0) { clearInterval(timer); load(); }
    }, 1000);
  }

  function renderSim() {
    const sim = data.simulation;
    if (!sim) { view = {name: 'panel'}; return render(); }
    if (sim.finished) { say('Simülasyon tamamlandı. Geri bildiriminiz panelde.', 'good'); view = {name: 'panel'}; return render(); }
    const tabs = h('div', {class: 'tabs', role: 'tablist'}, sim.cases.map(c => h('button', {role: 'tab', 'aria-selected': String(c.id === activeCase),
      onclick: () => { activeCase = c.id; render(); }},
      `Vaka ${c.id} · ${c.company}`, ' ', h('span', {class: `pill ${!c.arrived ? 'wait' : c.next_step ? 'warn' : 'ok'}`,
        text: !c.arrived ? `${fmt(c.arrives_at)}` : c.next_step ? 'açık' : 'kapandı'}))));
    const c = sim.cases.find(x => x.id === activeCase);
    show(
      h('div', {class: 'row noprint'}, h('button', {class: 'secondary', onclick: () => { view = {name: 'panel'}; load(); }}, '← Panele dön')),
      h('div', {class: 'case-head'}, h('h1', {text: 'WORKSIM satış simülasyonu'}),
        h('div', {class: 'card metric'}, h('small', {text: 'Kalan süre'}), h('strong', {id: 'clock', text: mmss(sim.remaining_seconds)}))),
      h('p', {class: 'lead', text: 'Üç müşteri paralel ilerler; aralarında geçiş yapabilirsiniz. Fiyatlar CONTROL kataloğundandır; indirim/özel fiyat yetkiniz yoktur.'}),
      noticeEl(), tabs, caseView(sim, c));
    startTicker();
  }

  function caseView(sim, c) {
    if (!c.arrived) return h('div', {class: 'card'}, h('p', {text: `Bu müşterinin ilk mesajı ${fmt(c.arrives_at)} saatinde gelecek.`}));
    const chat = h('div', {class: 'chat'}, c.messages.map(m => h('div', {class: `msg ${m.from}`},
      h('strong', {text: m.from === 'customer' ? `${c.contact} (${c.role})` : 'Siz'}), '\n', m.text, h('time', {text: fmt(m.at)}))));
    const info = h('div', {class: 'card'},
      h('div', {class: 'case-head'}, h('h2', {text: `${c.company}`}), h('span', {class: 'pill warn', text: `Hedef kapanış: ${fmt(c.deadline_at)}`})),
      h('p', {class: 'small muted', text: `${c.contact} · ${c.role} · ${c.status}`}),
      h('ul', {class: 'steps'}, Object.entries(sim.step_labels).map(([k, label]) =>
        h('li', {class: c.done.includes(k) ? 'done' : (c.next_step === k ? 'now' : ''), text: label}))));
    setTimeout(() => { chat.scrollTop = chat.scrollHeight; }, 0);
    return h('div', {class: 'grid g3'}, h('div', {class: 'card'}, h('h2', {text: 'Yazışma'}), chat), h('div', {}, info, actionPanel(sim, c)));
  }

  function field(label, el) { return h('label', {}, label, el); }
  function counter(area) { const s = h('small', {class: 'muted'}); const upd = () => { s.textContent = `${area.value.length} karakter`; }; area.addEventListener('input', upd); upd(); return s; }

  function actionPanel(sim, c) {
    const step = c.next_step;
    const box = h('div', {class: 'card'}, h('h2', {text: step ? sim.step_labels[step] : 'Vaka kapandı'}));
    if (!step) { box.append(h('p', {class: 'ok', text: 'Bu vakadaki tüm adımları tamamladınız.'})); return box; }
    if (step === 'open') {
      box.append(h('p', {text: 'Müşterinin mesajını dikkatle okuyun. Eksik bilgileri paket seçmeden önce en fazla 3 keşif sorusuyla netleştirebilirsiniz.'}),
        h('button', {onclick: () => act(c.id, 'open')}, 'Mesajları inceledim'));
      return box;
    }
    if (c.questions_left > 0 && ['need', 'package'].includes(step)) {
      const q = h('input', {maxlength: 400, placeholder: 'Örn. Sistemi kaç kişi kullanacak?'});
      box.append(h('div', {class: 'offer'}, h('strong', {text: `Keşif sorusu (kalan ${c.questions_left})`}), field('', q),
        h('button', {class: 'secondary', onclick: () => act(c.id, 'question', {text: q.value})}, 'Müşteriye sor')), h('br'));
    }
    if (step === 'need') {
      const t = h('textarea', {maxlength: 1500, placeholder: 'Müşterinin sorunu, sayıları (aday/katılımcı, pozisyon, kullanıcı), takvimi ve karar süreci…'});
      box.append(field('İhtiyaç analizi (CRM notu)', t), counter(t), h('p', {}, h('button', {onclick: () => act(c.id, 'need', {text: t.value})}, 'İhtiyacı kaydet')));
    } else if (step === 'package') {
      const products = data.catalog.products;
      const prod = h('select', {}, products.map(p => h('option', {value: p.id, text: p.label})));
      const plan = h('select');
      const limits = h('p', {class: 'small muted'});
      const fill = () => {
        const p = products.find(x => x.id === prod.value);
        plan.replaceChildren(...p.plans.map(r => h('option', {value: r.plan, text: `${r.plan} · ${r.monthly_text}/ay`})));
        showLimits();
      };
      const showLimits = () => { const p = products.find(x => x.id === prod.value).plans.find(r => r.plan === plan.value); limits.textContent = p ? `${p.plan}: ${p.limits} (KDV hariç)` : ''; };
      prod.addEventListener('change', fill); plan.addEventListener('change', showLimits); fill();
      const opp = h('select', {}, Object.entries(data.catalog.opportunity_types).map(([k, v]) => h('option', {value: k, text: v})));
      box.append(field('Ürün', prod), field('Paket (CONTROL kataloğu)', plan), limits, field('Sales Hub fırsat türü', opp),
        h('button', {onclick: () => act(c.id, 'package', {product: prod.value, plan: plan.value, opportunity_type: opp.value})}, 'Seçimi kaydet'));
    } else if (step === 'offer') {
      const t = h('textarea', {maxlength: 2000, placeholder: 'Müşteriye teklif mesajınız: ihtiyacı nasıl karşıladığınızı, paketi ve sonraki adımı yazın.'});
      box.append(h('p', {class: 'small muted', text: 'Fiyat satırı katalogdan otomatik eklenir ve değiştirilemez; teklif CONTROL onayına gidecek bir taslaktır.'}),
        field('Teklif mesajı', t), counter(t), h('button', {onclick: () => act(c.id, 'offer', {text: t.value})}, 'Teklifi gönder'));
    } else if (step === 'objection_reply') {
      const t = h('textarea', {maxlength: 2000, placeholder: 'Dinle → kabul et → keşfet → yanıtla. Yetkiniz dışındaki konularda söz vermeyin.'});
      box.append(c.offer ? h('div', {class: 'offer'}, h('strong', {text: 'Teklif taslağınız: '}), `${c.offer.product} ${c.offer.plan} — ${c.offer.monthly_text}/ay. `, c.offer.approval_note) : null,
        field('Fiyat itirazına yanıtınız', t), counter(t), h('button', {onclick: () => act(c.id, 'objection_reply', {text: t.value})}, 'Yanıtı gönder'));
    } else if (step === 'closing') {
      const a = h('select', {}, Object.entries(sim.closing_actions).map(([k, v]) => h('option', {value: k, text: v})));
      const d = h('input', {type: 'datetime-local'});
      const t = h('textarea', {maxlength: 1200, placeholder: 'Müşteriye kapanış mesajınız ve net sonraki adım…'});
      box.append(field('Kapanış aksiyonu', a), field('Sonraki adım tarihi ve saati', d), field('Müşteriye mesaj / CRM notu', t), counter(t),
        h('button', {onclick: () => act(c.id, 'closing', {action: a.value, due: d.value, text: t.value})}, 'Kapanışı kaydet'));
    }
    return box;
  }

  // Yeni vaka mesajları için periyodik yenileme (yalnız simülasyon ekranında, yazı alanı boşken).
  poll = setInterval(() => {
    if (view.name !== 'sim' || !data || !data.simulation || data.simulation.finished) return;
    const typing = [...document.querySelectorAll('textarea,input')].some(el => el.value && el.type !== 'radio');
    if (!typing) load();
  }, 30000);
  load();
})();
