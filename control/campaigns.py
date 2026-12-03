"""CONTROL · Prim kampanyası: "İlk 60 günde KDV hariç 5.000 USD satış → mevcut komisyonlara ek 500 USD prim".

* Tanım (eşik, prim, süre) yalnız control/commission_policy.py'dedir.
* Kampanya varsayılan KAPALIDIR; yalnız kurucu CONTROL'de onay metniyle etkinleştirir. Kapalıyken hiçbir prim onaylanamaz.
* Satış tutarı: temsilcinin doğrulanmış (Shopier/banka) tahsilatlarının katalog KDV hariç USD satış fiyatı; KDV dahil
  değildir. İade/iptal incelemesindeki veya geri alınan tahsilatlar sayılmaz. Doğrulanmamış (USD karşılığı bilinmeyen)
  elle girilmiş tahsilatlar eşik hesabına girmez ve ekranda ayrıca belirtilir.
* Temsilcinin 60 günü CONTROL'de hesabın ilk etkinleştirilmesiyle başlar (yoksa ilk denetim kaydı).
* Prim onayı ayrı bir kayıttır; komisyon satırlarını değiştirmez ve kesinleşmiş komisyonları yeniden hesaplamaz.
"""
from __future__ import annotations

import json
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from . import commission_policy as policy

DDL = (
    """CREATE TABLE IF NOT EXISTS ernasa_campaign_state (
        campaign_id TEXT PRIMARY KEY, active INTEGER NOT NULL, changed_at TEXT NOT NULL, changed_by TEXT NOT NULL,
        history_json TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS ernasa_campaign_awards (
        id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL, rep_id TEXT NOT NULL, rep_name TEXT, window_start TEXT NOT NULL,
        window_end TEXT NOT NULL, sales_usd TEXT NOT NULL, bonus_usd TEXT NOT NULL, approved_at TEXT NOT NULL,
        approved_by TEXT NOT NULL, UNIQUE(campaign_id, rep_id))""",
)


def _main():
    from database import get_connection
    return get_connection()


def initialize_schema():
    with closing(_main()) as db:
        c = db.cursor()
        for statement in DDL:
            c.execute(statement)
        db.commit()


def state():
    initialize_schema()
    with closing(_main()) as db:
        c = db.cursor()
        c.execute("SELECT * FROM ernasa_campaign_state WHERE campaign_id=?", (policy.CAMPAIGN_ID,))
        row = c.fetchone()
        c.execute("SELECT * FROM ernasa_campaign_awards WHERE campaign_id=? ORDER BY approved_at", (policy.CAMPAIGN_ID,))
        awards = [dict(r) for r in c.fetchall()]
    return {"active": bool(row and row["active"]), "changed_at": row["changed_at"] if row else None,
            "changed_by": row["changed_by"] if row else None,
            "history": json.loads(row["history_json"]) if row else [], "awards": awards}


def set_active(active, actor_id):
    """Kurucu onayıyla etkinleştirme/kapatma; her değişiklik geçmişe yazılır."""
    initialize_schema()
    now = datetime.now(timezone.utc).isoformat()
    current = state()
    history = current["history"] + [{"active": bool(active), "at": now, "by": str(actor_id)}]
    with closing(_main()) as db:
        c = db.cursor()
        c.execute("DELETE FROM ernasa_campaign_state WHERE campaign_id=?", (policy.CAMPAIGN_ID,))
        c.execute("INSERT INTO ernasa_campaign_state VALUES(?,?,?,?,?)",
                  (policy.CAMPAIGN_ID, int(bool(active)), now, str(actor_id), json.dumps(history[-50:])))
        db.commit()


def _has(db, table):
    try:
        db.execute(f"SELECT 1 FROM {table} LIMIT 0")
        return True
    except Exception:
        return False


def rep_starts(db):
    """Temsilci → 60 günlük pencerenin başlangıcı (CONTROL'de ilk etkinleştirme; yoksa ilk denetim kaydı)."""
    starts = {}
    for r in db.execute("""SELECT a.id, a.name, MIN(CASE WHEN s.event='account_activated' AND s.target=a.id THEN s.stamp END) AS activated,
            MIN(CASE WHEN s.actor_id=a.id THEN s.stamp END) AS first_action
            FROM sales_accounts a LEFT JOIN sales_audit s ON s.target=a.id OR s.actor_id=a.id GROUP BY a.id, a.name""").fetchall():
        start = r["activated"] or r["first_action"]
        starts[r["id"]] = (r["name"], date.fromisoformat(str(start)[:10]) if start else None)
    return starts


def eligibility(db, today=None):
    """Her temsilci için 60 günlük pencere, KDV hariç doğrulanmış satış (USD), eşik ve prim durumu."""
    today = today or datetime.now(timezone.utc).date()
    starts = rep_starts(db)
    verified = _has(db, "billing_checkout_sales") and _has(db, "billing_quotes")
    totals, unverified = {}, {}
    if verified:
        for r in db.execute("""SELECT p.owner_id, col.collected_on, col.held, q.monthly_usd, m.status
                FROM sales_collections col JOIN sales_proposals p ON p.id=col.proposal_id
                JOIN sales_commissions m ON m.collection_id=col.id
                LEFT JOIN billing_checkout_sales cs ON cs.sales_collection_id=col.id
                LEFT JOIN billing_checkouts ch ON ch.id=cs.checkout_id
                LEFT JOIN billing_quotes q ON q.id=ch.quote_id""").fetchall():
            rep = r["owner_id"]
            if rep not in starts or starts[rep][1] is None or r["held"] or r["status"] == "reversed":
                continue
            start = starts[rep][1]
            day = date.fromisoformat(str(r["collected_on"])[:10])
            if not start <= day < start + timedelta(days=policy.CAMPAIGN_WINDOW_DAYS):
                continue
            if r["monthly_usd"] is None:
                unverified[rep] = unverified.get(rep, 0) + 1
                continue
            totals[rep] = totals.get(rep, Decimal("0")) + Decimal(str(r["monthly_usd"]))
    current = state()
    awarded = {a["rep_id"]: a for a in current["awards"]}
    rows = []
    for rep, (name, start) in sorted(starts.items(), key=lambda x: str(x[1][0])):
        sales = totals.get(rep, Decimal("0")).quantize(Decimal("0.01"))
        end = start + timedelta(days=policy.CAMPAIGN_WINDOW_DAYS - 1) if start else None
        met = sales >= policy.CAMPAIGN_THRESHOLD_USD
        rows.append({"rep_id": rep, "name": name, "start": start.isoformat() if start else None,
                     "end": end.isoformat() if end else None, "window_open": bool(start and today <= end),
                     "sales_usd": str(sales), "threshold_met": met, "unverified_collections": unverified.get(rep, 0),
                     "award": awarded.get(rep), "can_award": current["active"] and met and rep not in awarded})
    return {"active": current["active"], "rows": rows, "verified_data": verified}


def award(db, rep_id, actor_id):
    """Kurucu onayıyla prim kaydı (tek sefer). Kampanya kapalıysa veya eşik karşılanmadıysa reddedilir."""
    data = eligibility(db)
    row = next((r for r in data["rows"] if r["rep_id"] == rep_id), None)
    if not data["active"]:
        raise ValueError("Kampanya etkin değil; önce kurucu onayıyla etkinleştirin.")
    if row is None:
        raise ValueError("Temsilci bulunamadı.")
    if row["award"]:
        raise ValueError("Bu temsilci için prim zaten onaylandı.")
    if not row["threshold_met"]:
        raise ValueError(f"Eşik karşılanmadı: {row['sales_usd']} USD < {policy.CAMPAIGN_THRESHOLD_USD} USD.")
    with closing(_main()) as main:
        c = main.cursor()
        c.execute("INSERT INTO ernasa_campaign_awards VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (uuid4().hex, policy.CAMPAIGN_ID, rep_id, row["name"], row["start"], row["end"], row["sales_usd"],
                   str(policy.CAMPAIGN_BONUS_USD), datetime.now(timezone.utc).isoformat(), str(actor_id)))
        main.commit()
    return row | {"bonus_usd": str(policy.CAMPAIGN_BONUS_USD)}


# --------------------------------------------------------------------------- CONTROL ekranı
def section(c, db, f):
    data = eligibility(db)
    status = "ETKİN" if data["active"] else "KAPALI (varsayılan)"
    out = c.card("Prim kampanyası — ilk 60 gün",
        f"<p>{c.e(policy.campaign_text())}</p><p>Durum: <strong>{status}</strong>. Prim, komisyon satırlarını değiştirmez; "
        "kesinleşmiş komisyonlar yeniden hesaplanmaz. Satış tutarı KDV hariç katalog satış fiyatıdır (doğrulanmış tahsilatlar).</p>"
        + f("campaign_state", '<label>Kampanya<select name="state"><option value="off"' + ("" if data["active"] else " selected")
            + '>Kapalı</option><option value="on"' + (" selected" if data["active"] else "") + '>Etkin</option></select></label>'
            '<label>Etkinleştirmek için onay metni: KAMPANYA AÇ<input name="confirm" maxlength="20" autocomplete="off"></label>',
            "Kampanya durumunu kaydet"))
    rows = []
    for r in data["rows"]:
        if r["award"]:
            action = f'Onaylandı · {c.e(r["award"]["approved_at"][:10])} · {c.e(r["award"]["bonus_usd"])} USD'
        elif r["can_award"]:
            action = f("campaign_award", c.hidden("rep_id", r["rep_id"]), "Primi onayla")
        else:
            action = "—" if r["threshold_met"] else "Eşik karşılanmadı"
        rows.append([c.e(r["name"] or r["rep_id"]), c.e(r["start"] or "Başlangıç yok"), c.e(r["end"] or "—"),
                     c.e(r["sales_usd"]) + (f' <small>({r["unverified_collections"]} doğrulanmamış tahsilat hariç)</small>'
                                             if r["unverified_collections"] else ""),
                     "Evet" if r["threshold_met"] else "Hayır", action])
    out += c.card("Temsilci bazında 60 günlük satış",
        c.table(("Temsilci", "60 gün başlangıcı", "Bitiş", "KDV hariç satış (USD)", f"Eşik ({policy.CAMPAIGN_THRESHOLD_USD} USD)", "Prim"), rows)
        if rows else '<p role="status">Henüz temsilci yok.</p>')
    return out


def command(db, actor, data, sales):
    sales.admin(actor)
    action = data.get("action")
    if action == "campaign_state":
        value = sales.text(data, "state", 3)
        if value not in ("on", "off"):
            sales.fail("Geçersiz durum.", 422)
        if value == "on" and str(data.get("confirm", "")).strip().upper() != "KAMPANYA AÇ":
            sales.fail("Kampanyayı etkinleştirmek için onay metnini (KAMPANYA AÇ) yazın.", 422)
        set_active(value == "on", actor.id)
        sales.audit(db, actor, "campaign_enabled" if value == "on" else "campaign_disabled", policy.CAMPAIGN_ID)
        return {"active": value == "on"}
    if action == "campaign_award":
        rep = sales.text(data, "rep_id", 64)
        try:
            row = award(db, rep, actor.id)
        except ValueError as error:
            sales.fail(str(error), 409)
        sales.audit(db, actor, "campaign_bonus_approved", rep, f"{row['sales_usd']} USD → {row['bonus_usd']} USD")
        return {"awarded": True, "rep_id": rep, "bonus_usd": row["bonus_usd"]}
    sales.fail("İşlem bulunamadı.", 404)
