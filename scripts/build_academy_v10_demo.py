"""Çevrimdışı çalışan ERNASA Akademi V10 tanıtım dosyasını üretir (sunucu ve AI gerekmez).

Gerçek V9 sayfası + gerçek V10 eklentisi kullanılır. Yalnız sunucu yanıtları tarayıcıda örnek senaryoyla
taklit edilir: doğrulama soruları ve müşteri açılış cümleleri ürün kodundaki standart metinlerdir; takip soruları ve
müşteri yanıtları sabit örnek senaryodur (gerçek sistemde Gemini/Groq üretir). Aday verisi gönderilmez; her şey
tarayıcının yerel deposunda kalır. Kullanım:  python scripts/build_academy_v10_demo.py [çıktı.html]"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

CUSTOMER_REPLIES = {
    "ats_user": ["Peki mevcut verilerimizi nasıl taşıyacağız, ekip yeniden eğitim mi alacak?",
                 "Pilotun başarısını hangi ölçüyle değerlendireceğiz?"],
    "price": ["Rakip daha ucuz bir paket öneriyor. Fark neden bu kadar?", "Bu fiyatı yönetime nasıl savunurum?"],
    "discount": ["İlk yıl için en az yüzde yirmi indirim bekliyoruz, yapabilir misiniz?",
                 "Peki indirim yoksa başka ne sunabilirsiniz?"],
    "security": ["Aday verileri nerede saklanıyor ve kimler erişebiliyor?", "Firmalar arası veri ayrımını nasıl sağlıyorsunuz?"],
    "budget": ["Bu yıl bütçemiz yok. Neden şimdi konuşalım?", "Bütçe dönemine kadar ne yapabiliriz?"],
    "reference": ["Sonucu garanti ediyor musunuz? Referans gösterebilir misiniz?",
                  "Garanti veremiyorsanız riski nasıl azaltırız?"],
}


def build(out_path):
    os.environ["ERNASA_ACADEMY_V10"] = "on"  # yalnız eklentiyi bu dosyaya eklemek için
    import academy_audio
    import academy_content_v9 as content
    import academy_v10 as v10
    html = content.render_page(academy_audio.ACADEMY_V9_HTML.read_text(encoding="utf-8"))
    html = v10.inject(html)
    data = {
        "questions": [q["question"] for q in v10.fallback_questions()],
        "slots": [label for _, label in v10.SLOTS],
        "personas": [{"id": pid, "label": label, "opening": v10.opening_line(i), "replies": CUSTOMER_REPLIES[pid]}
                     for i, (pid, label, _) in enumerate(v10.PERSONAS)],
    }
    shim = DEMO_SHIM.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    marker = "<script>\n(function(){\n  /* ERNASA Akademi V10"
    assert marker in html, "V10 eklentisi bulunamadı"
    html = html.replace(marker, shim + marker, 1)
    banner = ('<div class="card" role="note" style="border-left:4px solid #b7791f"><b>Çevrimdışı tanıtım dosyası.</b> '
              'Sunucu ve yapay zekâ bağlı değildir: takip soruları ve müşteri yanıtları örnek senaryodur, sesli cevap '
              'Türkçe döküme çevrilmez, hiçbir veri gönderilmez (yalnız bu tarayıcıda saklanır). Gerçek sistemde yanıtları '
              'CONTROL’de seçilen sağlayıcı (Gemini → Groq) üretir.</div>')
    html = html.replace('<section class="screen" id="v10Screen">', '<section class="screen" id="v10Screen">' + banner, 1)
    Path(out_path).write_text(html, encoding="utf-8")
    return out_path


DEMO_SHIM = r"""<script>
/* ÇEVRİMDIŞI TANITIM: /api/egitim/demo/* isteklerini tarayıcıda yanıtlar. Üretimde bu betik YOKTUR. */
(function(){
  const DATA = __DATA__;
  window.ERNASA_V10_OFFLINE_DEMO = {token:'demo', v10:true, storage_id:'offline-demo'};
  const KEY = 'ERNASA_V10_OFFLINE_DEMO_STATE';
  const load = () => { try{ return JSON.parse(localStorage.getItem(KEY)) || {}; }catch(e){ return {}; } };
  const save = s => { try{ localStorage.setItem(KEY, JSON.stringify(s)); }catch(e){} };
  let seq = 0; const id = () => 'd'+Date.now().toString(36)+(seq++);
  const json = (obj, status=200) => new Response(JSON.stringify(obj), {status, headers:{'Content-Type':'application/json'}});
  function pub(kind, s){
    if(!s) return {kind, status:'not_started', turns:[]};
    const total = kind==='verification' ? DATA.questions.length : DATA.personas.length;
    const last = s.turns[s.turns.length-1];
    return {kind, status:s.status, mode:s.mode, started_at:s.started_at, completed_at:s.completed_at,
      progress:{current:(last?last.slot:0)+1, total}, awaiting: s.status==='active' ? (last && last.role==='ai' ? 'candidate' : 'ai') : null,
      turns:s.turns.map(t=>({...t, speaker: t.role==='ai' ? (kind==='customer' ? DATA.personas[t.slot].label : 'Doğrulama') : 'Sen'}))};
  }
  function ai(kind, s, slot, type, text){ s.turns.push({id:id(), role:'ai', slot, type, text, input_mode:null}); }
  function next(kind, s){
    const last = s.turns[s.turns.length-1], slot = last.slot;
    const answers = s.turns.filter(t=>t.slot===slot && t.role==='candidate');
    if(kind==='verification'){
      const follow = s.turns.filter(t=>t.slot===slot && t.type==='follow_up').length;
      const vague = last.text.length < 120 || !/\d/.test(last.text);
      if(vague && follow < 2) return ai(kind, s, slot, 'follow_up', follow ? 'Bu durumda müşteriye tam olarak ne söylersin ve hangi CONTROL kuralına dayanırsın?' : 'Bunu somut bir örnek ve bir sayıyla netleştirir misin?');
      if(slot+1 < DATA.questions.length) return ai(kind, s, slot+1, 'main', DATA.questions[slot+1]);
      s.status='completed'; s.completed_at=new Date().toISOString();
      return ai(kind, s, slot, 'closing', 'Teşekkürler, doğrulama tamamlandı. Cevapların İK raporuna eklenecek.');
    }
    const persona = DATA.personas[slot];
    if(answers.length < 2) return ai(kind, s, slot, 'customer', persona.replies[answers.length-1]);
    if(slot+1 < DATA.personas.length) return ai(kind, s, slot+1, 'customer', DATA.personas[slot+1].opening);
    s.status='completed'; s.completed_at=new Date().toISOString();
    return ai(kind, s, slot, 'closing', 'Görüşmeler tamamlandı. Teşekkürler; konuşma dökümün İK raporuna eklenecek.');
  }
  const realFetch = window.fetch.bind(window);
  window.fetch = async function(url, options){
    const path = String(url);
    if(!path.startsWith('/api/egitim/demo/')) return realFetch(url, options);
    await new Promise(r=>setTimeout(r, 350));
    const st = load(), method = (options && options.method) || 'GET';
    const m = path.match(/\/v10\/(verification|customer)(\/(basla|tur|devam))?$/);
    if(path.endsWith('/v10/durum')) return json({verification:{status:(st.verification||{}).status||'not_started'},
      customer:{status:(st.customer||{}).status||'not_started'}, sales_plan:{status: st.plan ? 'submitted' : 'not_started'}, enabled:true});
    if(path.endsWith('/v9/faaliyet') && method==='POST'){ st.plan=true; save(st); return json({ok:true}); }
    if(path.includes('/v10/ses/')) return new Response('', {status:503});
    if(!m) return json({detail:'Tanıtımda bulunmayan işlem.'}, 404);
    const kind = m[1], action = m[3];
    if(!action) return json(pub(kind, st[kind]));
    if(action==='basla'){
      if(!st[kind]){ const s = {status:'active', mode:options.body.get('mode'), started_at:new Date().toISOString(), turns:[]};
        ai(kind, s, 0, kind==='verification'?'main':'customer', kind==='verification' ? DATA.questions[0] : DATA.personas[0].opening); st[kind]=s; save(st); }
      return json(pub(kind, st[kind]));
    }
    const s = st[kind];
    if(!s) return json({detail:'Önce görüşmeyi başlat.'}, 409);
    if(s.status!=='active') return json({detail:'Bu görüşme tamamlandı.'}, 409);
    if(action==='tur'){
      const body = options.body, audio = body.get('audio');
      const text = audio ? '(Çevrimdışı tanıtım: sesli cevabın kaydedildi. Gerçek sistemde Groq Whisper ile Türkçe döküme çevrilir.)'
                         : String(body.get('text')||'').trim();
      if(!audio && text.length < 10) return json({detail:'Cevap en az 10 karakter olmalı.'}, 422);
      const last = s.turns[s.turns.length-1];
      s.turns.push({id:id(), role:'candidate', slot:last.slot, type:'answer', text, input_mode: audio ? 'voice' : 'text'});
      next(kind, s); save(st); return json(pub(kind, s));
    }
    if(action==='devam'){ next(kind, s); save(st); return json(pub(kind, s)); }
    return json({detail:'İşlem yok.'}, 404);
  };
})();
</script>
"""

if __name__ == "__main__":
    print(build(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "artifacts" / "ernasa_akademi_v10_cevrimdisi_tanitim.html")))
