"""Private Telegram commands and connection checks delivered through the webhook."""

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
    telegram,
    verify_chat,
)
from .db import registered_user
from .deadlines import cutoff
from .ingest import command_name, ingest
from .login_codes import issue_code

COMMANDS = {
    "start": "Открыть личный кабинет",
    "login": "Получить код для входа на сайт",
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
    url = os.environ["PUBLIC_ORIGIN"].rstrip("/") + "/?from=bot"
    rows = [[{"text": "Открыть кабинет", "web_app": {"url": url}}]]
    if review:
        rows.insert(
            0,
            [
                {
                    "text": "Открыть очередь проверки",
                    "web_app": {"url": url + "&view=review"},
                }
            ],
        )
    return {"inline_keyboard": rows}


def connect(cur, user, account, chat, admin):
    role, title = verify_chat(cur, user, account, chat, admin_only=admin)
    if role == "pending":
        setup = bot_link(f"admin_{chat}")
        name = bot_identity()["username"]
        markup = website()
        markup["inline_keyboard"].append(
            [
                {
                    "text": "Проверить подключение",
                    "callback_data": f"{'admin' if admin else 'chat'}_{chat}",
                }
            ]
        )
        return (
            f"Чат ожидает подключения. Попросите администратора добавить @{name} в чат и назначить администратором. "
            f"Ссылка настройки для администратора:\n{setup}\n\n"
            "Кабинет можно открыть уже сейчас. Когда бот получит права, нажмите «Проверить подключение».",
            markup,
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
    callback = update.get("callback_query")
    if callback is not None and not isinstance(callback, dict):
        return {"status": "ignored"}
    message = callback.get("message") if callback is not None else update.get("message")
    if (
        not isinstance(message, dict)
        or message.get("chat", {}).get("type") != "private"
    ):
        return {"status": "ignored"} if callback is not None else ingest(cur, update)
    account = message["chat"].get("id")
    sender = (callback if callback is not None else message).get("from")
    if (
        type(account) is not int
        or not 0 < account < 2**63
        or not isinstance(sender, dict)
        or type(sender.get("id")) is not int
        or sender["id"] != account
        or sender.get("is_bot") is not False
    ):
        return {"status": "ignored"}
    if callback is not None:
        command = ""
        shared = {}
        arg = callback.get("data")
        if (
            not isinstance(callback.get("id"), str)
            or not callback["id"]
            or type(message.get("message_id")) is not int
            or message["message_id"] <= 0
        ):
            return {"status": "ignored"}
    else:
        command = command_name(message.get("text"))
        shared = message.get("chat_shared", {})
        if not command and not shared:
            return {"status": "ignored"}
        arg = (
            message.get("text", "").partition(" ")[2].strip()
            if command == "start"
            else ""
        )
    link = (
        re.fullmatch(r"(admin|chat)_(-[1-9][0-9]{0,15})", arg)
        if isinstance(arg, str)
        else None
    )
    if callback is not None and (not link or int(link[2]) <= -(2**52)):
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

    if callback is not None:
        telegram(
            "answerCallbackQuery",
            callback_query_id=callback["id"],
            text="Проверяю права в Telegram…",
        )
    markup = website()
    if command == "login" or (command == "start" and arg == "login"):
        name = " ".join(
            s for s in (sender.get("first_name"), sender.get("last_name")) if s
        )
        code = issue_code(cur, account, name)
        origin = os.environ["PUBLIC_ORIGIN"].rstrip("/")
        text = (
            f"Ваш код для входа в deadlines:\n\n{code}\n\n"
            f"Введите его на {origin} в течение 5 минут. Код предназначен только для вас."
        )
        markup = {
            "inline_keyboard": [
                [{"text": "Скопировать код", "copy_text": {"text": code}}],
                [{"text": "Ввести код на сайте", "url": origin + "/?login=code"}],
            ]
        }
    elif command in {"start", "admin", "addchat"} or shared or link:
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
            if callback is not None:
                text = f"Результат проверки\n\n{text}"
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
                "/login — получить одноразовый код для входа на сайт.\n"
                "/addchat — выбрать группу или канал. Можно добавить несколько.\n"
                "/admin — получить ссылку администратора чата.\n/deadlines — посмотреть ближайшие сроки."
            )
    elif command == "deadlines":
        text = upcoming(cur, account)
    elif command == "id":
        text = f"Ваш Telegram ID: {account}"
    else:
        text = "\n".join(f"/{name} — {detail}" for name, detail in COMMANDS.items())
    reply = {
        "method": "sendMessage",
        "chat_id": account,
        "text": text,
        "link_preview_options": {"is_disabled": True},
        "reply_markup": markup,
    }
    if callback is not None:
        reply.update(method="editMessageText", message_id=message["message_id"])
    return reply
