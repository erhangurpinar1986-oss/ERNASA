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

DEMO_REPLIES = ("(Tanıtım yanıtı — gerçek sistemde AI üretir) Anladım. Bunu bizim için somut olarak nasıl ölçersiniz?",
                "(Tanıtım yanıtı — gerçek sistemde AI üretir) Peki maliyet ve sonraki adım ne olur?",
                "(Tanıtım yanıtı — gerçek sistemde AI üretir) Teşekkürler, değerlendirip size döneceğim.")


def build(out_path):
    previous = os.environ.get("ERNASA_ACADEMY_V10")
    os.environ["ERNASA_ACADEMY_V10"] = "on"  # yalnız eklentiyi bu dosyaya eklemek için; sonunda geri alınır
    try:
        return _build(out_path)
    finally:
        if previous is None:
            os.environ.pop("ERNASA_ACADEMY_V10", None)
        else:
            os.environ["ERNASA_ACADEMY_V10"] = previous


def _build(out_path):
    import academy_audio
    import academy_content_v9 as content
    import academy_v10 as v10
    html = content.render_page(academy_audio.ACADEMY_V9_HTML.read_text(encoding="utf-8"))
    html = v10.inject(html)
    import academy_v10_lab as lab
    from control import billing_catalog
    data = {
        "questions": [q["question"] for q in v10.fallback_questions()],
        "slots": [label for _, label in v10.SLOTS],
        "personas": [{"label": v10.persona_public(i), "opening": v10.opening_line(i)} for i in range(len(v10.PERSONAS))],
        "replies": list(DEMO_REPLIES),
        "stages": [{"id": sid, "title": title, "task": task} for sid, title, task in lab.STAGES],
        "scenario": {"notice": "Bütün firmalar, kişiler ve profiller kurgusaldır (sentetik). Hiçbir mesaj gerçek kişilere gönderilmez.",
                     "companies": [{k: v for k, v in c.items() if k != "fit"} for c in lab.COMPANIES],
                     "profiles": {cid: [{"id": p[0], "name": p[1], "title": p[2]} for p in items] for cid, items in lab.PROFILES.items()},
                     "packages": [{"key": f"hr_flow:{p.name}", "label": f"HR FLOW + ATS {p.name} — aylık {p.capacity} CV, {p.positions} pozisyon, {p.hr_users} İK kullanıcısı"}
                                  for p in billing_catalog.HR_FLOW]
                                 + [{"key": f"education:{p.name}", "label": f"Eğitim Platformu {p.name} — aylık {p.capacity} katılımcı"}
                                    for p in billing_catalog.EDUCATION]},
        "phone": list(lab.SCRIPTED_PHONE), "objection": lab.SCRIPTED_OBJECTION["high"],
        "success_bonus": __import__("control.commission_policy", fromlist=["x"]).success_bonus_plan([])["text"],
        "rates": {"first": __import__("control.commission_policy", fromlist=["x"]).ACQUISITION_FIRST,
                  "second": __import__("control.commission_policy", fromlist=["x"]).SECOND_PRODUCT_FIRST},
        "working_days": lab.WORKING_DAYS_60,
    }
    shim = DEMO_SHIM.replace("__DATA__", json.dumps(data, ensure_ascii=False))
    marker = "<script>\n(function(){\n  /* ERNASA Akademi V10"
    assert marker in html, "V10 eklentisi bulunamadı"
    html = html.replace(marker, shim + marker, 1)
    banner = ('<div class="card" role="note" style="border-left:4px solid #b7791f"><b>Çevrimdışı tanıtım dosyası.</b> '
              'Sunucu ve yapay zekâ bağlı değildir: takip soruları ve müşteri yanıtları örnek senaryodur, sesli cevap '
              'Türkçe döküme çevrilmez, laboratuvar aşamaları değerlendirilmez (yalnız kaydedilir), hiçbir veri gönderilmez (yalnız bu '
              'tarayıcıda saklanır). Plan kontrolü CONTROL kataloğuyla tarayıcıda hesaplanır. Gerçek sistemde yanıtları ve '
              'geri bildirimleri CONTROL’de seçilen sağlayıcı (Gemini → Groq) üretir.</div>')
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
      if(vague && follow < 2) return ai(kind, s, slot, 'follow_up', follow ? '(Tanıtım) Bu durumda müşteriye tam olarak ne söylersin ve hangi CONTROL kuralına dayanırsın?' : '(Tanıtım) Bunu somut bir örnek ve bir sayıyla netleştirir misin?');
      if(slot+1 < DATA.questions.length) return ai(kind, s, slot+1, 'main', DATA.questions[slot+1]);
      s.status='completed'; s.completed_at=new Date().toISOString();
      return ai(kind, s, slot, 'closing', 'Teşekkürler, doğrulama tamamlandı.');
    }
    if(answers.length < 2) return ai(kind, s, slot, 'customer', DATA.replies[answers.length-1]);
    ai(kind, s, slot, 'closing', DATA.replies[2]);
    if(slot+1 < DATA.personas.length) return ai(kind, s, slot+1, 'customer', DATA.personas[slot+1].opening);
    s.status='completed'; s.completed_at=new Date().toISOString();
  }
  // ---- laboratuvar (tanıtım: değerlendirme yapılmaz, yalnız kayıt)
  function labState(st){
    const L = st.lab || (st.lab = {done:{}, context:{}, phone:{turns:[{role:'ai', text:DATA.phone[0], source:'standard'}]}});
    const stages = DATA.stages.map((x,i)=>{ const d=L.done[x.id]; const unlocked = i===0 || L.done[DATA.stages[i-1].id];
      return {id:x.id, no:i+1, title:x.title, task:x.task, status: d?'submitted':(unlocked?'open':'locked'), attempts: d?d.attempts:0,
              can_retry: !!d && d.attempts<3, score:null, source:'demo', checks:[], ai:null, payload: d?d.payload:null}; });
    const n = Object.keys(L.done).length;
    return {stages, completed:n===DATA.stages.length, done:n, total:DATA.stages.length, context:L.context, scenario:DATA.scenario,
            phone:L.phone, objection:{objection:'(Tanıtım itirazı) '+DATA.objection, source:'standard'}};
  }
  // ---- plan kontrolü (CONTROL kataloğu ve oranlarıyla, tarayıcıda)
  function planChecks(p){
    const errors=[], warnings=[]; let revenue=0, commission=0, total=0, first=0, second=0;
    for(const [key,count] of Object.entries(p.packages||{})){ const [prod,name,mode]=key.split(':'); const plan=(CATALOG[prod]||[]).find(x=>x.name===name);
      if(!plan) continue; revenue += Number(plan.monthly_usd)*count; commission += Math.round(Number(plan.basis_usd)*(mode==='second'?DATA.rates.second:DATA.rates.first))/100*count;
      total += count; if(mode==='second') second+=count; else first+=count; }
    if(Math.abs(p.weekly_research - p.daily_research*5) > Math.max(2, p.daily_research)) errors.push('Haftalık araştırma günlük hedefin 5 iş günü karşılığıyla uyumlu değil.');
    const f=[['İlk iletişim',p.contacts,'60 günlük araştırma',p.daily_research*DATA.working_days],['Görüşme',p.meetings,'ilk iletişim',p.contacts],['Demo',p.demos,'görüşme',p.meetings],['Teklif',p.offers,'görüşme',p.meetings],['Satış',p.sales,'teklif',p.offers]];
    for(const [a,v,b,r] of f) if(v>r) errors.push(a+' sayısı ('+v+') '+b+' sayısından ('+r+') fazla olamaz.');
    if(p.sales!==total) errors.push('Hedeflenen satış sayısı paket satırlarının toplamına eşit değil.');
    if(second>first) errors.push('İkinci ürün adedi ilk ürün satışlarından fazla olamaz.');
    const num = v => Number(String(v).replace(/\./g,'').replace(',','.'));
    if(!(Math.abs(num(p.revenue_usd)-revenue)<=1)) errors.push('Toplam satış geliri seçtiğin paketlerin CONTROL fiyatlarıyla tutmuyor.');
    if(!(Math.abs(num(p.commission_usd)-commission)<=1)) errors.push('Beklenen komisyon CONTROL kurallarıyla tutmuyor.');
    if((p.narrative||'').trim().length<150) warnings.push('Uygulama yöntemi en az 150 karakterle açıklanmalı.');
    return {ok:!errors.length, errors, warnings, success_bonus:DATA.success_bonus};
  }
  const realFetch = window.fetch.bind(window);
  window.fetch = async function(url, options){
    const path = String(url);
    if(!path.startsWith('/api/egitim/demo/')) return realFetch(url, options);
    await new Promise(r=>setTimeout(r, 350));
    const st = load(), method = (options && options.method) || 'GET';
    const m = path.match(/\/v10\/(verification|customer)(\/(basla|tur|devam))?$/);
    const body = options && options.body && typeof options.body === 'string' ? JSON.parse(options.body) : null;
    if(path.endsWith('/v10/durum')){ const ls=labState(st);
      return json({verification:{status:(st.verification||{}).status||'not_started'}, customer:{status:(st.customer||{}).status||'not_started'},
        sales_plan:{status: st.plan ? (st.plan.ok?'submitted':'needs_fix') : 'not_started'}, lab:{status: ls.completed?'completed':(ls.done?'started':'not_started'), done:ls.done, total:ls.total}, enabled:true}); }
    if(path.endsWith('/v10/plan/kontrol')) return json(planChecks(body));
    if(path.endsWith('/v10/plan') && method==='POST'){ const r=planChecks(body); st.plan={plan:body, ok:r.ok, version:((st.plan||{}).version||0)+1}; save(st); return json({version:st.plan.version, submitted:true, ...r}); }
    if(path.endsWith('/v10/plan')) return json({plan: st.plan ? {version:st.plan.version, plan:st.plan.plan, ...planChecks(st.plan.plan)} : null, success_bonus:{text:DATA.success_bonus}, working_days:DATA.working_days});
    if(path.endsWith('/v10/lab')){ const r=labState(st); save(st); return json(r); }
    if(path.endsWith('/v10/lab-telefon/tur')){ const L=st.lab; L.phone.turns.push({role:'candidate', text:body.text});
      const n=L.phone.turns.filter(t=>t.role==='candidate').length; if(n<3) L.phone.turns.push({role:'ai', text:'(Tanıtım sorusu) '+DATA.phone[n], source:'standard'});
      save(st); return json(L.phone); }
    const lm = path.match(/\/v10\/lab\/([a-z_]+)$/);
    if(lm){ labState(st); const L=st.lab, id=lm[1], prev=L.done[id];
      if(id==='arastirma' && body.company) L.context.company=body.company; if(id==='karar_verici' && body.profile) L.context.profile=body.profile; if(id==='paket' && body.package) L.context.package=body.package;
      L.done[id]={attempts:(prev?prev.attempts:0)+1, payload:body}; save(st); return json(labState(st)); }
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
