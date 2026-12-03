"""Monthly success bonus (aylık başarı primi) — founder approval 03.12.2026, tariff locked.

The bonus is an extra earning, independent of the normal commission rules (which are not changed here).
Basis: verified, not refunded, eligible NEW sales of one representative in one calendar month
(Europe/Istanbul), in USD, VAT and bank / payment provider costs excluded — i.e. the stored USD commission
basis (sales_commission_fx.basis_usd) of first-period collections that earned a commission:

* counted: first collected period of a new customer's first product, a separate product / add-on, a
  re-subscription, and the positive basis difference of a package upgrade;
* not counted: renewals (period 2+), existing (not won) customers (rate 0), held (refund / cancellation
  review) or reversed collections, test payments, projects and manual entries without a USD snapshot
  (the latter are listed for CONTROL review, never guessed).

Only the highest reached tier is paid; tiers are not cumulative. Accrual is a founder action after the
month has ended; one active bonus per representative and month (unique index), the counted collections
are snapshotted, and nothing is recalculated afterwards. A refund after accrual is flagged for review;
the founder may reverse the bonus (kept as history) and accrue it again from the current data.
Every representative gets the same tariff. CONTROL is the only source of these rules.
"""
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import time

from . import sales
from .ik_bridge import ISTANBUL

TARIFF_VERSION = "2026-12-03"
CENT = Decimal("0.01")
# (lower bound of the monthly eligible basis in USD, bonus in USD) — locked by the founder on 03.12.2026.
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
RULES = (
    "Başarı primi normal komisyondan bağımsız ek kazançtır; normal komisyon kuralları değişmez.",
    "Yalnız ulaşılan en yüksek kademe ödenir; primler birikimli değildir.",
    "Matrah: ay içinde tahsil edilmiş ve iade edilmemiş uygun yeni satışların USD komisyon matrahı "
    "(KDV, banka ve ödeme sağlayıcısı maliyetleri hariç). Yenileme gelirleri dahil değildir.",
    "Hesaplama her takvim ayında sıfırlanır (Türkiye saati). Bütün satış ortaklarına aynı tarife uygulanır.",
    "Prim ay kapandıktan sonra CONTROL tarafından tahakkuk ettirilir; aynı ay için ikinci prim oluşmaz.",
)
MIGRATION = Path(__file__).resolve().parents[1] / "migrations/control_postgresql/011_success_bonus.up.sql"


def sqlite_ddl():
    import re
    return re.sub(r"CREATE OR REPLACE TRIGGER.*?;", "", MIGRATION.read_text(encoding="utf-8"), flags=re.S).replace("ernasa_control.", "")


def dec(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value):
    text = f"{dec(value):,.2f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".") + " USD"


def tier(basis):
    """Reached tier for a monthly eligible basis: dict(bonus, floor, next_floor, next_bonus, remaining, progress)."""
    basis = dec(basis)
    index = max(i for i, (floor, _) in enumerate(TIERS) if basis >= floor) if basis >= 0 else 0
    floor, bonus = TIERS[index]
    out = {"bonus": dec(bonus), "floor": dec(floor), "index": index, "next_floor": None, "next_bonus": None,
           "remaining": None, "progress": 100}
    if index + 1 < len(TIERS):
        nxt, nbonus = TIERS[index + 1]
        out.update(next_floor=dec(nxt), next_bonus=dec(nbonus), remaining=dec(nxt - basis),
                   progress=int((max(basis, Decimal(0)) - floor) * 100 / (nxt - floor)))
    return out


def tariff_rows():
    rows = []
    for i, (floor, bonus) in enumerate(TIERS):
        upper = f"{fmt(TIERS[i + 1][0] - CENT)}" if i + 1 < len(TIERS) else "ve üzeri"
        rows.append((fmt(floor), upper, fmt(bonus)))
    return rows


def month_of(day=None):
    day = day or datetime.now(ISTANBUL).date()
    return f"{day.year:04d}-{day.month:02d}"


def parse_month(value):
    try:
        y, m = (int(x) for x in str(value).split("-"))
        if not (2026 <= y <= 2100 and 1 <= m <= 12) or len(str(value)) != 7:
            raise ValueError
    except (ValueError, TypeError):
        sales.fail("Geçerli ay gerekli (YYYY-AA).", 422)
    return f"{y:04d}-{m:02d}"


def month_bounds(month):
    y, m = (int(x) for x in month.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), 1 if m == 12 else m + 1, 1)
    return start, end


def month_label(month):
    names = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")
    y, m = month.split("-")
    return f"{names[int(m) - 1]} {y}"


def ready(db):
    db.execute("SAVEPOINT bonus_probe")
    try:
        db.execute("SELECT 1 FROM sales_success_bonuses LIMIT 1").fetchone()
        ok = True
    except Exception:
        db.execute("ROLLBACK TO SAVEPOINT bonus_probe")
        ok = False
    db.execute("RELEASE SAVEPOINT bonus_probe")
    return ok


def _fx_ready(db):
    db.execute("SAVEPOINT bonus_fx_probe")
    try:
        db.execute("SELECT 1 FROM sales_commission_fx LIMIT 1").fetchone()
        ok = True
    except Exception:
        db.execute("ROLLBACK TO SAVEPOINT bonus_fx_probe")
        ok = False
    db.execute("RELEASE SAVEPOINT bonus_fx_probe")
    return ok


def classify(row):
    """(eligible, reason) for one commission row of the month."""
    if row["held"] or row["status"] == "reversed":
        return False, "İade/iptal incelemesinde veya ters kayıt"
    if row["basis_usd"] is None:
        return False, "USD matrahı yok (manuel/proje kaydı) — CONTROL incelemesi"
    if int(row["period"]) != 1:
        return False, "Yenileme dönemi (matraha dahil değil)"
    if int(row["rate"]) == 0:
        return False, "Mevcut müşteri (uygun yeni satış değil)"
    return True, "Uygun yeni satış"


def month_rows(db, month, actor=None):
    """Commission rows whose collection date falls into the month; own rows only for a representative."""
    start, end = month_bounds(month)
    fx = _fx_ready(db)
    sql = f"""SELECT m.id AS commission_id, m.rate, m.status, col.period, col.held, col.collected_on,
                     p.owner_id, p.company_id, a.name AS rep_name, cu.name AS customer, o.kind,
                     {'f.basis_usd, f.commission_usd' if fx else 'NULL AS basis_usd, NULL AS commission_usd'}
              FROM sales_commissions m JOIN sales_collections col ON col.id=m.collection_id
              JOIN sales_proposals p ON p.id=col.proposal_id JOIN sales_opportunities o ON o.id=p.opportunity_id
              JOIN sales_customers cu ON cu.id=o.customer_id LEFT JOIN sales_accounts a ON a.id=p.owner_id
              {'LEFT JOIN sales_commission_fx f ON f.commission_id=m.id' if fx else ''}
              WHERE col.collected_on>=? AND col.collected_on<?"""
    params = [start.isoformat(), end.isoformat()]
    if actor is not None and not actor.founder:
        sql += " AND p.owner_id=? AND p.company_id=?"
        params += [actor.id, actor.company_id]
    out = []
    for r in db.execute(sql + " ORDER BY col.collected_on, m.id", params).fetchall():
        row = dict(r)
        row["held"] = bool(row["held"])
        row["eligible"], row["reason"] = classify(row)
        out.append(row)
    return out


def summarize(rows):
    """Per representative monthly figures (USD)."""
    reps = {}
    for r in rows:
        s = reps.setdefault(r["owner_id"], {"owner_id": r["owner_id"], "company_id": r["company_id"], "rep": r["rep_name"] or r["owner_id"],
                                            "eligible_basis": Decimal(0), "eligible": [], "total_basis": Decimal(0),
                                            "commission": Decimal(0), "review": 0})
        active = not r["held"] and r["status"] != "reversed"
        if active and r["basis_usd"] is not None:
            s["total_basis"] += dec(r["basis_usd"])
            s["commission"] += dec(r["commission_usd"])
        if active and r["basis_usd"] is None:
            s["review"] += 1
        if r["eligible"]:
            s["eligible_basis"] += dec(r["basis_usd"])
            s["eligible"].append(r)
    for s in reps.values():
        s["tier"] = tier(s["eligible_basis"])
        s["bonus"] = s["tier"]["bonus"]
        s["earning"] = s["commission"] + s["bonus"]
        s["ernasa"] = s["total_basis"] - s["earning"]
    return sorted(reps.values(), key=lambda s: s["rep"])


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
    return [dict(r) for r in db.execute(sql + " ORDER BY b.month DESC, b.owner_id, b.revision DESC", params).fetchall()]


def payable_from(month):
    return month_bounds(month)[1]


def accrue(db, actor, data, today=None):
    """Founder: accrue the bonuses of a closed month for every representative (idempotent)."""
    sales.admin(actor)
    if not ready(db):
        sales.fail("Başarı primi tabloları hazır değil.", 503)
    month = parse_month(data.get("month"))
    today = today or datetime.now(ISTANBUL).date()
    if today < month_bounds(month)[1]:
        sales.fail("Ay kapanmadan başarı primi tahakkuk ettirilemez (Türkiye saati).")
    reason = sales.text(data, "reason")
    created, skipped = [], []
    for s in summarize(month_rows(db, month)):
        if s["bonus"] <= 0:
            continue
        if db.execute("SELECT 1 FROM sales_success_bonuses WHERE owner_id=? AND month=? AND status<>'reversed'",
                      (s["owner_id"], month)).fetchone():
            skipped.append(s["owner_id"])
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
                       (target, r["commission_id"], str(dec(r["basis_usd"]))))
        sales.audit(db, actor, "success_bonus_accrued", target,
                    f"{month}; rep={s['owner_id']}; basis_usd={dec(s['eligible_basis'])}; bonus_usd={s['bonus']}; rev={revision}")
        created.append(target)
    return {"month": month, "created": len(created), "skipped_existing": len(skipped)}


def action(db, actor, data, today=None):
    """Founder: approve, mark paid (from the 1st of the following month) or reverse with a reason."""
    sales.admin(actor)
    target, decision, reason = sales.text(data, "id", 32), sales.text(data, "decision", 20), sales.text(data, "reason")
    row = db.execute("SELECT * FROM sales_success_bonuses WHERE id=?", (target,)).fetchone()
    if row is None:
        sales.fail("Başarı primi kaydı bulunamadı.", 404)
    today = today or datetime.now(ISTANBUL).date()
    if decision == "approved" and row["status"] == "pending":
        db.execute("UPDATE sales_success_bonuses SET status='approved',approved_by=? WHERE id=? AND status='pending'", (str(actor.id), target))
    elif decision == "paid" and row["status"] == "approved":
        if today < payable_from(row["month"]):
            sales.fail("Prim, ait olduğu ay kapandıktan sonra ödenebilir.")
        db.execute("UPDATE sales_success_bonuses SET status='paid',paid_on=? WHERE id=? AND status='approved'", (today.isoformat(), target))
    elif decision == "reversed" and row["status"] in ("pending", "approved", "paid"):
        db.execute("UPDATE sales_success_bonuses SET status='reversed',reversed_reason=?,reversed_at=? WHERE id=? AND status=?",
                   (reason, int(time.time()), target, row["status"]))
    else:
        sales.fail("Geçersiz başarı primi geçişi.")
    sales.audit(db, actor, "success_bonus_" + decision, target, reason)
    return {"id": target, "status": decision}


def review_needed(db, bonus_row):
    """True when the counted collections changed after accrual (refund / cancellation review)."""
    current = {r["commission_id"]: r for r in month_rows(db, bonus_row["month"]) if r["owner_id"] == bonus_row["owner_id"]}
    for item in db.execute("SELECT commission_id FROM sales_success_bonus_items WHERE bonus_id=?", (bonus_row["id"],)).fetchall():
        r = current.get(item["commission_id"])
        if r is None or not r["eligible"]:
            return True
    return False
