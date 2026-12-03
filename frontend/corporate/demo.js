/* ERNASA · Demo Talep Et formu. Satır içi betik yok; yalnız aynı kaynaklı API çağrıları. */
(function () {
  'use strict';
  var form = document.getElementById('demo-form');
  if (!form) return;
  var status = document.getElementById('demo-status');
  var dayBox = form.elements.gun, timeBox = form.elements.saat, productBox = form.elements.urun;
  var submit = form.querySelector('.demo-submit');
  var token = '', slots = [], turnstileToken = '';

  function say(text, error) { status.textContent = text; status.className = 'demo-status' + (error ? ' error' : ''); }
  function option(value, label, disabled) {
    var o = document.createElement('option'); o.value = value; o.textContent = label;
    if (disabled) { o.disabled = true; o.selected = true; }
    return o;
  }
  function fill(select, placeholder, items) {
    select.textContent = ''; select.appendChild(option('', placeholder, true));
    items.forEach(function (i) { select.appendChild(option(i[0], i[1])); });
  }
  function load() {
    say('Uygun zamanlar yükleniyor…');
    fetch('/api/demo/form', { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || 'Form yüklenemedi.'); return d; }); })
      .then(function (d) {
        token = d.token; slots = d.slots || [];
        fill(productBox, 'Ürün seçin', Object.keys(d.urunler).map(function (k) { return [k, d.urunler[k]]; }));
        var wanted = new URLSearchParams(location.search).get('urun');   // ürün sayfasından gelindiyse ön seçim
        if (wanted && Object.prototype.hasOwnProperty.call(d.urunler, wanted)) productBox.value = wanted;
        fill(dayBox, slots.length ? 'Gün seçin' : 'Şu an uygun gün yok', slots.map(function (s) { return [s.tarih, s.gun]; }));
        if (d.turnstile_site_key) loadTurnstile(d.turnstile_site_key);
        say(slots.length ? '' : 'Önümüzdeki günlerde boş saat kalmadı. Lütfen iletisim@ernasa.com adresine yazın.', !slots.length);
      })
      .catch(function (e) { say(e.message + ' Dilerseniz iletisim@ernasa.com adresine yazabilirsiniz.', true); });
  }
  function loadTurnstile(key) {
    window.ernasaDemoTurnstile = function () {
      window.turnstile.render('#demo-turnstile', { sitekey: key, action: 'demo_request', callback: function (t) { turnstileToken = t; } });
    };
    var s = document.createElement('script');
    s.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?onload=ernasaDemoTurnstile&render=explicit';
    s.async = true; document.head.appendChild(s);
  }
  dayBox.addEventListener('change', function () {
    var day = slots.filter(function (s) { return s.tarih === dayBox.value; })[0];
    fill(timeBox, 'Saat seçin', (day ? day.saatler : []).map(function (t) { return [t, t]; }));
    timeBox.disabled = !day;
  });

  var free = /@(gmail|googlemail|hotmail|outlook|live|msn|yahoo|ymail|icloud|me|mac|yandex|mail|aol|gmx|proton|protonmail|mynet|windowslive|zoho|tutanota)\./i;
  function check() {
    var problems = [];
    Array.prototype.forEach.call(form.querySelectorAll('[required]'), function (el) {
      var bad = el.type === 'checkbox' ? !el.checked : !String(el.value || '').trim();
      el.setAttribute('aria-invalid', bad ? 'true' : 'false');
      if (bad) problems.push(el);
    });
    var email = form.elements.eposta;
    if (email.value && (!/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(email.value) || free.test(email.value))) {
      email.setAttribute('aria-invalid', 'true'); problems.push(email);
      say('Lütfen firmanıza ait kurumsal e-posta adresini kullanın (ör. ad@firmaniz.com).', true);
      return problems;
    }
    if (problems.length) say('Lütfen işaretli alanları doldurun ve KVKK onayını verin.', true);
    return problems;
  }

  form.addEventListener('submit', function (event) {
    event.preventDefault();
    var problems = check();
    if (problems.length) { problems[0].focus(); return; }
    var body = {
      firma: form.elements.firma.value, yetkili: form.elements.yetkili.value, eposta: form.elements.eposta.value.trim(),
      telefon: form.elements.telefon.value, urun: productBox.value, slot: dayBox.value + 'T' + timeBox.value,
      not: form.elements.not.value, kvkk: form.elements.kvkk.checked ? '1' : '',
      iletisim_izni: form.elements.iletisim_izni.checked ? '1' : '0',
      kaynak: (new URLSearchParams(location.search).get('kaynak') || document.referrer.replace(/^https?:\/\//, '').split('/')[0] || 'dogrudan').slice(0, 60),
      web_sitesi: form.elements.web_sitesi.value, belirtec: token, turnstile: turnstileToken
    };
    submit.disabled = true; say('Talebiniz gönderiliyor…');
    fetch('/api/demo/talep', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body) })
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || 'Talep gönderilemedi.'); return d; }); })
      .then(function (d) {
        form.hidden = true;
        var done = document.getElementById('demo-done');
        document.getElementById('demo-done-text').textContent =
          'Talep numaranız ' + d.ref + (d.zaman ? '. Tercih ettiğiniz zaman: ' + d.zaman : '') + '. ' +
          (d.eposta_gonderildi ? 'Bilgilendirme e-postası adresinize gönderildi. ' : '') +
          'Ekibimiz zamanı teyit ettiğinde uzaktan görüşme bağlantısını e-postayla iletecek.';
        done.hidden = false; done.focus();
      })
      .catch(function (e) {
        submit.disabled = false; say(e.message, true);
        if (/doldu|uygun değil|süresi/.test(e.message)) load();
      });
  });
  load();
})();
