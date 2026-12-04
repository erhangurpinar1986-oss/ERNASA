-- Additive: ERNASA BÖRÜ salt okunur API anahtarları ve denetim kaydı.
-- Mevcut hiçbir tabloya ya da satıra dokunmaz. API, ERNASA_BORU_API_ENABLED=1 olmadıkça kapalıdır;
-- control/boru_api.py aynı tabloları ilk etkin istekte IF NOT EXISTS ile de oluşturur.
CREATE TABLE IF NOT EXISTS ernasa_control.boru_api_keys (
    id TEXT PRIMARY KEY,
    key_hash TEXT UNIQUE NOT NULL,
    label TEXT NOT NULL,
    scopes TEXT NOT NULL,
    created_at BIGINT NOT NULL,
    expires_at BIGINT NOT NULL,
    revoked_at BIGINT,
    last_used_at BIGINT,
    created_by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ernasa_control.boru_api_audit (
    id TEXT PRIMARY KEY,
    key_id TEXT,
    endpoint TEXT NOT NULL,
    status INTEGER NOT NULL,
    client TEXT NOT NULL,
    stamp BIGINT NOT NULL
);
CREATE INDEX IF NOT EXISTS boru_api_audit_stamp ON ernasa_control.boru_api_audit(stamp);
