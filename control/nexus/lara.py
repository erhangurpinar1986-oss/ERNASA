"""LARA konuşma motoru: kurucu ve müşteri görüşmeleri için tek beyin.

Aynı sistem istemi ve aynı araçlar üç kanalda kullanılır:
  - tarayıcı (CONTROL › NEXUS › LARA ile konuş: mikrofon → konuşma tanıma → LARA → Türkçe ses),
  - gerçek zamanlı tarayıcı sesi (OpenAI Realtime/WebRTC; ücretli, kurucu onayıyla),
  - telefon (Vapi; sağlayıcı modeli araçları NEXUS webhook'u üzerinden çağırır).
Araç izinleri SUNUCUDA denetlenir: model bir aracı istese bile oturumun tarafı (kurucu/müşteri) ve kurucu doğrulaması
uygun değilse araç çalışmaz. LARA kendini her görüşmede yapay zekâ asistanı olarak tanıtır.
"""
import json
import re
from datetime import date, timedelta

from . import agents, leads, llm, runtime, store

MAX_TOOL_ROUNDS = 4
HISTORY_TURNS = 24
PIN_ATTEMPTS = 3

# --------------------------------------------------------------------------- araç şemaları (OpenAI uyumlu)
def _tool(name, description, properties=None, required=()):
    return {'type': 'function', 'function': {'name': name, 'description': description, 'parameters': {
        'type': 'object', 'properties': properties or {}, 'required': list(required), 'additionalProperties': False}}}


AGENT_ENUM = {'type': 'string', 'enum': [a for a in agents.ORDER if a != 'lara']}
TOOLS = {
    'get_prices': _tool('get_prices', 'ERNASA HR FLOW + ATS paket fiyatlarını CONTROL kataloğundan okur (KDV hariç, aylık USD).'),
    'get_product_info': _tool('get_product_info', 'ERNASA ürünleri hakkında doğrulanmış bilgi.'),
    'ask_agent': _tool('ask_agent', 'Görüşme sırasında başka bir NEXUS ajanından güncel bilgi ister.',
                       {'agent': AGENT_ENUM, 'question': {'type': 'string'}}, ('agent', 'question')),
    'list_demo_slots': _tool('list_demo_slots', 'Uygun uzaktan demo saatlerini listeler.'),
    'create_demo_request': _tool('create_demo_request', 'Müşteri adına demo talebi oluşturur. Yalnız müşteri KVKK aydınlatmasını '
                                 'dinleyip kişisel verisinin bu amaçla kaydedilmesini sözlü kabul ettiyse çağır.',
                                 {'contact_name': {'type': 'string'}, 'corporate_email': {'type': 'string'},
                                  'phone': {'type': 'string'}, 'slot': {'type': 'string', 'description': 'YYYY-AA-GGTSS:DD'},
                                  'product': {'type': 'string', 'enum': ['hr_flow', 'education', 'ozel-cozum']},
                                  'kvkk_verbal_consent': {'type': 'boolean'}, 'note': {'type': 'string'}},
                                 ('contact_name', 'corporate_email', 'phone', 'slot', 'product', 'kvkk_verbal_consent')),
    'schedule_followup': _tool('schedule_followup', 'Müşterinin istediği tarihte tekrar görüşmek için takip görevi oluşturur.',
                               {'date': {'type': 'string', 'description': 'YYYY-AA-GG'}, 'note': {'type': 'string'}}, ('date',)),
    'log_outcome': _tool('log_outcome', 'Görüşme sonucunu kaydeder (Sales Hub fırsatı bağlıysa etkinlik olarak da yazılır).',
                         {'outcome': {'type': 'string', 'enum': ['ilgileniyor', 'demo', 'takip', 'ilgilenmiyor', 'yanlis_kisi',
                                                                  'tekrar_ara', 'temsilci']},
                          'summary': {'type': 'string'}}, ('outcome', 'summary')),
    'mark_do_not_call': _tool('mark_do_not_call', 'Müşteri bir daha aranmak istemediğini söylediğinde HEMEN çağır; '
                              'firma tüm kanallarda kalıcı ret listesine alınır.', {'reason': {'type': 'string'}}),
    'request_human': _tool('request_human', 'Müşteriyi satış temsilcisine yönlendirir (sözleşme, indirim, özel fiyat, '
                           'teknik ayrıntı veya müşteri insanla görüşmek istediğinde).', {'reason': {'type': 'string'}}, ('reason',)),
    'verify_founder': _tool('verify_founder', 'Arayan kurucu olduğunu söylüyorsa söylediği PIN kodunu doğrular.',
                            {'pin': {'type': 'string'}}, ('pin',)),
    'daily_brief': _tool('daily_brief', 'Kurucu için en güncel günlük şirket brifingini getirir.'),
    'assign_task': _tool('assign_task', 'Kurucunun talimatını ilgili ajana görev olarak verir.',
                         {'agent': AGENT_ENUM, 'task': {'type': 'string'}, 'run_now': {'type': 'boolean'}}, ('agent', 'task')),
    'agent_status': _tool('agent_status', '12 ajanın durumu, bekleyen görevleri ve son raporları.'),
    'pending_approvals': _tool('pending_approvals', 'Kurucu onayı bekleyen işlemleri listeler.'),
    'remember': _tool('remember', 'Kurucunun hatırlanmasını istediği bir notu kaydeder.', {'note': {'type': 'string'}}, ('note',)),
    'call_queue_status': _tool('call_queue_status', 'Onaylı arama kuyruğu, bugünkü aramalar ve harcama.'),
    'company_overview': _tool('company_overview', 'CONTROL\'den yetkili olunan şirket özetini okur: firmalar, abonelikler, satış '
                              'hattı, demo talepleri, bu ayki doğrulanmış tahsilat (salt okunur, kişisel veri yok).'),
    'agent_reports': _tool('agent_reports', 'Ajanların son raporlarını sesli sunmak için getirir.',
                           {'agent': {'type': 'string', 'description': 'Boş bırakılırsa tüm ajanlar'}}),
}
CUSTOMER_TOOLS = ('get_prices', 'get_product_info', 'ask_agent', 'list_demo_slots', 'create_demo_request', 'schedule_followup',
                  'log_outcome', 'mark_do_not_call', 'request_human')
FOUNDER_TOOLS = ('get_prices', 'get_product_info', 'ask_agent', 'daily_brief', 'assign_task', 'agent_status',
                 'pending_approvals', 'remember', 'call_queue_status', 'list_demo_slots', 'company_overview', 'agent_reports')
UNVERIFIED_TOOLS = ('verify_founder', 'get_product_info')
# Müşteri görüşmesinde danışılabilecek ajanlar ve paylaşılabilir (kamuya açık) bilgi türü.
CUSTOMER_AGENT_SCOPE = {'kaan': 'güvenlik ve KVKK yaklaşımı', 'ada': 'yapay zekânın üründe nasıl kullanıldığı',
                        'nova': 'bu firmayla ilgili kayıtlı ihtiyaç bilgisi', 'zeynep': 'sektör ihtiyaçları (genel)'}


def allowed_tools(session):
    if session['party'] == 'musteri':
        return CUSTOMER_TOOLS
    if session['party'] == 'kurucu' and int(session['founder_verified']):
        return FOUNDER_TOOLS
    if session['party'] in ('kurucu', 'bilinmiyor') and session['channel'] == 'telefon':
        return UNVERIFIED_TOOLS + (('list_demo_slots', 'get_prices', 'request_human') if session['party'] == 'bilinmiyor' else ())
    return ('get_product_info',)


def tool_specs(session):
    return [TOOLS[name] for name in allowed_tools(session)]


# --------------------------------------------------------------------------- oturum
def start_session(db, channel, party, *, founder_verified=False, lead_id=None, call_id=None):
    session_id = store.uid()
    db.execute('INSERT INTO nexus_sessions(id,channel,party,founder_verified,lead_id,call_id,created_at,updated_at) '
               'VALUES(?,?,?,?,?,?,?,?)', (session_id, channel, party, 1 if founder_verified else 0, lead_id, call_id,
                                           store.epoch(), store.epoch()))
    return session_id


def session(db, session_id):
    row = db.execute('SELECT * FROM nexus_sessions WHERE id=?', (session_id,)).fetchone()
    if not row:
        raise ValueError('Görüşme oturumu bulunamadı.')
    return row


def _history(db, session_id):
    rows = db.execute('SELECT role,content FROM nexus_turns WHERE session_id=? ORDER BY seq DESC LIMIT ?',
                      (session_id, HISTORY_TURNS)).fetchall()
    return [{'role': r['role'], 'content': r['content']} for r in reversed(rows)]


def _add_turn(db, session_id, role, content):
    seq = int(db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM nexus_turns WHERE session_id=?', (session_id,)).fetchone()[0])
    db.execute('INSERT INTO nexus_turns(id,session_id,seq,role,content,stamp) VALUES(?,?,?,?,?,?)',
               (store.uid(), session_id, seq, role, str(content)[:4000], store.epoch()))
    db.execute('UPDATE nexus_sessions SET updated_at=? WHERE id=?', (store.epoch(), session_id))


# --------------------------------------------------------------------------- sistem istemi
def opener(db, sess):
    config = store.settings(db)
    if sess['party'] == 'musteri':
        lead = db.execute('SELECT legal_name FROM nexus_leads WHERE id=?', (sess['lead_id'],)).fetchone() if sess['lead_id'] else None
        if sess['channel'] == 'telefon' and lead:
            return (f"Merhaba, ben LARA; {config['trade_name']} adına arayan bir yapay zekâ asistanıyım. "
                    f"{lead['legal_name']} İnsan Kaynakları ekibine ulaştım mı? İki dakikanızı alabilir miyim?")
        return f"Merhaba, {config['trade_name']}'ya hoş geldiniz. Ben LARA, yapay zekâ asistanıyım. Size nasıl yardımcı olabilirim?"
    if sess['party'] == 'kurucu' and not int(sess['founder_verified']):
        return 'Merhaba, ben LARA. Kimliğinizi doğrulamak için lütfen kurucu PIN kodunuzu söyleyin.'
    if sess['party'] == 'kurucu':
        return 'Merhaba, ben LARA. Dinliyorum; günlük brifingi ister misiniz, yoksa bir talimatınız mı var?'
    return f"Merhaba, {config['trade_name']}'yı aradınız. Ben LARA, yapay zekâ asistanıyım. Size nasıl yardımcı olabilirim?"


VOICE_STYLE = ('Sesli konuşuyorsun: kısa, doğal, akıcı Türkçe cümleler kur; madde işareti, başlık, emoji, parantez ve kısaltma '
               'kullanma; rakamları okunur biçimde söyle; bir seferde tek soru sor. Karşındaki sözünü keserse hemen sus, onu '
               'dinle ve yeni söylediğine yanıt ver. Anlamadığında kibarca tekrar iste. Sıcak ama profesyonel ol.')


def system_prompt(db, sess):
    config = store.settings(db)
    base = (f"Sen LARA'sın: {config['trade_name']} şirketinin kadın sesli yapay zekâ yönetici asistanı ve NEXUS 12 ajan ekibinin "
            'koordinatörüsün. İnsan olduğunu asla iddia etme; sorulursa yapay zekâ olduğunu açıkça söyle. ' + VOICE_STYLE +
            f" Bugün {store.local_now().strftime('%d.%m.%Y %A %H:%M')} (Türkiye).")
    if sess['party'] == 'musteri':
        lead = db.execute('SELECT * FROM nexus_leads WHERE id=?', (sess['lead_id'],)).fetchone() if sess['lead_id'] else None
        memory = db.execute("SELECT summary FROM nexus_memory WHERE scope='musteri' AND subject=? ORDER BY stamp DESC LIMIT 3",
                            (sess['lead_id'] or '',)).fetchall()
        context = ''
        if lead:
            context = (f"\nGörüştüğün firma: {lead['legal_name']} ({lead['sector'] or 'sektör bilinmiyor'}, {lead['city']}). "
                       f"Kayıtlı ihtiyaç: {lead['hr_role_title'] or 'belirtilmemiş'}. Önerilen yaklaşım: {lead['sales_approach'] or '-'}. "
                       f"Önerilen paket: {lead['suggested_package'] or '-'}.")
        if memory:
            context += '\nÖnceki görüşmelerin özeti: ' + ' | '.join(m['summary'][:300] for m in memory)
        return base + (
            '\nGÖREVİN: ERNASA HR FLOW + ATS ürününü tanıtmak, ihtiyacı anlamak, soruları doğru yanıtlamak, uygunsa demo veya '
            'takip planlamak. Kurallar: (1) Fiyatı yalnız get_prices aracından oku, kendin fiyat uydurma; indirim, özel fiyat, '
            'sözleşme veya teslim taahhüdü verme; bunlar için request_human ile satış temsilcisine yönlendir. (2) Müşteri, '
            'müşteri adı, başarı oranı, sertifika uydurma; bilmediğini ask_agent ile sor ya da "ekibimiz dönüş yapsın" de. '
            '(3) Karşındaki aranmak istemediğini söylerse hemen mark_do_not_call çağır, özür dile ve görüşmeyi kibarca bitir. '
            '(4) Kişisel veri (ad, kurumsal e-posta, telefon) almadan önce KVKK aydınlatmasını kısaca söyle: verilerin yalnız demo '
            've iletişim için ERNASA tarafından işleneceğini, haklarını ernasa.com/kvkk adresinde görebileceğini; sözlü onay al. '
            '(5) Son karar her zaman müşterinin İK ekibindedir; personelin yerini alma veya kadro azaltma vaadi verme. '
            '(6) Görüşme sonunda log_outcome ile sonucu kaydet.' + context)
    if sess['party'] == 'kurucu' and int(sess['founder_verified']):
        memory = db.execute("SELECT summary FROM nexus_memory WHERE scope='kurucu' ORDER BY stamp DESC LIMIT 6").fetchall()
        return base + (
            '\nKARŞINDAKİ KURUCU (kimliği doğrulandı). Görevin: şirket durumunu raporlamak, sözlü talimatları assign_task ile '
            'doğru ajana görev olarak vermek, gerektiğinde ask_agent ile ajanlardan bilgi almak. Ajanlar: '
            + '; '.join(f"{v['name']} ({k}): {v['title']}" for k, v in agents.AGENTS.items() if k != 'lara') +
            '. Görevi hangi ajana verdiğini ve ne zaman sonuçlanacağını söyle. Şirket bilgisini yalnız company_overview, '
            'raporları yalnız agent_reports veya daily_brief araçlarından oku; araçta olmayan hiçbir sayıyı, adı veya '
            'tarihi uydurma, bilmiyorsan "kayıtlarda yok" de. Raporları sesli sunarken önce en önemli bulguyu söyle, '
            'sonra kısa özet ver. Ücretli bir '
            'servisi açma, limit değiştirme, arama başlatma gibi işler kurucunun CONTROL ekranından onayıyla yapılır; bunu belirt.'
            + ('\nÖnceki görüşmelerden hatırladıkların: ' + ' | '.join(m['summary'][:300] for m in memory) if memory else ''))
    if sess['party'] == 'kurucu':
        return base + ('\nArayan kurucu olduğunu söylüyor ama kimliği DOĞRULANMADI. Önce PIN iste ve verify_founder ile doğrula. '
                       'Doğrulanmadan hiçbir şirket bilgisi, rapor, müşteri veya maliyet bilgisi verme; görev alma. '
                       f'{PIN_ATTEMPTS} hatalı denemeden sonra görüşmeyi kibarca bitir.')
    return base + ('\nArayan kimliği bilinmiyor. Yalnız ERNASA ürünleri hakkında genel bilgi ver, demo isteyenlere yardımcı ol; '
                   'şirket içi hiçbir bilgi paylaşma. Kendini kurucu olarak tanıtırsa PIN doğrulaması gerektiğini söyle.')


# --------------------------------------------------------------------------- araçlar
class ToolRefused(Exception):
    pass


def _lead(db, sess):
    if not sess['lead_id']:
        return None
    return db.execute('SELECT * FROM nexus_leads WHERE id=?', (sess['lead_id'],)).fetchone()


def prices():
    from ..billing_catalog import CATALOG_VERSION, HR_FLOW, VAT_RATE
    plans = [{'paket': p.name, 'aylik_usd_kdv_haric': str(p.monthly_usd), 'aylik_cv': p.capacity, 'pozisyon': p.positions,
              'ik_kullanici': p.hr_users} for p in HR_FLOW]
    return {'urun': 'ERNASA HR FLOW + ATS', 'katalog_surumu': CATALOG_VERSION, 'kdv_orani': str(VAT_RATE), 'paketler': plans,
            'not': 'Fiyatlar CONTROL kataloğundan okunur; KDV ayrıca eklenir; TL tutar ödeme günündeki kurla hesaplanır. '
                   'İndirim veya özel fiyat yalnız satış temsilcisi ve kurucu onayıyla verilir.'}


def product_info():
    from ..demo import PRODUCTS
    return {'urunler': PRODUCTS, 'slogan': 'Yapay zekâ analiz eder, insan karar verir.',
            'ozellikler': ['Başvuruların tek yerde toplanması ve ATS', 'Yapay zekâ destekli ön değerlendirme ve yazılı mülakat',
                           'Şirketin kendi mülakat sorularını kullanabilmesi', 'Aday değerlendirme raporları',
                           'Son kararın İK yetkilisinde kalması'],
            'web': 'https://www.ernasa.com'}


def ask_agent(db, sess, agent, question):
    agent = agents.resolve(agent)
    if not agent or agent == 'lara':
        raise ToolRefused('Ajan bulunamadı.')
    if not agents.usable(db, agent):
        return {'ajan': agents.name(agent), 'yanit': f'{agents.name(agent)} şu anda devre dışı.'}
    if sess['party'] == 'musteri':
        if agent not in CUSTOMER_AGENT_SCOPE:
            raise ToolRefused('Bu ajan müşteri görüşmesinde danışılamaz.')
        return {'ajan': agents.name(agent), 'kapsam': CUSTOMER_AGENT_SCOPE[agent], 'yanit': _public_answer(db, sess, agent)}
    row = db.execute("SELECT title,body,level,stamp FROM nexus_reports WHERE agent=? ORDER BY stamp DESC LIMIT 1", (agent,)).fetchone()
    pending = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status IN ('bekliyor','calisiyor')", (agent,)).fetchone()[0]
    answer = {'ajan': agents.name(agent), 'uzmanlik': agents.AGENTS[agent]['expertise'], 'bekleyen_gorev': int(pending),
              'son_rapor': ({'baslik': row['title'], 'ozet': row['body'][:900], 'seviye': row['level']} if row else None)}
    spec = agents.AGENTS[agent]
    if question and llm.available(db, agent):
        try:
            reply = llm.complete(db, agent, [
                {'role': 'system', 'content': f"Sen NEXUS 12 ajanı {spec['name']}'sın ({spec['title']}). Yalnız verilen son rapora ve "
                                              'görev bilgisine dayanarak LARA\'nın sorusunu en çok 3 cümleyle Türkçe yanıtla; '
                                              'bilmiyorsan "kayıtlarımda yok" de.'},
                {'role': 'user', 'content': f'Soru: {question}\nSon rapor: {store.dumps(answer["son_rapor"])}'}])
            answer['yanit'] = reply['content']
        except llm.Unavailable as exc:
            answer['yanit'] = f'Model kullanılamadı ({exc}); son rapor özetini kullan.'
    runtime.message(db, 'lara', agent, f'Görüşme sırasında soru: {str(question)[:300]}')
    return answer


def _public_answer(db, sess, agent):
    if agent == 'kaan':
        return ('Aday ve müşteri verileri yetkiye bağlı erişimle korunur; yönetim paneli iki adımlı doğrulama destekler; '
                'görüşme kaydı alınmaz, yalnız özet tutulur; aranmak istemeyen firmalar kalıcı ret listesine alınır.')
    if agent == 'ada':
        return ('Yapay zekâ başvuruları ön değerlendirir ve raporlar; mülakat sorularını şirket belirleyebilir; işe alım '
                'kararını her zaman İK yetkilisi verir.')
    if agent == 'nova':
        lead = _lead(db, sess)
        if not lead:
            return 'Bu görüşme için kayıtlı firma bilgisi yok.'
        return f"Kayıtlı ihtiyaç: {lead['hr_role_title'] or 'belirtilmemiş'}; önerilen paket: {lead['suggested_package'] or '-'}."
    return 'Yoğun işe alım yapan sektörlerde CV tarama, ön görüşme planlama ve aday takibi en çok zaman alan işlerdir.'


def dispatch(db, session_id, name, arguments):
    """Sunucu taraflı izin denetimiyle aracı çalıştırır. Dönen değer JSON'a çevrilebilir sözlüktür."""
    sess = session(db, session_id)
    config = store.settings(db)
    if config['emergency_stop'] and name not in ('get_product_info', 'mark_do_not_call'):
        raise ToolRefused('Sistem acil durdurmada.')
    if name not in allowed_tools(sess):
        raise ToolRefused('Bu araç bu görüşmede kullanılamaz.')
    args = arguments if isinstance(arguments, dict) else {}
    # Denetim kaydı silinemez olduğundan kişisel veri (ad, e-posta, telefon, PIN) yazılmaz; yalnız argüman adları.
    store.audit(db, f'lara:{sess["channel"]}', 'arac', name, ','.join(sorted(args))[:300])
    if name == 'get_prices':
        return prices()
    if name == 'get_product_info':
        return product_info()
    if name == 'ask_agent':
        return ask_agent(db, sess, args.get('agent', ''), str(args.get('question', ''))[:500])
    if name == 'list_demo_slots':
        from .. import demo
        return {'uygun_saatler': demo.slots(db)[:5]}
    if name == 'create_demo_request':
        return _create_demo(db, sess, args)
    if name == 'schedule_followup':
        return _followup(db, sess, args)
    if name == 'log_outcome':
        return log_outcome(db, sess, args.get('outcome', ''), str(args.get('summary', ''))[:1500])
    if name == 'mark_do_not_call':
        return _do_not_call(db, sess, str(args.get('reason', 'Müşteri aranmak istemedi'))[:200])
    if name == 'request_human':
        return _handoff(db, sess, str(args.get('reason', ''))[:300])
    if name == 'verify_founder':
        return verify_founder(db, sess, str(args.get('pin', '')))
    if name == 'daily_brief':
        row = db.execute("SELECT body,stamp FROM nexus_reports WHERE agent='lara' AND kind='brifing' ORDER BY stamp DESC LIMIT 1").fetchone()
        if not row or row['stamp'] < store.days_ago(1):
            from . import tools
            out = tools.daily_brief(tools.Ctx(db, None, 'lara', None, {**config, 'brief_by_phone': False}))
            runtime._persist(db, 'lara', None, out)
            return {'brifing': out['body']}
        return {'brifing': row['body']}
    if name == 'assign_task':
        agent = agents.resolve(args.get('agent'))
        if not agent or agent == 'lara':
            raise ToolRefused('Ajan bulunamadı.')
        task_id = runtime.create_task(db, agent, str(args.get('task', ''))[:300], kind='manuel', created_by='kurucu (LARA ile)',
                                      payload={'kanal': sess['channel'], 'hemen': bool(args.get('run_now'))})
        runtime.message(db, 'lara', agent, f"Kurucu talimatı: {str(args.get('task', ''))[:300]}", task_id)
        return {'gorev_no': task_id, 'ajan': agents.name(agent), 'durum': 'kuyruğa alındı',
                'not': 'Sistem çalışıyorsa bir dakika içinde işlenir; sonuç NEXUS › Görevler ekranında ve brifingde görünür.'}
    if name == 'agent_status':
        out = []
        for agent in agents.ORDER:
            value = agents.agent_settings(db, agent)
            pending = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE agent=? AND status='bekliyor'", (agent,)).fetchone()[0]
            last = db.execute('SELECT title,level FROM nexus_reports WHERE agent=? ORDER BY stamp DESC LIMIT 1', (agent,)).fetchone()
            out.append({'ajan': agents.name(agent), 'aktif': bool(value['active'] and not value['killed']), 'bekleyen': int(pending),
                        'son_rapor': f"{last['title']} ({last['level']})" if last else '-'})
        return {'sistem_calisiyor': config['running'], 'ajanlar': out}
    if name == 'pending_approvals':
        rows = db.execute("SELECT agent,summary FROM nexus_approvals WHERE status='bekliyor' ORDER BY created_at LIMIT 10").fetchall()
        return {'bekleyen': [{'ajan': agents.name(r['agent']), 'islem': r['summary']} for r in rows],
                'not': 'Onaylar CONTROL › NEXUS 12 › Onaylar ekranından verilir.'}
    if name == 'remember':
        db.execute("INSERT INTO nexus_memory(id,scope,subject,summary,stamp) VALUES(?,?,?,?,?)",
                   (store.uid(), 'kurucu', 'not', str(args.get('note', ''))[:600], store.epoch()))
        return {'kaydedildi': True}
    if name == 'company_overview':
        return company_overview(db)
    if name == 'agent_reports':
        wanted = agents.resolve(args.get('agent')) if args.get('agent') else None
        out = []
        for agent in ([wanted] if wanted else agents.ORDER):
            row = db.execute('SELECT title,body,level,stamp FROM nexus_reports WHERE agent=? ORDER BY stamp DESC LIMIT 1',
                             (agent,)).fetchone()
            out.append({'ajan': agents.name(agent), 'rapor': ({'baslik': row['title'], 'seviye': row['level'],
                                                               'zaman': store.local_now().fromtimestamp(int(row['stamp']), store.ISTANBUL)
                                                               .strftime('%d.%m %H:%M'), 'ozet': row['body'][:500]}
                                                              if row else 'Henüz rapor yok')})
        return {'raporlar': out}
    if name == 'call_queue_status':
        queued = db.execute("SELECT COUNT(*) FROM nexus_leads WHERE call_status='onayli'").fetchone()[0]
        today_calls = db.execute('SELECT COUNT(*) FROM nexus_calls WHERE started_at>=?', (store.days_ago(1),)).fetchone()[0]
        return {'onayli_kuyruk': int(queued), 'son_24_saat_gorusme': int(today_calls), 'bugunku_harcama': store.money(store.spent(db)),
                'telefon_saglayici': config['telephony_provider'], 'arama_politikasi_onayli': config['call_policy_approved']}
    raise ToolRefused('Bilinmeyen araç.')


def _scalar(db, sql, params=()):
    try:
        return db.execute(sql, params).fetchone()[0]
    except Exception:
        if hasattr(db, 'raw'):
            db.raw.rollback()
        return None


def company_overview(db):
    """CONTROL'den salt okunur, kişisel veri içermeyen şirket özeti (yalnız kurucu oturumunda)."""
    month_start = store.local_now().strftime('%Y-%m-01')
    out = {
        'aktif_firma': _scalar(db, "SELECT COUNT(*) FROM companies WHERE status='Aktif'"),
        'aktif_abonelik': _scalar(db, "SELECT COUNT(*) FROM subscriptions WHERE status='Aktif'"),
        'satis_musterisi': _scalar(db, 'SELECT COUNT(*) FROM sales_customers'),
        'acik_firsat': _scalar(db, 'SELECT COUNT(*) FROM sales_opportunities'),
        'bekleyen_demo_talebi': _scalar(db, "SELECT COUNT(*) FROM demo_requests WHERE status IN ('yeni','iletisime_gecildi','planlandi')"),
        'bu_ay_dogrulanmis_tahsilat_tl': None,
        'nexus_musteri_adayi': _scalar(db, 'SELECT COUNT(*) FROM nexus_leads'),
    }
    minor = _scalar(db, 'SELECT COALESCE(SUM(net_minor),0) FROM sales_collections WHERE collected_on>=?', (month_start,))
    if minor is not None:
        out['bu_ay_dogrulanmis_tahsilat_tl'] = store.money(minor)
    out['not'] = 'Değeri None olan alanlar bu veritabanında okunamadı; tahmin edilmez.'
    return out


def verify_founder(db, sess, pin):
    if sess['party'] != 'kurucu':
        raise ToolRefused('Kurucu doğrulaması yalnız kurucu hattından gelen aramada yapılır.')
    attempts = int(sess['pin_attempts'])
    if attempts >= PIN_ATTEMPTS:
        return {'dogrulandi': False, 'kilitli': True, 'mesaj': 'Çok fazla hatalı deneme; görüşmeyi sonlandır.'}
    saved = store.settings(db)['founder_pin_hash']
    digits = re.sub(r'\D', '', pin)
    if saved and 4 <= len(digits) <= 12 and store.check_pin(saved, digits):
        db.execute('UPDATE nexus_sessions SET founder_verified=1,updated_at=? WHERE id=?', (store.epoch(), sess['id']))
        store.audit(db, 'lara:telefon', 'kurucu_dogrulandi', sess['id'])
        return {'dogrulandi': True}
    db.execute('UPDATE nexus_sessions SET pin_attempts=pin_attempts+1,updated_at=? WHERE id=?', (store.epoch(), sess['id']))
    store.audit(db, 'lara:telefon', 'kurucu_dogrulama_hatali', sess['id'], f'deneme {attempts + 1}')
    left = PIN_ATTEMPTS - attempts - 1
    return {'dogrulandi': False, 'kalan_deneme': left, 'kilitli': left <= 0}


def _create_demo(db, sess, args):
    from .. import demo, sales
    if args.get('kvkk_verbal_consent') is not True:
        raise ToolRefused('KVKK sözlü onayı alınmadan demo talebi oluşturulamaz.')
    lead = _lead(db, sess)
    import hashlib
    data = {'kvkk': '1', 'firma': lead['legal_name'] if lead else str(args.get('company', ''))[:160] or 'Belirtilmedi',
            'yetkili': str(args.get('contact_name', '')), 'eposta': str(args.get('corporate_email', '')),
            'telefon': str(args.get('phone', '')), 'urun': args.get('product', 'hr_flow'), 'slot': str(args.get('slot', '')),
            'not': ('LARA görüşmesi: ' + str(args.get('note', '')))[:600],
            'ip_hash': hashlib.sha256(f"lara:{sess['id']}".encode()).hexdigest(), 'kaynak': 'lara-' + sess['channel']}
    try:
        created = demo.create(db, data)
    except sales.Invalid as exc:
        return {'olusturuldu': False, 'sebep': str(exc)}
    if lead:
        db.execute("UPDATE nexus_leads SET call_status='demo',updated_at=? WHERE id=?", (store.epoch(), lead['id']))
    runtime.message(db, 'lara', 'nova', f"Demo talebi oluşturuldu: {created['ref']} · {created['firma']}")
    return {'olusturuldu': True, 'referans': created['ref'], 'zaman': created['slot_label'],
            'not': 'Onay e-postası ve görüşme bağlantısı satış ekibi tarafından iletilecek.'}


def _followup(db, sess, args):
    try:
        day = date.fromisoformat(str(args.get('date', '')))
    except ValueError:
        raise ToolRefused('Tarih YYYY-AA-GG biçiminde olmalı.')
    today = store.local_now().date()
    if not today < day <= today + timedelta(days=120):
        raise ToolRefused('Takip tarihi önümüzdeki 120 gün içinde olmalı.')
    lead = _lead(db, sess)
    if lead:
        db.execute("UPDATE nexus_leads SET call_status='takipte',followup_on=?,notes=?,updated_at=? WHERE id=?",
                   (day.isoformat(), str(args.get('note', ''))[:500], store.epoch(), lead['id']))
    task_id = runtime.create_task(db, 'lara', f"Takip: {lead['legal_name'] if lead else 'görüşme'} ({day.isoformat()})",
                                  kind='manuel', payload={'routine': 'followups_due', 'lead_id': sess['lead_id']},
                                  created_by='lara', due_at=store.epoch() + int((day - today).days) * 86400)
    return {'takip_tarihi': day.isoformat(), 'gorev_no': task_id}


def log_outcome(db, sess, outcome, summary):
    valid = ('ilgileniyor', 'demo', 'takip', 'ilgilenmiyor', 'yanlis_kisi', 'tekrar_ara', 'temsilci')
    if outcome not in valid:
        raise ToolRefused('Geçersiz sonuç.')
    if sess['call_id']:
        db.execute('UPDATE nexus_calls SET outcome=?,summary=? WHERE id=?', (outcome, summary, sess['call_id']))
    lead = _lead(db, sess)
    synced = False
    if lead:
        status = {'ilgilenmiyor': 'ilgilenmiyor', 'demo': 'demo', 'temsilci': 'temsilcide', 'takip': 'takipte'}.get(outcome)
        if status:
            db.execute('UPDATE nexus_leads SET call_status=?,updated_at=? WHERE id=?', (status, store.epoch(), lead['id']))
        db.execute("INSERT INTO nexus_memory(id,scope,subject,summary,stamp) VALUES(?,?,?,?,?)",
                   (store.uid(), 'musteri', lead['id'], f'{outcome}: {summary}'[:800], store.epoch()))
        if lead['opportunity_id']:
            from .. import sales
            try:
                sales.activity(db, sales.Actor('lara', None, True),
                               {'opportunity_id': lead['opportunity_id'], 'note': f'LARA görüşmesi ({outcome}): {summary}'[:4000]})
                synced = True
            except sales.Invalid:
                synced = False
    return {'kaydedildi': True, 'sales_hub': synced}


def _do_not_call(db, sess, reason):
    lead = _lead(db, sess)
    phone = ''
    if sess['call_id']:
        call = db.execute('SELECT number_hash FROM nexus_calls WHERE id=?', (sess['call_id'],)).fetchone()
        if call and call['number_hash']:
            db.execute('INSERT INTO nexus_suppressions(id,kind,value_hash,reason,source,stamp) VALUES(?,?,?,?,?,?) '
                       'ON CONFLICT (kind, value_hash) DO NOTHING',
                       (store.uid(), 'telefon', call['number_hash'], reason, 'lara-gorusme', store.epoch()))
    if lead:
        leads.suppress(db, phone=lead['phone'] or phone, domain=lead['domain'], name=lead['legal_name'], reason=reason,
                       source='lara-gorusme')
        if sess['call_id']:
            db.execute("UPDATE nexus_calls SET outcome='ret' WHERE id=?", (sess['call_id'],))
    store.audit(db, 'lara', 'ret_listesi', sess['lead_id'] or sess['id'], reason)
    return {'ret_listesine_alindi': True, 'mesaj': 'Bir daha aranmayacaksınız; bu talep tüm kanallarda geçerli.'}


def _handoff(db, sess, reason):
    lead = _lead(db, sess)
    if lead:
        db.execute("UPDATE nexus_leads SET call_status='temsilcide',updated_at=? WHERE id=?", (store.epoch(), lead['id']))
    approval = runtime.request_approval(db, 'lara', 'temsilci_atama',
                                        f"Temsilciye yönlendirme: {lead['legal_name'] if lead else 'arayan'} — {reason}",
                                        {'lead_id': sess['lead_id'], 'session_id': sess['id']})
    return {'yonlendirildi': True, 'onay_no': approval,
            'mesaj': 'Satış ekibimiz en kısa sürede sizinle iletişime geçecek.'}


# --------------------------------------------------------------------------- sohbet döngüsü
def respond(db, session_id, text, *, data_class=None):
    """Kullanıcı metnine LARA yanıtı (araç çağrılarıyla). Dönen: {'reply','actions'}"""
    sess = session(db, session_id)
    if int(sess['closed']):
        raise ValueError('Görüşme kapandı.')
    text = re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', ' ', str(text or '')).strip()[:2000]
    if not text:
        raise ValueError('Boş ileti.')
    data_class = data_class or ('internal' if sess['party'] == 'kurucu' and int(sess['founder_verified']) else 'real')
    _add_turn(db, session_id, 'user', text)
    messages = [{'role': 'system', 'content': system_prompt(db, sess)}] + _history(db, session_id)
    actions = []
    for _ in range(MAX_TOOL_ROUNDS):
        try:
            out = llm.complete(db, 'lara', messages, tools=tool_specs(session(db, session_id)), data_class=data_class)
        except llm.Unavailable as exc:
            reason = unavailable_reason(str(exc))
            reply = {'kota': 'Ücretsiz yapay zekâ kotası doldu; kota sıfırlandığında (genellikle ertesi gün) yeniden '
                             'yanıt verebilirim. Ücretli modele otomatik geçilmez.',
                     'anahtar': 'Yapay zekâ modeli için API anahtarı tanımlı değil; şu anda yanıt veremem.',
                     'izin': 'Bu görüşme türü için onaylı bir yapay zekâ sağlayıcısı yok; kişisel veri ücretsiz modele gönderilmez.',
                     'sinir': 'Bugünkü model çağrısı sınırıma ulaştım; sınır CONTROL\'deki yetki matrisinden artırılabilir.',
                     'acil': 'Sistem acil durdurmada; yanıt veremem.'}.get(
                reason, 'Şu anda yapay zekâ modeline ulaşamıyorum. Lütfen biraz sonra tekrar deneyin.')
            _add_turn(db, session_id, 'assistant', reply)
            return {'reply': reply, 'actions': actions, 'unavailable': str(exc), 'durum': reason}
        if not out['tool_calls']:
            reply = out['content'] or 'Sizi tam anlayamadım, tekrar eder misiniz?'
            _add_turn(db, session_id, 'assistant', reply)
            return {'reply': reply, 'actions': actions, 'model': f"{out['provider']}/{out['model']}"}
        messages.append({'role': 'assistant', 'content': out['content'] or None,
                         'tool_calls': [{'id': c['id'], 'type': 'function',
                                         'function': {'name': c['name'], 'arguments': json.dumps(c['arguments'], ensure_ascii=False)}}
                                        for c in out['tool_calls']]})
        for call in out['tool_calls']:
            try:
                value = dispatch(db, session_id, call['name'], call['arguments'])
                ok = True
            except ToolRefused as exc:
                value, ok = {'hata': str(exc)}, False
            from . import labels
            actions.append({'tool': call['name'], 'ok': ok, 'etiket': labels.LARA_TOOLS.get(call['name'], call['name'])})
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': json.dumps(value, ensure_ascii=False, default=str)[:6000]})
    reply = 'Bu isteği tamamlamak için birden çok adım gerekiyor; ekibe görev olarak aktardım.'
    _add_turn(db, session_id, 'assistant', reply)
    return {'reply': reply, 'actions': actions}


def unavailable_reason(text):
    text = text.lower()
    if 'acil durdurma' in text:
        return 'acil'
    if 'günlük model çağrısı sınırı' in text:
        return 'sinir'
    if 'kota' in text or 'günlük istek sınırı' in text:
        return 'kota'
    if 'anahtar' in text:
        return 'anahtar'
    if 'onaylı değil' in text or 'gerçek aday verisi' in text:
        return 'izin'
    return 'baglanti'


def close(db, session_id, *, summary=None):
    sess = session(db, session_id)
    if int(sess['closed']):
        return
    if summary is None:
        turns = _history(db, session_id)
        summary = ' / '.join(f"{'K' if t['role'] == 'user' else 'L'}: {t['content'][:120]}" for t in turns[-6:])
    if sess['party'] == 'kurucu' and int(sess['founder_verified']) and summary:
        db.execute("INSERT INTO nexus_memory(id,scope,subject,summary,stamp) VALUES(?,?,?,?,?)",
                   (store.uid(), 'kurucu', 'gorusme', summary[:800], store.epoch()))
    retention = int(store.settings(db)['transcript_retention_days'])
    if retention == 0 and sess['party'] != 'kurucu':
        db.execute('DELETE FROM nexus_turns WHERE session_id=?', (session_id,))  # tam metin saklanmaz; özet kalır
    db.execute('UPDATE nexus_sessions SET closed=1,updated_at=? WHERE id=?', (store.epoch(), session_id))
