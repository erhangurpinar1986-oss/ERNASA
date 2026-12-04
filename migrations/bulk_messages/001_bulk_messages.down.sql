-- Geri dönüş: yalnızca bu modülün eklediği tablolar kaldırılır. Mevcut aday, CV, mülakat ve değerlendirme
-- kayıtları etkilenmez. DİKKAT: toplu mesaj iletişim geçmişi ve firma şablonları silinir; önce yedek alın:
--   pg_dump --data-only -t bulk_message_templates -t bulk_message_campaigns -t bulk_message_recipients "$DATABASE_URL" > bulk_messages_backup.sql
BEGIN;
DROP TABLE IF EXISTS bulk_message_recipients;
DROP TABLE IF EXISTS bulk_message_campaigns;
DROP TABLE IF EXISTS bulk_message_templates;
COMMIT;
