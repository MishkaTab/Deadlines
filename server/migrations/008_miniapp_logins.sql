CREATE TABLE miniapp_logins (
    digest text PRIMARY KEY,
    expires timestamptz NOT NULL
);
CREATE INDEX miniapp_logins_by_expiry ON miniapp_logins(expires);
