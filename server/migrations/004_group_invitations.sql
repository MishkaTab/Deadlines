CREATE TABLE group_invites (
    group_id bigint PRIMARY KEY REFERENCES study_groups ON DELETE CASCADE,
    digest text NOT NULL UNIQUE,
    expires_at timestamptz NOT NULL
);
-- Keep a snapshot of the invite digest so rotation invalidates in-flight logins.
ALTER TABLE login_attempts ADD COLUMN invite_digest text;
ALTER TABLE memberships ADD COLUMN last_invite_login timestamptz;
