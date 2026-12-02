"""Private Telegram bot commands. Telegram executes sendMessage in the webhook reply."""

import os
import re
from datetime import datetime, timezone
from itertools import islice

from fastapi import HTTPException

from .chats import (
    bot_identity,
    bot_link,
    membership_event,
    refresh_subscriptions,
    verify_chat,
)
from .db import registered_user
from .deadlines import cutoff
from .ingest import command_name, ingest

COMMANDS = {
    "start": "Открыть личный кабинет",
    "addchat": "Подключить группу или канал",
    "admin": "Получить админскую ссылку на чат",
    "deadlines": "Мои ближайшие дедлайны",
    "id": "Узнать свой Telegram ID",
    "help": "Как пользоваться ботом",
}
PICKERS = {
    1: ("Группа", False, False),
    2: ("Канал", True, False),
    3: ("Группа", False, True),
    4: ("Канал", True, True),
}


def upcoming(cur, account):
    cur.execute("SELECT id FROM users WHERE telegram_id=%s", (account,))
    user = cur.fetchone()
    if not user:
        return "Отправьте /start, чтобы открыть кабинет, затем /addchat, чтобы выбрать чат."
    user = user["id"]
    refresh_subscriptions(cur, user, account)
    cur.execute(
        """SELECT a.title,s.name AS subject,a.due_date,a.due_time,m.source_label,g.timezone
           FROM assignments a JOIN telegram_message_sources m ON m.id=a.origin_id
           JOIN source_access x ON x.source_id=m.source_id JOIN study_groups g ON g.id=a.group_id
           JOIN subjects s ON s.id=a.subject_id
           WHERE x.user_id=%s AND a.due_date >= (now() AT TIME ZONE g.timezone)::date AND NOT EXISTS (
             SELECT 1 FROM completions c WHERE c.assignment_id=a.id AND c.user_id=x.user_id
           ) ORDER BY (coalesce(a.due_date+a.due_time,(a.due_date+1)::timestamp)
               AT TIME ZONE g.timezone),a.id""",
        (user,),
    )
    now = datetime.now(timezone.utc)
    rows = list(
        islice(
            (
                row
                for row in cur
                if cutoff(row["due_date"], row["due_time"], row["timezone"]) > now
            ),
            5,
        )
    )
    if not rows:
        return "Предстоящих дедлайнов нет. Добавьте чат через /addchat или откройте кабинет."
    zones = {row["timezone"] for row in rows}
    lines = [
        "Ближайшие дедлайны" + (" · " + rows[0]["timezone"] if len(zones) == 1 else "")
    ]
    for row in rows:
        due = row["due_date"].strftime("%d.%m.%Y")
        if row["due_time"] is not None:
            due += row["due_time"].strftime(" в %H:%M")
            if len(zones) > 1:
                due += " " + row["timezone"]
        title = preview(row["title"], 180)
        subject = preview(row["subject"], 80)
        source = preview(row["source_label"], 90)
        lines.append(f"{due} — {title}\n{subject} · {source}")
    return "\n\n".join(lines)


def preview(text, limit):
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def chat_picker(admin):
    return {
        "keyboard": [
            [
                {
                    "text": label,
                    "request_chat": {
                        "request_id": key,
                        "chat_is_channel": channel,
                        "request_title": True,
                    },
                }
            ]
            for key, (label, channel, manage) in PICKERS.items()
            if manage == admin
        ],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def website(review=False):
    return {
        "inline_keyboard": [
            [
                {
                    "text": "Открыть очередь проверки" if review else "Открыть кабинет",
                    "web_app": {
                        "url": os.environ["PUBLIC_ORIGIN"].rstrip("/")
                        + ("/?from=bot&view=review" if review else "/?from=bot")
                    },
                }
            ]
        ]
    }


def connect(cur, user, account, chat, admin):
    role, title = verify_chat(cur, user, account, chat, admin_only=admin)
    if role == "pending":
        setup = bot_link(f"admin_{chat}")
        retry = setup if admin else bot_link(f"chat_{chat}")
        name = bot_identity()["username"]
        return (
            f"Попросите администратора добавить @{name} в чат и назначить администратором. "
            f"Затем он может открыть ссылку настройки:\n{setup}\n\nПосле этого нажмите «Проверить подключение».",
            {"inline_keyboard": [[{"text": "Проверить подключение", "url": retry}]]},
        )
    if role == "outside":
        return (
            "Telegram не подтвердил ваше участие в этом чате. Выберите свой чат через /addchat.",
            website(),
        )
    if role == "denied":
        return (
            "Эта ссылка доступна администраторам выбранного чата. Для получения дедлайнов используйте /addchat.",
            website(),
        )
    if role == "unavailable":
        return (
            "Не удалось подключить этот чат. Выберите другую группу или канал через /addchat.",
            website(),
        )
    if role == "reviewer":
        return (
            f"«{title}» подключён. Вы можете проверять объявления этого чата. "
            "Админскую ссылку можно переслать другим администраторам этого же чата. "
            f"При каждом открытии бот сверяет права в Telegram.\n\n{bot_link(f'admin_{chat}')}",
            website(True),
        )
    return (
        f"«{title}» подключён. После проверки дедлайны появятся в вашем кабинете. "
        f"Ссылка для администратора, который будет проверять объявления:\n{bot_link(f'admin_{chat}')}\n\nЧтобы добавить ещё один чат, отправьте /addchat.",
        website(),
    )


def handle_update(cur, update):
    """The caller has already authenticated Telegram's webhook secret."""
    for kind in ("my_chat_member", "chat_member"):
        if kind in update:
            membership_event(cur, update[kind], own=kind == "my_chat_member")
            return {"status": "updated"}
    message = update.get("message")
    if (
        not isinstance(message, dict)
        or message.get("chat", {}).get("type") != "private"
    ):
        return ingest(cur, update)
    command = command_name(message.get("text"))
    shared = message.get("chat_shared", {})
    if not command and not shared:
        return {"status": "ignored"}
    account = message["chat"].get("id")
    sender = message.get("from")
    if (
        type(account) is not int
        or not 0 < account < 2**63
        or not isinstance(sender, dict)
        or type(sender.get("id")) is not int
        or sender["id"] != account
        or sender.get("is_bot") is not False
    ):
        return {"status": "ignored"}
    update_id = update.get("update_id")
    if type(update_id) is not int or not 0 <= update_id < 2**63:
        raise HTTPException(422, "Некорректный номер обновления Telegram.")
    cur.execute(
        """INSERT INTO bot_command_receipts(update_id) VALUES (%s)
           ON CONFLICT DO NOTHING RETURNING update_id""",
        (update_id,),
    )
    if not cur.fetchone():
        return {"status": "duplicate"}

    arg = (
        message.get("text", "").partition(" ")[2].strip() if command == "start" else ""
    )
    link = re.fullmatch(r"(admin|chat)_(-[1-9][0-9]{0,15})", arg)
    markup = website()
    if command in {"start", "admin", "addchat"} or shared:
        name = " ".join(
            s for s in (sender.get("first_name"), sender.get("last_name")) if s
        )
        user = registered_user(cur, account, name)
        if shared or link:
            if link:
                chat = int(link[2])
                admin = link[1] == "admin"
            else:
                picker = PICKERS.get(shared.get("request_id"))
                chat = shared.get("chat_id")
                if not picker or type(chat) is not int or not -(2**52) < chat < 0:
                    return {"status": "ignored"}
                admin = picker[2]
            text, markup = connect(cur, user, account, chat, admin)
            if shared.get("title"):
                cur.execute(
                    "UPDATE chat_subscriptions SET selected_title=%s WHERE user_id=%s AND chat_id=%s",
                    (shared["title"][:255], user, chat),
                )
        elif command in {"addchat", "admin"} or arg in {"add", "admin"}:
            admin = command == "admin" or arg == "admin"
            text = (
                "Выберите чат, которым вы управляете в Telegram."
                if admin
                else "Выберите группу или канал, из которого хотите получать дедлайны."
            )
            markup = chat_picker(admin)
        else:
            text = (
                "Добро пожаловать в deadlines! Ваш личный кабинет готов.\n\n"
                "/addchat — выбрать группу или канал. Можно добавить несколько.\n"
                "/admin — получить ссылку администратора чата.\n/deadlines — посмотреть ближайшие сроки."
            )
    elif command == "deadlines":
        text = upcoming(cur, account)
    elif command == "id":
        text = f"Ваш Telegram ID: {account}"
    else:
        text = "\n".join(f"/{name} — {detail}" for name, detail in COMMANDS.items())
    return {
        "method": "sendMessage",
        "chat_id": account,
        "text": text,
        "link_preview_options": {"is_disabled": True},
        "reply_markup": markup,
    }
