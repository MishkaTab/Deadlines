CREATE TABLE bot_login_codes (
    telegram_id bigint PRIMARY KEY,
    display_name text NOT NULL,
    lookup text NOT NULL,
    proof text NOT NULL,
    expires timestamptz NOT NULL,
    attempts_left smallint NOT NULL CHECK (attempts_left BETWEEN 0 AND 5)
);
CREATE INDEX bot_login_codes_lookup ON bot_login_codes(lookup);
CREATE INDEX bot_login_codes_expiry ON bot_login_codes(expires);
