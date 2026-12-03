-- Monthly success bonus + re-acquisition rule + partial refunds (kurucu onayı 03.12.2026).
-- Additive and idempotent (re-run at every CONTROL start). No existing table or row is changed.
-- Financial history is append-only: snapshots, payments, offsets, re-acquisitions and refunds are never
-- updated or deleted (trigger). One active bonus per representative and month (partial unique index);
-- a reversed bonus stays as history and its payments stay with the month, so a re-accrual only pays the
-- difference.

-- Sale type of every subscription booked from now on, decided once at its first collection (append-only).
-- Bonus eligibility reads this explicit type, never the commission rate alone. A genuine re-acquisition
-- (previous subscription of the product really ended, re-won in another calendar month) earns %25 again;
-- at most one per customer, product and month.
CREATE TABLE IF NOT EXISTS ernasa_control.sales_subscription_types (
    subscription_id TEXT PRIMARY KEY REFERENCES ernasa_control.sales_subscriptions(id),
    customer_id TEXT NOT NULL REFERENCES ernasa_control.sales_customers(id),
    product TEXT NOT NULL,
    sale_type TEXT NOT NULL CHECK (sale_type IN ('acquisition', 'reacquisition', 'resubscription', 'second_product',
                                                 'upgrade', 'existing', 'manual')),
    collected_month TEXT NOT NULL CHECK (length(collected_month) = 7),
    previous_period_end TEXT,
    created_at BIGINT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS sales_one_reacquisition_per_month
    ON ernasa_control.sales_subscription_types(customer_id, product, collected_month) WHERE sale_type = 'reacquisition';
CREATE OR REPLACE TRIGGER sales_subscription_types_immutable
BEFORE UPDATE OR DELETE ON ernasa_control.sales_subscription_types
FOR EACH ROW EXECUTE FUNCTION ernasa_control.sales_reject_history_mutation();

-- Partial refunds: commission and bonus basis follow the real collected amount; nothing is deleted.
CREATE TABLE IF NOT EXISTS ernasa_control.sales_collection_refunds (
    id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL REFERENCES ernasa_control.sales_collections(id),
    seq INTEGER NOT NULL CHECK (seq > 0),
    refunded_minor BIGINT NOT NULL CHECK (refunded_minor > 0),
    basis_reduction_usd NUMERIC(12, 2) CHECK (basis_reduction_usd >= 0),
    commission_reduction_minor BIGINT NOT NULL CHECK (commission_reduction_minor >= 0),
    commission_reduction_usd NUMERIC(12, 2) CHECK (commission_reduction_usd >= 0),
    reason TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    stamp TEXT NOT NULL,
    UNIQUE (collection_id, seq)
);
CREATE OR REPLACE TRIGGER sales_collection_refunds_immutable
BEFORE UPDATE OR DELETE ON ernasa_control.sales_collection_refunds
FOR EACH ROW EXECUTE FUNCTION ernasa_control.sales_reject_history_mutation();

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
    approved_at BIGINT,
    fx_rate NUMERIC(12, 4) CHECK (fx_rate > 0),
    fx_date TEXT,
    fx_source TEXT,
    bonus_try_minor BIGINT CHECK (bonus_try_minor > 0),
    paid_on TEXT,
    reversed_reason TEXT,
    reversed_at BIGINT,
    UNIQUE (owner_id, month, revision),
    CHECK (month >= '2027-01'),
    CHECK (status = 'pending' OR status = 'reversed' OR (fx_rate IS NOT NULL AND bonus_try_minor IS NOT NULL)),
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

-- TRY payment ledger per representative and month: payments (+) and offsets (+/-, always in pairs).
-- outstanding(month) = fixed TRY of the finalised bonus - SUM(amount_minor); negative = overpayment.
CREATE TABLE IF NOT EXISTS ernasa_control.sales_success_bonus_payments (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    company_id BIGINT NOT NULL,
    month TEXT NOT NULL CHECK (length(month) = 7),
    bonus_id TEXT REFERENCES ernasa_control.sales_success_bonuses(id),
    kind TEXT NOT NULL CHECK (kind IN ('payment', 'offset')),
    amount_minor BIGINT NOT NULL CHECK (amount_minor <> 0 AND (kind = 'offset' OR amount_minor > 0)),
    counter_month TEXT,
    reference TEXT NOT NULL UNIQUE,
    reason TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    FOREIGN KEY (company_id, owner_id) REFERENCES ernasa_control.sales_accounts(company_id, id)
);
CREATE INDEX IF NOT EXISTS sales_success_bonus_payments_month
    ON ernasa_control.sales_success_bonus_payments(owner_id, month);
CREATE OR REPLACE TRIGGER sales_success_bonus_payments_immutable
BEFORE UPDATE OR DELETE ON ernasa_control.sales_success_bonus_payments
FOR EACH ROW EXECUTE FUNCTION ernasa_control.sales_reject_history_mutation();

-- Special projects: success bonus only with an explicit founder decision per sale (once, append-only).
CREATE TABLE IF NOT EXISTS ernasa_control.sales_success_bonus_project_decisions (
    commission_id TEXT PRIMARY KEY REFERENCES ernasa_control.sales_commissions(id),
    decision TEXT NOT NULL CHECK (decision IN ('included', 'excluded')),
    basis_usd NUMERIC(12, 2) CHECK (basis_usd > 0),
    reason TEXT NOT NULL,
    decided_by TEXT NOT NULL,
    decided_at BIGINT NOT NULL,
    CHECK ((decision = 'included') = (basis_usd IS NOT NULL))
);
CREATE OR REPLACE TRIGGER sales_success_bonus_project_decisions_immutable
BEFORE UPDATE OR DELETE ON ernasa_control.sales_success_bonus_project_decisions
FOR EACH ROW EXECUTE FUNCTION ernasa_control.sales_reject_history_mutation();
