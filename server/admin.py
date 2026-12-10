"""Owner-only CLI for provisioning and Telegram webhook registration."""

import argparse
import os
import re
import secrets
import sys
from zoneinfo import ZoneInfo

import httpx

from .auth import digest
from .bot import COMMANDS
from .db import db, demo, migrate


def telegram_method(token, method, payload):
    try:
        response = httpx.post(
            f"https://api.telegram.org/bot{token}/{method}",
            json=payload,
            timeout=15,
        )
        if response.is_success and response.json().get("ok") is True:
            return response.json()["result"]
        reason = f"HTTP {response.status_code}"
    except (httpx.HTTPError, ValueError, KeyError):
        reason = "connection or response error"
    sys.exit(
        f"Telegram did not confirm {method} ({reason}). Check configuration and retry."
    )


def set_bot_name(token):
    for language in ("", "ru"):
        telegram_method(
            token, "setMyName", {"name": "deadlines", "language_code": language}
        )
        current = telegram_method(token, "getMyName", {"language_code": language})
        if current.get("name") != "deadlines":
            sys.exit("Telegram returned a different bot name. Retry registration.")
    print("Telegram confirmed the bot name: deadlines.")


def main():
    ap = argparse.ArgumentParser()
    commands = ap.add_subparsers(dest="cmd", required=True)
    commands.add_parser("migrate")
    group = commands.add_parser("group")
    group.add_argument("name")
    group.add_argument("--timezone", default="Europe/Moscow")
    user = commands.add_parser("member")
    user.add_argument("group")
    user.add_argument("telegram_id", type=int)
    user.add_argument("name")
    user.add_argument("role", choices=["reviewer", "student"])
    source = commands.add_parser("source")
    source.add_argument("group")
    source.add_argument("chat_id", type=int)
    source.add_argument("label")
    invite = commands.add_parser(
        "invite", help="Issue or rotate a shared student enrollment link"
    )
    invite.add_argument("group")
    invite.add_argument("--days", type=int, default=7)
    revoke = commands.add_parser(
        "revoke-invite", help="Revoke the current student invitation"
    )
    revoke.add_argument("group")
    commands.add_parser("webhook")
    commands.add_parser("bot-name", help="Set and verify the Telegram display name")
    args = ap.parse_args()
    if args.cmd == "bot-name":
        set_bot_name(os.environ["TELEGRAM_BOT_TOKEN"])
        return
    migrate()
    if args.cmd == "migrate":
        return
    if args.cmd == "webhook":
        secret = os.environ["TELEGRAM_WEBHOOK_SECRET"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
            sys.exit("Invalid webhook secret format")
        origin = os.environ["PUBLIC_ORIGIN"].rstrip("/")
        if not origin.startswith("https://"):
            sys.exit("Use an HTTPS public origin")
        requests = [
            (
                "setMyCommands",
                {
                    "commands": [
                        {"command": key, "description": value}
                        for key, value in COMMANDS.items()
                    ],
                    "scope": {"type": "all_private_chats"},
                },
            ),
            (
                "setWebhook",
                {
                    "url": origin + "/api/telegram/webhook",
                    "secret_token": secret,
                    "allowed_updates": [
                        "message",
                        "channel_post",
                        "edited_message",
                        "edited_channel_post",
                        "my_chat_member",
                        "chat_member",
                        "callback_query",
                    ],
                },
            ),
        ]
        for method, payload in requests:
            telegram_method(os.environ["TELEGRAM_BOT_TOKEN"], method, payload)
        print("Private command menu and webhook registered.")
        return
    with db() as cur:
        if args.cmd == "group":
            ZoneInfo(args.timezone)
            cur.execute(
                "INSERT INTO study_groups(name,timezone) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                (args.name, args.timezone),
            )
            return
        cur.execute(
            "SELECT id FROM study_groups WHERE name=%s AND NOT is_demo", (args.group,)
        )
        row = cur.fetchone()
        if not row:
            sys.exit("Create the connected group first")
        group = row["id"]
        if args.cmd == "invite":
            origin = os.getenv("PUBLIC_ORIGIN", "").rstrip("/")
            if demo() or not origin.startswith("https://"):
                sys.exit(
                    "Invitations require connected mode and an HTTPS PUBLIC_ORIGIN"
                )
            if not 1 <= args.days <= 365:
                sys.exit("Choose an invitation lifetime of 1 to 365 days")
            token = secrets.token_urlsafe(32)
            cur.execute(
                """INSERT INTO group_invites(group_id,digest,expires_at)
                VALUES(%s,%s,clock_timestamp() + %s * interval '1 day')
                ON CONFLICT(group_id) DO UPDATE SET digest=excluded.digest,expires_at=excluded.expires_at""",
                (group, digest(token), args.days),
            )
        elif args.cmd == "revoke-invite":
            cur.execute("DELETE FROM group_invites WHERE group_id=%s", (group,))
        elif args.cmd == "member":
            cur.execute(
                """INSERT INTO users(telegram_id,name) VALUES(%s,%s) ON CONFLICT(telegram_id)
                DO UPDATE SET name=excluded.name RETURNING id""",
                (args.telegram_id, args.name),
            )
            cur.execute(
                """INSERT INTO memberships VALUES(%s,%s,%s) ON CONFLICT(group_id,user_id)
                DO UPDATE SET role=excluded.role""",
                (group, cur.fetchone()["id"], args.role),
            )
        elif args.cmd == "source":
            cur.execute(
                """INSERT INTO sources(group_id,chat_id,label) VALUES(%s,%s,%s) ON CONFLICT(chat_id)
                DO UPDATE SET label=excluded.label,enabled=true WHERE sources.group_id=excluded.group_id RETURNING id""",
                (group, args.chat_id, args.label),
            )
            if not cur.fetchone():
                sys.exit("This chat belongs to another group")

    if args.cmd == "invite":
        print(f"{origin}/#join={token}")


if __name__ == "__main__":
    main()
