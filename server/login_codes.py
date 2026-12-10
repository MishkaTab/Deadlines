"""One-time credentials for deadlines, issued in an authenticated private bot chat."""

import hmac
import os
import re
import secrets

ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def fingerprint(label, value):
    return hmac.digest(
        os.environ["TELEGRAM_WEBHOOK_SECRET"].encode(),
        f"deadlines/login-code/{label}/{value}".encode(),
        "sha256",
    ).hex()


def issue_code(cur, account, name):
    raw = "".join(secrets.choice(ALPHABET) for _ in range(12))
    cur.execute("DELETE FROM bot_login_codes WHERE expires <= now()")
    cur.execute(
        """INSERT INTO bot_login_codes(telegram_id,display_name,lookup,proof,expires,attempts_left)
           VALUES(%s,%s,%s,%s,clock_timestamp()+interval '5 minutes',5)
           ON CONFLICT(telegram_id) DO UPDATE SET display_name=excluded.display_name,
           lookup=excluded.lookup,proof=excluded.proof,expires=excluded.expires,attempts_left=5""",
        (
            account,
            name[:200],
            fingerprint("lookup", raw[:6]),
            fingerprint("proof", raw),
        ),
    )
    return "-".join(raw[i : i + 4] for i in range(0, 12, 4))


def redeem_code(cur, value):
    if not value.isascii():
        return None
    raw = re.sub(r"[\s-]", "", value).upper()
    if len(raw) != 12 or any(char not in ALPHABET for char in raw):
        return None
    lookup = fingerprint("lookup", raw[:6])
    proof = fingerprint("proof", raw)
    cur.execute(
        """SELECT telegram_id,display_name,proof FROM bot_login_codes
           WHERE lookup=%s AND expires>clock_timestamp() AND attempts_left>0
           ORDER BY telegram_id FOR UPDATE""",
        (lookup,),
    )
    candidates = cur.fetchall()
    for row in candidates:
        if hmac.compare_digest(row["proof"], proof):
            cur.execute(
                "DELETE FROM bot_login_codes WHERE telegram_id=%s AND expires>clock_timestamp() RETURNING telegram_id",
                (row["telegram_id"],),
            )
            return row if cur.fetchone() else None
    if candidates:
        cur.execute(
            """UPDATE bot_login_codes SET attempts_left=attempts_left-1
               WHERE telegram_id=ANY(%s)""",
            ([row["telegram_id"] for row in candidates],),
        )
    return None
