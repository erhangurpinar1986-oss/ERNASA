-- Manual rollback only (never run automatically). Drops only the success bonus tables.
DROP TABLE IF EXISTS ernasa_control.sales_success_bonus_items;
DROP TABLE IF EXISTS ernasa_control.sales_success_bonuses;
