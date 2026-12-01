-- Older assignments retain their recorded original message. New assignments
-- reference the exact Telegram delivery that the reviewer approved.
ALTER TABLE assignments ADD COLUMN origin_update_id bigint REFERENCES deliveries(update_id);
