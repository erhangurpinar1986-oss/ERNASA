/* ERNASA NEXUS 12 · LARA sesli görüşme (CONTROL, yalnız kurucu oturumu).
   Bir kez "Görüşmeyi başlat" → siz sonlandırana kadar sürekli, karşılıklı konuşma:
   - Tarayıcı motoru: Chrome/Edge konuşma tanıma (tr-TR) + LARA (sunucu, araçlı) + Türkçe kadın sesi. Ücretsiz.
   - LARA konuşurken sözünü keserseniz ses anında durur ve sizi dinler (yankı koruması: LARA'nın kendi cümlesi sayılmaz).
   - Gerçek zamanlı motor (OpenAI Realtime, WebRTC) yalnız kurucu onayıyla açılır; ücretlidir.
   API anahtarı tarayıcıya hiçbir zaman gönderilmez. */
(function () {
  'use strict';
  const root = document.getElementById('lara-voice');
  if (!root) return;
  const prefix = root.dataset.prefix || '';
  const csrf = root.dataset.csrf;
  const $ = (id) => document.getElementById(id);
  const log = $('lara-log'), stateBox = $('lara-state'), mic = $('lara-mic'), speaker = $('lara-speaker');
  const STATES = { hazir: 'Hazır', dinliyor: 'Dinliyor', dusunuyor: 'Düşünüyor', konusuyor: 'Konuşuyor', hata: 'Bağlantı hatası',
                   kapali: 'Mikrofon kapalı', bitti: 'Görüşme sona erdi' };
  let session = null, engine = 'browser', startedAt = 0, recognition = null, listening = false, wantListening = false;
  let speaking = false, spokenText = '', lastSpoken = '', lastSpokenAt = 0, muted = false, busy = false, queue = [];
  let pc = null, channel = null, localStream = null, voice = null, realtimeSince = 0, realtimeSeconds = 0;

  function setState(code, detail) {
    stateBox.dataset.state = code;
    stateBox.querySelector('.text').textContent = STATES[code] + (detail ? ' · ' + detail : '');
  }
  function add(role, text, extra) {
    const li = document.createElement('li');
    li.className = role === 'LARA' ? 'lara' : role === 'Siz' ? 'user' : 'system';
    const who = document.createElement('strong');
    who.textContent = role + ': ';
    li.appendChild(who);
    li.appendChild(document.createTextNode(text));
    if (extra) { const s = document.createElement('small'); s.textContent = ' ' + extra; li.appendChild(s); }
    log.appendChild(li);
    log.scrollTop = log.scrollHeight;
  }
  async function api(path, body, method) {
    const response = await fetch(prefix + '/nexus/api/' + path, {
      method: method || 'POST', credentials: 'same-origin',
      headers: method === 'GET' ? {} : { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: method === 'GET' ? undefined : JSON.stringify(body || {})
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.hata || ('Sunucu yanıtı ' + response.status));
    return data;
  }

  // ---------------------------------------------------------------- model durumu
  async function modelStatus() {
    try {
      const out = await api('durum', null, 'GET');
      $('lara-model').textContent = (out.model ? 'Model bağlantısı hazır' : 'Model bağlantısı yok') +
        (out.gercek === false ? ' (benzetim)' : '') + ' · ' + (out.zincir || []).join(' · ') + (out.not ? ' — ' + out.not : '');
      $('lara-model').dataset.ready = out.model ? '1' : '0';
    } catch (err) { $('lara-model').textContent = 'Model durumu okunamadı: ' + err.message; }
  }
  modelStatus();

  // ---------------------------------------------------------------- Türkçe kadın sesi
  function pickVoice() {
    const voices = window.speechSynthesis ? speechSynthesis.getVoices() : [];
    const turkish = voices.filter((v) => /^tr/i.test(v.lang));
    const female = /(emel|seda|yelda|filiz|female|kadın|google türkçe)/i;
    voice = turkish.find((v) => female.test(v.name)) || turkish[0] || null;
  }
  if (window.speechSynthesis) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }
  const words = (text) => (text || '').toLocaleLowerCase('tr').replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter((w) => w.length > 1);
  function overlap(text, reference) {
    const list = words(text); if (!list.length) return 1;
    const ref = new Set(words(reference));
    return list.filter((w) => ref.has(w)).length / list.length;
  }

  function speak(text) {
    if (!window.speechSynthesis || muted) { afterSpeech(); return; }
    speechSynthesis.cancel();
    // Uzun yanıtlar cümle cümle okunur (tarayıcıların uzun metni kesmesini önler, ilk cümle daha hızlı başlar).
    const parts = (text.match(/[^.!?…]+[.!?…]*/g) || [text]).map((p) => p.trim()).filter(Boolean);
    spokenText = text; speaking = true; setState('konusuyor', 'sözünü kesebilirsiniz');
    parts.forEach((part, index) => {
      const u = new SpeechSynthesisUtterance(part);
      u.lang = 'tr-TR'; u.rate = 1.03; u.pitch = 1.05;
      if (voice) u.voice = voice;
      if (index === parts.length - 1) { u.onend = afterSpeech; u.onerror = afterSpeech; }
      speechSynthesis.speak(u);
    });
  }
  function afterSpeech() {
    if (speaking) { lastSpoken = spokenText; lastSpokenAt = Date.now(); }
    speaking = false; spokenText = '';
    if (session) setState(wantListening ? 'dinliyor' : 'kapali');
  }
  function interrupt() {
    if (!speaking) return;
    lastSpoken = spokenText; lastSpokenAt = Date.now();
    speaking = false; spokenText = '';
    if (window.speechSynthesis) speechSynthesis.cancel();
    setState('dinliyor', 'söz kesildi');
  }
  function isEcho(text) {
    // LARA'nın kendi sesi mikrofondan geri gelirse kullanıcı sözü sayılmaz.
    if (speaking && overlap(text, spokenText) >= 0.6) return true;
    return Date.now() - lastSpokenAt < 1500 && overlap(text, lastSpoken) >= 0.6;
  }

  async function send(text) {
    text = (text || '').trim();
    if (!text || !session) return;
    if (busy) { queue.push(text); return; }
    busy = true;
    add('Siz', text);
    setState('dusunuyor');
    const t0 = performance.now();
    try {
      const out = await api('lara/soyle', { oturum: session, metin: text });
      const tools = (out.actions || []).map((a) => (a.etiket || a.tool) + (a.ok ? '' : ' (izin verilmedi)')).join(', ');
      const meta = Math.round(performance.now() - t0) + ' ms' + (out.model ? ' · ' + out.model : '') + (tools ? ' · ' + tools : '');
      add('LARA', out.reply, '(' + meta + ')');
      speak(out.reply);
      if (out.durum) setState('hata', 'model kullanılamıyor');
    } catch (err) {
      add('Sistem', 'Bağlantı hatası: ' + err.message);
      setState('hata', 'tekrar deneyin');
    } finally {
      busy = false;
      if (queue.length) send(queue.shift());
    }
  }

  // ---------------------------------------------------------------- tarayıcı motoru (sürekli dinleme)
  function startRecognition() {
    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) { add('Sistem', 'Bu tarayıcı Türkçe konuşma tanımayı desteklemiyor; Chrome veya Edge kullanın ya da yazarak konuşun.'); return false; }
    recognition = new Rec();
    recognition.lang = 'tr-TR'; recognition.continuous = true; recognition.interimResults = true;
    recognition.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        const text = result[0].transcript;
        if (isEcho(text)) continue;
        if (speaking && words(text).length >= 2) interrupt();   // söz kesme
        if (result.isFinal) send(text);
        else if (!speaking && !busy) setState('dinliyor', '…');
      }
    };
    recognition.onerror = (e) => {
      if (e.error === 'not-allowed' || e.error === 'service-not-allowed') {
        wantListening = false; updateMic();
        add('Sistem', 'Mikrofon izni verilmedi. Tarayıcı adres çubuğundaki mikrofon simgesinden izin verin.');
        setState('hata', 'mikrofon izni yok');
      } else if (e.error === 'network') { setState('hata', 'konuşma tanıma servisine ulaşılamadı'); }
    };
    recognition.onend = () => {
      listening = false;
      if (wantListening && session) setTimeout(() => { try { recognition.start(); listening = true; } catch (_) { /* yeniden */ } }, 150);
    };
    recognition.start(); listening = true;
    return true;
  }
  function updateMic() {
    mic.setAttribute('aria-pressed', wantListening ? 'true' : 'false');
    mic.textContent = wantListening ? 'Mikrofon: açık' : 'Mikrofon: kapalı';
  }
  function toggleMic() {
    if (engine === 'realtime') {
      if (localStream) { const track = localStream.getAudioTracks()[0]; track.enabled = !track.enabled; wantListening = track.enabled; updateMic(); }
      return;
    }
    if (wantListening) { wantListening = false; if (recognition) recognition.stop(); setState('kapali'); }
    else if (recognition || startRecognition()) {
      wantListening = true;
      try { if (!listening) { recognition.start(); listening = true; } } catch (_) { /* zaten açık */ }
      if (!speaking) setState('dinliyor');
    }
    updateMic();
  }
  function toggleSpeaker() {
    muted = !muted;
    speaker.setAttribute('aria-pressed', muted ? 'false' : 'true');
    speaker.textContent = muted ? 'Ses: kapalı' : 'Ses: açık';
    if (muted && speaking) interrupt();
    const audio = $('lara-audio'); if (audio) audio.muted = muted;
  }

  // ---------------------------------------------------------------- gerçek zamanlı motor (OpenAI Realtime, ücretli)
  async function startRealtime() {
    const token = await api('lara/gercek-zamanli', { oturum: session });
    pc = new RTCPeerConnection();
    pc.ontrack = (e) => { $('lara-audio').srcObject = e.streams[0]; };
    localStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    localStream.getTracks().forEach((t) => pc.addTrack(t, localStream));
    channel = pc.createDataChannel('oai-events');
    // Ücretli süre yalnız OpenAI ile ses kanalı gerçekten açıldığında sayılır (bağlantı reddedilirse 0).
    channel.onopen = () => { realtimeSince = Date.now(); };
    channel.onclose = () => { if (realtimeSince) { realtimeSeconds += Math.round((Date.now() - realtimeSince) / 1000); realtimeSince = 0; } };
    channel.onmessage = async (msg) => {
      let event; try { event = JSON.parse(msg.data); } catch (_) { return; }
      if (event.type === 'conversation.item.input_audio_transcription.completed' && event.transcript) add('Siz', event.transcript);
      else if (event.type === 'response.output_audio_transcript.done' && event.transcript) add('LARA', event.transcript);
      else if (event.type === 'response.function_call_arguments.done') {
        let args = {}; try { args = JSON.parse(event.arguments || '{}'); } catch (_) { /* boş */ }
        const out = await api('lara/arac', { oturum: session, ad: event.name, argumanlar: args }).catch((e) => ({ sonuc: { hata: e.message } }));
        channel.send(JSON.stringify({ type: 'conversation.item.create', item: { type: 'function_call_output', call_id: event.call_id, output: JSON.stringify(out.sonuc) } }));
        channel.send(JSON.stringify({ type: 'response.create' }));
      } else if (event.type === 'input_audio_buffer.speech_started') setState('dinliyor');
      else if (event.type === 'response.created') setState('konusuyor', 'sözünü kesebilirsiniz');
      else if (event.type === 'response.done') setState('dinliyor');
      else if (event.type === 'error') setState('hata', (event.error && event.error.message) || 'model hatası');
    };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const response = await fetch('https://api.openai.com/v1/realtime/calls?model=' + encodeURIComponent(token.model), {
      method: 'POST', body: offer.sdp, headers: { Authorization: 'Bearer ' + token.anahtar, 'Content-Type': 'application/sdp' }
    });
    if (!response.ok) {
      // Sağlayıcının gerçek hata kodu okunur ve sunucu kaydına yazılır (teşhis için; anahtar gönderilmez).
      const raw = await response.text().catch(() => '');
      let code = '', message = '';
      try { const err = JSON.parse(raw).error || {}; code = err.code || err.type || ''; message = err.message || ''; } catch (_) { message = raw.slice(0, 200); }
      api('lara/istemci-hatasi', { kaynak: 'openai-realtime', durum: response.status, kod: code, ileti: message }).catch(() => {});
      const human = code === 'insufficient_quota' || /credit|quota/i.test(message)
        ? 'OpenAI hesabında kullanılabilir kredi yok (' + (code || 'kota') + ')'
        : response.status === 429 ? 'OpenAI istek sınırına ulaşıldı (HTTP 429' + (code ? ', ' + code : '') + ')'
        : 'OpenAI bağlantısı reddedildi (HTTP ' + response.status + (code ? ', ' + code : '') + ')';
      throw new Error(human);
    }
    await pc.setRemoteDescription({ type: 'answer', sdp: await response.text() });
    wantListening = true; updateMic(); setState('dinliyor');
  }

  // ---------------------------------------------------------------- oturum
  async function start() {
    if (session) return;
    engine = $('lara-engine').value;
    $('lara-start').disabled = true;
    try {
      const out = await api('lara/basla', { motor: engine });
      session = out.oturum; startedAt = Date.now();
      $('lara-stop').disabled = false; $('lara-input').disabled = false; $('lara-send').disabled = false; mic.disabled = false;
      if (engine === 'realtime') {
        try { await startRealtime(); return; } catch (err) {
          // Ücretli motor kullanılamazsa aynı görüşme ücretsiz tarayıcı motoruyla sürer.
          add('Sistem', 'Gerçek zamanlı ses başlatılamadı: ' + err.message + '. Ücretsiz tarayıcı motoruyla devam ediliyor.');
          if (pc) { pc.close(); pc = null; }
          if (localStream) { localStream.getTracks().forEach((t) => t.stop()); localStream = null; }
          engine = 'browser'; $('lara-engine').value = 'browser';
        }
      }
      add('LARA', out.acilis);
      if (!out.model_hazir) add('Sistem', 'Model bağlantısı yok; LARA yanıt veremeyebilir. Ayrıntı: Modeller, maliyet ve limitler ekranı.');
      speak(out.acilis);
      wantListening = false; toggleMic();
    } catch (err) {
      add('Sistem', 'Görüşme başlatılamadı: ' + err.message);
      setState('hata', 'başlatılamadı'); $('lara-start').disabled = false; session = null;
    }
  }
  async function stop() {
    wantListening = false; updateMic();
    if (recognition) try { recognition.stop(); } catch (_) { /* kapalı */ }
    if (window.speechSynthesis) speechSynthesis.cancel();
    speaking = false;
    if (realtimeSince) { realtimeSeconds += Math.round((Date.now() - realtimeSince) / 1000); realtimeSince = 0; }
    if (pc) { pc.close(); pc = null; }
    if (localStream) { localStream.getTracks().forEach((t) => t.stop()); localStream = null; }
    const current = session; session = null;
    const connected = realtimeSeconds; realtimeSeconds = 0;
    if (current) { await api('lara/bitir', { oturum: current, saniye: Math.round((Date.now() - startedAt) / 1000), bagli_saniye: connected }).catch(() => {}); }
    mic.disabled = true; $('lara-stop').disabled = true; $('lara-start').disabled = false; $('lara-input').disabled = true; $('lara-send').disabled = true;
    setState('bitti', 'özet kurucu hafızasına kaydedildi');
  }

  // ---------------------------------------------------------------- kurucu cihazında gerçek ses testi
  async function deviceCheck() {
    const result = { konusma_tanima: !!(window.SpeechRecognition || window.webkitSpeechRecognition), turkce_ses: false,
                     mikrofon: false, ses_calindi: false, ses_adi: '' };
    pickVoice();
    result.turkce_ses = !!voice; result.ses_adi = voice ? voice.name : '';
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      result.mikrofon = stream.getAudioTracks().length > 0; stream.getTracks().forEach((t) => t.stop());
    } catch (_) { result.mikrofon = false; }
    if (window.speechSynthesis) {
      result.ses_calindi = await new Promise((resolve) => {
        const u = new SpeechSynthesisUtterance('Merhaba, ben LARA. Sesim net duyuluyorsa test tamam.');
        u.lang = 'tr-TR'; if (voice) u.voice = voice;
        u.onstart = () => resolve(true); u.onerror = () => resolve(false);
        speechSynthesis.speak(u); setTimeout(() => resolve(false), 4000);
      });
    }
    const out = await api('lara/tarayici-testi', result).catch((e) => ({ hata: e.message }));
    add('Test', 'Konuşma tanıma: ' + (result.konusma_tanima ? 'var' : 'yok') + ' · Türkçe ses: ' + (result.ses_adi || 'yok') +
        ' · Mikrofon: ' + (result.mikrofon ? 'izin verildi' : 'yok veya izin verilmedi') + ' · Ses çalındı: ' + (result.ses_calindi ? 'evet' : 'hayır'),
        out.tamam ? '(kaydedildi: TAMAM)' : '(kaydedildi: EKSİK)');
  }

  $('lara-start').addEventListener('click', start);
  $('lara-stop').addEventListener('click', stop);
  mic.addEventListener('click', toggleMic);
  speaker.addEventListener('click', toggleSpeaker);
  if ($('lara-check')) $('lara-check').addEventListener('click', deviceCheck);
  document.querySelectorAll('[data-lara-start]').forEach((button) => button.addEventListener('click', () => {
    root.scrollIntoView({ behavior: 'smooth', block: 'start' }); start();
  }));
  $('lara-text').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('lara-input'); const text = input.value; input.value = '';
    if (!text.trim()) return;
    if (engine === 'realtime' && channel) {
      add('Siz', text);
      channel.send(JSON.stringify({ type: 'conversation.item.create', item: { type: 'message', role: 'user', content: [{ type: 'input_text', text }] } }));
      channel.send(JSON.stringify({ type: 'response.create' }));
    } else { interrupt(); send(text); }
  });
  window.addEventListener('pagehide', () => { if (session) stop(); });
})();
