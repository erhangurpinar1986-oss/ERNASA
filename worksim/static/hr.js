'use strict';
(() => {
  const app = document.getElementById('app');
  const logoutBtn = document.getElementById('logout');
  let csrf = null, data = null, notice = null, detailId = null;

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
  const fmt = iso => iso ? new Date(iso).toLocaleString('tr-TR', {day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit'}) : '—';
  async function call(path, body) {
    const opts = body === undefined ? {credentials: 'same-origin'} :
      {method: 'POST', credentials: 'same-origin', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf || ''}, body: JSON.stringify(body)};
    const res = await fetch(path, opts);
    const json = await res.json().catch(() => ({error: 'Sunucuya ulaşılamadı.'}));
    if (res.status === 401) { csrf = null; }
    if (!res.ok) throw new Error(json.error || 'İşlem tamamlanamadı.');
    return json;
  }
  function noticeEl() { if (!notice) return null; const el = h('div', {class: `notice ${notice.kind || ''}`, role: 'status'}, notice.text, notice.extra || ''); notice = null; return el; }

  async function boot() {
    const s = await call('/api/ik/oturum');
    csrf = s.csrf;
    if (!s.authenticated) return renderLogin(s);
    logoutBtn.classList.remove('hidden');
    await refresh();
  }
  async function refresh() {
    try { data = await call('/api/ik/adaylar'); detailId ? renderDetail(detailId) : renderList(); }
    catch (e) { if (!csrf) return boot(); notice = {text: e.message, kind: 'err'}; renderList(); }
  }

  function renderLogin(s) {
    const pw = h('input', {type: 'password', autocomplete: 'current-password', required: true});
    const form = h('form', {class: 'card'}, h('h2', {text: 'İK girişi'}),
      !s.login_enabled ? h('p', {class: 'notice err', text: 'Giriş yapılandırılmadı: sunucuda WORKSIM_HR_PASSWORD (en az 12 karakter) tanımlanmalı.'}) : null,
      h('label', {}, 'Pilot İK parolası', pw), h('button', {type: 'submit', disabled: !s.login_enabled}, 'Giriş yap'));
    form.addEventListener('submit', async ev => {
      ev.preventDefault();
      try { const r = await call('/api/ik/giris', {password: pw.value}); csrf = r.csrf; logoutBtn.classList.remove('hidden'); await refresh(); }
      catch (e) { notice = {text: e.message, kind: 'err'}; renderLogin(s); }
    });
    show(h('h1', {text: 'WORKSIM pilot paneli'}), noticeEl(), form);
  }
  logoutBtn.addEventListener('click', async () => { await call('/api/ik/cikis', {}).catch(() => {}); csrf = null; logoutBtn.classList.add('hidden'); boot(); });

  // ------------------------------------------------------------------ liste
  function stagePill(ok, text) { return h('span', {class: `pill ${ok ? 'ok' : 'wait'}`, text}); }

  function renderList() {
    detailId = null;
    const sum = data ? data.summary : {total: 0};
    const stages = data ? data.stage_plan : [];
    const cards = h('div', {class: 'grid g4'}, stages.map(s => h('div', {class: 'card metric'},
      h('small', {text: s.label}), h('strong', {text: `${sum[s.id] || 0}/${sum.total}`}), h('small', {text: s.window}))));
    const plan = h('div', {class: 'card'}, h('h2', {text: '5–6 Aralık test aşamaları'}),
      h('table', {}, h('thead', {}, h('tr', {}, ['Aşama', 'Zaman penceresi', 'Kabul ölçütü', 'Durum'].map(t => h('th', {text: t})))),
        h('tbody', {}, stages.map(s => h('tr', {}, h('td', {text: s.label}), h('td', {text: s.window}), h('td', {text: s.check}),
          h('td', {}, stagePill(sum.total > 0 && sum[s.id] === sum.total, `${sum[s.id] || 0}/${sum.total}`)))))));

    const name = h('input', {required: true, maxlength: 120});
    const email = h('input', {type: 'email', maxlength: 200});
    const cohort = h('input', {value: 'Pilot 5–6 Aralık 2026', maxlength: 80});
    const form = h('form', {class: 'card'}, h('h2', {text: 'Pilot adaya atama'}),
      h('p', {class: 'small muted', text: 'Atama yalnız bu pilot ortamında kayıt oluşturur; canlı aday veritabanına yazılmaz ve e-posta gönderilmez. Oluşan kişisel bağlantıyı adaya siz iletin.'}),
      h('div', {class: 'grid g3'}, h('label', {}, 'Aday adı soyadı', name), h('label', {}, 'E-posta (isteğe bağlı)', email), h('label', {}, 'Kohort', cohort)),
      h('button', {type: 'submit'}, 'Eğitim + WORKSIM ata'));
    form.addEventListener('submit', async ev => {
      ev.preventDefault();
      try {
        const r = await call('/api/ik/atama', {name: name.value, email: email.value, cohort: cohort.value});
        const url = location.origin + r.link;
        const copy = h('button', {class: 'secondary', type: 'button', onclick: () => navigator.clipboard.writeText(url).then(() => { copy.textContent = 'Kopyalandı ✓'; })}, 'Bağlantıyı kopyala');
        notice = {kind: 'good', text: `Atandı. Kişisel bağlantı (yalnız şimdi gösterilir): `, extra: h('span', {}, h('code', {text: url}), ' ', copy)};
        await refresh();
      } catch (e) { notice = {text: e.message, kind: 'err'}; renderList(); }
    });

    const rows = (data ? data.candidates : []).map(c => {
      const st = c.stages || {};
      const rep = c.report;
      return h('tr', {},
        h('td', {}, h('strong', {text: c.name}), h('br'), h('span', {class: 'small muted', text: `${c.cohort}${c.email ? ' · ' + c.email : ''}`})),
        h('td', {}, c.revoked ? h('span', {class: 'pill bad', text: 'İptal'}) : h('div', {class: 'row'},
          stagePill(st.training_done, `Eğitim ${st.modules_done}/4`),
          stagePill(st.quizzes_scored, `Sınav ort. ${c.training.average ?? '—'}`),
          stagePill(st.simulation_done, st.simulation_done ? 'Simülasyon ✓' : st.simulation_started ? 'Simülasyon sürüyor' : 'Simülasyon —'),
          stagePill(st.report_ready, st.report_ready ? 'Rapor İK’da ✓' : 'Rapor —'))),
        h('td', {class: 'score', text: rep ? `${rep.overall}/100` : '—'}),
        h('td', {}, rep && rep.compliance_flags.length ? h('span', {class: 'pill warn', text: `${rep.compliance_flags.length} uyum uyarısı`}) : (rep ? h('span', {class: 'pill ok', text: 'Uyumlu'}) : '—')),
        h('td', {}, !c.revoked ? h('div', {class: 'row'},
          h('button', {class: 'secondary', onclick: () => { detailId = c.id; renderDetail(c.id); }}, 'Rapor / ayrıntı'),
          h('button', {class: 'secondary', onclick: () => revoke(c)}, 'İptal et')) : null));
    });
    const table = h('div', {class: 'card'}, h('div', {class: 'case-head'}, h('h2', {text: 'Pilot adaylar'}),
      h('div', {class: 'row'}, h('button', {class: 'secondary', onclick: refresh}, 'Yenile'), h('a', {class: 'btn', href: '/api/ik/rapor.csv'}, 'CSV indir'))),
      rows.length ? h('table', {}, h('thead', {}, h('tr', {}, ['Aday', 'Aşamalar', 'Genel', 'Uyum', ''].map(t => h('th', {text: t})))), h('tbody', {}, rows))
        : h('p', {class: 'muted', text: 'Henüz pilot aday atanmadı.'}));
    show(h('h1', {text: 'Eğitim + WORKSIM pilot paneli'}),
      h('p', {class: 'lead', text: 'Pilot ortamı ayrı veritabanı kullanır. Canlı ERNASA, aday ve CONTROL kayıtlarına dokunulmaz.'}),
      noticeEl(), cards, form, table, plan);
  }

  async function revoke(c) {
    if (!confirm(`${c.name} için bağlantı iptal edilsin mi? Aday artık giriş yapamaz; kayıtlar silinmez.`)) return;
    try { await call(`/api/ik/aday/${c.id}/iptal`, {}); notice = {text: 'Bağlantı iptal edildi.', kind: 'good'}; await refresh(); }
    catch (e) { notice = {text: e.message, kind: 'err'}; renderList(); }
  }

  // ------------------------------------------------------------------ rapor
  async function renderDetail(id) {
    const cand = data.candidates.find(c => c.id === id);
    let d;
    try { d = await call(`/api/ik/aday/${id}/detay`); } catch (e) { notice = {text: e.message, kind: 'err'}; return renderList(); }
    const back = h('div', {class: 'row noprint'}, h('button', {class: 'secondary', onclick: () => { detailId = null; renderList(); }}, '← Listeye dön'),
      h('button', {class: 'secondary', onclick: () => window.print()}, 'Yazdır / PDF'));
    const rep = d.report;
    const training = h('div', {class: 'card'}, h('h2', {text: 'Eğitim ve sınav puanları'}),
      h('table', {}, h('thead', {}, h('tr', {}, ['Modül', 'Anlatım', 'Özet', 'Sınav'].map(t => h('th', {text: t})))),
        h('tbody', {}, d.progress.map(m => h('tr', {}, h('td', {text: m.title}), h('td', {text: m.listened ? '✓' : '—'}),
          h('td', {text: m.summary_read ? '✓' : '—'}), h('td', {class: 'score', text: m.quiz_score ?? '—'}))))));
    if (!rep) {
      show(back, h('h1', {text: cand.name}), h('p', {class: 'lead', text: 'Yetkinlik raporu simülasyon tamamlandığında (veya süresi dolduğunda) otomatik oluşur.'}), training);
      return;
    }
    const comps = h('div', {class: 'card'}, h('div', {class: 'case-head'}, h('h2', {text: 'Yetkinlik raporu'}), h('span', {class: 'score', text: `Genel: ${rep.overall}/100`})),
      Object.values(rep.competencies).map(c => {
        const bar = h('div', {class: 'progress'}, h('span')); bar.firstChild.style.width = c.score + '%';
        return h('div', {}, h('div', {class: 'bar'}, h('strong', {text: c.label}), bar, h('span', {class: 'score', text: c.score})), h('p', {class: 'small', text: c.summary}));
      }),
      rep.compliance_flags.length ? h('div', {class: 'notice'}, h('strong', {text: 'CONTROL uyum uyarıları: '}), rep.compliance_flags.join(' · ')) :
        h('p', {class: 'notice good', text: 'CONTROL fiyat/indirim ve bilgi paylaşımı kurallarına aykırı ifade tespit edilmedi.'}),
      h('p', {class: 'small muted', text: `Rapor: ${fmt(rep.generated_at)} · Simülasyon ${fmt(rep.simulation.started_at)} – ${fmt(rep.simulation.finished_at)} (${rep.simulation.duration_min} dk) · Müşteri modu: ${rep.simulation.customer_mode} · Zorluk: ${rep.simulation.difficulty} · CONTROL politikası ${rep.simulation.control_policy}`}));
    const cases = rep.cases.map(e => h('div', {class: 'card'},
      h('div', {class: 'case-head'}, h('h2', {text: `Vaka ${e.id} · ${e.company}`}),
        h('div', {class: 'row'}, Object.entries(e.scores).map(([k, v]) => h('span', {class: 'pill wait', text: `${rep.competencies[k].label}: ${v}`})))),
      h('table', {}, h('tbody', {},
        h('tr', {}, h('th', {text: 'Seçilen paket'}), h('td', {text: `${e.chosen_plan || '—'} (${e.fit})`})),
        h('tr', {}, h('th', {text: 'Uygun paket'}), h('td', {text: e.correct_plan})),
        h('tr', {}, h('th', {text: 'Fırsat türü'}), h('td', {text: `${e.chosen_opportunity || '—'} ${e.opportunity_ok ? '✓' : '✗ (doğru: ' + e.correct_opportunity + ')'}`})),
        h('tr', {}, h('th', {text: 'İtiraz sonucu'}), h('td', {text: e.outcome === 'good' ? 'Müşteri ikna oldu' : e.outcome === 'weak' ? 'Müşteri tereddütte kaldı' : '—'})),
        h('tr', {}, h('th', {text: 'Kapanış'}), h('td', {text: e.closing_action ? `${e.closing_action}${e.closing_due ? ' · ' + e.closing_due : ''}` : '—'})),
        h('tr', {}, h('th', {text: 'Zamanlama'}), h('td', {text: `Hedef sürede kapanış: ${e.closed_in_time ? 'evet' : 'hayır'} · İtiraza zamanında dönüş: ${e.objection_reply_in_sla ? 'evet' : 'hayır'}`})))),
      e.strengths.length ? h('div', {}, h('h3', {text: 'Güçlü yönler'}), h('ul', {class: 'tight'}, e.strengths.map(s => h('li', {text: s})))) : null,
      e.gaps.length ? h('div', {}, h('h3', {text: 'Gelişim alanları'}), h('ul', {class: 'tight'}, e.gaps.map(s => h('li', {text: s})))) : null,
      d.transcripts ? h('details', {}, h('summary', {text: 'Yazışma dökümü'}), h('div', {class: 'chat'}, d.transcripts[e.id].map(m =>
        h('div', {class: `msg ${m.from}`}, m.text, h('time', {text: `${fmt(m.at)}${m.mode ? ' · ' + m.mode : ''}`}))))) : null));
    show(back, h('h1', {text: cand.name}), h('p', {class: 'lead', text: `${cand.cohort}${cand.email ? ' · ' + cand.email : ''}`}), comps, training, ...cases,
      h('details', {class: 'card noprint'}, h('summary', {text: 'İşlem geçmişi'}),
        h('table', {}, h('tbody', {}, d.events.map(ev => h('tr', {}, h('td', {text: fmt(ev.at)}), h('td', {text: ev.actor}), h('td', {text: ev.kind}),
          h('td', {class: 'small muted', text: ev.detail ? JSON.stringify(ev.detail) : ''})))))));
  }

  boot().catch(e => show(h('div', {class: 'notice err', text: e.message})));
})();
