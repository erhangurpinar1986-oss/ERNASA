-- ERNASA Akademi V9 · eğitim sonuçlandırma ve raporlama (PostgreSQL)
-- Yalnızca EK tablolar ve EK sütunlar. Mevcut tablolarda veri değiştirilmez veya silinmez.
-- Uygulama başlangıcında academy_results.initialize_schema() aynı DDL'yi idempotent olarak çalıştırır;
-- bu dosya elle inceleme/uygulama ve denetim içindir.
BEGIN;

CREATE TABLE IF NOT EXISTS ernasa_training_answer_attempts (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL REFERENCES ernasa_training_invites(token_hash),
    client_event_id TEXT NOT NULL,
    module_id TEXT NOT NULL, question_index INTEGER NOT NULL, question_id TEXT NOT NULL,
    question_text TEXT NOT NULL, options_json TEXT NOT NULL,
    selected_index INTEGER NOT NULL, selected_text TEXT NOT NULL,
    correct_index INTEGER NOT NULL, correct_text TEXT NOT NULL, is_correct INTEGER NOT NULL,
    response_ms INTEGER, client_answered_at TEXT, answered_at TEXT NOT NULL,
    UNIQUE(token_hash, client_event_id));
CREATE INDEX IF NOT EXISTS ernasa_training_answer_attempts_question
    ON ernasa_training_answer_attempts(token_hash, module_id, question_index, answered_at);

CREATE TABLE IF NOT EXISTS ernasa_training_activity_events (
    id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL REFERENCES ernasa_training_invites(token_hash),
    client_event_id TEXT NOT NULL, activity_id TEXT NOT NULL, kind TEXT NOT NULL,
    event TEXT NOT NULL CHECK(event IN ('started','saved','completed','submitted',
        'recording_started','recording_stopped','upload_failed')),
    content_text TEXT, payload_json TEXT, created_at TEXT NOT NULL,
    UNIQUE(token_hash, client_event_id));
CREATE INDEX IF NOT EXISTS ernasa_training_activity_events_owner
    ON ernasa_training_activity_events(token_hash, activity_id, created_at);

CREATE TABLE IF NOT EXISTS ernasa_training_media_meta (
    media_id TEXT PRIMARY KEY, token_hash TEXT NOT NULL REFERENCES ernasa_training_invites(token_hash),
    kind TEXT NOT NULL CHECK(kind IN ('ses','video')), activity_id TEXT NOT NULL, module_id TEXT NOT NULL,
    media_type TEXT NOT NULL, byte_size INTEGER NOT NULL, duration_seconds REAL,
    transcript TEXT, transcript_source TEXT,
    transcript_status TEXT NOT NULL DEFAULT 'pending'
        CHECK(transcript_status IN ('pending','done','unavailable','failed','too_large')),
    consented_at TEXT NOT NULL, submitted_at TEXT NOT NULL, superseded_at TEXT);
CREATE INDEX IF NOT EXISTS ernasa_training_media_meta_owner
    ON ernasa_training_media_meta(token_hash, kind, submitted_at);

CREATE TABLE IF NOT EXISTS ernasa_training_results (
    token_hash TEXT PRIMARY KEY REFERENCES ernasa_training_invites(token_hash),
    company_id BIGINT, report_no TEXT NOT NULL UNIQUE, version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL CHECK(status IN ('finalized','reopened')),
    finalized_at TEXT, snapshot_json TEXT NOT NULL,
    ai_status TEXT NOT NULL CHECK(ai_status IN ('pending','processing','done','failed','unavailable')),
    ai_attempts INTEGER NOT NULL DEFAULT 0, ai_next_at TEXT, ai_lease_until TEXT,
    ai_json TEXT, ai_error TEXT, ai_completed_at TEXT,
    hr_status TEXT NOT NULL DEFAULT 'awaiting_review'
        CHECK(hr_status IN ('awaiting_review','approved','retrain','extra_training','repeat_presentation')),
    hr_seen_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ernasa_training_results_queue ON ernasa_training_results(ai_status, ai_next_at);

CREATE TABLE IF NOT EXISTS ernasa_training_reviews (
    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL REFERENCES ernasa_training_invites(token_hash),
    company_id BIGINT, user_id BIGINT,
    action TEXT NOT NULL CHECK(action IN ('approve','retrain','extra_training','repeat_presentation',
        'note','pdf','ai_retry')),
    note TEXT, payload_json TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ernasa_training_reviews_owner ON ernasa_training_reviews(token_hash, created_at);

ALTER TABLE ernasa_training_v9_activity ADD COLUMN IF NOT EXISTS active_seconds INTEGER NOT NULL DEFAULT 0;
ALTER TABLE ernasa_training_v9_activity ADD COLUMN IF NOT EXISTS heartbeat_at TEXT;

COMMIT;
