"""Demo talepleri (CONTROL): yalnız sentetik geçici veri, ağ veya e-posta çağrısı yok."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
from types import SimpleNamespace

import pytest

from control import app, demo, sales, sales_http

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)  # Çarşamba 12:00 İstanbul
IP = hashlib.sha256(b'synthetic-ip').hexdigest()
F = sales.Actor('1', None, True)
A = sales.Actor('rep-a', 1)
B = sales.Actor('rep-b', 1)


@pytest.fixture
def store(tmp_path):
    path = tmp_path / 'synthetic-control.sqlite3'
    app.init(path)
    db = app.connect(path)
    demo.install(db)
    db.execute("INSERT INTO companies VALUES(1,'Sentetik ERNASA','Aktif')")
    for target in ('rep-a', 'rep-b'):
        db.execute('INSERT INTO sales_accounts VALUES(?,?,?,?,?,1)', (target, 1, target, target + '@example.test', 'x'))
    db.commit()
    yield db
    db.close()


def first_slot():
    return next(demo.candidate_slots(NOW))


def payload(**changes):
    data = {'firma': 'Sentetik A.Ş.', 'yetkili': 'Deneme Yetkili', 'eposta': 'yetkili@sentetik-firma.com.tr',
            'telefon': '0 532 000 00 00', 'urun': 'hr_flow', 'slot': first_slot(), 'not': '',
            'kvkk': '1', 'iletisim_izni': '0', 'ip_hash': IP, 'kaynak': 'site'}
    data.update(changes)
    return data


def create(db, **changes):
    with db:
        db.execute('BEGIN IMMEDIATE')
        return demo.create(db, payload(**changes), NOW)


def run(db, actor, **data):
    with db:
        db.execute('BEGIN IMMEDIATE')
        return sales_http.commands(app, db, actor, data)


def test_slots_are_future_weekdays_within_window_and_skip_holidays():
    slots = list(demo.candidate_slots(NOW))
    assert slots and slots[0] >= '2026-12-03T10:00'
    for slot in slots:
        day = datetime.fromisoformat(slot)
        assert day.weekday() < 5
        assert slot[5:10] not in demo.FIXED_HOLIDAYS
    assert all(s <= (NOW + timedelta(days=demo.WINDOW_DAYS + 1)).date().isoformat() for s in slots)


def test_create_stores_consent_hash_and_frees_slot_only_when_closed(store):
    result = create(store)
    assert result['ref'].startswith('DT-') and 'Türkiye saati' in result['slot_label']
    row = store.execute('SELECT * FROM demo_requests').fetchone()
    assert row['phone'] == '+905320000000' and row['kvkk_version'] == demo.KVKK_VERSION
    assert row['ip_hash'] == IP and row['status'] == 'yeni' and row['marketing_consent'] == 0
    assert first_slot() not in {s['tarih'] + 'T' + t for s in demo.slots(store, NOW) for t in s['saatler']}
    with pytest.raises(sales.Invalid, match='doldu'):
        create(store, eposta='baska@sentetik-iki.com', firma='İkinci Firma', telefon='0533 000 00 00', ip_hash=hashlib.sha256(b'other').hexdigest())
    run(store, F, action='demo_status', id=row['id'], status='iptal', meeting_url='', note='')
    create(store, eposta='baska@sentetik-iki.com', firma='İkinci Firma', telefon='0533 000 00 00', ip_hash=hashlib.sha256(b'other').hexdigest())


def test_validation_rejects_bad_input(store):
    cases = [
        ({'kvkk': ''}, 'KVKK'),
        ({'eposta': 'kisi@gmail.com'}, 'kurumsal'),
        ({'eposta': 'gecersiz'}, 'kurumsal e-posta'),
        ({'telefon': '12345'}, 'Telefon'),
        ({'urun': 'sales_ai'}, 'ürünü'),
        ({'slot': '2026-12-05T10:00'}, 'uygun değil'),  # Cumartesi
        ({'firma': '<script>'}, 'geçersiz karakter'),
        ({'ip_hash': '1.2.3.4'}, 'kaynağı'),
        ({'not': 'x' * 601}, 'en çok'),
    ]
    for changes, message in cases:
        with pytest.raises(sales.Invalid, match=message):
            create(store, **changes)
    assert store.execute('SELECT count(*) FROM demo_requests').fetchone()[0] == 0


def test_rate_limit_and_duplicate_email(store):
    slots = list(demo.candidate_slots(NOW))
    create(store, slot=slots[0], eposta='a@firma-bir.com', firma='Firma Bir', telefon='0532 100 00 01')
    with pytest.raises(sales.Invalid, match='bekleyen'):
        create(store, slot=slots[1], eposta='a@firma-bir.com', firma='Firma Bir', telefon='0532 100 00 01')
    create(store, slot=slots[2], eposta='b@firma-iki.com', firma='Firma İki', telefon='0532 100 00 02')
    create(store, slot=slots[3], eposta='c@firma-uc.com', firma='Firma Üç', telefon='0532 100 00 03')
    with pytest.raises(sales.Invalid, match='çok sayıda') as error:
        create(store, slot=slots[4], eposta='d@firma-dort.com', firma='Firma Dört', telefon='0532 100 00 04')
    assert error.value.status == 429


def test_reps_see_only_assigned_and_founder_assigns(store):
    create(store)
    target = store.execute('SELECT id FROM demo_requests').fetchone()['id']
    assert demo.visible(store, A) == [] and len(demo.visible(store, F)) == 1
    with pytest.raises(sales.Invalid):
        run(store, A, action='demo_assign', id=target, owner_id='rep-a')
    with pytest.raises(sales.Invalid, match='bulunamadı'):
        run(store, A, action='demo_status', id=target, status='iletisime_gecildi')
    run(store, F, action='demo_assign', id=target, owner_id='rep-a')
    assert len(demo.visible(store, A)) == 1 and demo.visible(store, B) == []
    with pytest.raises(sales.Invalid, match='bağlantısı'):
        run(store, A, action='demo_status', id=target, status='planlandi', meeting_url='')
    with pytest.raises(sales.Invalid, match='Google Meet'):
        run(store, A, action='demo_status', id=target, status='planlandi', meeting_url='http://evil.example/x')
    run(store, A, action='demo_status', id=target, status='planlandi', meeting_url='https://meet.google.com/abc-defg-hij')
    row = store.execute('SELECT * FROM demo_requests').fetchone()
    assert row['status'] == 'planlandi' and 'mailto:' in demo.confirmation_mail(row)
    events = [r['event'] for r in store.execute('SELECT event FROM demo_events ORDER BY stamp').fetchall()]
    assert events[0] == 'created' and 'assigned' in events and 'status:planlandi' in events


def test_anonymize_only_old_closed_requests(store):
    create(store)
    target = store.execute('SELECT id FROM demo_requests').fetchone()['id']
    run(store, F, action='demo_status', id=target, status='tamamlandi')
    assert run(store, F, action='demo_anonymize')['anonimlestirilen'] == 0
    store.execute("UPDATE demo_requests SET updated='2020-01-01T00:00:00+00:00'")
    store.commit()
    with pytest.raises(sales.Invalid):
        run(store, A, action='demo_anonymize')
    assert run(store, F, action='demo_anonymize')['anonimlestirilen'] == 1
    row = store.execute('SELECT * FROM demo_requests').fetchone()
    assert row['anonymized'] == 1 and row['company'] == '[anonim]' and row['phone'] == '' and row['ip_hash'] == ''


def test_no_pricing_or_commission_tables_touched(store):
    before = {t: store.execute(f'SELECT count(*) FROM {t}').fetchone()[0]
              for t in ('sales_proposals', 'sales_commissions', 'sales_collections', 'sales_customers')}
    create(store)
    target = store.execute('SELECT id FROM demo_requests').fetchone()['id']
    run(store, F, action='demo_status', id=target, status='tamamlandi')
    after = {t: store.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in before}
    assert before == after
    assert not any(word in json.dumps(demo.PRODUCTS, ensure_ascii=False).lower() for word in ('usd', 'tl', 'fiyat', '₺', '$'))


def test_internal_bridge_operations_and_sales_section_render(store):
    slots = demo.respond(store, {'operation': 'demo_slots'})
    assert slots['urunler'] == demo.PRODUCTS and slots['slots']
    create(store)
    html = demo.sales_section(app, store, F, lambda a, fields, button='Kaydet': f'<form>{a}{fields}</form>',
                              lambda *a, **k: '', lambda *a, **k: '')
    assert 'Sentetik A.Ş.' in html and 'fiyat, teklif veya komisyon kaydı oluşturmaz' in html
    assert '<script' not in html


def test_ensure_schema_is_idempotent(tmp_path):
    path = tmp_path / 'c.sqlite3'
    app.init(path)
    server = SimpleNamespace(db_path=path)
    demo.ensure_schema(server)
    demo._ready.discard(repr(path))
    demo.ensure_schema(server)
    with closing(app.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='demo_requests'").fetchone()[0] == 1


def test_duplicates_blocked_by_phone_company_and_domain(store):
    slots = list(demo.candidate_slots(NOW))
    ips = [hashlib.sha256(f'ip-{i}'.encode()).hexdigest() for i in range(6)]
    create(store, slot=slots[0], eposta='a@ornek-lojistik.com', firma='Örnek Lojistik A.Ş.', telefon='0532 111 11 11', ip_hash=ips[0])
    with pytest.raises(sales.Invalid, match='telefon'):
        create(store, slot=slots[1], eposta='b@baska-firma.com', firma='Başka', telefon='+90 532 111 11 11', ip_hash=ips[1])
    with pytest.raises(sales.Invalid, match='Firmanız adına'):
        create(store, slot=slots[2], eposta='c@baska-firma.com', firma='ÖRNEK LOJİSTİK Ltd. Şti.', telefon='0532 222 22 22', ip_hash=ips[2])
    with pytest.raises(sales.Invalid, match='alan adından'):
        create(store, slot=slots[3], eposta='d@ornek-lojistik.com', firma='Örnek Grup', telefon='0532 333 33 33', ip_hash=ips[3])
    # Aynı firma farklı ürün için talep edebilir; aynı saat ikinci kez verilemez
    create(store, slot=slots[4], eposta='e@ornek-lojistik.com', firma='Örnek Lojistik', telefon='0532 444 44 44', urun='education', ip_hash=ips[4])
    with pytest.raises(sales.Invalid, match='doldu'):
        create(store, slot=slots[4], eposta='f@tamamen-farkli.com', firma='Farklı', telefon='0532 555 55 55', ip_hash=ips[5])
    assert store.execute('SELECT count(*) FROM demo_requests').fetchone()[0] == 2
    assert demo.company_key('Örnek Lojistik A.Ş.') == demo.company_key('ÖRNEK LOJİSTİK Ltd. Şti.')


def test_boru_list_has_no_personal_contact_data(store):
    create(store, eposta='kisi@ozel-firma.com', firma='Özel Firma', telefon='0532 999 99 99', **{'not': 'gizli not'})
    rows = demo.respond(store, {'operation': 'demo_boru_list'})['talepler']
    assert len(rows) == 1 and rows[0]['firma'] == 'Özel Firma' and rows[0]['durum'] == 'yeni'
    text = json.dumps(rows, ensure_ascii=False)
    for secret in ('kisi@ozel-firma.com', '905329999999', 'Deneme Yetkili', 'gizli not', IP):
        assert secret not in text
