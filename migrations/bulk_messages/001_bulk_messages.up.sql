-- ERNASA Toplu Aday İletişim Modülü (04.12.2026) — PostgreSQL.
-- Uygulama açılışta bu ifadeleri ats_schema.BULK_MESSAGE_DDL üzerinden idempotent olarak zaten çalıştırır;
-- bu dosya elle uygulama / denetim içindir. Yalnızca YENİ tablolar ve indeksler oluşturur; mevcut tablolara dokunmaz.
BEGIN;
CREATE TABLE IF NOT EXISTS bulk_message_templates (
        id TEXT PRIMARY KEY, company_id BIGINT NOT NULL, template_key TEXT NOT NULL,
        name TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
        created_by BIGINT, updated_by BIGINT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        archived_at TEXT, UNIQUE(company_id, template_key));
CREATE TABLE IF NOT EXISTS bulk_message_campaigns (
        id TEXT PRIMARY KEY, company_id BIGINT NOT NULL, created_by BIGINT NOT NULL,
        sender_name TEXT, template_id TEXT, subject TEXT NOT NULL, body TEXT NOT NULL,
        total INTEGER NOT NULL, idempotency_key TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(company_id, idempotency_key));
CREATE INDEX IF NOT EXISTS bulk_message_campaigns_company
        ON bulk_message_campaigns(company_id, created_at);
CREATE TABLE IF NOT EXISTS bulk_message_recipients (
        id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES bulk_message_campaigns(id),
        company_id BIGINT NOT NULL, application_id TEXT NOT NULL, candidate_id TEXT NOT NULL,
        recipient TEXT, subject TEXT NOT NULL, body TEXT NOT NULL, content_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('queued','sending','retry','provider_accepted','delivered',
            'bounced','failed','unconfirmed','invalid_email','duplicate','cancelled')),
        attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT NOT NULL, claim_id TEXT,
        provider_message_id TEXT, http_status INTEGER, error_code TEXT, error_message TEXT,
        sent_by BIGINT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        sent_at TEXT, delivered_at TEXT, UNIQUE(campaign_id, application_id));
CREATE INDEX IF NOT EXISTS bulk_message_recipients_ready
        ON bulk_message_recipients(status, next_attempt_at);
CREATE INDEX IF NOT EXISTS bulk_message_recipients_application
        ON bulk_message_recipients(company_id, application_id, created_at);
CREATE INDEX IF NOT EXISTS bulk_message_recipients_dedupe
        ON bulk_message_recipients(company_id, recipient, content_hash);
CREATE INDEX IF NOT EXISTS bulk_message_recipients_provider
        ON bulk_message_recipients(provider_message_id);
COMMIT;
