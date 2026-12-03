"""Monthly success bonus (aylık başarı primi) — founder approval 03.12.2026, tariff locked.

Permanent earning model: no end date, valid while the sales partnership agreement is in force, reset every
calendar month (Europe/Istanbul), only the highest reached tier, independent of the normal commission
(whose rules are not changed here). Duly earned entitlements are kept for the term of the agreement.

Eligibility is decided from the sale itself, never from the commission rate alone:
  * counted: first collected period of a won customer's first subscription (sale type recorded at booking in
    sales_subscription_types) and of a genuine re-acquisition, verified and not refunded, USD basis (VAT,
    bank and payment provider costs excluded), reduced by partial refunds;
  * pending founder decision (open, NOT counted, accrual of that representative's month is blocked):
    second product / add-on, package upgrade difference, project revenue;
  * excluded: renewals (period 2+), same-month cancel + re-subscribe and continuous re-subscriptions,
    existing customers, held / reversed collections, test payments and duplicate references (never booked
    as sales rows); rows without a USD snapshot or a recorded sale type are listed for CONTROL review.

Accrual: founder action after the month has ended, not before the founder-set effective month, one active
bonus per representative and month (unique index), counted collections snapshotted. Payments and offsets are
an append-only ledger per representative and month, so a reversed and re-accrued bonus only pays the
difference and an overpayment stays visible until it is offset. Approval and payment are refused while a
counted collection is under refund review. CONTROL is the only source of these rules.
"""
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from pathlib import Path
import re
import time

from . import sales
from .ik_bridge import ISTANBUL

TARIFF_VERSION = "2026-12-03"
CENT = Decimal("0.01")
# (lower bound of the monthly eligible basis in USD, bonus in USD) — locked by the founder; never change.
TIERS = (
    (Decimal("0"), Decimal("0")),
    (Decimal("500"), Decimal("25")),
    (Decimal("1000"), Decimal("50")),
    (Decimal("2000"), Decimal("100")),
    (Decimal("3000"), Decimal("150")),
    (Decimal("4000"), Decimal("250")),
    (Decimal("5000"), Decimal("500")),
    (Decimal("10000"), Decimal("750")),
    (Decimal("15000"), Decimal("1000")),
    (Decimal("20000"), Decimal("1500")),
)
STATUS = {"pending": "Onay bekliyor", "approved": "Ödemeye hazır", "paid": "Ödendi", "reversed": "Ters kayıt"}
CATEGORY = {
    "acquisition": "Yeni müşteri ilk satışı",
    "reacquisition": "Gerçek yeniden kazanım (farklı ay)",
    "second_product": "İkinci ürün / ek ürün — kurucu kararı bekliyor",
    "upgrade": "Paket yükseltme farkı — kurucu kararı bekliyor",
    "project": "Özel proje — kurucu kararı bekliyor",
    "renewal": "Yenileme / devam eden dönem (dahil değil)",
    "resubscription": "Aynı ay içinde iptal-yeniden abonelik veya kesintisiz devam (yeni satış değil)",
    "no_type": "Satış türü kaydı yok — CONTROL incelemesi",
    "existing": "Mevcut müşteri (dahil değil)",
    "refunded": "İade/iptal incelemesinde veya ters kayıt",
    "no_usd": "USD matrahı yok (manuel kayıt) — CONTROL incelemesi",
}
COUNTED = ("acquisition", "reacquisition")
PENDING_DECISION = ("second_product", "upgrade", "project")
RULES = (
    "Başarı primi kalıcı bir kazanç modelidir: bitiş tarihi yoktur, satış ortaklığı sözleşmesi yürürlükte olduğu sürece geçerlidir.",
    "Normal komisyonlardan bağımsız ek kazançtır; normal komisyon kuralları değişmez.",
    "Her takvim ayında sıfırlanır (Türkiye saati); yalnız ulaşılan en yüksek kademe uygulanır, primler birikimli değildir.",
    "Matrah: ay içinde tahsil edilmiş ve iade edilmemiş uygun yeni satışların USD komisyon matrahı (KDV, banka ve ödeme "
    "sağlayıcısı maliyetleri hariç; kısmi iadede gerçek tahsilata göre düzeltilir). Yenilemeler dahil değildir.",
    "Uygun yeni satış: yeni müşterinin ilk aboneliği ve önceki aboneliği gerçekten sona ermiş müşterinin farklı bir takvim "
    "ayında yeniden kazanılması. Aynı ay içinde iptal ve yeniden abonelik yeni satış sayılmaz.",
    "Prim ay kapandıktan sonra CONTROL tarafından tahakkuk ettirilir; aynı ay için ikinci prim ödenmez. Sözleşme "
    "süresince usulüne uygun kazanılmış hak edişler korunur.",
)
MIGRATION = Path(__file__).resolve().parents[1] / "migrations/control_postgresql/011_success_bonus.up.sql"


def sqlite_ddl():
    return re.sub(r"CREATE OR REPLACE TRIGGER.*?;", "", MIGRATION.read_text(encoding="utf-8"), flags=re.S).replace("ernasa_control.", "")


def dec(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value):
    text = f"{dec(value):,.2f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".") + " USD"


def tier(basis):
    """Reached tier for a monthly eligible basis."""
    basis = max(dec(basis), Decimal("0.00"))
    index = max(i for i, (floor, _) in enumerate(TIERS) if basis >= floor)
    floor, bonus = TIERS[index]
    out = {"bonus": dec(bonus), "floor": dec(floor), "index": index, "next_floor": None, "next_bonus": None,
           "remaining": None, "progress": 100}
    if index + 1 < len(TIERS):
        nxt, nbonus = TIERS[index + 1]
        out.update(next_floor=dec(nxt), next_bonus=dec(nbonus), remaining=dec(nxt - basis),
                   progress=int((basis - floor) * 100 / (nxt - floor)))
    return out


def tariff_rows():
    rows = []
    for i, (floor, bonus) in enumerate(TIERS):
        upper = fmt(TIERS[i + 1][0] - CENT) if i + 1 < len(TIERS) else "ve üzeri"
        rows.append((fmt(floor), upper, fmt(bonus)))
    return rows


def month_of(day=None):
    day = day or datetime.now(ISTANBUL).date()
    return f"{day.year:04d}-{day.month:02d}"


def parse_month(value):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", str(value)):
            raise ValueError
        y, m = (int(x) for x in str(value).split("-"))
        if not (2026 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except (ValueError, TypeError):
        sales.fail("Geçerli ay gerekli (YYYY-AA).", 422)
    return f"{y:04d}-{m:02d}"


def month_bounds(month):
    y, m = (int(x) for x in month.split("-"))
    return date(y, m, 1), date(y + (m == 12), 1 if m == 12 else m + 1, 1)


def month_label(month):
    names = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
    y, m = month.split("-")
    return f"{names[int(m) - 1]} {y}"


def amount(data, key):
    raw = str(data.get(key, "")).strip().replace(" ", "")
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        sales.fail(f"{key}: geçerli USD tutarı gerekli.", 422)
    if not value.is_finite() or value <= 0 or value != value.quantize(CENT) or value > Decimal("1000000"):
        sales.fail(f"{key}: pozitif, en çok iki ondalıklı USD tutarı gerekli.", 422)
    return value


def _has(db, table):
    db.execute("SAVEPOINT bonus_probe")
    try:
        db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        ok = True
    except Exception:
        db.execute("ROLLBACK TO SAVEPOINT bonus_probe")
        ok = False
    db.execute("RELEASE SAVEPOINT bonus_probe")
    return ok


def ready(db):
    return _has(db, "sales_success_bonuses") and _has(db, "sales_commission_fx")


# ---------------------------------------------------------------- effective month (founder decision)
def effective_month(db):
    if not _has(db, "sales_success_bonus_settings"):
        return None
    row = db.execute("SELECT value FROM sales_success_bonus_settings WHERE key='effective_month'").fetchone()
    return row["value"] if row else None


def set_effective(db, actor, data):
    """Founder: record the first month of the system once (append-only; never changed afterwards)."""
    sales.admin(actor)
    month = parse_month(data.get("month"))
    if str(data.get("confirm", "")).strip() != "YÜRÜRLÜK " + month:
        sales.fail(f"Onay metni gerekli: YÜRÜRLÜK {month}", 422)
    reason = sales.text(data, "reason")
    if effective_month(db):
        sales.fail("Başarı primi yürürlük ayı daha önce kaydedildi; değiştirilemez.")
    db.execute("INSERT INTO sales_success_bonus_settings VALUES('effective_month',?,?,?)", (month, str(actor.id), int(time.time())))
    sales.audit(db, actor, "success_bonus_effective_month", month, reason)
    return {"effective_month": month}


# ---------------------------------------------------------------- monthly figures
def classify(row):
    """Bonus category from the explicit sale facts (sale type recorded at booking, period, refund state)."""
    if row["held"] or row["status"] == "reversed":
        return "refunded"
    if row["classification"] != "new":
        return "existing"
    if row["kind"] == "project":
        return "project"
    if row["basis_usd"] is None:
        return "no_usd"
    if int(row["period"]) != 1:
        return "renewal"
    sale_type = row["sale_type"]
    if sale_type is None or sale_type == "manual":
        return "no_type"
    return {"acquisition": "acquisition", "reacquisition": "reacquisition", "resubscription": "resubscription",
            "second_product": "second_product", "upgrade": "upgrade", "existing": "existing"}[sale_type]


def month_rows(db, month, actor=None):
    """Commission rows whose (verified) collection date falls into the month; own rows only for a representative."""
    start, end = month_bounds(month)
    fx = _has(db, "sales_commission_fx")
    types = _has(db, "sales_subscription_types")
    refunds = _has(db, "sales_collection_refunds")
    sql = f"""SELECT m.id AS commission_id, m.rate, m.status, m.amount_minor, col.id AS collection_id, col.period, col.held,
                     col.collected_on, col.reference, p.owner_id, p.company_id, a.name AS rep_name, cu.name AS customer,
                     cu.classification, o.kind, s.eligible AS first_product,
                     {'f.basis_usd, f.commission_usd' if fx else 'NULL AS basis_usd, NULL AS commission_usd'},
                     {'t.sale_type' if types else 'NULL'} AS sale_type,
                     {'(SELECT COALESCE(SUM(x.basis_reduction_usd),0) FROM sales_collection_refunds x WHERE x.collection_id=col.id)' if refunds else '0'} AS basis_refund,
                     {'(SELECT COALESCE(SUM(x.commission_reduction_usd),0) FROM sales_collection_refunds x WHERE x.collection_id=col.id)' if refunds else '0'} AS commission_refund
              FROM sales_commissions m JOIN sales_collections col ON col.id=m.collection_id
              JOIN sales_proposals p ON p.id=col.proposal_id JOIN sales_opportunities o ON o.id=p.opportunity_id
              JOIN sales_customers cu ON cu.id=o.customer_id LEFT JOIN sales_accounts a ON a.id=p.owner_id
              LEFT JOIN sales_subscriptions s ON s.id=col.subscription_id
              {'LEFT JOIN sales_commission_fx f ON f.commission_id=m.id' if fx else ''}
              {'LEFT JOIN sales_subscription_types t ON t.subscription_id=col.subscription_id' if types else ''}
              WHERE col.collected_on>=? AND col.collected_on<? AND col.reference NOT LIKE 'TEST-%'"""
    params = [start.isoformat(), end.isoformat()]
    if actor is not None and not actor.founder:
        sql += " AND p.owner_id=? AND p.company_id=?"
        params += [actor.id, actor.company_id]
    out, seen = [], set()
    for r in db.execute(sql + " ORDER BY col.collected_on, m.id", params).fetchall():
        row = dict(r)
        if row["commission_id"] in seen:  # defensive: a commission is never counted twice
            continue
        seen.add(row["commission_id"])
        row["held"] = bool(row["held"])
        row["category"] = classify(row)
        row["reason"] = CATEGORY[row["category"]]
        row["eligible"] = row["category"] in COUNTED
        row["net_basis"] = None if row["basis_usd"] is None else dec(row["basis_usd"]) - dec(row["basis_refund"] or 0)
        row["net_commission"] = None if row["commission_usd"] is None else dec(row["commission_usd"]) - dec(row["commission_refund"] or 0)
        out.append(row)
    return out


def summarize(rows):
    """Per representative monthly figures (USD). These are current calculations, not entitlements."""
    reps = {}
    for r in rows:
        s = reps.setdefault(r["owner_id"], {"owner_id": r["owner_id"], "company_id": r["company_id"], "rep": r["rep_name"] or r["owner_id"],
                                            "eligible_basis": Decimal(0), "eligible": [], "total_basis": Decimal(0),
                                            "commission": Decimal(0), "pending_decision": 0, "review": 0, "held": 0})
        active = r["category"] != "refunded"
        if active and r["net_basis"] is not None:
            s["total_basis"] += r["net_basis"]
            s["commission"] += r["net_commission"]
        if r["category"] in PENDING_DECISION:
            s["pending_decision"] += 1
        if r["category"] in ("no_usd", "no_type"):
            s["review"] += 1
        if r["held"] and r["status"] != "reversed":
            s["held"] += 1
        if r["eligible"]:
            s["eligible_basis"] += r["net_basis"]
            s["eligible"].append(r)
    for s in reps.values():
        s["tier"] = tier(s["eligible_basis"])
        s["bonus"] = s["tier"]["bonus"]
        s["earning"] = s["commission"] + s["bonus"]
        s["ernasa"] = s["total_basis"] - s["earning"]
    return sorted(reps.values(), key=lambda s: s["rep"])


# ---------------------------------------------------------------- entitlements and ledger
def bonuses(db, actor=None, month=None):
    if not ready(db):
        return []
    sql = "SELECT b.*, a.name AS rep_name FROM sales_success_bonuses b LEFT JOIN sales_accounts a ON a.id=b.owner_id WHERE 1=1"
    params = []
    if actor is not None and not actor.founder:
        sql += " AND b.owner_id=? AND b.company_id=?"
        params += [actor.id, actor.company_id]
    if month:
        sql += " AND b.month=?"
        params.append(month)
    out = []
    for r in db.execute(sql + " ORDER BY b.month DESC, b.owner_id, b.revision DESC", params).fetchall():
        row = dict(r)
        row.update(ledger(db, row["owner_id"], row["month"]))
        out.append(row)
    return out


def active_bonus(db, owner_id, month):
    return db.execute("SELECT * FROM sales_success_bonuses WHERE owner_id=? AND month=? AND status<>'reversed'",
                      (owner_id, month)).fetchone()


def ledger(db, owner_id, month):
    """entitlement (active bonus), settled (payments + offsets), outstanding (+) / overpaid (-)."""
    active = active_bonus(db, owner_id, month)
    entitlement = dec(active["bonus_usd"]) if active else Decimal("0.00")
    settled = dec(db.execute("SELECT COALESCE(SUM(amount_usd),0) FROM sales_success_bonus_payments WHERE owner_id=? AND month=?",
                             (owner_id, month)).fetchone()[0])
    return {"entitlement": entitlement, "settled": settled, "outstanding": entitlement - settled}


def payments(db, actor=None):
    if not ready(db):
        return []
    sql = "SELECT * FROM sales_success_bonus_payments WHERE 1=1"
    params = []
    if actor is not None and not actor.founder:
        sql += " AND owner_id=? AND company_id=?"
        params += [actor.id, actor.company_id]
    return [dict(r) for r in db.execute(sql + " ORDER BY created_at DESC, id", params).fetchall()]


def review_needed(db, bonus_row):
    """True when a counted collection changed after accrual (refund review, reversal, partial refund)."""
    current = {r["commission_id"]: r for r in month_rows(db, bonus_row["month"]) if r["owner_id"] == bonus_row["owner_id"]}
    for item in db.execute("SELECT commission_id, basis_usd FROM sales_success_bonus_items WHERE bonus_id=?", (bonus_row["id"],)).fetchall():
        r = current.get(item["commission_id"])
        if r is None or not r["eligible"] or r["net_basis"] != dec(item["basis_usd"]):
            return True
    return False


def _guard_row(cursor, message="Kayıt eş zamanlı olarak değişti; sayfayı yenileyip tekrar deneyin."):
    if getattr(cursor, "rowcount", 1) != 1:
        sales.fail(message)


def accrue(db, actor, data, today=None):
    """Founder: accrue the bonuses of a closed month for every representative (idempotent)."""
    sales.admin(actor)
    if not ready(db):
        sales.fail("Başarı primi tabloları hazır değil.", 503)
    month = parse_month(data.get("month"))
    reason = sales.text(data, "reason")
    effective = effective_month(db)
    if not effective:
        sales.fail("Başarı primi yürürlük ayı kurucu tarafından henüz kaydedilmedi; tahakkuk yapılamaz.")
    if month < effective:
        sales.fail(f"{month_label(month)}, başarı primi yürürlük ayından ({month_label(effective)}) önce.")
    today = today or datetime.now(ISTANBUL).date()
    if today < month_bounds(month)[1]:
        sales.fail("Ay kapanmadan başarı primi tahakkuk ettirilemez (Türkiye saati).")
    created, skipped, blocked = [], [], []
    for s in summarize(month_rows(db, month)):
        if s["bonus"] <= 0:
            continue
        if active_bonus(db, s["owner_id"], month):
            skipped.append(s["owner_id"])
            continue
        if s["pending_decision"] or s["review"] or s["held"]:
            blocked.append({"owner_id": s["owner_id"], "pending_decision": s["pending_decision"], "review": s["review"], "held": s["held"]})
            continue
        revision = (db.execute("SELECT MAX(revision) FROM sales_success_bonuses WHERE owner_id=? AND month=?",
                               (s["owner_id"], month)).fetchone()[0] or 0) + 1
        target = sales.uid()
        db.execute("""INSERT INTO sales_success_bonuses(id,owner_id,company_id,month,revision,eligible_basis_usd,bonus_usd,
                      tier_floor_usd,eligible_count,tariff_version,status,accrued_by,accrued_at,reason)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (target, s["owner_id"], s["company_id"], month, revision, str(dec(s["eligible_basis"])), str(s["bonus"]),
                    str(s["tier"]["floor"]), len(s["eligible"]), TARIFF_VERSION, "pending", str(actor.id), int(time.time()), reason))
        for r in s["eligible"]:
            db.execute("INSERT INTO sales_success_bonus_items(bonus_id,commission_id,basis_usd) VALUES(?,?,?)",
                       (target, r["commission_id"], str(r["net_basis"])))
        sales.audit(db, actor, "success_bonus_accrued", target,
                    f"{month}; rep={s['owner_id']}; basis_usd={dec(s['eligible_basis'])}; bonus_usd={s['bonus']}; rev={revision}")
        created.append(target)
    return {"month": month, "created": len(created), "skipped_existing": len(skipped), "blocked": blocked}


def _bonus(db, data):
    row = db.execute("SELECT * FROM sales_success_bonuses WHERE id=?", (sales.text(data, "id", 32),)).fetchone()
    if row is None:
        sales.fail("Başarı primi kaydı bulunamadı.", 404)
    return row


def _settle_if_complete(db, row, today):
    if row["status"] == "approved" and ledger(db, row["owner_id"], row["month"])["outstanding"] <= 0:
        _guard_row(db.execute("UPDATE sales_success_bonuses SET status='paid',paid_on=? WHERE id=? AND status='approved'",
                              (today.isoformat(), row["id"])))
        return True
    return False


def action(db, actor, data, today=None):
    """Founder: approve or reverse (with reason). Approval is refused while a counted collection is under review."""
    sales.admin(actor)
    row, decision, reason = _bonus(db, data), sales.text(data, "decision", 20), sales.text(data, "reason")
    today = today or datetime.now(ISTANBUL).date()
    if decision == "approved" and row["status"] == "pending":
        if review_needed(db, row):
            sales.fail("Prime giren tahsilatlardan biri iade/iptal incelemesinde veya değişti; prim onaylanamaz.")
        _guard_row(db.execute("UPDATE sales_success_bonuses SET status='approved',approved_by=? WHERE id=? AND status='pending'",
                              (str(actor.id), row["id"])))
        _settle_if_complete(db, db.execute("SELECT * FROM sales_success_bonuses WHERE id=?", (row["id"],)).fetchone(), today)
    elif decision == "reversed" and row["status"] in ("pending", "approved", "paid"):
        _guard_row(db.execute("UPDATE sales_success_bonuses SET status='reversed',reversed_reason=?,reversed_at=? WHERE id=? AND status=?",
                              (reason, int(time.time()), row["id"], row["status"])))
    else:
        sales.fail("Geçersiz başarı primi geçişi.")
    sales.audit(db, actor, "success_bonus_" + decision, row["id"], reason)
    return {"id": row["id"], "status": decision}


def pay(db, actor, data, today=None):
    """Founder: record a (partial) payment; never more than the outstanding amount of the month."""
    sales.admin(actor)
    row = _bonus(db, data)
    value, reference, reason = amount(data, "amount_usd"), sales.text(data, "reference", 120), sales.text(data, "reason")
    today = today or datetime.now(ISTANBUL).date()
    if row["status"] != "approved":
        sales.fail("Yalnız onaylanmış ve ödenmemiş prim için ödeme kaydedilir.")
    if today < month_bounds(row["month"])[1]:
        sales.fail("Prim, ait olduğu ay kapanmadan ödenemez.")
    if review_needed(db, row):
        sales.fail("Prime giren tahsilatlardan biri iade/iptal incelemesinde veya değişti; ödeme yapılamaz.")
    if value > ledger(db, row["owner_id"], row["month"])["outstanding"]:
        sales.fail("Ödeme tutarı kalan prim tutarını aşamaz.")
    pid = sales.uid()
    db.execute("INSERT INTO sales_success_bonus_payments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (pid, row["owner_id"], row["company_id"], row["month"], row["id"], "payment", str(value), None,
                "PAY:" + reference, reason, str(actor.id), int(time.time())))
    sales.audit(db, actor, "success_bonus_payment", row["id"], f"amount_usd={value}; ref={reference}; {reason}")
    paid = _settle_if_complete(db, row, today)
    return {"id": pid, "paid_in_full": paid}


def offset(db, actor, data, today=None):
    """Founder: offset an overpayment of one month against the outstanding bonus of another month (same rep)."""
    sales.admin(actor)
    owner, reason = sales.text(data, "owner_id", 32), sales.text(data, "reason")
    source, target_month = parse_month(data.get("from_month")), parse_month(data.get("to_month"))
    value = amount(data, "amount_usd")
    today = today or datetime.now(ISTANBUL).date()
    if source == target_month:
        sales.fail("Mahsup farklı iki ay arasında yapılır.")
    target = active_bonus(db, owner, target_month)
    if target is None or target["status"] != "approved":
        sales.fail("Mahsup yalnız onaylanmış ve ödenmemiş prime yapılır.")
    if review_needed(db, target):
        sales.fail("Hedef ayın primi iade/iptal incelemesinde; mahsup yapılamaz.")
    over = -ledger(db, owner, source)["outstanding"]
    if value > over:
        sales.fail("Mahsup tutarı kaynak aydaki fazla ödemeyi aşamaz.")
    if value > ledger(db, owner, target_month)["outstanding"]:
        sales.fail("Mahsup tutarı hedef aydaki kalan primi aşamaz.")
    stamp, ref = int(time.time()), sales.uid()
    db.execute("INSERT INTO sales_success_bonus_payments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (sales.uid(), owner, target["company_id"], target_month, target["id"], "offset", str(value), source,
                f"OFFSET-IN:{ref}", reason, str(actor.id), stamp))
    db.execute("INSERT INTO sales_success_bonus_payments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (sales.uid(), owner, target["company_id"], source, None, "offset", str(-value), target_month,
                f"OFFSET-OUT:{ref}", reason, str(actor.id), stamp))
    sales.audit(db, actor, "success_bonus_offset", target["id"], f"{source}->{target_month}; amount_usd={value}; {reason}")
    _settle_if_complete(db, target, today)
    return {"from": source, "to": target_month, "amount_usd": str(value)}


COMMANDS = {"bonus_accrue": accrue, "bonus_action": action, "bonus_pay": pay, "bonus_offset": offset,
            "bonus_effective": set_effective}
