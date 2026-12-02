-- Connected sessions belong to the Telegram account, even before it selects a chat.
ALTER TABLE sessions ALTER COLUMN group_id DROP NOT NULL;
ALTER TABLE sessions ADD FOREIGN KEY (user_id) REFERENCES users ON DELETE CASCADE;
ALTER TABLE completions DROP CONSTRAINT completions_group_id_user_id_fkey;
ALTER TABLE completions ADD FOREIGN KEY (user_id) REFERENCES users ON DELETE CASCADE;

-- NULL preserves explicitly provisioned legacy sources until Telegram reports their status.
ALTER TABLE sources ADD COLUMN bot_admin boolean, ADD COLUMN managed boolean NOT NULL DEFAULT false;
CREATE TABLE chat_subscriptions (
    user_id bigint REFERENCES users ON DELETE CASCADE,
    chat_id bigint NOT NULL CHECK (chat_id < 0),
    role text NOT NULL CHECK (role IN ('pending','student','reviewer')),
    verified_until timestamptz NOT NULL,
    selected_title text,
    PRIMARY KEY (user_id, chat_id)
);
CREATE INDEX subscriptions_by_chat ON chat_subscriptions(chat_id);
CREATE VIEW source_access AS
SELECT user_id, source_id, bool_or(can_review) AS can_review FROM (
    SELECT m.user_id, s.id AS source_id, m.role='reviewer' AS can_review
    FROM memberships m JOIN sources s ON s.group_id=m.group_id WHERE NOT s.managed
    UNION ALL
    SELECT c.user_id, s.id, c.role='reviewer'
    FROM chat_subscriptions c JOIN sources s ON s.chat_id=c.chat_id
    WHERE s.enabled AND s.bot_admin AND c.role<>'pending' AND c.verified_until>now()
) grants GROUP BY user_id, source_id;
