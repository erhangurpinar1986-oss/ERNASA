/* ERNASA NEXUS 12 · Canlı görev akışı. Yalnız sunucudaki gerçek kayıtları 5 saniyede bir çeker; animasyon üretmez. */
(function () {
  'use strict';
  const root = document.getElementById('nexus-live');
  if (!root) return;
  const prefix = root.dataset.prefix || '';
  let since = parseInt(root.dataset.since, 10) - 5;
  const feed = document.getElementById('live-feed');
  const seen = new Set(Array.from(feed.querySelectorAll('[data-id]')).map((li) => li.dataset.id));

  function cell(row, label, text, extra) {
    const td = document.createElement('td'); td.dataset.label = label;
    if (extra) td.appendChild(extra); else td.textContent = text;
    row.appendChild(td);
  }
  function renderAgents(list) {
    const body = document.getElementById('live-agents');
    body.textContent = '';
    list.forEach((a) => {
      const tr = document.createElement('tr'); tr.dataset.agent = a.kod;
      const name = document.createElement('strong'); name.textContent = a.ajan; cell(tr, 'Ajan', '', name);
      const badge = document.createElement('span'); badge.className = 'status nexus-w-' + a.durum_kod; badge.textContent = a.durum;
      cell(tr, 'Durum', '', badge);
      cell(tr, 'Şu anda', a.simdi);
      const last = document.createElement('span'); last.textContent = a.son;
      if (a.hata) { const err = document.createElement('small'); err.className = 'nexus-err'; err.textContent = a.hata; last.appendChild(document.createElement('br')); last.appendChild(err); }
      cell(tr, 'Son görev', '', last);
      cell(tr, 'Sırada', String(a.bekleyen));
      cell(tr, 'Sonraki çalışma', a.sonraki);
      body.appendChild(tr);
    });
  }
  function addEvents(events) {
    const fresh = events.filter((e) => !seen.has(e.id)).reverse();   // eskiden yeniye ekle, en yeni en üstte kalsın
    fresh.forEach((e) => {
      seen.add(e.id);
      const li = document.createElement('li'); li.className = 'nexus-ev nexus-ev-' + e.tur + ' nexus-new'; li.dataset.id = e.id;
      const time = document.createElement('time'); time.textContent = e.saat; li.appendChild(time);
      li.appendChild(document.createTextNode(' '));
      const who = document.createElement('strong'); who.textContent = e.ajan; li.appendChild(who);
      li.appendChild(document.createTextNode(' ' + e.metin));
      if (e.ayrinti) { li.appendChild(document.createElement('br')); const d = document.createElement('span'); d.textContent = e.ayrinti; li.appendChild(d); }
      const empty = feed.querySelector('li:not([data-id])'); if (empty) empty.remove();
      feed.insertBefore(li, feed.firstChild);
    });
    while (feed.children.length > 200) feed.removeChild(feed.lastChild);
  }
  async function poll() {
    try {
      const response = await fetch(prefix + '/nexus/api/akis?son=' + since, { credentials: 'same-origin' });
      if (!response.ok) throw new Error('Sunucu yanıtı ' + response.status);
      const data = await response.json();
      renderAgents(data.ajanlar);
      addEvents(data.olaylar);
      since = data.simdi - 5;
      document.getElementById('live-time').textContent = data.saat;
      document.getElementById('live-loop').textContent = data.dongu.aciklama + ' Son döngü: ' + data.dongu.son + '.';
      root.dataset.error = '';
    } catch (err) {
      document.getElementById('live-time').textContent = 'bağlantı hatası (' + err.message + '), yeniden deneniyor';
      root.dataset.error = '1';
    }
  }
  setInterval(poll, 5000);
  window.__nexusLivePoll = poll;   // testlerin beklemeden yenileyebilmesi için
})();
