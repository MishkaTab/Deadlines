import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from psycopg2.extras import Json
from pydantic import BaseModel, Field, ValidationError, field_validator

from .chats import chat_lock
from .db import demo, lock_group


class TaskFields(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=10000)
    due_date: date
    due_time: time | None = None
    new_task: bool = False
    target: int | None = None
    revision: int | None = None

    @field_validator("title", "subject")
    @classmethod
    def clean(cls, value):
        if not value.strip():
            raise ValueError("Заполните поле")
        return value.strip()

    @field_validator("due_time")
    @classmethod
    def local_minutes(cls, value):
        if value and (value.tzinfo or value.second or value.microsecond):
            raise ValueError("Введите местное время в формате ЧЧ:ММ")
        return value


DATE = r"\b\d{2}\.\d{2}\.\d{4}\b"
TIME = r"\b(?:[01]\d|2[0-3]):[0-5]\d\b"
RELATIVE = r"\b(?:сегодня|завтра|послезавтра)\b"
MOVING = re.compile(r"перен[еоё]|перен[а-я]*с|новый срок|продл[иеё]|сдви[нг]", re.I)


def extract(body, original, zone, subjects):
    fields = []
    safe = True
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in lines:
        parts = [s.strip() for s in line.split("|")]
        structured = len(parts) == 3
        candidate = parts[-1] if structured else line
        dates = re.findall(f"{DATE}|{RELATIVE}", candidate.lower())
        clocks = re.findall(TIME, candidate)
        due = None
        if len(dates) == 1 and not re.search(
            r"следующ|на неделе|через|(?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)",
            candidate,
            re.I,
        ):
            raw = dates[0]
            offsets = {"сегодня": 0, "завтра": 1, "послезавтра": 2}
            try:
                due = (
                    original.astimezone(ZoneInfo(zone)).date()
                    + timedelta(days=offsets[raw])
                    if raw in offsets
                    else datetime.strptime(raw, "%d.%m.%Y").date()
                )
            except ValueError:
                pass
        subject = (
            parts[0]
            if structured
            else next(
                (name for name in subjects if name.casefold() in line.casefold()), ""
            )
        )
        title = parts[1] if structured else line
        row = dict(
            subject=subject,
            title=title,
            description=line,
            due_date=due.isoformat() if due else "",
            due_time=clocks[0] if len(clocks) == 1 else None,
            target=None,
            revision=None,
        )
        fields.append(row)
        safe = safe and bool(
            structured
            and re.fullmatch(rf"{DATE}(?: {TIME})?", candidate)
            and not MOVING.search(line)
        )
        try:
            TaskFields(**row)
        except ValidationError:
            safe = False
    keys = [(x["subject"], x["title"]) for x in fields]
    return fields, bool(safe and fields and len(set(keys)) == len(keys))


BOT_COMMAND = re.compile(r"^/([a-zA-Z0-9_]{1,32})(?:@[a-zA-Z0-9_]+)?(?:\s|$)")


def command_name(text):
    match = BOT_COMMAND.match(text) if isinstance(text, str) else None
    return match[1].lower() if match else None


def source_link(chat, message_id, thread_id=None):
    suffix = f"?thread={thread_id}" if thread_id else ""
    username = chat.get("username", "")
    if re.fullmatch(r"[A-Za-z0-9_]+", username):
        return f"https://t.me/{username}/{message_id}{suffix}"
    chat_id = str(chat["id"])
    if chat.get("type") in ("channel", "supergroup") and chat_id.startswith("-100"):
        return f"https://t.me/c/{chat_id[4:]}/{message_id}{suffix}"
    return None


def message_thread(cur, source_id, envelope):
    """Remember topic names even when service messages arrive after their assignments."""
    chat = envelope["chat"]
    thread_id = envelope.get("message_thread_id")
    reply = envelope.get("reply_to_message") or {}
    if reply.get("chat", {}).get("id", chat["id"]) != chat["id"]:
        reply = {}
    if not thread_id:
        if "forum_topic_created" in envelope:
            thread_id = envelope["message_id"]
        elif "forum_topic_created" in reply:
            thread_id = reply["message_id"]
        elif chat.get("is_forum"):
            thread_id = 1  # Telegram's General topic.
    if type(thread_id) is not int or not 0 < thread_id < 2**63:
        return None

    for event in (reply, envelope):
        change = (
            event.get("forum_topic_edited") or event.get("forum_topic_created") or {}
        )
        name = change.get("name")
        if isinstance(name, str) and name.strip():
            # A reply may quote the original topic creation long after a rename.
            if (
                event is reply
                and event.get("message_thread_id", event.get("message_id")) != thread_id
            ):
                continue
            cur.execute(
                """INSERT INTO telegram_topics(source_id,thread_id,name,name_message_id)
                VALUES(%s,%s,%s,%s) ON CONFLICT(source_id,thread_id) DO UPDATE SET
                name=excluded.name,name_message_id=excluded.name_message_id
                WHERE telegram_topics.name_message_id < excluded.name_message_id""",
                (source_id, thread_id, name.strip(), event["message_id"]),
            )
    return thread_id


def publish_review(cur, group, draft, message, fields):
    """Caller locks the group. Publish the selected rows and their approved source atomically."""
    cur.execute(
        """UPDATE review_drafts SET status='published'
           WHERE id=%s AND group_id=%s AND message_id=%s AND status='pending' RETURNING update_id""",
        (draft, group, message),
    )
    approved = cur.fetchone()
    if not approved:
        raise HTTPException(
            409, "Объявление уже обработано или изменилось. Обновите очередь."
        )
    targets = [f.target for f in fields if f.target is not None]
    if len(set(targets)) != len(targets):
        raise HTTPException(422, "Выберите разные задания для переноса.")
    cur.execute(
        "DELETE FROM message_tasks WHERE message_id=%s AND group_id=%s",
        (message, group),
    )
    for index, task in enumerate(fields):
        cur.execute(
            """INSERT INTO subjects(group_id,name) VALUES(%s,%s) ON CONFLICT(group_id,name)
            DO UPDATE SET name=excluded.name RETURNING id""",
            (group, task.subject),
        )
        subject = cur.fetchone()["id"]
        values = (subject, task.title, task.description, task.due_date, task.due_time)
        if task.target is None:
            cur.execute(
                """INSERT INTO assignments(subject_id,title,description,due_date,due_time,group_id,origin_id,origin_update_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (*values, group, message, approved["update_id"]),
            )
            assignment = cur.fetchone()["id"]
        else:
            assignment = task.target
            cur.execute(
                """SELECT a.* FROM assignments a JOIN messages origin ON origin.id=a.origin_id
                   JOIN messages draft ON draft.source_id=origin.source_id
                   WHERE a.group_id=%s AND a.id=%s AND draft.id=%s""",
                (group, assignment, message),
            )
            old = cur.fetchone()
            if not old:
                raise HTTPException(404, "Задание не найдено.")
            if old["revision"] != task.revision:
                raise HTTPException(
                    409, "Задание уже изменилось. Обновите очередь проверки."
                )
            if (old["due_date"], old["due_time"]) != (task.due_date, task.due_time):
                cur.execute(
                    """INSERT INTO deadline_changes(group_id,assignment_id,old_date,old_time,new_date,new_time,message_id)
                    VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        group,
                        assignment,
                        old["due_date"],
                        old["due_time"],
                        task.due_date,
                        task.due_time,
                        message,
                    ),
                )
            cur.execute(
                """UPDATE assignments SET subject_id=%s,title=%s,description=%s,due_date=%s,due_time=%s,
                revision=revision+1 WHERE group_id=%s AND id=%s""",
                (*values, group, assignment),
            )
        cur.execute(
            "INSERT INTO message_tasks VALUES(%s,%s,%s,%s)",
            (group, message, assignment, index),
        )


def ingest(cur, update, required_group=None):
    kinds = ("message", "channel_post", "edited_message", "edited_channel_post")
    envelope = next((update[k] for k in kinds if k in update), None)
    if not envelope:
        return {"status": "ignored"}
    try:
        chat = envelope["chat"]
        chat_id = int(chat["id"])
        message_id = int(envelope["message_id"])
        update_id = int(update["update_id"])
        sent = datetime.fromtimestamp(envelope["date"], timezone.utc)
        revised = datetime.fromtimestamp(
            envelope.get("edit_date", envelope["date"]), timezone.utc
        )
        body = envelope.get("text") or envelope.get("caption") or ""
        if not isinstance(body, str) or len(body) > 16384:
            raise ValueError()
    except (ValueError, KeyError, TypeError, OverflowError, OSError):
        raise HTTPException(422, "Некорректное обновление Telegram.") from None
    if required_group is None and chat_id < 0:
        chat_lock(cur, chat_id)
    cur.execute(
        """SELECT s.*,g.timezone FROM sources s JOIN study_groups g ON g.id=s.group_id
        WHERE s.chat_id=%s AND s.enabled AND s.bot_admin IS DISTINCT FROM false AND g.is_demo=%s""",
        (chat_id, demo()),
    )
    source = cur.fetchone()
    if not source and required_group is None:
        # Only explicitly configured chats can supply announcement text.
        return {"status": "ignored"}
    if not source or (
        required_group is not None and required_group != source["group_id"]
    ):
        raise HTTPException(403, "Этот источник не подключён.")
    group = source["group_id"]
    lock_group(cur, group)
    cur.execute(
        """INSERT INTO deliveries VALUES(%s,%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING RETURNING update_id""",
        (update_id, source["id"], message_id, body, sent, revised),
    )
    if not cur.fetchone():
        return {"status": "duplicate"}
    cur.execute("UPDATE sources SET last_seen=now() WHERE id=%s", (source["id"],))
    thread_id = message_thread(cur, source["id"], envelope)
    cur.execute(
        "SELECT * FROM messages WHERE source_id=%s AND message_id=%s",
        (source["id"], message_id),
    )
    prior = cur.fetchone()
    if prior and (revised, update_id) <= (prior["revised_at"], prior["last_update"]):
        return {"status": "stale"}
    command = command_name(envelope.get("text"))
    if not prior and (not body.strip() or command):
        return {"status": "ignored"}
    thread_id = thread_id or (prior["thread_id"] if prior else None)
    link = source_link(chat, message_id, thread_id)
    cur.execute(
        """INSERT INTO messages(group_id,source_id,message_id,sent_at,revised_at,last_update,body,link,chat_title,thread_id)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(source_id,message_id) DO UPDATE SET
        revised_at=excluded.revised_at,last_update=excluded.last_update,body=excluded.body,link=COALESCE(excluded.link,messages.link),
        chat_title=COALESCE(excluded.chat_title,messages.chat_title),thread_id=excluded.thread_id
        RETURNING id,sent_at""",
        (
            group,
            source["id"],
            message_id,
            sent,
            revised,
            update_id,
            body,
            link,
            chat.get("title") or None,
            thread_id,
        ),
    )
    record = cur.fetchone()
    message = record["id"]
    cur.execute(
        "UPDATE review_drafts SET status='superseded' WHERE message_id=%s AND status='pending'",
        (message,),
    )
    cur.execute(
        "SELECT name FROM subjects WHERE group_id=%s ORDER BY length(name) DESC",
        (group,),
    )
    fields, structured = extract(
        body, record["sent_at"], source["timezone"], [s["name"] for s in cur.fetchall()]
    )
    cur.execute(
        """SELECT a.id,a.title,a.revision,s.name AS subject FROM message_tasks mt
        JOIN assignments a ON a.id=mt.assignment_id JOIN subjects s ON s.id=a.subject_id
        WHERE mt.message_id=%s ORDER BY mt.position""",
        (message,),
    )
    existing = cur.fetchall()
    if existing:
        matches = {(x["subject"], x["title"]): x for x in existing}
        keys = [(x["subject"], x["title"]) for x in fields]
        for row, key in zip(fields, keys):
            if key in matches:
                row.update(target=matches[key]["id"], revision=matches[key]["revision"])
        if len(fields) == len(existing) == 1 and fields[0]["target"] is None:
            fields[0].update(target=existing[0]["id"], revision=existing[0]["revision"])
    if existing or MOVING.search(body):
        reason = "Сверьте изменения с опубликованными заданиями."
    elif structured:
        reason = "Проверьте задание перед публикацией."
    else:
        reason = "Уточните формулировки и сроки."
    cur.execute(
        """INSERT INTO review_drafts(group_id,message_id,update_id,fields,reason)
        VALUES(%s,%s,%s,%s,%s)""",
        (group, message, update_id, Json(fields), reason),
    )
    return {"status": "review"}
