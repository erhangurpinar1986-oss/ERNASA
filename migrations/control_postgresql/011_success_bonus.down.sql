-- DO NOT RUN ON A DATABASE WITH FINANCIAL RECORDS. Manual, development-only rollback.
-- Rolling back the application (Render rollback / previous deploy) does NOT require this file:
-- the tables are additive and ignored by older code. Financial history must be kept.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM ernasa_control.sales_success_bonuses)
       OR EXISTS (SELECT 1 FROM ernasa_control.sales_success_bonus_payments)
       OR EXISTS (SELECT 1 FROM ernasa_control.sales_subscription_types)
       OR EXISTS (SELECT 1 FROM ernasa_control.sales_collection_refunds)
       OR EXISTS (SELECT 1 FROM ernasa_control.sales_success_bonus_project_decisions) THEN
        RAISE EXCEPTION 'Finansal kayıt var: 011 geri alma migration''ı çalıştırılamaz.';
    END IF;
END $$;
DROP TABLE IF EXISTS ernasa_control.sales_success_bonus_payments;
DROP TABLE IF EXISTS ernasa_control.sales_success_bonus_items;
DROP TABLE IF EXISTS ernasa_control.sales_success_bonuses;
DROP TABLE IF EXISTS ernasa_control.sales_success_bonus_project_decisions;
DROP TABLE IF EXISTS ernasa_control.sales_collection_refunds;
DROP TABLE IF EXISTS ernasa_control.sales_subscription_types;
