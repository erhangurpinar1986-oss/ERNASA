"""Sales business rules. Caller holds one CONTROL write transaction per command.

Amounts are integer kuruş, exclusive of VAT. No mail or payment provider calls.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
import re
from uuid import uuid4
from .ik_bridge import ISTANBUL


class Invalid(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class Actor:
    id: str
    company_id: int | None
    founder: bool = False


DDL = (Path(__file__).resolve().parents[1] / 'migrations/sales/001_sales.up.sql').read_text(encoding='utf-8')
SQLITE_GUARDS = (Path(__file__).resolve().parents[1] / 'migrations/sales/002_sqlite_guards.up.sql').read_text(encoding='utf-8')


def uid():
    return uuid4().hex


def stamp():
    return datetime.now(timezone.utc).isoformat()


def business_today():
    return datetime.now(ISTANBUL).date()


def fail(message, status=409):
    raise Invalid(status, message)


def text(data, key, limit=1000):
    value = data.get(key)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        fail(f'Geçerli {key} alanı gerekli (en çok {limit} karakter).', 422)
    return value.strip()


def integer(data, key, minimum=0, maximum=10**12):
    value = data.get(key)
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,13}', str(value)):
        fail(f'{key}: tam sayı kuruş/değer gerekli.', 422)
    value = int(value)
    if not minimum <= value <= maximum:
        fail(f'{key}: değer sınır dışında.', 422)
    return value


def admin(actor):
    if not actor.founder:
        fail('CONTROL kurucu yetkisi gerekli.', 403)


def audit(db, actor, event, target, detail=''):
    db.execute('INSERT INTO sales_audit VALUES(?,?,?,?,?,?,?)',
               (uid(), actor.company_id, actor.id, event, target, detail, stamp()))


TABLES = {'customers', 'opportunities', 'activities', 'proposals'}


def owned(db, actor, table, target):
    assert table in TABLES
    sql = f'SELECT * FROM sales_{table} WHERE id=?'
    params = [target]
    if not actor.founder:
        sql += ' AND company_id=? AND owner_id=?'
        params += [actor.company_id, actor.id]
    row = db.execute(sql, params).fetchone()
    if row is None:
        fail('Kayıt bulunamadı.', 404)
    return row


def rows(db, actor, table):
    assert table in TABLES
    if actor.founder:
        return [dict(r) for r in db.execute(f'SELECT * FROM sales_{table} ORDER BY id').fetchall()]
    return [dict(r) for r in db.execute(f'SELECT * FROM sales_{table} WHERE company_id=? AND owner_id=? ORDER BY id',
                                      (actor.company_id, actor.id)).fetchall()]


def identity_key(data):
    # A strong business identifier is required. No fuzzy matches reveal other owners.
    tax = str(data.get('tax_id', '')).strip()
    domain = str(data.get('domain', '')).strip().lower().rstrip('.')
    if tax:
        if not re.fullmatch(r'[0-9]{10,11}', tax):
            fail('Vergi numarası 10 veya 11 rakam olmalı.', 422)
        return 'tax:' + tax
    if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}', domain):
        fail('Vergi numarası veya geçerli firma alan adı gerekli.', 422)
    return 'domain:' + domain


def customer(db, actor, data):
    if actor.founder:
        fail('Müşteri temsilci hesabından oluşturulmalı.', 403)
    name, key = text(data, 'name', 160), identity_key(data)
    keys = [key]
    if data.get('tax_id') and data.get('domain'):
        keys.append(identity_key({'domain': data['domain']}))
    prior = None
    for match in keys:
        found = db.execute('SELECT c.* FROM sales_customers c JOIN sales_customer_identities i ON i.customer_id=c.id WHERE i.identity_key=?', (match,)).fetchone()
        if found:
            prior = found
    if prior:
        target = uid()
        db.execute('INSERT INTO sales_claims(id,company_id,owner_id,customer_id,requested_name) VALUES(?,?,?,?,?)',
                   (target, actor.company_id, actor.id, prior['id'], name))
        audit(db, actor, 'ownership_claim', target)
        return {'claim_id': target, 'status': 'pending', 'detail': 'Sahiplik incelemesi CONTROL kuyruğuna alındı.'}
    target = uid()
    db.execute('INSERT INTO sales_customers(id,company_id,owner_id,name,identity_key) VALUES(?,?,?,?,?)',
               (target, actor.company_id, actor.id, name, key))
    for match in keys:
        db.execute('INSERT INTO sales_customer_identities VALUES(?,?)', (match, target))
    audit(db, actor, 'customer_created', target)
    return {'id': target}


def resolve_claim(db, actor, data):
    admin(actor)
    target, decision, reason = text(data, 'id', 32), text(data, 'decision', 20), text(data, 'reason')
    row = db.execute('SELECT * FROM sales_claims WHERE id=? AND status=?', (target, 'pending')).fetchone()
    if not row or decision not in ('accepted', 'rejected'):
        fail('Bekleyen sahiplik talebi ve geçerli karar gerekli.')
    if decision == 'accepted':
        # History must retain its original owner. Transfer only before any opportunity exists.
        if db.execute('SELECT 1 FROM sales_opportunities WHERE customer_id=?', (row['customer_id'],)).fetchone():
            fail('Fırsat geçmişi olan müşteri devredilemez; mevcut sahipte tutup talebi gerekçeyle reddedin.')
        db.execute('UPDATE sales_customers SET company_id=?,owner_id=? WHERE id=?',
                   (row['company_id'], row['owner_id'], row['customer_id']))
    db.execute('UPDATE sales_claims SET status=?,reason=? WHERE id=?', (decision, reason, target))
    audit(db, actor, 'ownership_' + decision, target, reason)
    return {'id': target, 'status': decision}


def classify(db, actor, data):
    admin(actor)
    row = owned(db, actor, 'customers', text(data, 'id', 32))
    value, reason = text(data, 'classification', 20), text(data, 'reason')
    if value not in ('new', 'existing'):
        fail('Yeni/mevcut müşteri seçin.', 422)
    if db.execute('SELECT 1 FROM sales_subscriptions WHERE customer_id=?', (row['id'],)).fetchone():
        fail('Tahsilat geçmişinden sonra müşteri sınıfı değiştirilemez.')
    db.execute('UPDATE sales_customers SET classification=? WHERE id=?', (value, row['id']))
    audit(db, actor, 'customer_classified', row['id'], value + ': ' + reason)
    return {'id': row['id']}


def opportunity(db, actor, data):
    row = owned(db, actor, 'customers', text(data, 'customer_id', 32))
    kind = text(data, 'kind', 20)
    if kind not in ('subscription', 'upgrade', 'addon', 'project'):
        fail('Geçersiz satış türü.', 422)
    target = uid()
    db.execute('INSERT INTO sales_opportunities VALUES(?,?,?,?,?,?)',
               (target, row['company_id'], row['owner_id'], row['id'], text(data, 'title', 200), kind))
    audit(db, actor, 'opportunity_created', target)
    return {'id': target}


def activity(db, actor, data):
    row = owned(db, actor, 'opportunities', text(data, 'opportunity_id', 32))
    due = data.get('due_date', '')
    if due:
        try:
            due = date.fromisoformat(due).isoformat()
        except (ValueError, TypeError):
            fail('Geçersiz görev tarihi.', 422)
    target = uid()
    db.execute('INSERT INTO sales_activities VALUES(?,?,?,?,?,?)',
               (target, row['company_id'], row['owner_id'], row['id'], text(data, 'note', 4000), due))
    audit(db, actor, 'activity_created', target)
    return {'id': target}


def proposal(db, actor, data):
    row = owned(db, actor, 'opportunities', text(data, 'opportunity_id', 32))
    previous = db.execute('SELECT * FROM sales_proposals WHERE opportunity_id=? ORDER BY version DESC LIMIT 1', (row['id'],)).fetchone()
    if previous and previous['status'] != 'revision':
        fail('Yeni sürüm için CONTROL revizyon kararı gerekli.')
    target = uid()
    db.execute('INSERT INTO sales_proposals(id,company_id,owner_id,opportunity_id,version,status,requested_minor,brief) VALUES(?,?,?,?,?,?,?,?)',
               (target, row['company_id'], row['owner_id'], row['id'], 1 if not previous else previous['version']+1,
                'draft', integer(data, 'requested_minor', 1), text(data, 'brief', 4000)))
    audit(db, actor, 'proposal_drafted', target)
    return {'id': target}


def submit(db, actor, data):
    row = owned(db, actor, 'proposals', text(data, 'id', 32))
    if row['status'] != 'draft':
        fail('Yalnız taslak gönderilebilir.')
    db.execute("UPDATE sales_proposals SET status='submitted' WHERE id=?", (row['id'],))
    audit(db, actor, 'proposal_submitted', row['id'])
    return {'id': row['id']}


def decide(db, actor, data):
    admin(actor)
    row = owned(db, actor, 'proposals', text(data, 'id', 32))
    decision, reason = text(data, 'decision', 20), text(data, 'reason')
    if row['status'] != 'submitted' or decision not in ('approved', 'revision', 'rejected'):
        fail('Karar yalnız gönderilmiş teklif için verilebilir.')
    official = integer(data, 'official_minor', 1) if decision == 'approved' else None
    discount = integer({'discount_minor': data.get('discount_minor') or '0'}, 'discount_minor') if decision == 'approved' else 0
    if official and discount >= official:
        fail('İndirim liste tutarından küçük olmalı.', 422)
    db.execute('UPDATE sales_proposals SET status=?,official_minor=?,discount_minor=? WHERE id=?',
               (decision, official, discount, row['id']))
    db.execute('INSERT INTO sales_decisions VALUES(?,?,?,?,?,?)', (uid(), row['id'], actor.id, decision, reason, stamp()))
    audit(db, actor, 'proposal_' + decision, row['id'], reason)
    return {'id': row['id'], 'status': decision}


def collection(db, actor, data):
    admin(actor)
    p = owned(db, actor, 'proposals', text(data, 'proposal_id', 32))
    if p['status'] != 'approved':
        fail('Onaysız teklif için tahsilat doğrulanamaz.')
    op = owned(db, actor, 'opportunities', p['opportunity_id'])
    c = owned(db, actor, 'customers', op['customer_id'])
    if c['classification'] == 'unverified':
        fail('CONTROL müşteri sınıflandırmasını tamamlamalı.')
    amount = integer(data, 'net_minor', 1)
    if amount != p['official_minor'] - p['discount_minor']:
        fail('MVP: KDV hariç tam dönem tahsilatı resmi net teklife eşit olmalı.', 422)
    try:
        collected = date.fromisoformat(text(data, 'collected_on', 10))
    except ValueError:
        fail('Geçersiz tahsilat tarihi.', 422)
    if collected > business_today():
        fail('Gelecek tarihli tahsilat doğrulanamaz.', 422)
    period = integer(data, 'period', 1, 12000)
    target, rate = _book(db, p, op, c, period, text(data, 'reference', 120), amount,
                         integer(data, 'cost_minor'), collected.isoformat(), actor.id, text(data, 'reason'))
    audit(db, actor, 'collection_verified', target, f'net_minor={amount}; rate={rate}')
    return {'id': target}


def customer_has_history(db, c):
    """True if this customer - or any sales customer linked to the same CONTROL company - already has
    a verified collection. Re-creating the customer, opening a new opportunity or a new subscription
    therefore never resets the history (identity keys are unique, so the tax number/domain cannot be
    registered twice either)."""
    if db.execute("""SELECT 1 FROM sales_collections x JOIN sales_proposals p ON p.id=x.proposal_id
                     JOIN sales_opportunities o ON o.id=p.opportunity_id WHERE o.customer_id=?""", (c['id'],)).fetchone():
        return True
    db.execute('SAVEPOINT history_probe')
    try:
        row = db.execute("""SELECT 1 FROM sales_customer_companies me
                            JOIN sales_customer_companies other ON other.company_id=me.company_id
                            JOIN sales_opportunities o ON o.customer_id=other.customer_id
                            JOIN sales_proposals p ON p.opportunity_id=o.id
                            JOIN sales_collections x ON x.proposal_id=p.id
                            WHERE me.customer_id=?""", (c['id'],)).fetchone()
    except Exception:  # billing link table not installed (sales-only installation)
        db.execute('ROLLBACK TO SAVEPOINT history_probe')
        row = None
    db.execute('RELEASE SAVEPOINT history_probe')
    return row is not None


def _month(value):
    return str(value)[:7]


def _record_type(db, sub_id, c, op, won, acquisition, reacquired, prior, commission_fx, collected_on):
    """Explicit, append-only sale type of a new subscription (used for success bonus eligibility)."""
    product = (commission_fx or {}).get('product', '')
    if commission_fx is None:
        kind = 'manual'
    elif not won:
        kind = 'existing'
    elif op['kind'] == 'upgrade':
        kind = 'upgrade'
    elif acquisition:
        kind = 'acquisition'
    elif reacquired:
        kind = 'reacquisition'
    elif op['kind'] == 'subscription' and (commission_fx or {}).get('prior_paid_periods'):
        kind = 'resubscription'
    else:
        kind = 'second_product'
    db.execute('SAVEPOINT type_probe')
    try:
        db.execute('SELECT 1 FROM sales_subscription_types LIMIT 1').fetchone()
    except Exception:  # sales-only installation without migration 011: nothing recorded, bonus shows review
        db.execute('ROLLBACK TO SAVEPOINT type_probe')
        db.execute('RELEASE SAVEPOINT type_probe')
        if reacquired:
            fail('Yeniden kazanım kaydı için migration 011 gerekli; CONTROL incelemesine alındı.')
        return
    db.execute('RELEASE SAVEPOINT type_probe')
    db.execute('INSERT INTO sales_subscription_types VALUES(?,?,?,?,?,?,?)',
               (sub_id, c['id'], product, kind, _month(collected_on),
                (commission_fx or {}).get('previous_period_end'), int(datetime.now(timezone.utc).timestamp())))


def is_reacquisition(db, c, commission_fx, collected_on):
    """Genuine re-acquisition of the same product (founder rule 03.12.2026), from verified payment facts only.

    True only if the previous subscription of this product really ended: its last paid period ended before the
    new period starts and before the collection (no continuous coverage = not an extension), the customer has
    no other active product, and the end, the new period start and the collection are not in the same calendar
    month (same-month cancel + re-subscribe is not a new sale). At most one re-acquisition per customer,
    product and month (also a unique index), so artificial cancellations cannot repeat the acquisition rate."""
    from datetime import timedelta
    end, start = commission_fx.get('previous_period_end'), commission_fx.get('period_start')
    if not commission_fx.get('prior_paid_periods') or not end or not start or commission_fx.get('other_product_active'):
        return False
    try:
        end, start, collected = (date.fromisoformat(str(x)[:10]) for x in (end, start, collected_on))
    except ValueError:
        return False
    if not (end + timedelta(days=1) < start and end < collected):
        return False
    if _month(end) in (_month(start), _month(collected)):
        return False
    db.execute('SAVEPOINT reacq_probe')
    try:
        again = db.execute("SELECT 1 FROM sales_subscription_types WHERE customer_id=? AND product=? AND collected_month=? "
                           "AND sale_type='reacquisition'",
                           (c['id'], commission_fx.get('product', ''), _month(collected))).fetchone()
    except Exception:  # table not installed: no automatic re-acquisition
        db.execute('ROLLBACK TO SAVEPOINT reacq_probe')
        db.execute('RELEASE SAVEPOINT reacq_probe')
        return False
    db.execute('RELEASE SAVEPOINT reacq_probe')
    return again is None


def _book(db, p, op, c, period, reference, amount, cost, collected_on, verified_by, reason, commission_basis_minor=None,
          commission_fx=None):
    """Shared booking + automatic commission rules (manual CONTROL entry and verified Shopier/bank payment).

    Commission policy (control.commission_policy, the single commercial source; rates are read from there):
    - first product subscription of a won customer without any earlier collection: ACQUISITION_FIRST once per
      customer (sales_first_product index + customer_has_history); later periods ACQUISITION_LATER;
    - package upgrade month (kind 'upgrade'): UPGRADE_MONTH of the POSITIVE USD basis difference (new - old package);
      no UPGRADE_LATER in that month; later periods UPGRADE_LATER on the new basis (EK-1 Sürüm 2, 28.11.2026);
    - second product (kind 'addon'): SECOND_PRODUCT_FIRST in its first period, later SECOND_PRODUCT_LATER;
    - re-subscription (founder rule 03.12.2026): a genuine re-acquisition - the previous subscription of the same
      product really ended (no continuous coverage, no other active product) and the customer was re-won in a
      different calendar month (Europe/Istanbul) - earns REACQUISITION_FIRST on its first collection, later
      ACQUISITION_LATER. Same-month cancel + re-subscribe or an extension of an active subscription is not a new
      sale: RESUBSCRIPTION. Only verified payments carry the period facts; manual entries use RESUBSCRIPTION;
    - existing (not won) customer: EXISTING_CUSTOMER. Projects: manual CONTROL decision.
    Commissions already booked are stored rows/snapshots and are never recalculated.
    With commission_fx (verified payments) the commission is USD-based, rounded to cents, and fixed in
    TRY at the sale's TCMB rate; the snapshot is stored and never recalculated.
    Rates come only from control.commission_policy (single commercial source)."""
    from . import commission_policy as policy
    sub_id, rate, upgrade_month = None, 0, False
    won = c['classification'] == 'new'
    if op['kind'] != 'project':
        sub = db.execute('SELECT * FROM sales_subscriptions WHERE opportunity_id=?', (op['id'],)).fetchone()
        if sub is None:
            if period != 1:
                fail('İlk tahsilat dönemi 1 olmalı.')
            prior = customer_has_history(db, c) or bool(commission_fx and commission_fx.get('prior_paid_periods'))
            acquisition = won and op['kind'] == 'subscription' and not prior
            reacquired = (won and op['kind'] == 'subscription' and prior and commission_fx is not None
                          and is_reacquisition(db, c, commission_fx, collected_on))
            sub_id = uid()
            db.execute('INSERT INTO sales_subscriptions VALUES(?,?,?,?)', (sub_id, op['id'], c['id'], int(acquisition)))
            _record_type(db, sub_id, c, op, won, acquisition, reacquired, prior, commission_fx, collected_on)
            if acquisition:
                rate = policy.ACQUISITION_FIRST
            elif reacquired:
                rate = policy.REACQUISITION_FIRST
            elif not won:
                rate = policy.EXISTING_CUSTOMER
            elif op['kind'] == 'upgrade':
                rate, upgrade_month = policy.UPGRADE_MONTH, True
            elif op['kind'] == 'addon':
                rate = policy.SECOND_PRODUCT_FIRST
            else:
                rate = policy.RESUBSCRIPTION
        else:
            sub_id = sub['id']
            if db.execute('SELECT 1 FROM sales_collections WHERE subscription_id=? AND held=1', (sub_id,)).fetchone():
                fail('İade/iptal incelemesindeki aboneliğe yeni tahakkuk üretilemez.')
            last = db.execute('SELECT MAX(period) FROM sales_collections WHERE subscription_id=?', (sub_id,)).fetchone()[0]
            if period != last+1:
                fail('Tahsilat dönemi mükerrer veya sırasız.')
            if won and op['kind'] == 'subscription' and commission_fx is not None and is_reacquisition(db, c, commission_fx, collected_on):
                # A really ended subscription re-won in another month is a new sale, not period N+1 of the old one.
                fail('Sona ermiş abonelik farklı bir ayda yeniden kazanıldı: yeni fırsat ve teklifle satılmalı; CONTROL incelemesine alındı.')
            if not won:
                rate = policy.EXISTING_CUSTOMER
            else:
                rate = {'upgrade': policy.UPGRADE_LATER, 'addon': policy.SECOND_PRODUCT_LATER}.get(op['kind'], policy.ACQUISITION_LATER)
    elif period != 1:
        fail('Tek seferlik proje dönemi 1 olmalı.', 422)
    if upgrade_month and rate and commission_fx is None:
        fail('Paket yükseltme komisyonu yalnız doğrulanmış USD bazlı tahsilatta hesaplanır; CONTROL incelemesine alındı.')
    target = uid()
    db.execute('INSERT INTO sales_collections(id,proposal_id,subscription_id,period,reference,net_minor,cost_minor,collected_on,verified_by,reason) VALUES(?,?,?,?,?,?,?,?,?,?)',
               (target, p['id'], sub_id, period, reference, amount, cost, collected_on, verified_by, reason))
    basis = amount if commission_basis_minor is None else commission_basis_minor
    if not 0 <= basis <= amount:
        fail('Komisyon matrahı geçersiz.', 422)
    # Projects deliberately have no automatic accrual.
    if op['kind'] != 'project':
        commission_id = uid()
        if commission_fx is None:
            db.execute('INSERT INTO sales_commissions(id,collection_id,amount_minor,rate,status) VALUES(?,?,?,?,?)',
                       (commission_id, target, (basis*rate+50)//100, rate, 'pending'))
        else:
            from decimal import Decimal
            from .billing_catalog import commission_usd, fixed_try_minor
            from .tcmb_rates import RATE_TYPE, SOURCE
            fx_rate = commission_fx.get('fx_rate')
            if (not isinstance(fx_rate, Decimal) or not fx_rate.is_finite() or fx_rate <= 0
                    or not commission_fx.get('fx_date') or commission_fx.get('fx_source') != SOURCE
                    or commission_fx.get('rate_type', RATE_TYPE) != RATE_TYPE):
                fail('Satış kuru doğrulanamadı; kesin hak ediş oluşturulmadı, CONTROL incelemesine alındı.')
            if fixed_try_minor(commission_fx['basis_usd'], fx_rate) > amount:
                fail('Komisyon matrahı tahsilattan büyük olamaz.', 422)
            usd_basis = Decimal(commission_fx['basis_usd'])
            upgrade = None
            if upgrade_month and rate:
                old = commission_fx.get('previous_basis_usd')
                if old is None or not commission_fx.get('previous_plan'):
                    fail('Yükseltme öncesi paket doğrulanamadı; komisyon CONTROL incelemesine alındı.')
                old = Decimal(old)
                if usd_basis <= old:
                    fail('Paket yükseltmesinde pozitif matrah farkı yok; CONTROL incelemesine alındı.')
                if commission_fx.get('upgrades_same_month'):
                    fail('Aynı ay içinde birden fazla paket yükseltmesi; CONTROL incelemesine alındı.')
                upgrade = (commission_fx['previous_plan'], old, usd_basis)
                usd_basis = usd_basis - old
            usd = commission_usd(usd_basis, rate)
            amount_try = fixed_try_minor(usd, fx_rate)
            now_ts = int(datetime.now(timezone.utc).timestamp())
            db.execute('INSERT INTO sales_commissions(id,collection_id,amount_minor,rate,status) VALUES(?,?,?,?,?)',
                       (commission_id, target, amount_try, rate, 'pending'))
            db.execute('INSERT INTO sales_commission_fx VALUES(?,?,?,?,?,?,?,?,?)',
                       (commission_id, str(usd_basis), rate, str(usd), str(fx_rate),
                        commission_fx['fx_date'], commission_fx['fx_source'], amount_try, now_ts))
            if upgrade:
                db.execute('INSERT INTO sales_commission_upgrades VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           (commission_id, commission_fx.get('product', ''), upgrade[0], commission_fx.get('plan', ''),
                            str(upgrade[1]), str(upgrade[2]), str(usd_basis), str(usd), int(commission_fx.get('company_id') or 0),
                            str(collected_on)[:7], now_ts))
    return target, rate


def next_period(db, opportunity_id):
    sub = db.execute('SELECT id FROM sales_subscriptions WHERE opportunity_id=?', (opportunity_id,)).fetchone()
    if sub is None:
        return 1
    return (db.execute('SELECT MAX(period) FROM sales_collections WHERE subscription_id=?', (sub['id'],)).fetchone()[0] or 0) + 1


def book_verified_payment(db, *, proposal_id, net_minor, reference, collected_on, verifier_user_id, commission_basis_minor=None,
                          commission_fx=None):
    """Called inside the payment-activation transaction after Shopier verification.
    HR FLOW may supply a separate approved commission basis; other products retain net collection."""
    p = db.execute('SELECT * FROM sales_proposals WHERE id=?', (proposal_id,)).fetchone()
    if p is None or p['status'] != 'approved':
        fail('Onaylı teklif yok; tahsilat CONTROL incelemesine alındı.')
    op = db.execute('SELECT * FROM sales_opportunities WHERE id=?', (p['opportunity_id'],)).fetchone()
    c = db.execute('SELECT * FROM sales_customers WHERE id=?', (op['customer_id'],)).fetchone()
    if c['classification'] == 'unverified':
        fail('Müşteri sınıflandırması bekliyor; tahsilat CONTROL incelemesine alındı.')
    if op['kind'] == 'project':
        fail('Proje satışları otomatik komisyona girmez.')
    target, rate = _book(db, p, op, c, next_period(db, op['id']), reference, net_minor, 0,
                         collected_on, verifier_user_id, 'Doğrulanmış otomatik tahsilat (Shopier / banka)', commission_basis_minor,
                         commission_fx)
    db.execute('INSERT INTO sales_audit VALUES(?,?,?,?,?,?,?)',
               (uid(), p['company_id'], 'shopier_verifier', 'collection_verified', target,
                f'net_minor={net_minor}; basis={commission_basis_minor}; rate={rate}; ref={reference}', stamp()))
    return target, rate


def project_commission(db, actor, data):
    admin(actor)
    target = text(data, 'collection_id', 32)
    row = db.execute('SELECT c.* FROM sales_collections c JOIN sales_proposals p ON p.id=c.proposal_id JOIN sales_opportunities o ON o.id=p.opportunity_id WHERE c.id=? AND o.kind=?', (target, 'project')).fetchone()
    if not row or row['held']:
        fail('Aktif ve doğrulanmış proje tahsilatı gerekli.')
    reason = text(data, 'reason', 4000)
    # This written decision must include the founder's cost/profit analysis, not a rate.
    analysis = text(data, 'analysis', 4000)
    amount = integer(data, 'amount_minor', 0, row['net_minor'])
    cid = uid()
    db.execute('INSERT INTO sales_commissions(id,collection_id,amount_minor,rate,status,manual_reason,approved_by) VALUES(?,?,?,?,?,?,?)',
               (cid, target, amount, 0, 'approved', reason+' | Maliyet/kâr: '+analysis, actor.id))
    audit(db, actor, 'project_commission_decided', cid, reason+' | '+analysis)
    return {'id': cid}


def commission_row(db, target):
    row = db.execute('SELECT m.*,c.collected_on,c.held FROM sales_commissions m JOIN sales_collections c ON c.id=m.collection_id WHERE m.id=?', (target,)).fetchone()
    if row is None:
        fail('Hak ediş bulunamadı.', 404)
    return row


def payment_window(collected_on):
    d = date.fromisoformat(collected_on)
    start = date(d.year + (d.month == 12), 1 if d.month == 12 else d.month+1, 1)
    return start, start.replace(day=15)


def commission_action(db, actor, data, today=None):
    admin(actor)
    row = commission_row(db, text(data, 'id', 32))
    action, reason = text(data, 'decision', 20), text(data, 'reason')
    if row['held'] or row['status'] == 'reversed':
        fail('İade/iptal incelemesindeki hak ediş ödenemez.')
    if action == 'approved' and row['status'] == 'pending':
        db.execute("UPDATE sales_commissions SET status='approved',approved_by=? WHERE id=?", (actor.id, row['id']))
    elif action == 'paid' and row['status'] == 'approved':
        start, end = payment_window(row['collected_on'])
        today = today or business_today()
        if not start <= today <= end:
            fail('Ödeme işareti tahsilatı izleyen ayın 1–15 günleri arasında verilebilir.')
        db.execute("UPDATE sales_commissions SET status='paid',paid_on=? WHERE id=?", (today.isoformat(), row['id']))
    else:
        fail('Geçersiz hak ediş geçişi.')
    audit(db, actor, 'commission_' + action, row['id'], reason)
    return {'id': row['id']}


def hold(db, actor, data):
    admin(actor)
    target, reason = text(data, 'collection_id', 32), text(data, 'reason')
    row = db.execute('SELECT * FROM sales_collections WHERE id=?', (target,)).fetchone()
    if not row or row['held']:
        fail('Aktif tahsilat bulunamadı.')
    db.execute('UPDATE sales_collections SET held=1 WHERE id=?', (target,))
    audit(db, actor, 'refund_or_cancellation_hold', target, reason)
    return {'id': target}


def reverse(db, actor, data):
    admin(actor)
    row = commission_row(db, text(data, 'id', 32))
    if not row['held'] or row['status'] == 'reversed':
        fail('Ters kayıt için önce iade/iptal incelemesi gerekli.')
    reason = text(data, 'reason', 4000)
    db.execute('INSERT INTO sales_adjustments VALUES(?,?,?,?,?,?)', (uid(), row['id'], -row['amount_minor'], reason, actor.id, stamp()))
    db.execute("UPDATE sales_commissions SET status='reversed' WHERE id=?", (row['id'],))
    audit(db, actor, 'commission_reversed', row['id'], reason)
    return {'id': row['id']}


def partial_refund(db, actor, data):
    """CONTROL: record a partial refund (KDV hariç net) of a verified collection. Commission (TL and USD) and the
    success bonus basis are reduced proportionally to the really collected amount; nothing is deleted or
    rewritten (append-only rows). A full refund keeps using hold + reverse."""
    from decimal import Decimal, ROUND_HALF_UP
    admin(actor)
    target, reason = text(data, 'collection_id', 32), text(data, 'reason', 4000)
    col = db.execute('SELECT * FROM sales_collections WHERE id=?', (target,)).fetchone()
    if col is None or col['held']:
        fail('Aktif ve doğrulanmış tahsilat gerekli (iade incelemesindeki tahsilat için tam ters kayıt kullanılır).')
    m = db.execute('SELECT * FROM sales_commissions WHERE collection_id=?', (target,)).fetchone()
    if m is None or m['status'] == 'reversed':
        fail('Komisyonu olan aktif tahsilat gerekli.')
    refunded = integer(data, 'refunded_minor', 1, int(col['net_minor']))
    prev = db.execute('SELECT COALESCE(SUM(refunded_minor),0), COALESCE(SUM(commission_reduction_minor),0), COUNT(*) '
                      'FROM sales_collection_refunds WHERE collection_id=?', (target,)).fetchone()
    done, done_minor, seq = int(prev[0]), int(prev[1]), int(prev[2]) + 1
    net = int(col['net_minor'])
    total = done + refunded
    if total >= net:
        fail('Tam iade için tahsilatı iade incelemesine alıp tam ters kayıt oluşturun.')
    reduce_minor = (int(m['amount_minor']) * total + net // 2) // net - done_minor
    fx = db.execute('SELECT basis_usd, commission_usd FROM sales_commission_fx WHERE commission_id=?', (m['id'],)).fetchone() \
        if _table(db, 'sales_commission_fx') else None
    basis_red = usd_red = None
    if fx is not None:
        cent = Decimal('0.01')
        sums = db.execute('SELECT COALESCE(SUM(basis_reduction_usd),0), COALESCE(SUM(commission_reduction_usd),0) '
                          'FROM sales_collection_refunds WHERE collection_id=?', (target,)).fetchone()
        share = Decimal(total) / Decimal(net)
        basis_red = (Decimal(str(fx['basis_usd'])) * share).quantize(cent, ROUND_HALF_UP) - Decimal(str(sums[0]))
        usd_red = (Decimal(str(fx['commission_usd'])) * share).quantize(cent, ROUND_HALF_UP) - Decimal(str(sums[1]))
    rid = uid()
    db.execute('INSERT INTO sales_collection_refunds VALUES(?,?,?,?,?,?,?,?,?,?)',
               (rid, target, seq, refunded, None if basis_red is None else str(basis_red), reduce_minor,
                None if usd_red is None else str(usd_red), reason, str(actor.id), stamp()))
    audit(db, actor, 'partial_refund', target,
          f'refunded_minor={refunded}; total_refunded_minor={total}; commission_reduction_minor={reduce_minor}; '
          f'basis_reduction_usd={basis_red}; commission_status={m["status"]}; {reason}')
    return {'id': rid, 'commission_reduction_minor': reduce_minor,
            'recover_from_paid': m['status'] == 'paid'}


def _table(db, name):
    db.execute('SAVEPOINT table_probe')
    try:
        db.execute(f'SELECT 1 FROM {name} LIMIT 1').fetchone()
        ok = True
    except Exception:
        db.execute('ROLLBACK TO SAVEPOINT table_probe')
        ok = False
    db.execute('RELEASE SAVEPOINT table_probe')
    return ok


COMMANDS = {'customer': customer, 'resolve_claim': resolve_claim, 'classify': classify,
            'opportunity': opportunity, 'activity': activity, 'proposal': proposal,
            'submit': submit, 'decide': decide, 'collection': collection,
            'project_commission': project_commission, 'commission_action': commission_action,
            'hold': hold, 'reverse': reverse, 'partial_refund': partial_refund}


def snapshot(db, actor):
    result = {t: rows(db, actor, t) for t in TABLES}
    scope = '' if actor.founder else ' WHERE p.company_id=? AND p.owner_id=?'
    params = () if actor.founder else (actor.company_id, actor.id)
    result['decisions'] = [dict(r) for r in db.execute('SELECT d.* FROM sales_decisions d JOIN sales_proposals p ON p.id=d.proposal_id'+scope+' ORDER BY d.stamp', params).fetchall()]
    result['collections'] = [dict(r) for r in db.execute('SELECT c.* FROM sales_collections c JOIN sales_proposals p ON p.id=c.proposal_id'+scope, params).fetchall()]
    result['commissions'] = [dict(r) for r in db.execute('SELECT m.*,c.collected_on,c.held FROM sales_commissions m JOIN sales_collections c ON c.id=m.collection_id JOIN sales_proposals p ON p.id=c.proposal_id'+scope, params).fetchall()]
    for item in result['commissions']:
        start, end = payment_window(item['collected_on'])
        item.update(payable_from=start.isoformat(), payable_until=end.isoformat())
    result['adjustments'] = [dict(r) for r in db.execute('SELECT a.* FROM sales_adjustments a JOIN sales_commissions m ON m.id=a.commission_id JOIN sales_collections c ON c.id=m.collection_id JOIN sales_proposals p ON p.id=c.proposal_id'+scope, params).fetchall()]
    if actor.founder:
        result['accounts'] = [dict(r) for r in db.execute('SELECT id,company_id,name,email,active FROM sales_accounts').fetchall()]
        result['claims'] = [dict(r) for r in db.execute('SELECT * FROM sales_claims').fetchall()]
        result['audit'] = [dict(r) for r in db.execute('SELECT * FROM sales_audit ORDER BY stamp').fetchall()]
    else:
        result['claims'] = [dict(r) for r in db.execute('SELECT id,status,requested_name,reason FROM sales_claims WHERE company_id=? AND owner_id=?', params).fetchall()]
        # Provider costs and management profitability are not representative data.
        for item in result['collections']:
            item.pop('cost_minor', None)
    return result
