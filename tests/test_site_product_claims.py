"""Kurumsal sitedeki ürün özellikleri kaynak kodda karşılığı olan iddialardır.

Her özellik cümlesi, onu kanıtlayan kaynak kod işaretlerine bağlanır (API yolu veya arayüz metni).
Yeni bir özellik sayfaya eklenirse burada kanıtı gösterilmeden test geçmez; kodda kaldırılan
bir özellik de siteden kaldırılana kadar testi düşürür.
"""
import html
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAGES = {
    'frontend/corporate/detay/project-ik.html': {
        'İş ilanı yayınlama ve kariyer sayfasından CV ile başvuru': ['"/api/ik/ats/jobs"', '/api/ats/jobs/{job_id}/apply-with-cv'],
        'Toplu CV içe aktarma': ['/api/ik/ats/cv-import/preview', '/api/ik/ats/cv-import/save'],
        'Aday ve CV bilgilerini tek panelde görüntüleme': ['/api/ik/ats/applications/{application_id}/documents/{document_id}'],
        'CV ile ilan gereksinimlerinin kanıtlarıyla karşılaştırılması': ['/documents/{document_id}/match', 'Kanıt kapsamı'],
        '10 soruluk yazılı yapay zekâ mülakatı (şablonlarla uyarlanabilir)': ['/api/ik/ats/applications/{application_id}/ai-interview', 'or 10', 'interview_templates'],
        'Otomatik değerlendirme ve PDF raporu': ['/api/hr/interviews/{token}/assessment', '/api/hr/interviews/{token}/pdf'],
        'İK kararını destekleyen aday takip akışı': ['/api/ik/ats/applications/{application_id}/stage', '/api/ik/flow/decision-center'],
        'İşe alım panosunda aşama yönetimi ve İK sorumlusu ataması': ['/api/ik/ats/applications/{application_id}/assignment', 'İşe Alım Panosu'],
        'Görüşme planlama ve takvim': ['/api/ik/ats/applications/{application_id}/schedules', '/api/ik/ats/calendar'],
        'Teklif kaydı ve teklif belgesi': ['/api/ik/ats/applications/{application_id}/offers', '/offers/{offer_id}/document'],
        'İK Karar Merkezi': ['/api/ik/flow/decision-center/{application_id}'],
        'Aday KVKK talepleri, arşivleme ve kontrollü silme': ['/api/ik/ats/applications/{application_id}/privacy-requests', '/api/ik/ats/candidates/{candidate_id}/archive', '/removal-preflight'],
        'İşe alım metrikleri ve raporlar': ['/api/ik/ats/metrics', '/api/ik/flow/reports'],
    },
    'frontend/corporate/detay/project-egitim.html': {
        'Eğitim kataloğundan program ve ders seçerek eğitim atama': ['/api/egitim/ik/katalog', '/api/egitim/ik/atama'],
        'Kişiye özel eğitim bağlantısı ve e-posta daveti': ['/api/egitim/ik/davet/{token}/gonder'],
        'Ders ilerlemesinin takibi': ['/api/egitim/ik/takip', '/api/egitim/{token}/v9/ilerleme'],
        'Bilgi ölçme sınavı ve deneme sınavı': ['/api/egitim/{token}/v9/sinav', '/api/egitim/{token}/v9/deneme'],
        'İsteğe bağlı, izinli sesli ve görüntülü sunum kaydı': ['/api/egitim/{token}/ses', '/api/egitim/{token}/video', 'görüntülü sunum kaydına izin ver'],
        'Eğitim sonuç raporu (PDF) ve İK kararı': ['/api/egitim/ik/sonuc/{ref}/pdf', '/api/egitim/ik/sonuc/{ref}/karar'],
        'Mülakat raporundan eğitim önerisi': ['/api/egitim/ik/kayitli-raporlar/{interview_token}/oneriler', 'Mülakat raporundan öneriler'],
        'Eğitim verilerinin KVKK kapsamında silinmesi': ['/api/egitim/ik/sonuc/{ref}/verileri-sil'],
    },
}
SOURCES = [p for p in ROOT.rglob('*') if p.suffix in {'.py', '.html', '.js'} and 'tests' not in p.parts and 'node_modules' not in p.parts and '.git' not in p.parts]
CORPUS = '\n'.join(p.read_text(encoding='utf-8', errors='ignore') for p in SOURCES if 'frontend/corporate' not in str(p))


def features(page):
    text = (ROOT / page).read_text(encoding='utf-8')
    return [html.unescape(x) for x in re.findall(r'<div class="feature"><span class="check">✓</span><p>([^<]+)</p></div>', text)]


def test_every_feature_on_site_has_source_evidence():
    for page, claims in PAGES.items():
        shown = features(page)
        assert shown, page
        assert set(shown) == set(claims), (page, set(shown) ^ set(claims))
        for claim, markers in claims.items():
            missing = [m for m in markers if m not in CORPUS]
            assert not missing, (claim, missing)


def test_product_naming_and_no_stale_status():
    home = (ROOT / 'frontend/corporate/index.html').read_text(encoding='utf-8')
    ik = (ROOT / 'frontend/corporate/detay/project-ik.html').read_text(encoding='utf-8')
    assert 'ERNASA HR FLOW + ATS' in home and 'ERNASA Eğitim Platformu' in home and 'data-project="egitim"' in home
    assert 'GELİŞTİRME AŞAMASINDA' not in ik and 'konsept amaçlıdır' not in ik
    assert 'ayrı ürünler değildir' in ik and 'işe alım kararı insan tarafından verilir' in ik
    for page in PAGES:
        text = (ROOT / page).read_text(encoding='utf-8')
        assert 'kurgu verilerle' in text
        for image in re.findall(r'src="\.\./assets/([^"]+)"', text):
            assert (ROOT / 'frontend/corporate/assets' / image).is_file(), image
        assert not re.search(r'(?i)garanti|%\s?\d{2,}|en iyi|\d+\s?kat', re.sub(r'<[^>]+>', ' ', text))
