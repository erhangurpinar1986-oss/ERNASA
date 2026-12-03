-- Monthly success bonus (kurucu onayı 03.12.2026). Additive and idempotent (re-run at every CONTROL start).
-- No existing table or row is changed. One active bonus per representative and month (partial unique index);
-- a reversed bonus stays as history and a new revision may be accrued. Counted collections are snapshotted.
CREATE TABLE IF NOT EXISTS ernasa_control.sales_success_bonuses (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    company_id BIGINT NOT NULL,
    month TEXT NOT NULL CHECK (length(month) = 7),
    revision INTEGER NOT NULL CHECK (revision > 0),
    eligible_basis_usd NUMERIC(14, 2) NOT NULL CHECK (eligible_basis_usd >= 0),
    bonus_usd NUMERIC(12, 2) NOT NULL CHECK (bonus_usd IN (25, 50, 100, 150, 250, 500, 750, 1000, 1500)),
    tier_floor_usd NUMERIC(12, 2) NOT NULL CHECK (tier_floor_usd >= 500),
    eligible_count INTEGER NOT NULL CHECK (eligible_count > 0),
    tariff_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'paid', 'reversed')),
    accrued_by TEXT NOT NULL,
    accrued_at BIGINT NOT NULL,
    reason TEXT NOT NULL,
    approved_by TEXT,
    paid_on TEXT,
    reversed_reason TEXT,
    reversed_at BIGINT,
    UNIQUE (owner_id, month, revision),
    FOREIGN KEY (company_id, owner_id) REFERENCES ernasa_control.sales_accounts(company_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS sales_success_bonus_one_active
    ON ernasa_control.sales_success_bonuses(owner_id, month) WHERE status <> 'reversed';
CREATE TABLE IF NOT EXISTS ernasa_control.sales_success_bonus_items (
    bonus_id TEXT NOT NULL REFERENCES ernasa_control.sales_success_bonuses(id),
    commission_id TEXT NOT NULL REFERENCES ernasa_control.sales_commissions(id),
    basis_usd NUMERIC(12, 2) NOT NULL CHECK (basis_usd >= 0),
    PRIMARY KEY (bonus_id, commission_id)
);
CREATE OR REPLACE TRIGGER sales_success_bonus_items_immutable
BEFORE UPDATE OR DELETE ON ernasa_control.sales_success_bonus_items
FOR EACH ROW EXECUTE FUNCTION ernasa_control.sales_reject_history_mutation();
