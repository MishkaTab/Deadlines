"""Telegram-verified subscriptions and moderation rights, scoped to individual chats."""

import os
from functools import lru_cache
from uuid import uuid4

import httpx
from fastapi import HTTPException

ADMIN = {"administrator", "creator"}


def telegram(method, **params):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    try:
        response = httpx.post(url, json=params, timeout=5)
        if response.status_code in (400, 403):
            return None
        response.raise_for_status()
        reply = response.json()
        if reply.get("ok"):
            return reply["result"]
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    raise HTTPException(503, "Telegram временно недоступен. Попробуйте ещё раз.")


@lru_cache(maxsize=1)
def bot_identity():
    result = telegram("getMe")
    if not result:
        raise HTTPException(503, "Не удалось подключиться к боту.")
    return result


def bot_link(action):
    return f"https://t.me/{bot_identity()['username']}?start={action}"


def chat_lock(cur, chat):
    cur.execute("SELECT pg_advisory_xact_lock(%s::bigint)", (chat,))


def pause_chat(cur, chat):
    cur.execute("UPDATE sources SET bot_admin=false WHERE chat_id=%s", (chat,))
    cur.execute(
        """UPDATE chat_subscriptions SET role='pending',verified_until=now()
           WHERE chat_id=%s AND role<>'pending'""",
        (chat,),
    )


def remember(cur, user, chat, role):
    cur.execute(
        """INSERT INTO chat_subscriptions(user_id,chat_id,role,verified_until)
           VALUES(%s,%s,%s,clock_timestamp()+interval '15 minutes')
           ON CONFLICT(user_id,chat_id) DO UPDATE
           SET role=excluded.role,verified_until=excluded.verified_until""",
        (user, chat, role),
    )


def verify_chat(cur, user, account, chat, *, admin_only=False):
    """Serialize Telegram checks with membership events and concurrent first subscriptions."""
    chat_lock(cur, chat)
    bot = telegram("getChatMember", chat_id=chat, user_id=bot_identity()["id"])
    if not bot or bot["status"] not in ADMIN:
        pause_chat(cur, chat)
        if not admin_only:
            remember(cur, user, chat, "pending")
        return "pending", None

    member = telegram("getChatMember", chat_id=chat, user_id=account) or {}
    status = member.get("status")
    if status not in ADMIN | {"member"} and not (
        status == "restricted" and member.get("is_member")
    ):
        cur.execute(
            "DELETE FROM chat_subscriptions WHERE user_id=%s AND chat_id=%s",
            (user, chat),
        )
        return "outside", None
    if admin_only and status not in ADMIN:
        # A forwarded admin link must not enroll its recipient or retain stale rights.
        cur.execute(
            """UPDATE chat_subscriptions SET role='student',verified_until=now()
               WHERE user_id=%s AND chat_id=%s AND role='reviewer'""",
            (user, chat),
        )
        return "denied", None

    title = connect_source(cur, chat)
    if not title:
        return "unavailable", None
    role = "reviewer" if status in ADMIN else "student"
    remember(cur, user, chat, role)
    return role, title


def connect_source(cur, chat):
    details = telegram("getChat", chat_id=chat)
    if not details or details.get("type") not in ("group", "supergroup", "channel"):
        return None
    title = details["title"]
    cur.execute(
        """SELECT s.id,s.group_id,s.enabled,s.bot_admin,s.managed,g.is_demo FROM sources s
           JOIN study_groups g ON g.id=s.group_id WHERE chat_id=%s""",
        (chat,),
    )
    source = cur.fetchone()
    if source and (source["is_demo"] or not source["enabled"]):
        return None
    if source:
        if not source["managed"]:
            # Existing readers select this source implicitly via their old enrollment.
            # Verify each against Telegram before showing any data under the new model.
            cur.execute(
                """INSERT INTO chat_subscriptions(user_id,chat_id,role,verified_until,selected_title)
                           SELECT m.user_id,%s,'pending',now(),%s FROM memberships m WHERE m.group_id=%s
                           ON CONFLICT DO NOTHING""",
                (chat, title, source["group_id"]),
            )
        cur.execute(
            "UPDATE sources SET managed=true,bot_admin=true,label=%s WHERE id=%s",
            (title, source["id"]),
        )
    else:
        cur.execute(
            "INSERT INTO study_groups(name) VALUES(%s) RETURNING id",
            (f"Telegram {chat} ({uuid4().hex})",),
        )
        group = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO sources(group_id,chat_id,label,bot_admin,managed) VALUES(%s,%s,%s,true,true)",
            (group, chat, title),
        )
    if not source or not source["bot_admin"]:
        cur.execute(
            "UPDATE chat_subscriptions SET verified_until=now() WHERE chat_id=%s AND role='pending'",
            (chat,),
        )
    return title


def refresh_subscriptions(cur, user, account):
    # After missed Telegram events (e.g. host asleep), expired grants fail closed.
    cur.execute(
        """SELECT chat_id FROM chat_subscriptions WHERE user_id=%s AND verified_until<=now()
           ORDER BY chat_id""",
        (user,),
    )
    for row in cur.fetchall():
        chat = row["chat_id"]
        chat_lock(cur, chat)
        cur.execute(
            "SELECT 1 FROM chat_subscriptions WHERE user_id=%s AND chat_id=%s AND verified_until<=now()",
            (user, chat),
        )
        if cur.fetchone():
            verify_chat(cur, user, account, chat)


def membership_event(cur, event, *, own):
    chat = event["chat"]["id"]
    if chat >= 0:
        return
    chat_lock(cur, chat)
    new = event["new_chat_member"]
    if own:
        if new["status"] not in ADMIN:
            pause_chat(cur, chat)
        else:
            cur.execute(
                "SELECT 1 FROM chat_subscriptions WHERE chat_id=%s LIMIT 1", (chat,)
            )
            if cur.fetchone():
                current = (
                    telegram(
                        "getChatMember", chat_id=chat, user_id=bot_identity()["id"]
                    )
                    or {}
                )
                if current.get("status") in ADMIN:
                    connect_source(cur, chat)
            # Even a delayed promotion cannot restore a user's access without a live check.
            cur.execute(
                "UPDATE chat_subscriptions SET verified_until=now() WHERE chat_id=%s",
                (chat,),
            )
    else:
        cur.execute(
            """UPDATE chat_subscriptions SET verified_until=now() WHERE chat_id=%s
               AND user_id=(SELECT id FROM users WHERE telegram_id=%s)""",
            (chat, new["user"]["id"]),
        )
