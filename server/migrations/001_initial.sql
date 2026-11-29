CREATE TABLE study_groups (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE,
    timezone text NOT NULL DEFAULT 'Europe/Moscow',
    is_demo boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX one_demo_group ON study_groups (is_demo) WHERE is_demo;
CREATE TABLE users (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    telegram_id bigint UNIQUE,
    name text NOT NULL,
    demo_key text UNIQUE,
    CHECK ((telegram_id IS NULL) <> (demo_key IS NULL))
);
CREATE TABLE memberships (
    group_id bigint REFERENCES study_groups ON DELETE CASCADE,
    user_id bigint REFERENCES users ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('student','reviewer')),
    PRIMARY KEY (group_id,user_id)
);
CREATE TABLE sessions (
    digest text PRIMARY KEY,
    group_id bigint NOT NULL,
    user_id bigint NOT NULL,
    expires timestamptz NOT NULL DEFAULT now() + interval '14 days',
    FOREIGN KEY (group_id,user_id) REFERENCES memberships ON DELETE CASCADE
);
CREATE TABLE login_attempts (
    state text PRIMARY KEY, browser_digest text NOT NULL, verifier text NOT NULL,
    expires timestamptz NOT NULL DEFAULT now() + interval '10 minutes'
);
CREATE TABLE subjects (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id bigint NOT NULL REFERENCES study_groups,
    name text NOT NULL, color text NOT NULL DEFAULT '#8195b8',
    UNIQUE(group_id,name), UNIQUE(group_id,id)
);
CREATE TABLE sources (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id bigint NOT NULL REFERENCES study_groups,
    chat_id bigint NOT NULL UNIQUE, label text NOT NULL, enabled boolean NOT NULL DEFAULT true,
    last_seen timestamptz, UNIQUE(group_id,id)
);
CREATE TABLE messages (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id bigint NOT NULL, source_id bigint NOT NULL,
    message_id bigint NOT NULL, sent_at timestamptz NOT NULL, revised_at timestamptz NOT NULL,
    last_update bigint NOT NULL, body text NOT NULL, link text,
    FOREIGN KEY(group_id,source_id) REFERENCES sources(group_id,id),
    UNIQUE(source_id,message_id), UNIQUE(group_id,id)
);
CREATE TABLE deliveries (
    update_id bigint PRIMARY KEY, source_id bigint NOT NULL REFERENCES sources, message_id bigint NOT NULL,
    body text NOT NULL, sent_at timestamptz NOT NULL, revised_at timestamptz NOT NULL
);
CREATE TABLE assignments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id bigint NOT NULL, subject_id bigint NOT NULL,
    title text NOT NULL CHECK(length(trim(title))>0), description text NOT NULL, due_date date NOT NULL,
    due_time time, origin_id bigint NOT NULL, revision integer NOT NULL DEFAULT 1,
    FOREIGN KEY(group_id,origin_id) REFERENCES messages(group_id,id),
    FOREIGN KEY(group_id,subject_id) REFERENCES subjects(group_id,id),
    UNIQUE(group_id,id)
);
CREATE TABLE message_tasks (
    group_id bigint NOT NULL, message_id bigint NOT NULL, assignment_id bigint NOT NULL,
    position integer NOT NULL, PRIMARY KEY(message_id,assignment_id), UNIQUE(message_id,position),
    FOREIGN KEY(group_id,message_id) REFERENCES messages(group_id,id),
    FOREIGN KEY(group_id,assignment_id) REFERENCES assignments(group_id,id)
);
CREATE TABLE review_drafts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id bigint NOT NULL,
    message_id bigint NOT NULL, update_id bigint NOT NULL UNIQUE REFERENCES deliveries,
    fields jsonb NOT NULL, reason text NOT NULL, status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','published','dismissed','superseded')),
    FOREIGN KEY(group_id,message_id) REFERENCES messages(group_id,id)
);
CREATE UNIQUE INDEX one_pending_review ON review_drafts(message_id) WHERE status='pending';
CREATE TABLE deadline_changes (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, group_id bigint NOT NULL, assignment_id bigint NOT NULL,
    old_date date NOT NULL, old_time time, new_date date NOT NULL, new_time time,
    message_id bigint NOT NULL, changed_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(group_id,message_id) REFERENCES messages(group_id,id),
    FOREIGN KEY(group_id,assignment_id) REFERENCES assignments(group_id,id)
);
CREATE TABLE completions (
    group_id bigint NOT NULL, assignment_id bigint NOT NULL, user_id bigint NOT NULL,
    completed_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(assignment_id,user_id),
    FOREIGN KEY(group_id,user_id) REFERENCES memberships ON DELETE CASCADE,
    FOREIGN KEY(group_id,assignment_id) REFERENCES assignments(group_id,id)
);
CREATE INDEX assignments_by_due ON assignments(group_id,due_date,due_time);
