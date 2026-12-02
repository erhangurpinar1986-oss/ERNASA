-- ERNASA Akademi V9 · genel yeterlilik sınavı (son kalite kontrolü, 02.12.2026).
-- Yalnızca yeni tablo ekler; mevcut tablolar ve aday ilerlemesi değişmez. Uygulama açılışta aynı DDL'i
-- (CREATE TABLE IF NOT EXISTS) idempotent olarak çalıştırır.
CREATE TABLE IF NOT EXISTS ernasa_training_exam_results (
    token_hash TEXT PRIMARY KEY REFERENCES ernasa_training_invites(token_hash),
    content_version INTEGER NOT NULL, answers_json TEXT NOT NULL, result_json TEXT NOT NULL,
    duration_seconds INTEGER, submitted_at TEXT NOT NULL);
