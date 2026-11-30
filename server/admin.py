"""Owner-only CLI for provisioning and Telegram webhook registration."""

import argparse
import os
import re
import sys
from zoneinfo import ZoneInfo

import httpx

from .bot import COMMANDS
from .db import db, migrate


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
    commands.add_parser("webhook")
    args = ap.parse_args()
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
                    ],
                },
            ),
        ]
        for method, payload in requests:
            try:
                response = httpx.post(
                    f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}",
                    json=payload,
                    timeout=15,
                )
                ok = response.is_success and response.json().get("ok") is True
            except (httpx.HTTPError, ValueError):
                ok = False
            if not ok:
                sys.exit(
                    f"Telegram did not confirm {method}. Check configuration and retry registration."
                )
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
        if args.cmd == "member":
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


if __name__ == "__main__":
    main()
