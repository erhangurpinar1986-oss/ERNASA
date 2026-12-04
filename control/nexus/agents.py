"""NEXUS 12 ajan tanımları ve varsayılan yetki matrisi.

İsimler ve uzmanlık alanları kurumsal sitedeki NEXUS 12 sayfalarından (frontend/corporate/detay/expert-*.html)
alınmıştır. Selin artık NOVA olarak anılır. Her ajanın düzenli görevleri (routines) gerçek bir araç çalıştırır;
LLM yalnız gerektiğinde ve ajanın günlük çağrı sınırı içinde kullanılır.
"""

# cadence: 'tick' (her döngü, en çok `every` dakikada bir), 'daily' (TSİ `at` saatinden sonra günde bir),
# 'weekly' (`weekday` günü `at` saatinden sonra haftada bir). Ollama veya yerel model hiçbir ajanda yoktur.
AGENTS = {
    'lara': {
        'name': 'LARA', 'title': 'Yönetici Asistanı ve Akıllı Telefon Merkezi',
        'expertise': 'Kurucu ile sesli iletişim, müşteri görüşmeleri ve 11 ajanın koordinasyonu',
        'duties': ['Kurucuya günlük şirket raporunu hazırlar ve sesli sunar.',
                   'Kurucunun sözlü talimatlarını ilgili ajanlara görev olarak dağıtır.',
                   'Onaylı arama kuyruğundaki müşterileri arar, gelen aramaları karşılar.',
                   'Görüşme sırasında diğer ajanlardan bilgi ister.',
                   'Görüşme sonucunu, demo talebini ve takip görevini kaydeder.'],
        'tools': ['daily_brief', 'process_call_queue', 'followups_due', 'ask_agent', 'assign_task'],
        'data': ['NEXUS raporları ve görevleri', 'CONTROL fiyat kataloğu (salt okunur)', 'Onaylı müşteri adayları',
                 'Demo takvimi', 'Sales Hub fırsat etkinliği (yalnız bağlı fırsat)'],
        'autonomy': 'Rapor ve görev dağıtımı otonomdur; müşteri araması yalnız onaylı politika ve onaylı listeyle yapılır.',
        'routines': [{'id': 'daily_brief', 'cadence': 'daily', 'at': '08:30'},
                     {'id': 'process_call_queue', 'cadence': 'tick', 'every': 30},
                     {'id': 'followups_due', 'cadence': 'daily', 'at': '09:45'}],
        'reporting': 'Her sabah 08.30\'da kurucu brifingi; her görüşmeden sonra özet.',
        'success': ['Brifing her iş günü hazır.', 'Görüşmelerin tamamı özet ve sonuçla kayıtlı.',
                    'Ret talebi olan hiçbir firma tekrar aranmaz.'],
        'approval': ['Müşteri arama politikası', 'Arama listesine firma ekleme', 'Ücretli ses/model kullanımı',
                     'Fiyat dışı ticari taahhüt (yapılmaz; temsilciye devredilir)'],
        'llm_daily_calls': 200, 'autonomy_level': 'onayli',
    },
    'nova': {
        'name': 'NOVA', 'title': 'Pazarlama ve Müşteri Kazanımı',
        'expertise': 'Potansiyel müşteri araştırması, veri havuzu, iletişim uygunluğu',
        'duties': ['NOVA veri havuzundan gelen firmaları içe aktarır ve mükerrer kaydı engeller.',
                   'İletişim uygunluğunu (kurumsal sabit hat, ret listesi, İYS) denetler.',
                   'Arama kuyruğu önerisini kurucu onayına sunar.',
                   'Günlük satış hunisi raporu verir.'],
        'tools': ['pipeline_report', 'build_call_queue'],
        'data': ['NEXUS müşteri adayı kayıtları', 'Ret listesi (yalnız özet değer)', 'Demo talepleri (sayım)'],
        'autonomy': ('Araştırma zamanlanmış NOVA görevlerinde sürer (değiştirilmez); NEXUS içinde yalnız içe aktarma, '
                     'uygunluk ve öneri yapılır. Arama listesine ekleme kurucu onayıyla olur.'),
        'routines': [{'id': 'pipeline_report', 'cadence': 'daily', 'at': '11:45'},
                     {'id': 'build_call_queue', 'cadence': 'daily', 'at': '12:00'}],
        'reporting': 'Günlük huni raporu; kuyruk önerisi onay ekranında.',
        'success': ['Mükerrer firma sıfır.', 'Uygunsuz numara (cep, ret, İYS kontrolsüz) kuyruğa girmez.'],
        'approval': ['Arama kuyruğuna ekleme', 'Toplu içe aktarma (CONTROL kurucu ekranında)'],
        'llm_daily_calls': 0, 'autonomy_level': 'onayli',
    },
    'ada': {
        'name': 'Ada', 'title': 'Yapay Zekâ',
        'expertise': 'Model mimarileri, ajan sistemleri, model değerlendirme ve güvenlik',
        'duties': ['Bulut model sağlayıcılarının durumunu, kota ve hata oranlarını izler.',
                   'Ajan bazında model kullanımını ve gecikmeyi raporlar.',
                   'Fiyat tablosu eskidiğinde uyarı üretir.'],
        'tools': ['ai_health'],
        'data': ['Yapay zekâ kullanım defteri (aday metni içermez)', 'NEXUS maliyet defteri'],
        'autonomy': 'Salt okunur izleme ve uyarı; ayar değiştirmez.',
        'routines': [{'id': 'ai_health', 'cadence': 'daily', 'at': '07:30'}],
        'reporting': 'Günlük yapay zekâ sağlık raporu.',
        'success': ['Hata oranı %5 altında.', 'Fiyat tablosu 45 günden eski değil.'],
        'approval': ['Sağlayıcı veya model değişikliği', 'Ücretli kullanım izni'],
        'llm_daily_calls': 5, 'autonomy_level': 'yalniz_rapor',
    },
    'aras': {
        'name': 'Aras', 'title': 'Robotik ve Otonom Sistemler',
        'expertise': 'Simülasyon ve kontrollü otonom sistem doğrulaması',
        'duties': ['LARA ve arama kurallarını her gün izole bir benzetim ortamında sınar.',
                   'Yapay zekâ kimliği bildirimi, ret listesi, fiyat doğruluğu ve kurucu doğrulamasını test eder.',
                   'Başarısız senaryo için Mert\'e görev açar.'],
        'tools': ['simulation_suite'],
        'data': ['Yalnız sentetik veri (geçici bellek içi veritabanı)'],
        'autonomy': 'Tam otonom (gerçek kişiyle iletişim yok).',
        'routines': [{'id': 'simulation_suite', 'cadence': 'daily', 'at': '06:30'}],
        'reporting': 'Günlük benzetim sonucu.',
        'success': ['Tüm güvenlik senaryoları geçer.'],
        'approval': [],
        'llm_daily_calls': 3, 'autonomy_level': 'tam',
    },
    'atlas': {
        'name': 'Atlas', 'title': 'Ar-Ge ve İnovasyon',
        'expertise': 'Teknoloji izleme ve yeni teknoloji fırsatları',
        'duties': ['Kullanılan modellerin kullanımdan kalkma tarihlerini ve fiyat tablolarının güncelliğini izler.',
                   'Ses ve telefon sağlayıcısı yapılandırmasını öneriyle karşılaştırır.',
                   'Yaklaşan değişiklik için Ada ve Mert\'e görev açar.'],
        'tools': ['tech_watch'],
        'data': ['Sağlayıcı yapılandırması (anahtar değerleri hariç)'],
        'autonomy': 'Salt okunur; öneri ve görev açma.',
        'routines': [{'id': 'tech_watch', 'cadence': 'weekly', 'weekday': 0, 'at': '09:00'}],
        'reporting': 'Haftalık teknoloji izleme raporu.',
        'success': ['Kullanımdan kalkan model 30 gün önceden bildirilir.'],
        'approval': ['Sağlayıcı değişikliği'],
        'llm_daily_calls': 3, 'autonomy_level': 'yalniz_rapor',
    },
    'defne': {
        'name': 'Defne', 'title': 'Yazılım Kalite ve Test',
        'expertise': 'Kalite güvencesi, regresyon ve veri tutarlılığı',
        'duties': ['NEXUS görev ve görüşme kayıtlarının tutarlılığını denetler.',
                   'Takılı kalan görevleri kapatır, bekleyen demo taleplerinin süresini izler.',
                   'Hata bulduğunda Mert\'e görev açar.'],
        'tools': ['qa_checks'],
        'data': ['NEXUS kayıtları', 'Demo talepleri (durum ve tarih)'],
        'autonomy': 'Takılı görevi başarısız olarak kapatabilir; başka veri değiştirmez.',
        'routines': [{'id': 'qa_checks', 'cadence': 'tick', 'every': 60}],
        'reporting': 'Saatlik kalite kontrolü; bulgu olursa uyarı.',
        'success': ['Bir saatten uzun çalışan görev kalmaz.', 'Sonuçsuz görüşme kaydı kalmaz.'],
        'approval': [],
        'llm_daily_calls': 0, 'autonomy_level': 'tam',
    },
    'deniz': {
        'name': 'Deniz', 'title': 'Bulut ve Altyapı',
        'expertise': 'Veritabanı, dağıtım ve sistem sürekliliği',
        'duties': ['Veritabanı gecikmesini ve tablo büyüklüklerini ölçer.',
                   'Kritik ortam değişkenlerinin varlığını (değerlerini okumadan) denetler.',
                   'Yükleme klasörü boyutunu izler.'],
        'tools': ['infra_health'],
        'data': ['Tablo satır sayıları', 'Ortam değişkeni adları ve uzunlukları'],
        'autonomy': 'Salt okunur.',
        'routines': [{'id': 'infra_health', 'cadence': 'tick', 'every': 60}],
        'reporting': 'Saatlik altyapı ölçümü; günlük özet brifingde.',
        'success': ['Veritabanı gecikmesi 500 ms altında.'],
        'approval': ['Altyapı değişikliği (yapılmaz; öneri)'],
        'llm_daily_calls': 0, 'autonomy_level': 'yalniz_rapor',
    },
    'emre': {
        'name': 'Emre', 'title': 'Finans ve Muhasebe',
        'expertise': 'Maliyet disiplini, bütçe ve harcama limitleri',
        'duties': ['Ajan bazında yapay zekâ ve telefon maliyetini limitlerle karşılaştırır.',
                   'Limitin %80\'inde uyarır, aşımda ücretli işlemleri durdurur.',
                   'Ay sonu harcama tahmini üretir; tahsilat özetini salt okunur verir.'],
        'tools': ['cost_report'],
        'data': ['NEXUS maliyet defteri', 'Sales Hub tahsilat toplamı (salt okunur)'],
        'autonomy': 'Aşımda ücretli işlemleri durdurur; limit artırımı kurucu onayıyla.',
        'routines': [{'id': 'cost_report', 'cadence': 'daily', 'at': '18:00'}],
        'reporting': 'Günlük maliyet raporu.',
        'success': ['Limit aşımı yok.', 'Her maliyet bir ajana ve kayda bağlı.'],
        'approval': ['Harcama limiti değişikliği', 'Finansal işlem (yapılmaz)'],
        'llm_daily_calls': 0, 'autonomy_level': 'onayli',
    },
    'eylul': {
        'name': 'Eylül', 'title': 'Arayüz ve Kullanıcı Deneyimi Tasarımı',
        'expertise': 'Kullanıcı deneyimi ve erişilebilirlik',
        'duties': ['Kurumsal site ve uygulama sayfalarında erişilebilirlik denetimi yapar.',
                   'Aday deneyimi anketi puanlarını izler.'],
        'tools': ['ux_audit'],
        'data': ['Web sayfası dosyaları', 'Aday deneyimi özetleri (kişisel veri yok)'],
        'autonomy': 'Salt okunur; bulgu ve öneri.',
        'routines': [{'id': 'ux_audit', 'cadence': 'weekly', 'weekday': 2, 'at': '10:00'}],
        'reporting': 'Haftalık kullanıcı deneyimi raporu.',
        'success': ['Kritik erişilebilirlik bulgusu sıfır.'],
        'approval': ['Arayüz değişikliği (Mert üzerinden değişiklik isteğiyle)'],
        'llm_daily_calls': 2, 'autonomy_level': 'yalniz_rapor',
    },
    'kaan': {
        'name': 'Kaan', 'title': 'Siber Güvenlik',
        'expertise': 'Erişim kontrolü, veri koruma ve risk',
        'duties': ['Gizli anahtar uzunluklarını (değer okumadan), kurucu iki adımlı doğrulamasını denetler.',
                   'Telefon bildirim anahtarını ve kurucu PIN yapılandırmasını kontrol eder.',
                   'Ret listesi ve denetim kaydının silinemezliğini doğrular.'],
        'tools': ['security_audit'],
        'data': ['Ortam değişkeni adları ve uzunlukları', 'CONTROL güvenlik ayarları (salt okunur)'],
        'autonomy': 'Salt okunur; kritik bulguda kurucuya uyarı.',
        'routines': [{'id': 'security_audit', 'cadence': 'daily', 'at': '07:00'}],
        'reporting': 'Günlük güvenlik raporu.',
        'success': ['Kritik bulgu sıfır.'],
        'approval': ['Güvenlik ayarı değişikliği'],
        'llm_daily_calls': 0, 'autonomy_level': 'yalniz_rapor',
    },
    'mert': {
        'name': 'Mert', 'title': 'Yazılım Geliştirme',
        'expertise': 'Uygulama mimarisi ve hata analizi',
        'duties': ['Diğer ajanların bulgularından mühendislik kaydı taslağı hazırlar.',
                   'Mükerrer bulguları birleştirir, öncelik verir.',
                   'GitHub kaydı açmayı kurucu onayına sunar.'],
        'tools': ['engineering_triage'],
        'data': ['NEXUS raporları ve görevleri'],
        'autonomy': 'Taslak hazırlar; depoya yazmaz.',
        'routines': [{'id': 'engineering_triage', 'cadence': 'daily', 'at': '17:00'}],
        'reporting': 'Günlük mühendislik özeti.',
        'success': ['Her uyarı ve kritik bulgu bir mühendislik kaydına bağlanır.'],
        'approval': ['GitHub kaydı veya değişiklik isteği açma', 'Kod değişikliği'],
        'llm_daily_calls': 5, 'autonomy_level': 'onayli',
    },
    'zeynep': {
        'name': 'Zeynep', 'title': 'İş Stratejisi',
        'expertise': 'Pazar analizi ve büyüme',
        'duties': ['Müşteri adaylarının sektör/il dağılımını ve dönüşüm hunisini çözümler.',
                   'Haftalık odak sektör önerisini NOVA\'ya iletir.'],
        'tools': ['market_analysis'],
        'data': ['nexus_leads ve görüşme sonuçları', 'Demo talepleri (sayım)'],
        'autonomy': 'Öneri üretir; NOVA zamanlanmış görevlerini değiştirmez.',
        'routines': [{'id': 'market_analysis', 'cadence': 'weekly', 'weekday': 4, 'at': '16:00'}],
        'reporting': 'Haftalık strateji raporu.',
        'success': ['Her hafta veriye dayalı odak önerisi.'],
        'approval': ['Fiyat/paket değişikliği (yapılmaz; CONTROL kurucu kararı)'],
        'llm_daily_calls': 3, 'autonomy_level': 'yalniz_rapor',
    },
}

ORDER = ('lara', 'nova', 'ada', 'aras', 'atlas', 'defne', 'deniz', 'emre', 'eylul', 'kaan', 'mert', 'zeynep')
assert set(ORDER) == set(AGENTS) and len(ORDER) == 12

AUTONOMY = {'tam': 'Tam otonom', 'onayli': 'Onaylı işlem', 'yalniz_rapor': 'Yalnız rapor'}


def name(agent):
    return AGENTS[agent]['name'] if agent in AGENTS else agent


def resolve(text):
    """'kaan', 'Kaan', 'Selin' (eski ad) → ajan kimliği."""
    value = str(text or '').strip().lower().replace('ü', 'u').replace('ı', 'i').replace('ş', 's')
    if value in ('selin', 'nova'):
        return 'nova'
    for key, spec in AGENTS.items():
        plain = spec['name'].lower().replace('ü', 'u').replace('ı', 'i')
        if value in (key, plain):
            return key
    return None


def defaults(agent):
    spec = AGENTS[agent]
    return {'active': 1, 'killed': 0, 'autonomy': spec['autonomy_level'], 'llm_daily_calls': spec['llm_daily_calls'],
            'budget_daily_minor': 0 if agent not in ('lara',) else 20000, 'disabled_tools': []}


def agent_settings(db, agent):
    from . import store
    value = defaults(agent)
    row = db.execute('SELECT * FROM nexus_agent_settings WHERE agent=?', (agent,)).fetchone()
    if row:
        value.update(active=int(row['active']), killed=int(row['killed']), autonomy=row['autonomy'],
                     llm_daily_calls=int(row['llm_daily_calls']), budget_daily_minor=int(row['budget_daily_minor']),
                     disabled_tools=store.loads(row['disabled_tools'], []))
    return value


def save_agent_settings(db, agent, value, actor):
    from . import store
    if agent not in AGENTS:
        raise ValueError('Ajan bulunamadı')
    tools = [t for t in value.get('disabled_tools', []) if t in AGENTS[agent]['tools']]
    if value.get('autonomy') not in AUTONOMY:
        raise ValueError('Geçersiz otonomi düzeyi')
    db.execute('DELETE FROM nexus_agent_settings WHERE agent=?', (agent,))
    db.execute('INSERT INTO nexus_agent_settings(agent,active,killed,autonomy,llm_daily_calls,budget_daily_minor,'
               'disabled_tools,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?,?)',
               (agent, 1 if value.get('active') else 0, 1 if value.get('killed') else 0, value['autonomy'],
                max(0, min(int(value.get('llm_daily_calls', 0)), 2000)),
                max(0, min(int(value.get('budget_daily_minor', 0)), 10_000_000)), store.dumps(tools),
                store.epoch(), str(actor)[:80]))
    store.audit(db, actor, 'ajan_ayari', agent, store.dumps({k: v for k, v in value.items()}))


def usable(db, agent, tool=None):
    """Ajan çalışabilir mi? (Sistem acil durdurma ayrıca runtime'da denetlenir.)"""
    value = agent_settings(db, agent)
    if not value['active'] or value['killed']:
        return False
    return not (tool and tool in value['disabled_tools'])


DAYS = ('Pazartesi', 'Salı', 'Çarşamba', 'Perşembe', 'Cuma', 'Cumartesi', 'Pazar')


def schedule_text(routine):
    if routine['cadence'] == 'tick':
        return f"Her {routine.get('every', 60)} dakikada bir"
    clock = routine['at'].replace(':', '.')
    if routine['cadence'] == 'daily':
        return f"Her gün saat {clock}"
    return f"Her {DAYS[routine['weekday']]} saat {clock}"


def next_run(routine, local):
    """Bir sonraki planlı çalışma (TSİ). Döngü kapalıysa yalnız plan bilgisidir."""
    from datetime import datetime, timedelta, time as clock
    if routine['cadence'] == 'tick':
        minutes = int(routine.get('every', 60))
        start = local.replace(second=0, microsecond=0)
        return start + timedelta(minutes=minutes - (start.minute % minutes))
    hour, minute = map(int, routine['at'].split(':'))
    candidate = datetime.combine(local.date(), clock(hour, minute), local.tzinfo)
    if routine['cadence'] == 'daily':
        return candidate if candidate > local else candidate + timedelta(days=1)
    days = (routine['weekday'] - local.weekday()) % 7
    candidate = candidate + timedelta(days=days)
    return candidate if candidate > local else candidate + timedelta(days=7)
