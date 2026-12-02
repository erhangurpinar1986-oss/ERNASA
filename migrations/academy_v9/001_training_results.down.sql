-- GERİ DÖNÜŞ (yalnızca kurucu onayıyla ve önce yedek alındıktan sonra).
-- Uygulamayı önceki sürüme döndürmek için bu dosyayı çalıştırmak GEREKMEZ: eski kod yeni tabloları
-- kullanmaz ve ek sütunlar eski sorguları etkilemez. Bu dosya yalnızca yeni verilerin de kalıcı olarak
-- kaldırılması istenirse kullanılır ve bu tablolardaki aday cevaplarını/raporlarını SİLER.
BEGIN;
DROP TABLE IF EXISTS ernasa_training_reviews;
DROP TABLE IF EXISTS ernasa_training_results;
DROP TABLE IF EXISTS ernasa_training_media_meta;
DROP TABLE IF EXISTS ernasa_training_activity_events;
DROP TABLE IF EXISTS ernasa_training_answer_attempts;
ALTER TABLE ernasa_training_v9_activity DROP COLUMN IF EXISTS heartbeat_at;
ALTER TABLE ernasa_training_v9_activity DROP COLUMN IF EXISTS active_seconds;
COMMIT;
