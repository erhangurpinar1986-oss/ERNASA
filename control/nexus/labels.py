"""NEXUS 12 kullanıcı arayüzü etiketleri (Türkçe).

Teknik görev kodları, API yolları ve veritabanı değerleri DEĞİŞMEZ; kullanıcıya yalnız buradaki etiketler gösterilir.
Yeni bir kod eklendiğinde etiketi de buraya eklenir (tests/test_nexus12_turkce.py eksik etiketi yakalar).
"""
from . import agents

ROUTINES = {
    'daily_brief': 'Günlük Yönetim Brifingi',
    'process_call_queue': 'Arama Kuyruğunu İşle',
    'followups_due': 'Takip Zamanı Gelen Müşteriler',
    'pipeline_report': 'Satış Fırsatları Raporu',
    'build_call_queue': 'Arama Listesi Oluştur',
    'ai_health': 'Yapay Zekâ Sistem Kontrolü',
    'simulation_suite': 'Güvenlik Benzetim Testleri',
    'tech_watch': 'Teknoloji İzleme Raporu',
    'qa_checks': 'Kalite ve Tutarlılık Kontrolü',
    'infra_health': 'Altyapı Sağlık Kontrolü',
    'cost_report': 'Maliyet ve Bütçe Raporu',
    'ux_audit': 'Erişilebilirlik ve Kullanıcı Deneyimi Denetimi',
    'security_audit': 'Güvenlik Denetimi',
    'engineering_triage': 'Mühendislik Bulgularını Değerlendir',
    'market_analysis': 'Pazar ve Strateji Analizi',
    # Ajan matrisinde araç olarak geçen LARA yetenekleri (düzenli görev değil)
    'ask_agent': 'Ajanlardan Bilgi İste',
    'assign_task': 'Ajana Görev Ver',
}

LARA_TOOLS = {
    'get_prices': 'Fiyatları okudu', 'get_product_info': 'Ürün bilgisini okudu', 'ask_agent': 'Ajana danıştı',
    'list_demo_slots': 'Demo saatlerine baktı', 'create_demo_request': 'Demo talebi oluşturdu',
    'schedule_followup': 'Takip görevi oluşturdu', 'log_outcome': 'Görüşme sonucunu kaydetti',
    'mark_do_not_call': 'Ret listesine aldı', 'request_human': 'Satış temsilcisine yönlendirdi',
    'verify_founder': 'Kurucu kimliğini doğruladı', 'daily_brief': 'Brifingi getirdi', 'assign_task': 'Ajana görev verdi',
    'agent_status': 'Ajan durumlarına baktı', 'pending_approvals': 'Onay bekleyenlere baktı', 'remember': 'Not kaydetti',
    'call_queue_status': 'Arama kuyruğuna baktı', 'company_overview': 'Şirket özetini okudu',
    'agent_reports': 'Ajan raporlarını okudu',
}

TASK_KIND = {'rutin': 'Düzenli görev', 'manuel': 'Manuel görev', 'bulgu': 'Bulgu'}
TASK_STATUS = {'bekliyor': 'Bekliyor', 'calisiyor': 'Çalışıyor', 'onay_bekliyor': 'Onay bekliyor', 'tamamlandi': 'Tamamlandı',
               'basarisiz': 'Başarısız', 'iptal': 'İptal edildi'}
LEVEL = {'bilgi': 'Bilgi', 'uyari': 'Uyarı', 'kritik': 'Kritik'}
REPORT_KIND = {'rapor': 'Rapor', 'brifing': 'Brifing', 'manuel': 'Manuel görev sonucu', 'bulgu': 'Bulgu',
               'benzetim': 'Benzetim', 'gercek_test': 'Gerçek test', 'telefon_on_denetim': 'Telefon ön denetimi'}
PARTY = {'kurucu': 'Kurucu', 'musteri': 'Müşteri', 'bilinmiyor': 'Bilinmeyen arayan'}
DIRECTION = {'gelen': 'Gelen', 'giden': 'Giden', 'tarayici': 'Tarayıcı'}
CALL_STATUS = {'planlandi': 'Planlandı', 'caliyor': 'Çalıyor', 'gorusmede': 'Görüşmede', 'tamamlandi': 'Tamamlandı',
               'cevapsiz': 'Cevapsız', 'basarisiz': 'Başarısız', 'reddedildi': 'Reddedildi'}
LEAD_STATUS = {'yeni': 'Yeni', 'uygun_degil': 'Uygun değil', 'onay_bekliyor': 'Onay bekliyor', 'onayli': 'Aranabilir (onaylı)',
               'arandi': 'Arandı', 'takipte': 'Takipte', 'demo': 'Demo planlandı', 'temsilcide': 'Temsilcide',
               'ilgilenmiyor': 'İlgilenmiyor', 'ret': 'Ret listesinde'}
OUTCOME = {'ilgileniyor': 'İlgileniyor', 'demo': 'Demo planlandı', 'takip': 'Takip edilecek', 'ilgilenmiyor': 'İlgilenmiyor',
           'yanlis_kisi': 'Yanlış kişi', 'tekrar_ara': 'Tekrar aranacak', 'temsilci': 'Temsilciye yönlendirildi',
           'ret': 'Aranmak istemiyor', 'ret_listesinde_arayan': 'Ret listesindeki numara aradı'}
APPROVAL = {'arama_listesi': 'Arama listesine ekleme', 'github_issue': 'GitHub kaydı açma',
            'limit_degisikligi': 'Harcama limiti kararı', 'temsilci_atama': 'Satış temsilcisine yönlendirme'}
APPROVAL_STATUS = {'bekliyor': 'Bekliyor', 'onaylandi': 'Onaylandı', 'reddedildi': 'Reddedildi', 'uygulandi': 'Uygulandı',
                   'hata': 'Hata'}
PROVIDER = {'none': 'Kapalı', 'simulation': 'Benzetim', 'vapi': 'Netgsm + Vapi', 'bridge': 'Netgsm + ERNASA köprüsü',
            'browser': 'Tarayıcı sesi', 'realtime': 'OpenAI Realtime', 'sip': 'SIP hattı', 'openai': 'OpenAI',
            'gemini': 'Google Gemini', 'groq': 'Groq', 'test': 'Test'}
SEGMENT_CATEGORY = {'A': 'A (iletişime hazır)', 'B': 'B (iletişim eksik)', 'C': 'C (araştırılıyor)'}


def routine(code):
    return ROUTINES.get(code, code)


def actor(value):
    """Görevi oluşturan: ajan, zamanlayıcı veya kurucu (teknik kimlik gösterilmez)."""
    value = str(value or '')
    if value in agents.AGENTS:
        return agents.name(value)
    if value == 'zamanlayici':
        return 'Zamanlayıcı'
    if value.startswith('kurucu'):
        return 'Kurucu (LARA ile)' if 'LARA' in value else 'Kurucu'
    if value.startswith('lara'):
        return 'LARA'
    return 'Sistem'


def outcome(value):
    if not value:
        return '—'
    return OUTCOME.get(value, 'Görüşme sona erdi')


def get(table, value):
    return table.get(value, value if value else '—')
