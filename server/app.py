import hmac
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from psycopg2 import Error as DatabaseError
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from .auth import demo_only, member, router
from .bot import handle_update
from .db import db, demo, lock_group, migrate
from .deadlines import cutoff
from .ingest import TaskFields, ingest, publish_review
from .seed import seed

ROOT = Path(__file__).resolve().parent.parent


@asynccontextmanager
async def lifespan(app):
    mode = os.getenv("APP_MODE", "demo")
    if mode not in {"demo", "connected"} or (
        os.getenv("APP_ENV") == "production" and demo()
    ):
        raise RuntimeError("Production requires APP_MODE=connected")
    if not demo():
        for key in [
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_WEBHOOK_SECRET",
            "TELEGRAM_CLIENT_ID",
            "TELEGRAM_CLIENT_SECRET",
            "PUBLIC_ORIGIN",
        ]:
            if not os.getenv(key):
                raise RuntimeError(f"Missing configuration: {key}")
        if not os.environ["PUBLIC_ORIGIN"].startswith("https://"):
            raise RuntimeError("PUBLIC_ORIGIN must use HTTPS")
    migrate()
    if demo():
        seed()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router, prefix="/api")


@app.middleware("http")
async def protect_requests(request, call_next):
    if (
        request.method not in ("GET", "HEAD", "OPTIONS")
        and request.url.path != "/api/telegram/webhook"
    ):
        if request.headers.get("X-Sroki-Request") != "1":
            return JSONResponse(
                {"detail": "Обновите страницу и повторите действие."}, 403
            )
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse(
        {"detail": "Проверьте поля задания: предмет, название, дату и время."}, 422
    )


@app.exception_handler(StarletteHTTPException)
async def http_error(request, exc):
    detail = {
        "Not Found": "Страница не найдена.",
        "Method Not Allowed": "Действие недоступно.",
    }.get(str(exc.detail), exc.detail)
    return JSONResponse({"detail": detail}, exc.status_code)


@app.exception_handler(DatabaseError)
async def storage_error(request, exc):
    return JSONResponse(
        {"detail": "Не удалось обратиться к базе данных. Попробуйте ещё раз."}, 503
    )


@app.get("/api/health")
def health():
    with db() as cur:
        cur.execute("SELECT 1")
    return {"ok": True}


@app.get("/api/dashboard")
def dashboard(request: Request):
    with db() as cur:
        me = member(cur, request)
        group = me["group_id"]
        cur.execute(
            "SELECT id,name,color FROM subjects WHERE group_id=%s ORDER BY id", (group,)
        )
        subjects = cur.fetchall()
        cur.execute(
            """SELECT a.id,a.subject_id,a.title,a.description,a.due_date,a.due_time,a.revision,
            c.completed_at,m.source_label AS source,m.link,m.message_id,m.sent_at,
            COALESCE(approved.body, (SELECT d.body FROM deliveries d WHERE d.source_id=m.source_id AND d.message_id=m.message_id
             ORDER BY d.revised_at,d.update_id LIMIT 1)) AS original_text
            FROM assignments a JOIN telegram_message_sources m ON m.id=a.origin_id
            LEFT JOIN deliveries approved ON approved.update_id=a.origin_update_id
            LEFT JOIN completions c ON c.assignment_id=a.id AND c.user_id=%s
            WHERE a.group_id=%s ORDER BY a.due_date,a.due_time NULLS LAST,a.id""",
            (me["user_id"], group),
        )
        assignments = cur.fetchall()
        cur.execute(
            """SELECT ch.assignment_id,ch.old_date,ch.old_time,ch.new_date,ch.new_time,ch.changed_at,
            m.link,m.source_label AS source FROM deadline_changes ch JOIN telegram_message_sources m ON m.id=ch.message_id
            WHERE ch.group_id=%s ORDER BY ch.id DESC""",
            (group,),
        )
        changes = {}
        for change in cur.fetchall():
            changes.setdefault(change.pop("assignment_id"), []).append(change)
        for task in assignments:
            task["cutoff"] = cutoff(task["due_date"], task["due_time"], me["timezone"])
            task["changes"] = changes.get(task["id"], [])
        cur.execute(
            "SELECT id,label,enabled,last_seen FROM sources WHERE group_id=%s ORDER BY id",
            (group,),
        )
        return dict(
            me=me,
            subjects=subjects,
            tasks=assignments,
            sources=cur.fetchall(),
            now=datetime.now(timezone.utc),
        )


class Completion(BaseModel):
    done: bool


@app.put("/api/assignments/{assignment}/completion")
def complete(assignment: int, body: Completion, request: Request):
    with db() as cur:
        me = member(cur, request)
        group = me["group_id"]
        cur.execute(
            "SELECT id FROM assignments WHERE id=%s AND group_id=%s",
            (assignment, group),
        )
        if not cur.fetchone():
            raise HTTPException(404, "Задание не найдено.")
        params = (group, assignment, me["user_id"])
        if body.done:
            cur.execute(
                """INSERT INTO completions(group_id,assignment_id,user_id) VALUES(%s,%s,%s)
                ON CONFLICT(assignment_id,user_id) DO UPDATE SET user_id=excluded.user_id RETURNING completed_at""",
                params,
            )
            return cur.fetchone()
        cur.execute(
            "DELETE FROM completions WHERE group_id=%s AND assignment_id=%s AND user_id=%s",
            params,
        )
        return {"completed_at": None}


@app.get("/api/review")
def queue(request: Request):
    with db() as cur:
        me = member(cur, request, True)
        cur.execute(
            """SELECT d.id,d.fields,d.reason,m.body,m.sent_at,m.link,m.message_id,m.source_label AS label,m.thread_id,m.topic_name,
            EXISTS(SELECT 1 FROM message_tasks mt WHERE mt.message_id=m.id) AS has_existing
            FROM review_drafts d
            JOIN telegram_message_sources m ON m.id=d.message_id
            WHERE d.group_id=%s AND d.status='pending' ORDER BY d.id""",
            (me["group_id"],),
        )
        return cur.fetchall()


class Approval(BaseModel):
    topic_name: str | None = Field(default=None, max_length=128)
    tasks: list[TaskFields] = Field(min_length=1, max_length=100)


def pending(cur, request, draft):
    me = member(cur, request, True)
    group = me["group_id"]
    lock_group(cur, group)
    cur.execute(
        "SELECT message_id,status FROM review_drafts WHERE id=%s AND group_id=%s",
        (draft, group),
    )
    row = cur.fetchone()
    if not row:
        raise HTTPException(404, "Черновик не найден.")
    if row["status"] != "pending":
        raise HTTPException(
            409, "Объявление уже обработано или изменилось. Обновите очередь."
        )
    return group, row["message_id"]


@app.post("/api/review/{draft}/publish")
def approve(draft: int, body: Approval, request: Request):
    with db() as cur:
        group, message = pending(cur, request, draft)
        if any(t.target is None and not t.new_task for t in body.tasks):
            cur.execute(
                "SELECT 1 FROM message_tasks WHERE group_id=%s AND message_id=%s LIMIT 1",
                (group, message),
            )
            if cur.fetchone():
                raise HTTPException(
                    422,
                    "Свяжите строку с опубликованным заданием или явно выберите «Новое задание».",
                )
        if body.topic_name and body.topic_name.strip():
            cur.execute(
                """INSERT INTO telegram_topics(source_id,thread_id,name)
                SELECT source_id,thread_id,%s FROM messages WHERE id=%s AND group_id=%s AND thread_id IS NOT NULL
                ON CONFLICT(source_id,thread_id) DO NOTHING""",
                (body.topic_name.strip(), message, group),
            )
        publish_review(cur, group, draft, message, body.tasks)
    return {"ok": True}


@app.post("/api/review/{draft}/dismiss")
def dismiss(draft: int, request: Request):
    with db() as cur:
        pending(cur, request, draft)
        cur.execute("UPDATE review_drafts SET status='dismissed' WHERE id=%s", (draft,))
    return {"ok": True}


@app.post("/api/telegram/webhook")
def webhook(update: dict, request: Request):
    if demo():
        raise HTTPException(404, "Страница не найдена.")
    expected = os.environ["TELEGRAM_WEBHOOK_SECRET"]
    if not hmac.compare_digest(
        request.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode(),
        expected.encode(),
    ):
        raise HTTPException(403, "Не удалось подтвердить источник.")
    with db() as cur:
        return handle_update(cur, update)


@app.post("/api/demo/ingest")
def fixture(update: dict, request: Request):
    demo_only()
    with db() as cur:
        me = member(cur, request, True)
        return ingest(cur, update, me["group_id"])


@app.post("/api/demo/replay/{sample}")
def replay(sample: str, request: Request):
    demo_only()
    if sample not in {"structured", "edit", "review"}:
        raise HTTPException(404, "Пример не найден.")
    with db() as cur:
        me = member(cur, request, True)
        data = json.loads((ROOT / "fixtures" / f"{sample}.json").read_text())
        cur.execute(
            """SELECT min(m.sent_at) AS anchor FROM messages m WHERE group_id=%s""",
            (me["group_id"],),
        )
        anchor = cur.fetchone()["anchor"]
        envelope = next(v for v in data.values() if isinstance(v, dict))
        envelope["date"] = int(anchor.timestamp())
        if sample != "review":
            due = anchor.astimezone(ZoneInfo(me["timezone"])).date() + timedelta(
                days=2 if sample == "structured" else 14
            )
            envelope["text"] = (
                envelope["text"].rsplit("|", 1)[0]
                + f"| {due:%d.%m.%Y}"
                + (" 23:59" if sample == "structured" else "")
            )
        if sample == "edit":
            envelope["edit_date"] = envelope["date"] + 300
        return ingest(cur, data, me["group_id"])


app.mount("/", StaticFiles(directory=ROOT / "dist", html=True, check_dir=False))
