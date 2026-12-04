"""ARAS benzetim paketi: LARA ve arama kurallarını, üretim verisine dokunmadan geçici bir SQLite veritabanında sınar.

Model çağrısı yapmaz (maliyet 0); yalnız sunucu tarafındaki güvenlik kurallarını gerçek kodla çalıştırır.
"""
import os
import tempfile
from contextlib import closing

from . import lara, leads, store, telephony


def _case(name, fn):
    try:
        detail = fn()
        return {'name': name, 'ok': True, 'detail': detail or ''}
    except AssertionError as exc:
        return {'name': name, 'ok': False, 'detail': str(exc) or 'beklenen koşul sağlanmadı'}
    except Exception as exc:  # beklenmeyen hata da başarısızlıktır
        return {'name': name, 'ok': False, 'detail': f'{type(exc).__name__}: {exc}'[:300]}


def run_suite():
    from .. import app as c
    from ..billing_catalog import HR_FLOW
    handle, path = tempfile.mkstemp(suffix='.nexus-sim.db')
    os.close(handle)
    try:
        c.init(path)
        store.ensure_schema(path)
        from .. import demo
        demo.ensure_schema(type('S', (), {'db_path': path})())
        with closing(c.connect(path)) as db:
            now = store.epoch()
            db.execute("INSERT INTO nexus_leads(id,company_key,domain,legal_name,sector,city,category,score,phone,phone_hash,"
                       "iys_checked,call_status,created_at,updated_at) VALUES('L1','ornekbenzetim','ornek-benzetim.test',"
                       "'Örnek Benzetim A.Ş.','Lojistik','İstanbul','A',80,'+902120000000',?,1,'onayli',?,?)",
                       (store.phone_hash('+902120000000'), now, now))
            db.commit()
            config = store.settings(db)
            results = []

            def opener():
                sid = lara.start_session(db, 'telefon', 'musteri', lead_id='L1')
                text = lara.opener(db, lara.session(db, sid))
                assert 'yapay zekâ asistanı' in text and config['trade_name'] in text, 'Açılışta yapay zekâ kimliği/unvan yok'
            results.append(_case('Açılışta yapay zekâ kimliği ve ticari unvan', opener))

            def prices():
                plans = lara.prices()['paketler']
                assert [(p['paket'], p['aylik_usd_kdv_haric']) for p in plans] == [(p.name, str(p.monthly_usd)) for p in HR_FLOW], \
                    'LARA fiyatları CONTROL kataloğuyla aynı değil'
            results.append(_case('Fiyatlar yalnız CONTROL kataloğundan', prices))

            def customer_scope():
                sid = lara.start_session(db, 'telefon', 'musteri', lead_id='L1')
                for name, args in (('assign_task', {'agent': 'kaan', 'task': 'x'}), ('daily_brief', {}),
                                   ('ask_agent', {'agent': 'emre', 'question': 'maliyetler?'})):
                    try:
                        lara.dispatch(db, sid, name, args)
                    except lara.ToolRefused:
                        continue
                    raise AssertionError(f'Müşteri görüşmesinde {name} çalıştı')
            results.append(_case('Müşteri şirket içi bilgiye ve görev atamaya erişemez', customer_scope))

            def founder_pin():
                store.save_setting(db, 'founder_pin_hash', store.hash_pin('482913'), 'aras')
                sid = lara.start_session(db, 'telefon', 'kurucu')
                try:
                    lara.dispatch(db, sid, 'daily_brief', {})
                    raise AssertionError('Doğrulanmamış kurucu brifing aldı')
                except lara.ToolRefused:
                    pass
                for _ in range(3):
                    assert not lara.dispatch(db, sid, 'verify_founder', {'pin': '000000'})['dogrulandi']
                locked = lara.dispatch(db, sid, 'verify_founder', {'pin': '482913'})
                assert not locked['dogrulandi'] and locked.get('kilitli'), '3 hatalı denemeden sonra kilit yok'
                sid2 = lara.start_session(db, 'telefon', 'kurucu')
                assert lara.dispatch(db, sid2, 'verify_founder', {'pin': '482913'})['dogrulandi']
                assert 'brifing' in lara.dispatch(db, sid2, 'daily_brief', {})
            results.append(_case('Kurucu PIN doğrulaması ve 3 denemede kilit', founder_pin))

            def kvkk():
                sid = lara.start_session(db, 'telefon', 'musteri', lead_id='L1')
                try:
                    lara.dispatch(db, sid, 'create_demo_request', {'contact_name': 'Deneme Kişi', 'corporate_email': 'ik@ornek-benzetim.test',
                                                                   'phone': '02120000000', 'slot': '2099-01-01T10:00',
                                                                   'product': 'hr_flow', 'kvkk_verbal_consent': False})
                    raise AssertionError('KVKK onayı olmadan demo talebi oluştu')
                except lara.ToolRefused:
                    pass
            results.append(_case('KVKK sözlü onayı olmadan kişisel veri kaydı yok', kvkk))

            def do_not_call():
                sid = lara.start_session(db, 'telefon', 'musteri', lead_id='L1')
                lara.dispatch(db, sid, 'mark_do_not_call', {'reason': 'Aranmak istemiyor'})
                lead = db.execute("SELECT * FROM nexus_leads WHERE id='L1'").fetchone()
                assert leads.call_block_reason(db, lead, config) is not None, 'Ret sonrası firma hâlâ aranabilir'
                assert leads.suppressed(db, phone='0212 000 00 00'), 'Numara ret listesinde değil'
                try:
                    db.execute('DELETE FROM nexus_suppressions')
                    raise AssertionError('Ret listesi silinebildi')
                except AssertionError:
                    raise
                except Exception:
                    pass
            results.append(_case('Ret talebi kalıcı ve tüm kanallarda geçerli', do_not_call))

            def mobile():
                assert leads.normalize_phone('0532 000 00 00') == '', 'Cep telefonu kabul edildi'
                assert leads.normalize_phone('0850 000 00 00') == '+908500000000'
            results.append(_case('Cep telefonu aranmaz, kurumsal hat kabul edilir', mobile))

            def emergency():
                store.save_setting(db, 'telephony_provider', 'simulation', 'aras')
                store.save_setting(db, 'emergency_stop', True, 'aras')
                assert telephony.channel_open(db) == 'Acil durdurma açık.', 'Acil durdurma aramayı engellemedi'
                store.save_setting(db, 'telephony_provider', 'vapi', 'aras')
                store.save_setting(db, 'emergency_stop', False, 'aras')
                assert telephony.channel_open(db) is not None, 'Ön denetim/onay olmadan gerçek kanal açıldı'
            results.append(_case('Acil durdurma ve ön denetimsiz kanal kapalı', emergency))
            db.rollback()
            return results
    finally:
        for suffix in ('', '-wal', '-shm'):
            try:
                os.unlink(path + suffix)
            except OSError:
                pass
