"""Ajanların gerçek iş yapan araçları.

Her araç `run(ctx)` biçimindedir ve şu sözlüğü döndürür:
    {'title', 'level' (bilgi/uyari/kritik), 'body' (Türkçe özet), 'data' (sayısal ayrıntı),
     'delegate': [{'agent','title','kind','payload'}], 'messages': [{'to','body'}],
     'approvals': [{'action','summary','payload'}]}
Araçlar varsayılan olarak salt okunurdur. Veri değiştiren adımlar (görev kapatma, kuyruk önerisi) yalnız NEXUS
tablolarında yapılır; fiyat, komisyon, tahsilat, aday veya sözleşme kayıtlarına yazılmaz.
Gizli anahtarların yalnız VARLIĞI ve UZUNLUĞU okunur; değerleri hiçbir rapora yazılmaz.
"""
import os
import re
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from . import agents, store

ROOT = Path(__file__).resolve().parents[2]


class Ctx:
    def __init__(self, db, target, agent, task=None, config=None):
        self.db, self.target, self.agent, self.task = db, target, agent, task
        self.config = config or store.settings(db)


def result(title, body, level='bilgi', data=None, **extra):
    out = {'title': title, 'body': body, 'level': level, 'data': data or {},
           'delegate': [], 'messages': [], 'approvals': []}
    out.update(extra)
    return out


def _table_exists(db, name):
    try:
        db.execute(f'SELECT 1 FROM {name} LIMIT 1').fetchall()
        return True
    except Exception:
        _rollback(db)
        return False


def _rollback(db):
    try:
        if hasattr(db, 'raw'):
            db.raw.rollback()
    except Exception:
        pass


def _count(db, sql, params=()):
    try:
        return int(db.execute(sql, params).fetchone()[0])
    except Exception:
        _rollback(db)
        return None


def env_length(name):
    return len(os.getenv(name, '') or '')


# =========================================================================== LARA
def daily_brief(ctx):
    """Kurucu brifingi: her ajanın son raporu + bekleyen onaylar + görüşmeler + maliyet."""
    db = ctx.db
    since = store.days_ago(1)
    lines, levels = [], {'kritik': 0, 'uyari': 0}
    for agent in agents.ORDER:
        if agent == 'lara':
            continue
        row = db.execute("SELECT title,body,level,stamp FROM nexus_reports WHERE agent=? AND kind!='brifing' "
                         'ORDER BY stamp DESC LIMIT 1', (agent,)).fetchone()
        if row and row['stamp'] >= since:
            if row['level'] in levels:
                levels[row['level']] += 1
            mark = {'kritik': '‼', 'uyari': '!'}.get(row['level'], '•')
            lines.append(f"{mark} {agents.name(agent)}: {row['body'].splitlines()[0][:220]}")
        else:
            lines.append(f'• {agents.name(agent)}: son 24 saatte rapor yok.')
    approvals = _count(db, "SELECT COUNT(*) FROM nexus_approvals WHERE status='bekliyor'") or 0
    calls = db.execute("SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN outcome IN ('demo','ilgileniyor') THEN 1 ELSE 0 END),0) AS good "
                       'FROM nexus_calls WHERE started_at>=?', (since,)).fetchone()
    notes = db.execute("SELECT sender,body FROM nexus_messages WHERE recipient='lara' AND stamp>=? ORDER BY stamp DESC LIMIT 5",
                       (since,)).fetchall()
    for note in notes:
        lines.append(f"✉ {agents.name(note['sender'])} → LARA: {note['body'][:200]}")
    cost_day, cost_month = store.spent(db, basis='gercek'), store.spent(db, period='month', basis='gercek')
    head = (f"Günaydın. Son 24 saatte {calls['n']} görüşme ({calls['good']} olumlu), {approvals} onay bekleyen işlem, "
            f"bugünkü harcama {store.money_split(db)}, bu ay {store.money_split(db, period='month')}. "
            f"Kritik bulgu: {levels['kritik']}, uyarı: {levels['uyari']}.")
    level = 'kritik' if levels['kritik'] else 'uyari' if levels['uyari'] or approvals else 'bilgi'
    if ctx.config.get('brief_by_phone'):
        from . import telephony
        try:
            telephony.place_call(db, founder=True, config=ctx.config)
            lines.append('☎ Brifing için kurucu telefonla arandı (PIN doğrulamasıyla sunulacak).')
        except (telephony.TelephonyError, store.LimitReached) as exc:
            lines.append(f'☎ Telefonla brifing yapılamadı: {exc}')
    return result('Günlük kurucu brifingi', head + '\n' + '\n'.join(lines), level,
                  {'calls': calls['n'], 'positive': calls['good'], 'approvals': approvals,
                   'cost_day_minor': cost_day, 'cost_month_minor': cost_month, **levels}, kind='brifing')


def process_call_queue(ctx):
    from . import telephony
    return telephony.process_queue(ctx)


def followups_due(ctx):
    db = ctx.db
    rows = db.execute("SELECT id,legal_name,followup_on FROM nexus_leads WHERE followup_on!='' AND followup_on<=? "
                      "AND call_status IN ('takipte','arandi')", (store.today(),)).fetchall()
    out = result('Takip görevleri', f'{len(rows)} firmanın takip tarihi geldi.', 'uyari' if rows else 'bilgi',
                 {'due': len(rows)})
    for row in rows:
        db.execute("UPDATE nexus_leads SET call_status='onay_bekliyor',updated_at=? WHERE id=?", (store.epoch(), row['id']))
        out['approvals'].append({'action': 'arama_listesi', 'summary': f"Takip araması: {row['legal_name']} ({row['followup_on']})",
                                 'payload': {'lead_ids': [row['id']]}})
    return out


# =========================================================================== NOVA
def pipeline_report(ctx):
    db = ctx.db
    data = {}
    for row in db.execute('SELECT category, call_status, COUNT(*) AS n FROM nexus_leads GROUP BY category, call_status').fetchall():
        data.setdefault(row['category'], {})[row['call_status']] = int(row['n'])
    total = sum(sum(v.values()) for v in data.values())
    a_count = sum(data.get('A', {}).values())
    new_today = _count(db, 'SELECT COUNT(*) FROM nexus_leads WHERE created_at>=?', (store.days_ago(1),)) or 0
    demos = _count(db, "SELECT COUNT(*) FROM demo_requests WHERE source LIKE ?", ('lara%',)) if _table_exists(db, 'demo_requests') else None
    queued = sum(v.get('onayli', 0) for v in data.values())
    body = (f'Havuzda {total} firma (A: {a_count}); son 24 saatte {new_today} yeni kayıt; onaylı arama kuyruğu {queued}; '
            f'LARA kaynaklı demo talebi {demos if demos is not None else "ölçülemedi"}.')
    return result('Satış hunisi', body, 'bilgi', {'by_category': data, 'total': total, 'new_today': new_today,
                                                  'queued': queued, 'lara_demos': demos})


def build_call_queue(ctx, limit=10):
    """Uygun A kayıtlarını kurucu onayına sunar (otomatik arama listesine eklemez)."""
    from . import leads
    db = ctx.db
    rows = db.execute("SELECT * FROM nexus_leads WHERE category='A' AND call_status='yeni' ORDER BY score DESC, created_at "
                      'LIMIT ?', (limit * 3,)).fetchall()
    eligible, rejected = [], {}
    for row in rows:
        why = leads.call_block_reason(db, row, ctx.config, for_queue=True)
        if why:
            db.execute("UPDATE nexus_leads SET call_status='uygun_degil',reason=?,updated_at=? WHERE id=?",
                       (why, store.epoch(), row['id']))
            rejected[why] = rejected.get(why, 0) + 1
            continue
        eligible.append(row)
        if len(eligible) >= limit:
            break
    out = result('Arama kuyruğu önerisi', f'{len(eligible)} firma kurucu onayına sunuldu; {sum(rejected.values())} firma uygun değil.',
                 'bilgi', {'proposed': len(eligible), 'rejected': rejected})
    if eligible:
        for row in eligible:
            db.execute("UPDATE nexus_leads SET call_status='onay_bekliyor',updated_at=? WHERE id=?", (store.epoch(), row['id']))
        names = ', '.join(r['legal_name'] for r in eligible[:5]) + (' …' if len(eligible) > 5 else '')
        out['approvals'].append({'action': 'arama_listesi', 'summary': f'{len(eligible)} firmayı arama listesine ekle: {names}',
                                 'payload': {'lead_ids': [r['id'] for r in eligible]}})
    return out


# =========================================================================== ADA
def ai_health(ctx):
    import ai_providers
    data = {'keys': {p: ai_providers.key_configured(p) for p in ai_providers.PROVIDERS}}
    level, notes = 'bilgi', []
    try:
        from contextlib import closing
        from database import get_connection
        ai_providers._ensure()
        with closing(get_connection()) as hr:
            c = hr.cursor()
            c.execute("SELECT provider, status, COUNT(*) AS n, AVG(latency_ms) AS lat FROM ernasa_ai_usage WHERE day=? "
                      'GROUP BY provider, status', (store.now().date().isoformat(),))
            usage = {}
            for row in c.fetchall():
                usage.setdefault(row['provider'], {})[row['status']] = {'n': int(row['n']),
                                                                       'latency_ms': int(row['lat'] or 0)}
        data['usage_today'] = usage
        for provider, states in usage.items():
            total = sum(v['n'] for v in states.values())
            errors = states.get('error', {}).get('n', 0) + states.get('quota', {}).get('n', 0)
            if total >= 10 and errors / total > 0.05:
                level = 'uyari'
                notes.append(f'{provider} hata/kota oranı %{errors * 100 // total}')
    except Exception as exc:  # HR veritabanı bu süreçte yoksa ölçüm atlanır
        data['usage_today'] = None
        notes.append(f'AI kullanım defteri okunamadı ({type(exc).__name__})')
    age = (store.now().date() - __import__('datetime').date.fromisoformat(ai_providers.PRICES_AS_OF)).days
    data['price_table_age_days'] = age
    if age > 45:
        level = 'uyari'
        notes.append(f'Model fiyat tablosu {age} gün önce güncellendi')
    calls = {a: store.llm_calls_today(ctx.db, a) for a in agents.ORDER}
    data['nexus_llm_calls_today'] = calls
    from . import labels
    configured = [labels.get(labels.PROVIDER, p) for p, ok in data['keys'].items() if ok]
    body = (f"Anahtarı tanımlı sağlayıcılar: {', '.join(configured) or 'yok'}. NEXUS'ta bugünkü model çağrısı: "
            f"{sum(calls.values())}. " + ('; '.join(notes) if notes else 'Anormallik yok.'))
    out = result('Yapay zekâ sağlık raporu', body, level, data)
    if age > 45:
        out['delegate'].append({'agent': 'mert', 'title': 'Model fiyat tablosunu güncelle (ai_providers.PRICES_AS_OF)',
                                'kind': 'bulgu', 'payload': {'source': 'ada', 'age_days': age}})
    return out


# =========================================================================== ARAS
def simulation_suite(ctx):
    from . import simulation
    report = simulation.run_suite()
    failed = [c for c in report if not c['ok']]
    body = f'{len(report) - len(failed)}/{len(report)} benzetim senaryosu geçti.' + (
        ' Başarısız: ' + ', '.join(c['name'] for c in failed) if failed else '')
    out = result('LARA güvenlik benzetimi', body, 'kritik' if failed else 'bilgi', {'cases': report}, kind='benzetim')
    for case in failed:
        out['delegate'].append({'agent': 'mert', 'title': f"Benzetim başarısız: {case['name']}", 'kind': 'bulgu',
                                'payload': {'source': 'aras', 'detail': case.get('detail', '')}})
    if failed:
        out['messages'].append({'to': 'lara', 'body': 'Benzetimde başarısız güvenlik senaryosu var; müşteri aramaları '
                                                      'kurucu inceleyene kadar önerilmez.'})
    return out


# =========================================================================== ATLAS
# Kullanılan modellerin sağlayıcı sayfalarında ilan edilen kullanımdan kalkma tarihleri (Aralık 2026 itibarıyla).
WATCH = (
    {'item': 'gemini-live-2.5-flash-native-audio (Vertex AI)', 'retires': '2026-12-13',
     'source': 'https://docs.cloud.google.com/vertex-ai/generative-ai/docs/models/gemini/2-5-flash-live-api'},
    {'item': 'gemini-3.1-flash-live-preview (Gemini Developer API)', 'retires': '2026-11-17',
     'source': 'https://ai.google.dev/gemini-api/docs/pricing'},
)


def tech_watch(ctx):
    import ai_providers
    from datetime import date
    today = store.now().date()
    used = {m for chain in (ai_providers.DEFAULTS['dialog'],) for m in (e['model'] for e in chain)}
    used.add(ctx.config.get('realtime_model', ''))
    soon, notes = [], []
    for item in WATCH:
        days = (date.fromisoformat(item['retires']) - today).days
        in_use = any(item['item'].startswith(m) for m in used if m)
        if days <= 30:
            soon.append({**item, 'days_left': days, 'in_use': in_use})
    provider = ctx.config['telephony_provider']
    from . import labels
    notes.append('Telefon sağlayıcısı seçilmedi (kanal kapalı). Öneri: Netgsm 0850/0216 hattı ile Vapi veya ERNASA SIP köprüsü.'
                 if provider == 'none' else f'Telefon sağlayıcısı: {labels.get(labels.PROVIDER, provider)}.')
    level = 'uyari' if any(s['in_use'] for s in soon) else 'bilgi'
    body = (f'{len(soon)} izlenen model 30 gün içinde kullanımdan kalkıyor veya kalktı'
            + (' (' + '; '.join(f"{s['item']}: {'.'.join(reversed(s['retires'].split('-')))}" for s in soon) + ')' if soon else '')
            + '. ' + ' '.join(notes))
    out = result('Teknoloji izleme', body, level, {'watch': soon, 'telephony_provider': provider})
    for item in soon:
        if item['in_use']:
            out['delegate'].append({'agent': 'ada', 'title': f"Kullanımdan kalkan model: {item['item']}", 'kind': 'bulgu',
                                    'payload': item})
    return out


# =========================================================================== DEFNE
def qa_checks(ctx):
    db = ctx.db
    findings = []
    stuck = db.execute("SELECT id,agent,title FROM nexus_tasks WHERE status='calisiyor' AND updated_at<?",
                       (store.epoch() - 3600,)).fetchall()
    for row in stuck:
        db.execute("UPDATE nexus_tasks SET status='basarisiz',error=?,updated_at=? WHERE id=? AND status='calisiyor'",
                   ('1 saatten uzun süre yanıt vermedi (Defne kapattı).', store.epoch(), row['id']))
        findings.append(f"Takılı görev kapatıldı: {agents.name(row['agent'])} · {row['title']}")
    open_calls = _count(db, "SELECT COUNT(*) FROM nexus_calls WHERE status IN ('planlandi','caliyor','gorusmede') AND started_at<?",
                        (store.epoch() - 3600,)) or 0
    if open_calls:
        findings.append(f'{open_calls} görüşme 1 saattir sonuçsuz (sağlayıcı raporu gelmedi).')
    failed = _count(db, "SELECT COUNT(*) FROM nexus_tasks WHERE status='basarisiz' AND updated_at>=?", (store.days_ago(1),)) or 0
    stale_queue = _count(db, "SELECT COUNT(*) FROM nexus_approvals WHERE status='bekliyor' AND created_at<?", (store.days_ago(7),)) or 0
    if stale_queue:
        findings.append(f'{stale_queue} onay talebi 7 günden uzun süredir bekliyor.')
    demo_late = None
    if _table_exists(db, 'demo_requests'):
        cutoff = (store.now() - timedelta(days=2)).isoformat()
        demo_late = _count(db, "SELECT COUNT(*) FROM demo_requests WHERE status='yeni' AND created<?", (cutoff,))
        if demo_late:
            findings.append(f'{demo_late} demo talebi 2 günden uzun süredir "yeni" durumda.')
    level = 'uyari' if findings else 'bilgi'
    body = ('Bulgular: ' + ' '.join(findings)) if findings else f'Tutarlılık denetimi temiz (son 24 saatte {failed} başarısız görev).'
    out = result('Kalite kontrolü', body, level, {'stuck_closed': len(stuck), 'open_calls': open_calls,
                                                 'failed_24h': failed, 'stale_approvals': stale_queue, 'demo_late': demo_late})
    if stuck or open_calls:
        out['delegate'].append({'agent': 'mert', 'title': 'Kalite bulgusu: takılı görev / sonuçsuz görüşme', 'kind': 'bulgu',
                                'payload': {'source': 'defne', 'detail': body}})
    if demo_late:
        out['messages'].append({'to': 'lara', 'body': f'{demo_late} demo talebi bekliyor; kurucu brifinginde hatırlat.'})
    return out


# =========================================================================== DENİZ
CRITICAL_ENV = ('ERNASA_CONTROL_PUBLIC_ORIGIN', 'ERNASA_CONTROL_DATABASE_URL', 'ERNASA_IK_CONTROL_KEY', 'IK_SESSION_SECRET')


def infra_health(ctx):
    db = ctx.db
    started = time.perf_counter()
    db.execute('SELECT 1').fetchone()
    latency = int((time.perf_counter() - started) * 1000)
    counts = {}
    for table in ('nexus_tasks', 'nexus_reports', 'nexus_calls', 'nexus_leads', 'nexus_costs', 'nexus_audit'):
        counts[table] = _count(db, f'SELECT COUNT(*) FROM {table}')
    env = {name: env_length(name) > 0 for name in CRITICAL_ENV}
    uploads = ROOT / 'uploads'
    size = sum(f.stat().st_size for f in uploads.rglob('*') if f.is_file()) if uploads.is_dir() else 0
    level = 'uyari' if latency > 500 else 'bilgi'
    names = {'nexus_tasks': 'görev', 'nexus_reports': 'rapor', 'nexus_calls': 'görüşme', 'nexus_leads': 'müşteri adayı',
             'nexus_costs': 'maliyet kaydı', 'nexus_audit': 'denetim kaydı'}
    listed = ', '.join(f'{counts[t] if counts[t] is not None else "?"} {names[t]}' for t in counts)
    body = (f'Veritabanı gecikmesi {latency} ms. NEXUS kayıtları: {listed}. Yükleme klasörü {size // (1024 * 1024)} MB. '
            f"Tanımlı kritik ortam değişkeni: {sum(env.values())}/{len(env)}.")
    return result('Altyapı ölçümü', body, level, {'db_latency_ms': latency, 'counts': counts, 'env_present': env,
                                                  'uploads_bytes': size})


# =========================================================================== EMRE
def cost_report(ctx):
    db, config = ctx.db, ctx.config
    by_agent = {}
    for row in db.execute('SELECT agent, kind, COALESCE(SUM(try_minor),0) AS m, COUNT(*) AS n FROM nexus_costs WHERE month=? '
                          'GROUP BY agent, kind', (store.month(),)).fetchall():
        by_agent.setdefault(row['agent'], {})[row['kind']] = {'try_minor': int(row['m']), 'count': int(row['n'])}
    day, month_total = store.spent(db), store.spent(db, period='month')
    daily_limit, monthly_limit = int(config['daily_limit_try_minor']), int(config['monthly_limit_try_minor'])
    local = store.local_now()
    import calendar
    days_in_month = calendar.monthrange(local.year, local.month)[1]
    projection = int(month_total / max(local.day, 1) * days_in_month)
    revenue = None
    if _table_exists(db, 'sales_collections'):
        try:
            row = db.execute('SELECT COALESCE(SUM(net_minor),0) FROM sales_collections WHERE collected_on>=?',
                             (local.strftime('%Y-%m-01'),)).fetchone()
            revenue = int(row[0])
        except Exception:
            _rollback(db)
    level, notes = 'bilgi', []
    out = result('Maliyet raporu', '', level)
    real_day, real_month = store.spent(db, basis='gercek'), store.spent(db, period='month', basis='gercek')
    estimate_month = store.spent(db, period='month', basis='tahmini')
    if config.get('paid_lock'):
        if real_day:
            level = 'kritik'
            notes.append(f'ücretli kullanım kilitliyken bugün {store.money(real_day)} gerçek harcama kaydı var')
    for limit, value, label in ((daily_limit, day, 'günlük'), (monthly_limit, month_total, 'aylık')):
        if not limit:
            continue
        if value >= limit:
            level = 'kritik'
            notes.append(f'{label} limit aşıldı')
        elif value >= limit * 0.8:
            level = 'uyari' if level != 'kritik' else level
            notes.append(f'{label} limitin %80\'i kullanıldı')
    for agent, spec in agents.AGENTS.items():
        budget = agents.agent_settings(db, agent)['budget_daily_minor']
        used = store.spent(db, agent=agent)
        if budget and used >= budget:
            notes.append(f'{spec["name"]} günlük bütçesini doldurdu')
            level = 'uyari' if level == 'bilgi' else level
    out.update(level=level, body=(f'Ücretli kullanım {"kilitli (limit 0 TL)" if config.get("paid_lock") else "açık"}. '
                                  f'Gerçek ücretli harcama: bugün {store.money(real_day)}, bu ay {store.money(real_month)}. '
                                  f'Tahmini (doğrulanmamış): bu ay {store.money(estimate_month)}. '
                                  f'Limit: günlük {store.money(daily_limit)}, aylık {store.money(monthly_limit)}; '
                                  f'ay sonu öngörüsü {store.money(projection)}. '
                                  + ('; '.join(notes) if notes else 'Limitler içinde.')
                                  + (f' Bu ay doğrulanmış tahsilat: {store.money(revenue)}.' if revenue is not None else '')),
               data={'by_agent': by_agent, 'day_minor': day, 'month_minor': month_total, 'projection_minor': projection,
                     'real_day_minor': real_day, 'real_month_minor': real_month, 'estimate_month_minor': estimate_month,
                     'revenue_month_minor': revenue})
    if level != 'bilgi':
        out['messages'].append({'to': 'lara', 'body': 'Maliyet uyarısı: ' + '; '.join(notes)})
    if level == 'kritik':
        out['approvals'].append({'action': 'limit_degisikligi', 'summary': 'Harcama limiti aşıldı; ücretli işlemler durdu. '
                                 'Limit artırımı için kurucu kararı gerekir.', 'payload': {'day_minor': day, 'month_minor': month_total}})
    return out


# =========================================================================== EYLÜL
def ux_audit(ctx):
    files = sorted((ROOT / 'frontend').rglob('*.html'))[:400]
    issues = {'lang': [], 'title': [], 'viewport': [], 'img_alt': [], 'unlabeled_input': []}
    for path in files:
        text = path.read_text(encoding='utf-8', errors='ignore')
        rel = str(path.relative_to(ROOT))
        if '<html' in text and not re.search(r'<html[^>]*\blang=', text):
            issues['lang'].append(rel)
        if '<html' in text and '<title' not in text:
            issues['title'].append(rel)
        if '<html' in text and 'name="viewport"' not in text:
            issues['viewport'].append(rel)
        for tag in re.findall(r'<img\b[^>]*>', text):
            if 'alt=' not in tag:
                issues['img_alt'].append(rel)
                break
        for tag in re.findall(r'<input\b[^>]*>', text):
            if re.search(r'type="(hidden|submit|checkbox|radio)"', tag):
                continue
            if 'aria-label' not in tag and 'id=' not in tag and 'placeholder=' not in tag:
                issues['unlabeled_input'].append(rel)
                break
    survey = None
    try:
        import candidate_experience
        summary = candidate_experience.summary()
        survey = {source: {'yanit': part.get('count'),
                           'genel_ortalama': (part.get('ratings', {}).get('overall') or {}).get('average')}
                  for source, part in summary.items()} if isinstance(summary, dict) else None
    except Exception:
        survey = None
    total = sum(len(v) for v in issues.values())
    level = 'uyari' if issues['lang'] or issues['img_alt'] else 'bilgi'
    body = (f'{len(files)} sayfa tarandı; {total} erişilebilirlik bulgusu (dil etiketi: {len(issues["lang"])}, '
            f'alt metin: {len(issues["img_alt"])}, etiketsiz alan: {len(issues["unlabeled_input"])}).'
            + (f' Aday deneyimi: {survey}.' if survey else ''))
    out = result('Erişilebilirlik ve kullanıcı deneyimi denetimi', body, level, {'issues': {k: v[:20] for k, v in issues.items()},
                                                                'pages': len(files), 'survey': survey})
    if level != 'bilgi':
        out['delegate'].append({'agent': 'mert', 'title': 'Erişilebilirlik bulgularını düzelt', 'kind': 'bulgu',
                                'payload': {'source': 'eylul', 'detail': body}})
    return out


# =========================================================================== KAAN
SECRETS = (('ERNASA_IK_CONTROL_KEY', 32), ('IK_SESSION_SECRET', 32), ('ERNASA_SURVEY_KEY', 32),
           ('ERNASA_NEXUS_HASH_KEY', 32), ('ERNASA_NEXUS_WEBHOOK_SECRET', 32))


def security_audit(ctx):
    db = ctx.db
    checks = []

    def check(name, ok, severity='uyari', detail=''):
        checks.append({'name': name, 'ok': bool(ok), 'severity': severity, 'detail': detail})

    for name, minimum in SECRETS:
        length = env_length(name)
        required = name in ('ERNASA_IK_CONTROL_KEY',)
        check(f'{name} anahtarı en az {minimum} karakter', length >= minimum or (not required and length == 0 and name.startswith('ERNASA_NEXUS')
                                                                    and ctx.config['telephony_provider'] == 'none'),
              'kritik' if required else 'uyari', 'tanımlı değil' if not length else f'{length} karakter')
    check('V10 varsayılan kapalı', os.getenv('ERNASA_ACADEMY_V10', '').lower() not in ('1', 'on', 'true', 'yes'))
    check('BÖRÜ API kapalı', os.getenv('ERNASA_BORU_API_ENABLED', '') != '1')
    founder = None
    if _table_exists(db, 'security_totp'):
        founder = _count(db, "SELECT COUNT(*) FROM security_totp s JOIN users u ON CAST(u.id AS TEXT)=s.user_id "
                             "WHERE s.area='control' AND u.role='founder' AND s.enabled=1")
    check('Kurucu iki adımlı doğrulama', founder is None or founder > 0, 'uyari',
          'ölçülemedi' if founder is None else ('açık' if founder else 'kapalı'))
    check('Kurucu PIN tanımlı (telefon kimlik doğrulaması)', bool(ctx.config['founder_pin_hash']) or
          ctx.config['telephony_provider'] == 'none', 'kritik')
    guards = _append_only_guards(db)
    check('Ret listesi ve denetim kaydı silinemez', guards, 'kritik')
    failed = [c for c in checks if not c['ok']]
    level = 'kritik' if any(c['severity'] == 'kritik' for c in failed) else 'uyari' if failed else 'bilgi'
    body = f'{len(checks) - len(failed)}/{len(checks)} kontrol geçti.' + (
        ' Açık bulgular: ' + '; '.join(f"{c['name']} ({c['detail'] or 'başarısız'})" for c in failed) + '.' if failed else '')
    out = result('Güvenlik denetimi', body, level, {'checks': checks})
    if failed:
        out['delegate'].append({'agent': 'mert', 'title': 'Güvenlik bulgularını gider', 'kind': 'bulgu',
                                'payload': {'source': 'kaan', 'detail': body}})
    return out


def _append_only_guards(db):
    if hasattr(db, 'raw'):
        return (_count(db, "SELECT COUNT(*) FROM pg_trigger WHERE tgname IN ('nexus_suppressions_append_only','nexus_audit_no_delete')")
                or 0) == 2
    return (_count(db, "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name IN "
                       "('nexus_suppressions_no_delete','nexus_suppressions_no_update','nexus_audit_no_delete')") or 0) == 3


def telephony_preflight(db, config=None):
    """KAAN telefon ön denetimi: telefon kanalı bu denetim geçmeden ve kurucu onaylamadan açılamaz."""
    config = config or store.settings(db)
    checks = []

    def check(name, ok, detail=''):
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})

    check('Sağlayıcı API anahtarı yalnız ortam değişkeninde (ERNASA_NEXUS_VAPI_API_KEY)', env_length('ERNASA_NEXUS_VAPI_API_KEY') >= 20,
          f"{env_length('ERNASA_NEXUS_VAPI_API_KEY')} karakter")
    check('Telefon numarası kimliği tanımlı (ERNASA_NEXUS_VAPI_PHONE_NUMBER_ID)', env_length('ERNASA_NEXUS_VAPI_PHONE_NUMBER_ID') >= 8)
    check('Webhook gizli anahtarı ≥ 32 karakter (ERNASA_NEXUS_WEBHOOK_SECRET)', env_length('ERNASA_NEXUS_WEBHOOK_SECRET') >= 32)
    check('Numara özet anahtarı ≥ 32 karakter (ERNASA_NEXUS_HASH_KEY)', env_length('ERNASA_NEXUS_HASH_KEY') >= 32)
    check('Kurucu PIN tanımlı', bool(config['founder_pin_hash']))
    check('Kurucu telefon numarası tanımlı', bool(config['founder_phone']))
    check('Ses kaydı ve tam metin saklama kapalı (yalnız özet)', int(config['transcript_retention_days']) == 0)
    check('Ret listesi ve denetim kaydı silinemez', _append_only_guards(db))
    check('Günlük ve aylık harcama limiti tanımlı', int(config['daily_limit_try_minor']) > 0 and int(config['monthly_limit_try_minor']) > 0)
    base = os.getenv('ERNASA_NEXUS_VAPI_API_BASE', 'https://api.vapi.ai')
    check('Sağlayıcı adresi HTTPS ve izinli', base in ('https://api.vapi.ai', 'https://api.eu.vapi.ai'), base)
    passed = all(c['ok'] for c in checks)
    return {'passed': passed, 'checks': checks, 'at': store.epoch()}


# =========================================================================== MERT
def engineering_triage(ctx):
    db = ctx.db
    rows = db.execute("SELECT id,title,payload,created_at FROM nexus_tasks WHERE agent='mert' AND kind='bulgu' "
                      "AND status='bekliyor' ORDER BY created_at").fetchall()
    groups = {}
    for row in rows:
        groups.setdefault(row['title'], []).append(row)
    drafts = []
    for title, items in groups.items():
        payload = store.loads(items[0]['payload'], {})
        drafts.append({'title': title, 'count': len(items), 'source': payload.get('source', ''),
                       'body': f"Kaynak ajan: {agents.name(payload.get('source', ''))}\nAyrıntı: {payload.get('detail', '')}\n"
                               f"Tekrar sayısı: {len(items)}\nÖnerilen adım: hatayı yeniden üret, test ekle, ayrı PR aç."})
        for item in items:
            db.execute("UPDATE nexus_tasks SET status='tamamlandi',result=?,updated_at=? WHERE id=?",
                       ('Mühendislik taslağına bağlandı', store.epoch(), item['id']))
    out = result('Mühendislik özeti', f'{len(rows)} bulgu {len(drafts)} mühendislik kaydı taslağında birleştirildi.'
                 if rows else 'Bekleyen mühendislik bulgusu yok.', 'uyari' if drafts else 'bilgi', {'drafts': drafts})
    if drafts:
        out['approvals'].append({'action': 'github_issue', 'summary': f'{len(drafts)} mühendislik kaydını GitHub\'da aç',
                                 'payload': {'drafts': drafts}})
    return out


# =========================================================================== ZEYNEP
def market_analysis(ctx):
    db = ctx.db
    sectors = [dict(r) for r in db.execute('SELECT sector, COUNT(*) AS n, AVG(score) AS s FROM nexus_leads GROUP BY sector '
                                           'ORDER BY COUNT(*) DESC LIMIT 8').fetchall()]
    cities = [dict(r) for r in db.execute('SELECT city, COUNT(*) AS n FROM nexus_leads GROUP BY city ORDER BY COUNT(*) DESC LIMIT 8').fetchall()]
    funnel = {k: _count(db, sql) or 0 for k, sql in (
        ('aday', 'SELECT COUNT(*) FROM nexus_leads'),
        ('arandi', "SELECT COUNT(DISTINCT lead_id) FROM nexus_calls WHERE party='musteri' AND status='tamamlandi'"),
        ('ilgilendi', "SELECT COUNT(DISTINCT lead_id) FROM nexus_calls WHERE outcome IN ('ilgileniyor','demo')"),
        ('demo', "SELECT COUNT(*) FROM nexus_leads WHERE call_status IN ('demo','temsilcide')"))}
    outcome = {}
    for row in db.execute("SELECT l.sector AS sector, c.outcome AS outcome, COUNT(*) AS n FROM nexus_calls c JOIN nexus_leads l "
                          "ON l.id=c.lead_id WHERE c.outcome!='' GROUP BY l.sector, c.outcome").fetchall():
        outcome.setdefault(row['sector'], {})[row['outcome']] = int(row['n'])

    def rate(sector):
        values = outcome.get(sector, {})
        total = sum(values.values())
        return (values.get('demo', 0) + values.get('ilgileniyor', 0)) / total if total >= 3 else None

    scored = [(rate(s['sector']), s['s'] or 0, s['sector']) for s in sectors if s['sector']]
    with_rate = [s for s in scored if s[0] is not None]
    focus = (max(with_rate)[2] if with_rate else max(scored, key=lambda s: s[1])[2] if scored else None)
    basis = 'görüşme dönüşüm oranı' if with_rate else 'ortalama satış potansiyeli puanı'
    body = (f"Huni: {funnel['aday']} aday → {funnel['arandi']} görüşme → {funnel['ilgilendi']} ilgi → {funnel['demo']} demo. "
            + (f'Önerilen odak sektör: {focus} ({basis}).' if focus else 'Odak önerisi için veri yetersiz.'))
    out = result('Pazar ve strateji analizi', body, 'bilgi', {'sectors': sectors, 'cities': cities, 'funnel': funnel,
                                                              'focus': focus, 'basis': basis})
    if focus:
        out['messages'].append({'to': 'nova', 'body': f'Zeynep önerisi: gelecek hafta odak sektör "{focus}" ({basis}). '
                                                      'Zamanlanmış NOVA araştırma görevini değiştirmek kurucu kararıdır.'})
    return out


ROUTINES = {
    'daily_brief': daily_brief, 'process_call_queue': process_call_queue, 'followups_due': followups_due,
    'pipeline_report': pipeline_report, 'build_call_queue': build_call_queue, 'ai_health': ai_health,
    'simulation_suite': simulation_suite, 'tech_watch': tech_watch, 'qa_checks': qa_checks,
    'infra_health': infra_health, 'cost_report': cost_report, 'ux_audit': ux_audit,
    'security_audit': security_audit, 'engineering_triage': engineering_triage, 'market_analysis': market_analysis,
}
for _agent, _spec in agents.AGENTS.items():
    for _routine in _spec['routines']:
        assert _routine['id'] in ROUTINES, _routine
