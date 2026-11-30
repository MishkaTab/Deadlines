-- A retry must not produce a second personal reply. No private chat content is retained.
CREATE TABLE bot_command_receipts (
    update_id bigint PRIMARY KEY
);
