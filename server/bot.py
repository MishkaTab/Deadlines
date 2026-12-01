"""Private Telegram bot commands. Telegram executes sendMessage in the webhook reply."""

import os
from datetime import datetime, timezone
from itertools import islice
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from .db import telegram_membership
from .deadlines import cutoff
from .ingest import command_name, ingest

COMMANDS = {
    "start": "Открыть учебный кабинет",
    "deadlines": "Посмотреть ближайшие дедлайны",
    "id": "Узнать свой Telegram ID",
    "help": "Как пользоваться ботом",
}


def upcoming(cur, account):
    member = telegram_membership(cur, account)
    if not member:
        return (
            "У вас пока нет доступа к учебной группе. "
            "Попросите у администратора приглашение и войдите по ссылке через Telegram. "
            "Для ручного зачисления отправьте администратору свой ID из /id."
        )
    zone = member["timezone"]
    now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo(zone)).date()
    cur.execute(
        """SELECT a.title,s.name AS subject,a.due_date,a.due_time,m.source_label FROM assignments a
           JOIN telegram_message_sources m ON m.id=a.origin_id
           JOIN subjects s ON s.id=a.subject_id
           WHERE a.group_id=%s AND a.due_date >= %s AND NOT EXISTS (
             SELECT 1 FROM completions c WHERE c.assignment_id=a.id AND c.user_id=%s
           )
           ORDER BY a.due_date,a.due_time NULLS LAST,a.id""",
        (member["group_id"], today, member["user_id"]),
    )
    eligible = (
        row for row in cur if cutoff(row["due_date"], row["due_time"], zone) > now
    )
    rows = list(islice(eligible, 5))
    if not rows:
        return (
            "Предстоящих дедлайнов нет. Все задания группы можно посмотреть в кабинете."
        )

    lines = [f"Ближайшие дедлайны · {member['timezone']}"]
    for row in rows:
        due = row["due_date"].strftime("%d.%m.%Y")
        if row["due_time"] is not None:
            due += row["due_time"].strftime(" в %H:%M")
        # Bound the preview even when every character takes two UTF-16 code units.
        title = preview(row["title"], 180)
        subject = preview(row["subject"], 80)
        source = preview(row["source_label"], 90)
        lines.append(f"{due} — {title}\n{subject} · {source}")
    return "\n\n".join(lines)


def preview(text, limit):
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def handle_update(cur, update):
    """The caller has already authenticated Telegram's webhook secret."""
    message = update.get("message")
    if not isinstance(message, dict):
        return ingest(cur, update)
    chat = message.get("chat")
    command = command_name(message.get("text"))
    if not command or not isinstance(chat, dict) or chat.get("type") != "private":
        return ingest(cur, update)

    account = chat.get("id")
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

    if command == "deadlines":
        text = upcoming(cur, account)
    elif command == "id":
        text = f"Ваш Telegram ID: {account}\nПередайте его администратору, чтобы получить доступ к группе."
    elif command == "start":
        text = (
            "Добро пожаловать в deadlines! Если вы здесь впервые, откройте ссылку-приглашение "
            "от администратора вашей учебной группы. Если вы уже в группе, откройте кабинет "
            "или отправьте /deadlines, чтобы увидеть ближайшие сроки."
        )
    else:
        text = "\n".join(f"/{name} — {detail}" for name, detail in COMMANDS.items())
    return {
        "method": "sendMessage",
        "chat_id": account,
        "text": text,
        "link_preview_options": {"is_disabled": True},
        "reply_markup": {
            "inline_keyboard": [
                [
                    {
                        "text": "Открыть кабинет",
                        "url": os.environ["PUBLIC_ORIGIN"].rstrip("/") + "/",
                    }
                ]
            ]
        },
    }
