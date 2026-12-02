import os
from contextlib import contextmanager, nullcontext
from threading import Lock
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor


embedded_connection = Lock()


def demo():
    return os.getenv("APP_MODE", "demo") == "demo"


@contextmanager
def db():
    # PGlite multiplexes clients onto one backend; keep each transaction together.
    guard = embedded_connection if os.getenv("SROKI_EMBEDDED") == "1" else nullcontext()
    with guard:
        connection = psycopg2.connect(os.environ["DATABASE_URL"], connect_timeout=5)
        try:
            with connection, connection.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute("SET LOCAL TIME ZONE 'UTC'")
                yield cur
        finally:
            connection.close()


def migrate():
    with db() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(720901)")
        cur.execute(
            "CREATE TABLE IF NOT EXISTS schema_versions (version text PRIMARY KEY)"
        )
        for path in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
            cur.execute("SELECT 1 FROM schema_versions WHERE version=%s", (path.name,))
            if not cur.fetchone():
                cur.execute(path.read_text())
                cur.execute("INSERT INTO schema_versions VALUES (%s)", (path.name,))


def lock_group(cur, group):
    cur.execute("SELECT id FROM study_groups WHERE id=%s FOR UPDATE", (group,))


def telegram_membership(cur, account):
    """Use the same connected cohort for private bot commands and web sign-in."""
    cur.execute(
        """SELECT m.*,g.timezone FROM memberships m JOIN users u ON u.id=m.user_id
           JOIN study_groups g ON g.id=m.group_id
           WHERE u.telegram_id=%s AND NOT g.is_demo ORDER BY m.last_invite_login DESC NULLS LAST,g.id LIMIT 1""",
        (account,),
    )
    return cur.fetchone()


def registered_user(cur, account, name):
    cur.execute(
        """INSERT INTO users(telegram_id,name) VALUES(%s,%s) ON CONFLICT(telegram_id)
           DO UPDATE SET telegram_id=excluded.telegram_id RETURNING id""",
        (account, name.strip()[:200] or f"Пользователь {account}"),
    )
    return cur.fetchone()["id"]
