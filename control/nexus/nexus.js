/* ERNASA NEXUS 12 · LARA sesli görüşme konsolu (CONTROL, yalnız kurucu oturumu).
   Motorlar:
   - browser : Tarayıcının konuşma tanıması (tr-TR) + LARA (sunucu, araçlı) + tarayıcının Türkçe sesi. Ücretsiz.
               Söz kesme: LARA konuşurken yeni konuşma algılanırsa ses anında durur.
   - realtime: OpenAI Realtime (WebRTC, kısa ömürlü anahtar sunucudan). Ücretli; kurucu onayı gerekir.
   API anahtarı tarayıcıya hiçbir zaman gönderilmez. */
(function () {
  'use strict';
  const root = document.getElementById('lara-voice');
  if (!root) return;
  const prefix = root.dataset.prefix || '';
  const csrf = root.dataset.csrf;
  const $ = (id) => document.getElementById(id);
  const log = $('lara-log'), state = $('lara-state'), mic = $('lara-mic');
  let session = null, engine = 'browser', startedAt = 0, recognition = null, listening = false;
  let speaking = false, currentUtterance = '', pc = null, channel = null, localStream = null, voice = null;

  function setState(text) { state.textContent = text; }
  function add(role, text, extra) {
    const li = document.createElement('li');
    li.className = role === 'LARA' ? 'lara' : 'user';
    const who = document.createElement('strong');
    who.textContent = role + ': ';
    li.appendChild(who);
    li.appendChild(document.createTextNode(text));
    if (extra) { const s = document.createElement('small'); s.textContent = ' ' + extra; li.appendChild(s); }
    log.appendChild(li);
    li.scrollIntoView({ block: 'nearest' });
  }
  async function api(path, body) {
    const response = await fetch(prefix + '/nexus/api/lara/' + path, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify(body || {})
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.hata || ('HTTP ' + response.status));
    return data;
  }

  // ---------------------------------------------------------------- Türkçe kadın sesi
  function pickVoice() {
    const voices = window.speechSynthesis ? speechSynthesis.getVoices() : [];
    const turkish = voices.filter((v) => /^tr/i.test(v.lang));
    const female = /(emel|seda|yelda|filiz|female|kadın|google türkçe)/i;
    voice = turkish.find((v) => female.test(v.name)) || turkish[0] || null;
  }
  if (window.speechSynthesis) { pickVoice(); speechSynthesis.onvoiceschanged = pickVoice; }

  function speak(text) {
    if (!window.speechSynthesis) return;
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.lang = 'tr-TR'; u.rate = 1.04; u.pitch = 1.05;
    if (voice) u.voice = voice;
    u.onstart = () => { speaking = true; currentUtterance = text.toLocaleLowerCase('tr'); setState('LARA konuşuyor… (sözünü kesebilirsiniz)'); };
    u.onend = u.onerror = () => { speaking = false; currentUtterance = ''; setState(listening ? 'Dinliyorum…' : 'Hazır.'); };
    speechSynthesis.speak(u);
  }
  function bargeIn(interim) {
    // Yankı koruması: LARA'nın kendi cümlesinden olmayan en az iki kelime duyulursa sözü kesilmiş say.
    if (!speaking) return;
    const words = interim.toLocaleLowerCase('tr').split(/\s+/).filter((w) => w.length > 1 && !currentUtterance.includes(w));
    if (words.length >= 2) { speechSynthesis.cancel(); speaking = false; setState('Dinliyorum…'); }
  }

  async function send(text) {
    text = (text || '').trim();
    if (!text || !session) return;
    add('Siz', text);
    setState('LARA düşünüyor…');
    const t0 = performance.now();
    try {
      const out = await api('soyle', { oturum: session, metin: text });
      const tools = (out.actions || []).map((a) => a.tool + (a.ok ? '' : ' (reddedildi)')).join(', ');
      add('LARA', out.reply, '(' + Math.round(performance.now() - t0) + ' ms' + (tools ? ' · araçlar: ' + tools : '') + ')');
      speak(out.reply);
    } catch (err) { add('Sistem', err.message); setState('Hata: ' + err.message); }
  }

  // ---------------------------------------------------------------- tarayıcı motoru
  function startRecognition() {
    const Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Rec) { setState('Bu tarayıcı konuşma tanımayı desteklemiyor; Chrome veya Edge kullanın ya da yazın.'); return false; }
    recognition = new Rec();
    recognition.lang = 'tr-TR'; recognition.continuous = true; recognition.interimResults = true;
    recognition.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        const text = result[0].transcript;
        if (result.isFinal) { if (!speaking || text.trim().split(/\s+/).length > 1) send(text); }
        else bargeIn(text);
      }
    };
    recognition.onspeechstart = () => { if (!speaking) setState('Dinliyorum…'); };
    recognition.onerror = (e) => { if (e.error !== 'no-speech') setState('Mikrofon hatası: ' + e.error); };
    recognition.onend = () => { if (listening) { try { recognition.start(); } catch (_) { /* yeniden başlıyor */ } } };
    recognition.start();
    return true;
  }
  function toggleMic() {
    if (engine !== 'browser') return;
    if (listening) { listening = false; recognition && recognition.stop(); mic.setAttribute('aria-pressed', 'false'); mic.textContent = '🎙 Konuş'; setState('Mikrofon kapalı.'); return; }
    if (startRecognition()) { listening = true; mic.setAttribute('aria-pressed', 'true'); mic.textContent = '⏸ Mikrofonu kapat'; setState('Dinliyorum…'); }
  }

  // ---------------------------------------------------------------- gerçek zamanlı motor (OpenAI Realtime, WebRTC)
  async function startRealtime() {
    const token = await api('gercek-zamanli', { oturum: session });
    pc = new RTCPeerConnection();
    pc.ontrack = (e) => { $('lara-audio').srcObject = e.streams[0]; };
    localStream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    localStream.getTracks().forEach((t) => pc.addTrack(t, localStream));
    channel = pc.createDataChannel('oai-events');
    channel.onmessage = async (msg) => {
      let event; try { event = JSON.parse(msg.data); } catch (_) { return; }
      if (event.type === 'conversation.item.input_audio_transcription.completed' && event.transcript) add('Siz', event.transcript);
      else if (event.type === 'response.output_audio_transcript.done' && event.transcript) add('LARA', event.transcript);
      else if (event.type === 'response.function_call_arguments.done') {
        let args = {}; try { args = JSON.parse(event.arguments || '{}'); } catch (_) { /* boş */ }
        const out = await api('arac', { oturum: session, ad: event.name, argumanlar: args }).catch((e) => ({ sonuc: { hata: e.message } }));
        channel.send(JSON.stringify({ type: 'conversation.item.create', item: { type: 'function_call_output', call_id: event.call_id, output: JSON.stringify(out.sonuc) } }));
        channel.send(JSON.stringify({ type: 'response.create' }));
      } else if (event.type === 'input_audio_buffer.speech_started') setState('Dinliyorum…');
      else if (event.type === 'response.created') setState('LARA konuşuyor… (sözünü kesebilirsiniz)');
    };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const response = await fetch('https://api.openai.com/v1/realtime/calls?model=' + encodeURIComponent(token.model), {
      method: 'POST', body: offer.sdp, headers: { Authorization: 'Bearer ' + token.anahtar, 'Content-Type': 'application/sdp' }
    });
    if (!response.ok) throw new Error('Gerçek zamanlı bağlantı kurulamadı (HTTP ' + response.status + ')');
    await pc.setRemoteDescription({ type: 'answer', sdp: await response.text() });
    setState('Gerçek zamanlı görüşme açık. Konuşabilirsiniz.');
  }

  // ---------------------------------------------------------------- oturum
  async function start() {
    engine = $('lara-engine').value;
    $('lara-start').disabled = true;
    try {
      const out = await api('basla', { motor: engine });
      session = out.oturum; startedAt = Date.now();
      $('lara-stop').disabled = false; $('lara-input').disabled = false; $('lara-send').disabled = false;
      if (engine === 'realtime') { await startRealtime(); }
      else {
        mic.disabled = false;
        add('LARA', out.acilis); speak(out.acilis);
        if (!out.model_hazir) add('Sistem', 'Model sağlayıcısı şu an kullanılamıyor; LARA yanıt veremeyebilir (NEXUS › Maliyet ve limitler).');
        toggleMic();
      }
    } catch (err) { setState('Başlatılamadı: ' + err.message); $('lara-start').disabled = false; }
  }
  async function stop() {
    listening = false;
    if (recognition) try { recognition.stop(); } catch (_) { /* kapalı */ }
    if (window.speechSynthesis) speechSynthesis.cancel();
    if (pc) { pc.close(); pc = null; }
    if (localStream) { localStream.getTracks().forEach((t) => t.stop()); localStream = null; }
    if (session) { await api('bitir', { oturum: session, saniye: Math.round((Date.now() - startedAt) / 1000) }).catch(() => {}); }
    session = null;
    mic.disabled = true; $('lara-stop').disabled = true; $('lara-start').disabled = false; $('lara-input').disabled = true; $('lara-send').disabled = true;
    setState('Görüşme bitti. Özet kurucu hafızasına kaydedildi.');
  }

  // ---------------------------------------------------------------- gerçek cihaz testi (mikrofon, tanıma, Türkçe ses)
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
    const out = await api('tarayici-testi', result).catch((e) => ({ hata: e.message }));
    add('Test', 'Konuşma tanıma: ' + (result.konusma_tanima ? 'var' : 'yok') + ' · Türkçe ses: ' + (result.ses_adi || 'yok') +
        ' · Mikrofon: ' + (result.mikrofon ? 'izin verildi' : 'yok/izin yok') + ' · Ses çalındı: ' + (result.ses_calindi ? 'evet' : 'hayır'),
        out.tamam ? '(kaydedildi: TAMAM)' : '(kaydedildi: EKSİK)');
  }
  $('lara-check').addEventListener('click', deviceCheck);
  $('lara-start').addEventListener('click', start);
  $('lara-stop').addEventListener('click', stop);
  mic.addEventListener('click', toggleMic);
  $('lara-text').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('lara-input'); const text = input.value; input.value = '';
    if (engine === 'realtime' && channel) {
      add('Siz', text);
      channel.send(JSON.stringify({ type: 'conversation.item.create', item: { type: 'message', role: 'user', content: [{ type: 'input_text', text }] } }));
      channel.send(JSON.stringify({ type: 'response.create' }));
    } else { speechSynthesis && speechSynthesis.cancel(); send(text); }
  });
  window.addEventListener('beforeunload', () => { if (session) navigator.sendBeacon && stop(); });
})();
