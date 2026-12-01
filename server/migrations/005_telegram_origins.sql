ALTER TABLE messages ADD COLUMN chat_title text, ADD COLUMN thread_id bigint;

CREATE TABLE telegram_topics (
    source_id bigint REFERENCES sources ON DELETE CASCADE,
    thread_id bigint NOT NULL,
    name text NOT NULL,
    name_message_id bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (source_id, thread_id)
);

CREATE VIEW telegram_message_sources AS
SELECT m.*, t.name AS topic_name,
    concat_ws(' · ', coalesce(m.chat_title, s.label),
        coalesce(t.name, CASE WHEN m.thread_id = 1 THEN 'Общая тема' ELSE 'Тема №' || m.thread_id END)
    ) AS source_label
FROM messages m JOIN sources s ON s.id = m.source_id
LEFT JOIN telegram_topics t ON t.source_id = m.source_id AND t.thread_id = m.thread_id;
