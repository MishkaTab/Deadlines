import os
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from server import admin
from server.app import app
from server.auth import digest
from server.bot import COMMANDS
from server.db import db


@pytest.fixture
def bot(sandbox, monkeypatch):
    monkeypatch.setenv("APP_MODE", "connected")
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://study.example")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", secrets.token_urlsafe())
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", secrets.token_urlsafe())
    for name in ("TELEGRAM_CLIENT_ID", "TELEGRAM_CLIENT_SECRET"):
        monkeypatch.setenv(name, secrets.token_urlsafe())
    with TestClient(app, base_url="https://study.example") as client:
        yield client


def deliver(client, update):
    return client.post(
        "/api/telegram/webhook",
        json=update,
        headers={
            "X-Telegram-Bot-Api-Secret-Token": os.environ["TELEGRAM_WEBHOOK_SECRET"]
        },
    )


def dm(text, update_id, user=9101):
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 1800000000,
            "chat": {"type": "private", "id": user},
            "from": {"id": user, "is_bot": False, "first_name": "Тест"},
            "text": text,
        },
    }


def provision(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["server.admin", *args])
    admin.main()


def test_private_onboarding_and_retries(bot):
    start = dm("/start invite", 510)
    assert bot.post("/api/telegram/webhook", json=start).status_code == 403
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: deliver(bot, start).json(), range(4)))
    assert answers.count({"status": "duplicate"}) == 3
    reply = next(v for v in answers if "method" in v)
    assert reply["method"] == "sendMessage" and reply["chat_id"] == 9101
    assert (
        reply["reply_markup"]["inline_keyboard"][0][0]["url"]
        == "https://study.example/"
    )
    assert "deadlines!" in reply["text"] and "/deadlines" in reply["text"]
    assert "9101" in deliver(bot, dm("/id", 511)).json()["text"]
    assert "/id" in deliver(bot, dm("/deadlines", 512)).json()["text"]
    help_text = deliver(bot, dm("/help", 513)).json()["text"]
    assert all("/" + cmd in help_text for cmd in COMMANDS)
    spoofed = dm("/deadlines", 517)
    spoofed["message"]["from"]["id"] = 9999
    assert deliver(bot, spoofed).json() == {"status": "ignored"}
    ordinary = dm("Личное сообщение", 518)
    assert deliver(bot, ordinary).json() == {"status": "ignored"}
    edited = dm("/start", 519)
    edited["edited_message"] = edited.pop("message")
    assert deliver(bot, edited).json() == {"status": "ignored"}
    with db() as cur:
        cur.execute("SELECT 1 FROM deliveries WHERE update_id BETWEEN 510 AND 519")
        assert cur.fetchone() is None
        cur.execute("SELECT 1 FROM users WHERE telegram_id=9101")
        assert cur.fetchone() is None


def test_deadlines_in_private_chat_follow_membership_and_completion(
    bot, monkeypatch, approve_message
):
    zone = "Asia/Tokyo"
    reviewer_sessions = []
    for group, source in [("ИВТ", "-911"), ("Физфак", "-922")]:
        provision(monkeypatch, "group", group, "--timezone", zone)
        provision(monkeypatch, "source", group, source, "Канал группы")
        reviewer = -int(source)
        provision(monkeypatch, "member", group, str(reviewer), "Редактор", "reviewer")
        cookie = secrets.token_urlsafe()
        with db() as cur:
            cur.execute(
                """INSERT INTO sessions(digest,group_id,user_id)
                       SELECT %s,m.group_id,u.id FROM users u JOIN memberships m ON m.user_id=u.id
                       WHERE u.telegram_id=%s""",
                (digest(cookie), reviewer),
            )
        reviewer_sessions.append(cookie)
    for number in (9101, 9102):
        provision(monkeypatch, "member", "ИВТ", str(number), "Студент", "student")
    today = datetime.now(ZoneInfo(zone)).date()

    def post(chat, seq, text):
        packet = {
            "update_id": seq,
            "channel_post": {
                "message_id": seq,
                "date": 1800000000,
                "chat": {"id": chat, "type": "channel"},
                "text": text,
            },
        }
        return deliver(bot, packet).json()["status"]

    assert post(-911, 610, "/deadlines@test_bot") == "ignored"
    assert post(-911, 611, "Уточнить срок отчёта") == "review"
    assert post(-922, 612, f"История | Чужое задание | {today:%d.%m.%Y}") == "review"
    assert (
        post(-911, 613, f"Физика | Просрочено | {today - timedelta(days=1):%d.%m.%Y}")
        == "review"
    )
    assert post(-911, 614, f"Физика | Сдать конспект | {today:%d.%m.%Y}") == "review"
    assert (
        post(
            -911,
            615,
            f"Физика | Сдать отчёт | {today + timedelta(days=1):%d.%m.%Y} 18:15",
        )
        == "review"
    )
    assert "Сдать конспект" not in deliver(bot, dm("/deadlines", 619)).json()["text"]
    for cookie, messages in zip(reviewer_sessions, [[613, 614, 615], [612]]):
        bot.cookies.set("sid", cookie)
        for message_id in messages:
            approve_message(bot, message_id)
    text = deliver(bot, dm("/deadlines", 620)).json()["text"]
    assert text.split("\n\n")[1:] == [
        f"{today:%d.%m.%Y} — Сдать конспект\nФизика · Канал группы",
        f"{today + timedelta(days=1):%d.%m.%Y} в 18:15 — Сдать отчёт\nФизика · Канал группы",
    ]
    assert zone in text
    cookie = secrets.token_urlsafe()
    with db() as cur:
        cur.execute(
            """INSERT INTO sessions(digest,group_id,user_id) SELECT %s,m.group_id,u.id
                       FROM users u JOIN memberships m ON m.user_id=u.id WHERE u.telegram_id=9101""",
            (digest(cookie),),
        )
    bot.cookies.set("sid", cookie)
    assignment = next(
        t
        for t in bot.get("/api/dashboard").json()["tasks"]
        if t["title"] == "Сдать конспект"
    )
    assert bot.put(
        f"/api/assignments/{assignment['id']}/completion",
        json={"done": True},
        headers={"X-Sroki-Request": "1"},
    ).is_success
    assert "Сдать конспект" not in deliver(bot, dm("/deadlines", 621)).json()["text"]
    assert "Сдать конспект" in deliver(bot, dm("/deadlines", 622, 9102)).json()["text"]
    with db() as cur:
        cur.execute(
            "DELETE FROM memberships WHERE user_id=(SELECT id FROM users WHERE telegram_id=9101)"
        )
    assert "пока нет доступа" in deliver(bot, dm("/deadlines", 623)).json()["text"]


@pytest.mark.parametrize("failed", [None, "setMyCommands", "setWebhook"])
def test_owner_registers_private_menu_and_webhook(bot, monkeypatch, failed, capsys):
    calls = []

    def telegram(url, *, json, timeout):
        method = url.rsplit("/", 1)[1]
        assert url.startswith(
            f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/"
        )
        calls.append((method, json))
        return httpx.Response(200, json={"ok": method != failed, "result": True})

    monkeypatch.setattr(admin.httpx, "post", telegram)
    if failed:
        with pytest.raises(SystemExit, match=failed) as error:
            provision(monkeypatch, "webhook")
        assert os.environ["TELEGRAM_BOT_TOKEN"] not in str(error.value)
    else:
        provision(monkeypatch, "webhook")
    assert calls[0] == (
        "setMyCommands",
        {
            "scope": {"type": "all_private_chats"},
            "commands": [{"command": k, "description": v} for k, v in COMMANDS.items()],
        },
    )
    if failed == "setMyCommands":
        assert len(calls) == 1
    else:
        assert calls[1] == (
            "setWebhook",
            {
                "url": "https://study.example/api/telegram/webhook",
                "secret_token": os.environ["TELEGRAM_WEBHOOK_SECRET"],
                "allowed_updates": [
                    "message",
                    "channel_post",
                    "edited_message",
                    "edited_channel_post",
                ],
            },
        )
    assert os.environ["TELEGRAM_BOT_TOKEN"] not in capsys.readouterr().out


def test_register_display_name_without_database(monkeypatch, capsys):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", secrets.token_urlsafe())
    monkeypatch.delenv("DATABASE_URL", raising=False)
    calls = []

    def telegram(url, *, json, timeout):
        method = url.rsplit("/", 1)[1]
        calls.append((method, json))
        result = True if method == "setMyName" else {"name": "deadlines"}
        return httpx.Response(200, json={"ok": True, "result": result})

    monkeypatch.setattr(admin.httpx, "post", telegram)
    provision(monkeypatch, "bot-name")
    assert calls == [
        (method, payload)
        for lang in ("", "ru")
        for method, payload in [
            ("setMyName", {"name": "deadlines", "language_code": lang}),
            ("getMyName", {"language_code": lang}),
        ]
    ]
    assert "confirmed" in capsys.readouterr().out
