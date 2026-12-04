"""NEXUS çalışma zamanı: düzenli görevler, görev kuyruğu, ajanlar arası devir/mesaj, onay ve acil durdurma.

Döngü (tick) her dakika (CONTROL ağ geçidindeki zamanlayıcı veya /nexus/hook/tick) çalışır:
  1. Acil durdurma açıksa hiçbir şey yapmaz.
  2. Sistem çalışıyorsa her aktif ajanın zamanı gelen düzenli görevini (idempotent anahtarla) kuyruğa ekler.
  3. Zamanı gelen görevleri sırayla, her biri kendi işleminde çalıştırır; sonucu rapor, mesaj, devir ve onay
     talebi olarak kaydeder.
Ajanlar gereksiz model çağrısı yapmaz: düzenli görevler deterministik araçlardır; model yalnız serbest metinli
görevde ve günlük çağrı sınırı içinde kullanılır.
"""
import logging
import os
import threading
import time
from contextlib import closing

from . import agents, labels, llm, store, tools

logger = logging.getLogger(__name__)
MAX_TASKS_PER_TICK = 25


def _connect(target):
    from .. import app as c
    store.ensure_schema(target)
    return c.connect(target)


# --------------------------------------------------------------------------- görevler
def create_task(db, agent, title, *, kind='manuel', payload=None, created_by='kurucu', parent_id=None, idem_key=None,
                due_at=None, priority=5):
    if agent not in agents.AGENTS:
        raise ValueError('Ajan bulunamadı')
    task_id = store.uid()
    now = store.epoch()
    cursor = db.execute('INSERT INTO nexus_tasks(id,agent,kind,title,payload,status,priority,created_by,parent_id,idem_key,due_at,'
                        "created_at,updated_at) VALUES(?,?,?,?,?,'bekliyor',?,?,?,?,?,?,?) ON CONFLICT (idem_key) DO NOTHING",
                        (task_id, agent, kind, str(title)[:300], store.dumps(payload or {}), int(priority), str(created_by)[:80],
                         parent_id, idem_key, due_at or now, now, now))
    return task_id if (cursor.rowcount or 0) > 0 else None


def message(db, sender, recipient, body, task_id=None):
    db.execute('INSERT INTO nexus_messages(id,sender,recipient,task_id,body,stamp) VALUES(?,?,?,?,?,?)',
               (store.uid(), sender, recipient, task_id, str(body)[:1000], store.epoch()))


def request_approval(db, agent, action, summary, payload=None, task_id=None):
    approval_id = store.uid()
    db.execute('INSERT INTO nexus_approvals(id,agent,action,summary,payload,task_id,created_at) VALUES(?,?,?,?,?,?,?)',
               (approval_id, agent, action, str(summary)[:500], store.dumps(payload or {}), task_id, store.epoch()))
    return approval_id


def _period_key(routine, local):
    if routine['cadence'] == 'daily':
        return local.date().isoformat()
    if routine['cadence'] == 'weekly':
        year, week, _ = local.isocalendar()
        return f'{year}-W{week:02d}'
    minutes = int(routine.get('every', 60))
    return str(int(local.timestamp()) // (minutes * 60))


def _due(routine, local):
    if routine['cadence'] == 'tick':
        return True
    clock = local.strftime('%H:%M')
    if routine['cadence'] == 'daily':
        return clock >= routine['at']
    return local.weekday() > routine['weekday'] or (local.weekday() == routine['weekday'] and clock >= routine['at'])


def schedule_routines(db):
    local = store.local_now()
    created = 0
    for agent in agents.ORDER:
        if not agents.usable(db, agent):
            continue
        for routine in agents.AGENTS[agent]['routines']:
            if not agents.usable(db, agent, routine['id']) or not _due(routine, local):
                continue
            key = f"{agent}:{routine['id']}:{_period_key(routine, local)}"
            if create_task(db, agent, labels.routine(routine['id']), kind='rutin', payload={'routine': routine['id']},
                           created_by='zamanlayici', idem_key=key):
                created += 1
    return created


def _persist(db, agent, task_id, out):
    report_id = store.uid()
    db.execute('INSERT INTO nexus_reports(id,agent,kind,day,title,level,body,data,task_id,stamp) VALUES(?,?,?,?,?,?,?,?,?,?)',
               (report_id, agent, out.get('kind', 'rapor'), store.today(), out['title'][:200], out['level'], out['body'][:6000],
                store.dumps(out.get('data', {}))[:200000], task_id, store.epoch()))
    for item in out.get('messages', []):
        message(db, agent, item['to'], item['body'], task_id)
    for item in out.get('delegate', []):
        create_task(db, item['agent'], item['title'], kind=item.get('kind', 'manuel'), payload=item.get('payload'),
                    created_by=agent, parent_id=task_id)
        message(db, agent, item['agent'], f"Görev devredildi: {item['title']}", task_id)
    for item in out.get('approvals', []):
        request_approval(db, agent, item['action'], item['summary'], item.get('payload'), task_id)
    return report_id


def _manual(ctx, task):
    """Serbest metinli görev: önce ajanın kendi aracına eşle, olmazsa (izinliyse) modelle yanıtla."""
    payload = store.loads(task['payload'], {})
    routine = payload.get('routine')
    spec = agents.AGENTS[ctx.agent]
    if not routine:
        text = task['title'].lower()
        for candidate in spec['tools']:
            if candidate in tools.ROUTINES and any(word in text for word in _KEYWORDS.get(candidate, ())):
                routine = candidate
                break
    if routine and routine in tools.ROUTINES and routine in spec['tools']:
        return tools.ROUTINES[routine](ctx)
    if not llm.available(ctx.db, ctx.agent):
        return tools.result(task['title'], 'Bu görev ajanın araçlarıyla eşleşmedi ve uygun model sağlayıcısı yok; '
                                           'kurucu incelemesine bırakıldı.', 'uyari', kind='manuel')
    latest = ctx.db.execute('SELECT title,body FROM nexus_reports WHERE agent=? ORDER BY stamp DESC LIMIT 3', (ctx.agent,)).fetchall()
    context = '\n'.join(f"- {r['title']}: {r['body'][:600]}" for r in latest) or '- (henüz rapor yok)'
    answer = llm.complete(ctx.db, ctx.agent, [
        {'role': 'system', 'content': f"Sen ERNASA NEXUS 12 ekibinden {spec['name']} ({spec['title']}) ajanısın. Uzmanlık: "
                                      f"{spec['expertise']}. Yetki sınırın: {spec['autonomy']}. Kurucu onayı gerektiren işler: "
                                      f"{', '.join(spec['approval']) or 'yok'}. Yalnız verilen kayıtlara dayan; bilmediğini "
                                      'uydurma; fiyat, indirim veya taahhüt verme. Türkçe, kısa ve uygulanabilir yaz.'},
        {'role': 'user', 'content': f'Görev: {task["title"]}\nAyrıntı: {store.dumps(payload)[:1500]}\nSon raporların:\n{context}'}])
    return tools.result(task['title'], answer['content'] or '(boş yanıt)', 'bilgi',
                        {'model': f"{answer['provider']}/{answer['model']}"}, kind='manuel')


_KEYWORDS = {
    'daily_brief': ('brifing', 'günlük rapor', 'özet'), 'security_audit': ('güvenlik', 'denetim'),
    'cost_report': ('maliyet', 'harcama', 'bütçe'), 'infra_health': ('altyapı', 'veritabanı', 'sunucu'),
    'qa_checks': ('kalite', 'test', 'tutarlılık'), 'ai_health': ('model', 'yapay zekâ', 'yapay zeka', 'kota'),
    'simulation_suite': ('benzetim', 'simülasyon', 'senaryo'), 'tech_watch': ('teknoloji', 'ar-ge', 'arge'),
    'ux_audit': ('erişilebilirlik', 'ux', 'arayüz'), 'pipeline_report': ('huni', 'havuz', 'müşteri adayı'),
    'build_call_queue': ('kuyruk', 'arama listesi'), 'market_analysis': ('pazar', 'strateji', 'sektör'),
    'engineering_triage': ('mühendislik', 'hata', 'issue'), 'process_call_queue': ('aramaları başlat',),
    'followups_due': ('takip',),
}


def execute(target, task_id, *, actor='zamanlayici'):
    """Tek görevi kendi işleminde çalıştırır. Dönen: (durum, rapor_id)."""
    with closing(_connect(target)) as db:
        task = db.execute('SELECT * FROM nexus_tasks WHERE id=?', (task_id,)).fetchone()
        config = store.settings(db)
        if not task or task['status'] not in ('bekliyor', 'onay_bekliyor'):
            return (task['status'] if task else 'yok'), None
        if config['emergency_stop']:
            return 'acil_durdurma', None
        if not agents.usable(db, task['agent']):
            return 'ajan_kapali', None
        if task['kind'] == 'bulgu' and task['agent'] == 'mert':
            return 'triyaj_bekliyor', None  # Mert'in günlük triyajı toplu işler
        claimed = db.execute("UPDATE nexus_tasks SET status='calisiyor',attempts=attempts+1,updated_at=? WHERE id=? "
                             "AND status IN ('bekliyor','onay_bekliyor')", (store.epoch(), task_id)).rowcount
        db.commit()
        if not claimed:
            return 'baska_isci', None
    status, report_id, error = 'tamamlandi', None, ''
    try:
        with closing(_connect(target)) as db:
            task = db.execute('SELECT * FROM nexus_tasks WHERE id=?', (task_id,)).fetchone()
            ctx = tools.Ctx(db, target, task['agent'], task)
            payload = store.loads(task['payload'], {})
            if task['kind'] == 'rutin':
                out = tools.ROUTINES[payload['routine']](ctx)
            elif task['kind'] == 'bulgu':
                out = tools.result(task['title'], f"{agents.name(task['created_by'])} bulgusu kaydedildi: "
                                                  f"{store.dumps(payload)[:400]}", 'uyari', kind='bulgu')
            else:
                out = _manual(ctx, task)
            report_id = _persist(db, task['agent'], task_id, out)
            db.execute("UPDATE nexus_tasks SET status='tamamlandi',result=?,updated_at=? WHERE id=?",
                       (out['body'][:2000], store.epoch(), task_id))
            db.commit()
    except Exception as exc:  # hata ayrıntısı (gizli veri içermeyen tür adı) kaydedilir
        logger.exception('NEXUS task failed')
        status, error = 'basarisiz', describe_error(exc)
        with closing(_connect(target)) as db:
            db.execute("UPDATE nexus_tasks SET status='basarisiz',error=?,updated_at=? WHERE id=?", (error, store.epoch(), task_id))
            if task and task['agent'] != 'mert':
                create_task(db, 'mert', f"Görev hatası: {agents.name(task['agent'])} · {task['title'][:80]}", kind='bulgu',
                            payload={'source': task['agent'], 'detail': error}, created_by='defne')
            db.commit()
    return status, report_id


def describe_error(exc):
    """Görev hatasının gerçek nedeni (Türkçe başlık + özgün ileti); olası gizli değerler maskelenir."""
    import re
    known = {'Unavailable': 'Yapay zekâ modeli kullanılamadı', 'LimitReached': 'Harcama limiti doldu',
             'TelephonyError': 'Telefon hizmeti hatası', 'OperationalError': 'Veritabanı işlemi tamamlanamadı',
             'KeyError': 'Beklenen bir kayıt alanı bulunamadı', 'ValueError': 'Geçersiz değer', 'TimeoutError': 'Zaman aşımı',
             'ConnectionError': 'Bağlantı hatası', 'RateLimitError': 'Sağlayıcı istek sınırı veya kota (HTTP 429)'}
    name = type(exc).__name__
    detail = re.sub(r'(sk-|gsk_|AIza|Bearer\s+)[A-Za-z0-9_\-]{6,}', r'\1***', str(exc))[:300]
    head = known.get(name, 'Beklenmeyen hata')
    return f'{head}: {detail} ({name})' if detail else f'{head} ({name}).'


def recover_interrupted(db, minutes=15):
    """Sunucu yeniden başlarsa yarım kalan görevler kaybolmaz: yeniden kuyruğa alınır (en çok 3 deneme)."""
    cutoff = store.epoch() - minutes * 60
    requeued = db.execute("UPDATE nexus_tasks SET status='bekliyor',error=?,updated_at=? WHERE status='calisiyor' AND updated_at<? "
                          'AND attempts<3', ('Sunucu yeniden başladığı için yeniden kuyruğa alındı.', store.epoch(), cutoff)).rowcount
    failed = db.execute("UPDATE nexus_tasks SET status='basarisiz',error=?,updated_at=? WHERE status='calisiyor' AND updated_at<?",
                        ('Üç denemede tamamlanamadı (sunucu kesintisi).', store.epoch(), cutoff)).rowcount
    return (requeued or 0) + (failed or 0)


def heartbeat(db, value):
    import socket
    # Denetim kaydına yazılmaz (her dakika); yalnız ayar satırı güncellenir.
    db.execute("DELETE FROM nexus_settings WHERE key='scheduler_heartbeat'")
    db.execute('INSERT INTO nexus_settings(key,value_json,updated_at,updated_by) VALUES(?,?,?,?)',
               ('scheduler_heartbeat', store.dumps({**value, 'at': store.epoch(), 'host': socket.gethostname()[:40]}),
                store.epoch(), 'zamanlayici'))


def tick(target):
    """Bir zamanlayıcı döngüsü. Dönen: {'scheduled','executed','skipped'}. Her döngü kalp atışı yazar."""
    with closing(_connect(target)) as db:
        config = store.settings(db)
        if config['emergency_stop'] or not config['running']:
            out = {'scheduled': 0, 'executed': 0, 'skipped': 'acil_durdurma' if config['emergency_stop'] else 'duraklatildi'}
            heartbeat(db, out)
            db.commit()
            return out
        recovered = recover_interrupted(db)
        scheduled = schedule_routines(db)
        db.commit()
        due = [r['id'] for r in db.execute("SELECT id FROM nexus_tasks WHERE status='bekliyor' AND due_at<=? AND NOT "
                                           "(agent='mert' AND kind='bulgu') ORDER BY priority, due_at LIMIT ?",
                                           (store.epoch(), MAX_TASKS_PER_TICK)).fetchall()]
    executed = failed = 0
    for task_id in due:
        state, _ = execute(target, task_id)
        executed += state in ('tamamlandi', 'basarisiz')
        failed += state == 'basarisiz'
    out = {'scheduled': scheduled, 'executed': executed, 'failed': failed, 'recovered': recovered, 'skipped': ''}
    with closing(_connect(target)) as db:
        heartbeat(db, out)
        db.commit()
    return out


def run_routine_now(target, agent, routine, actor):
    """Kurucunun 'şimdi çalıştır' komutu (sistem duraklatılmış olsa da; acil durdurmada çalışmaz)."""
    with closing(_connect(target)) as db:
        if routine not in agents.AGENTS[agent]['tools']:
            raise ValueError('Bu araç bu ajana ait değil.')
        task_id = create_task(db, agent, f'Elle çalıştırma: {labels.routine(routine)}', kind='rutin', payload={'routine': routine},
                              created_by=actor)
        store.audit(db, actor, 'simdi_calistir', agent, routine)
        db.commit()
    return task_id, execute(target, task_id, actor=actor)


# --------------------------------------------------------------------------- onaylar
def decide(db, approval_id, decision, actor):
    from . import leads
    row = db.execute("SELECT * FROM nexus_approvals WHERE id=? AND status='bekliyor'", (approval_id,)).fetchone()
    if not row:
        raise ValueError('Bekleyen onay bulunamadı.')
    payload = store.loads(row['payload'], {})
    outcome = ''
    status = 'reddedildi'
    if decision == 'onayla':
        status = 'uygulandi'
        if row['action'] == 'arama_listesi':
            outcome = f"{leads.approve(db, payload.get('lead_ids', []), actor)} firma onaylı arama listesine eklendi."
        elif row['action'] == 'github_issue':
            outcome = _github_issues(payload.get('drafts', []))
            status = 'uygulandi' if outcome.startswith('Açıldı') else 'onaylandi'
        elif row['action'] == 'limit_degisikligi':
            outcome = 'Kurucu limiti NEXUS › Maliyet ekranından günceller; onay kaydedildi.'
            status = 'onaylandi'
        else:
            outcome = 'Onay kaydedildi.'
            status = 'onaylandi'
    elif row['action'] == 'arama_listesi':
        leads.reject(db, payload.get('lead_ids', []), actor)
        outcome = 'Firmalar yeniden "yeni" durumuna alındı.'
    db.execute('UPDATE nexus_approvals SET status=?,decided_by=?,decided_at=?,outcome=? WHERE id=?',
               (status, str(actor)[:80], store.epoch(), outcome[:500], approval_id))
    store.audit(db, actor, 'onay_' + decision, row['action'], outcome)
    message(db, 'kurucu', row['agent'], f"Onay kararı ({decision}): {row['summary'][:200]}")
    return status, outcome


def _github_issues(drafts):
    """Kurucu onayından sonra GitHub issue açar (yalnız ERNASA_NEXUS_GITHUB_TOKEN + _REPO tanımlıysa)."""
    import json
    import urllib.request
    token, repo = os.getenv('ERNASA_NEXUS_GITHUB_TOKEN', ''), os.getenv('ERNASA_NEXUS_GITHUB_REPO', '')
    if not token or not repo or '/' not in repo:
        return 'GitHub anahtarı tanımlı değil; taslaklar Mert raporunda duruyor.'
    opened = 0
    for draft in drafts[:10]:
        request = urllib.request.Request(f'https://api.github.com/repos/{repo}/issues', method='POST',
                                         data=json.dumps({'title': '[NEXUS] ' + draft['title'][:200],
                                                          'body': draft['body'][:6000]}).encode(),
                                         headers={'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json',
                                                  'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                opened += response.status == 201
        except Exception as exc:
            return f'GitHub isteği başarısız ({type(exc).__name__}); {opened} kayıt açıldı.'
    return f'Açıldı: {opened} GitHub kaydı.'


# --------------------------------------------------------------------------- acil durdurma
def emergency(db, on, actor):
    store.save_setting(db, 'emergency_stop', bool(on), actor)
    if on:
        store.save_setting(db, 'running', False, actor)
        db.execute("UPDATE nexus_tasks SET status='iptal',error='Acil durdurma',updated_at=? WHERE status='bekliyor'",
                   (store.epoch(),))


def kill_agent(db, agent, on, actor):
    value = agents.agent_settings(db, agent)
    value['killed'] = 1 if on else 0
    agents.save_agent_settings(db, agent, value, actor)
    if on:
        db.execute("UPDATE nexus_tasks SET status='iptal',error='Ajan acil durduruldu',updated_at=? WHERE agent=? AND status='bekliyor'",
                   (store.epoch(), agent))


# --------------------------------------------------------------------------- zamanlayıcı
_scheduler = {'thread': None, 'stop': None, 'last': None, 'error': ''}


def start_scheduler(target, interval=60):
    """CONTROL ağ geçidinde varsayılan olarak başlar (ERNASA_NEXUS_SCHEDULER=0 kapatır). Ajan görevleri yalnız sistem
    CONTROL'de 'çalışıyor' iken yürütülür; her döngü kalp atışı yazar. İlk döngü 5 saniye sonra."""
    if _scheduler['thread'] and _scheduler['thread'].is_alive():
        return False
    stop = threading.Event()

    try:  # açılışta anahtar teşhisi (yalnız ad ve durum; değer yazılmaz)
        for provider, info in llm.key_report().items():
            print(f"NEXUS_KEYS provider={provider} state={info['durum']} similar={','.join(info['benzer']) or '-'}", flush=True)
    except Exception as exc:
        print(f'NEXUS_KEYS error={type(exc).__name__}', flush=True)

    def loop():
        wait = 5
        while not stop.wait(wait):
            wait = interval
            try:
                tick(target)
                _scheduler['last'], _scheduler['error'] = int(time.time()), ''
            except Exception as exc:
                _scheduler['error'] = type(exc).__name__
                logger.exception('NEXUS scheduler tick failed')

    thread = threading.Thread(target=loop, name='nexus-scheduler', daemon=True)
    _scheduler.update(thread=thread, stop=stop)
    thread.start()
    return True


def stop_scheduler():
    if _scheduler['stop']:
        _scheduler['stop'].set()


def scheduler_state():
    thread = _scheduler['thread']
    return {'alive': bool(thread and thread.is_alive()), 'last': _scheduler['last'], 'error': _scheduler['error']}
