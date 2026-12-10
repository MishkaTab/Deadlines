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
        reply["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"]
        == "https://study.example/?from=bot"
    )
    assert "deadlines!" in reply["text"] and "/deadlines" in reply["text"]
    assert "9101" in deliver(bot, dm("/id", 511)).json()["text"]
    assert "/addchat" in deliver(bot, dm("/deadlines", 512)).json()["text"]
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
        assert cur.fetchone()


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
                "date": int(
                    (datetime.now(ZoneInfo(zone)) - timedelta(days=2)).timestamp()
                ),
                "chat": {"id": chat, "type": "channel"},
                "text": text,
            },
        }
        return deliver(bot, packet).json()["status"]

    assert post(-911, 610, "/deadlines@test_bot") == "ignored"
    assert post(-911, 611, "Уточнить срок отчёта") == "ignored"
    assert (
        post(-922, 612, f"Дедлайны:\nИстория | Чужое задание | {today:%d.%m.%Y}")
        == "review"
    )
    assert (
        post(
            -911,
            613,
            f"Дедлайны:\nФизика | Просрочено | {today - timedelta(days=1):%d.%m.%Y}",
        )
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
    assert "/addchat" in deliver(bot, dm("/deadlines", 623)).json()["text"]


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
                    "my_chat_member",
                    "chat_member",
                    "callback_query",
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


@pytest.fixture
def chat_roles(monkeypatch):
    from server import chats

    roles = {}

    def telegram(method, **params):
        if method == "getMe":
            return {"id": 700, "username": "deadlines_test_bot"}
        chat = params["chat_id"]
        if method == "getChat":
            return {"id": chat, "title": f"Семинар {chat}", "type": "supergroup"}
        assert method == "getChatMember"
        return {"status": roles.get((chat, params["user_id"]), "left")}

    chats.bot_identity.cache_clear()
    monkeypatch.setattr(chats, "telegram", telegram)
    yield roles
    chats.bot_identity.cache_clear()


def share_chat(bot, chat, seq, user=9101, picker=1):
    packet = dm("", seq, user)
    packet["message"]["chat_shared"] = {
        "request_id": picker,
        "chat_id": chat,
        "title": "Выбранный чат",
    }
    return deliver(bot, packet).json()


@pytest.mark.parametrize(
    ("picker", "mode", "role", "result"),
    [
        (1, "chat", "member", "подключён"),
        (3, "admin", "creator", "подключён"),
        (3, "admin", "member", "доступна администраторам"),
    ],
)
def test_pending_connection_buttons(
    bot, chat_roles, monkeypatch, picker, mode, role, result
):
    chat = -225
    acknowledgements = []
    monkeypatch.setattr(
        "server.bot.telegram",
        lambda method, **params: acknowledgements.append(
            (method, params["callback_query_id"])
        ),
    )
    cabinet = {
        "text": "Открыть кабинет",
        "web_app": {"url": "https://study.example/?from=bot"},
    }
    pending = share_chat(bot, chat, 870, picker=picker)
    cabinet_row, retry_row = pending["reply_markup"]["inline_keyboard"]
    assert cabinet_row == [cabinet]
    assert retry_row == [
        {"text": "Проверить подключение", "callback_data": f"{mode}_{chat}"}
    ]
    # The URL in previously delivered messages still gives the new keyboard.
    legacy = deliver(bot, dm(f"/start {mode}_{chat}", 871)).json()
    assert legacy["reply_markup"] == pending["reply_markup"]
    message = dm("", 870)["message"]
    sender = message.pop("from")
    message["from"] = {"id": 700, "is_bot": True}
    query = {
        "id": "first",
        "message": message,
        "from": sender,
        "data": retry_row[0]["callback_data"],
    }
    packet = {"update_id": 872, "callback_query": query}
    wrong_sender = {**query, "from": {**sender, "id": 9102}}
    assert deliver(bot, {**packet, "callback_query": wrong_sender}).json() == {
        "status": "ignored"
    }
    assert deliver(
        bot, {**packet, "callback_query": {**query, "data": "other"}}
    ).json() == {"status": "ignored"}
    waiting = deliver(bot, packet).json()
    assert (
        waiting["method"] == "editMessageText"
        and waiting["message_id"] == message["message_id"]
    )
    assert (
        waiting["chat_id"] == sender["id"] and "ожидает подключения" in waiting["text"]
    )
    assert waiting["reply_markup"] == pending["reply_markup"]
    assert deliver(bot, packet).json() == {"status": "duplicate"}
    chat_roles[chat, 700] = "administrator"
    chat_roles[chat, sender["id"]] = role
    checked = deliver(
        bot, {"update_id": 873, "callback_query": {**query, "id": "second"}}
    ).json()
    assert checked["method"] == "editMessageText" and result in checked["text"]
    url = checked["reply_markup"]["inline_keyboard"][0][0]["web_app"]["url"]
    assert url == cabinet["web_app"]["url"] + (
        "&view=review" if role == "creator" else ""
    )
    assert [cabinet] in checked["reply_markup"]["inline_keyboard"]
    assert acknowledgements == [
        ("answerCallbackQuery", "first"),
        ("answerCallbackQuery", "second"),
    ]


def sign_in_registered(bot, user):
    cookie = secrets.token_urlsafe()
    with db() as cur:
        cur.execute(
            "INSERT INTO sessions(digest,user_id) SELECT %s,id FROM users WHERE telegram_id=%s",
            (digest(cookie), user),
        )
    bot.cookies.set("sid", cookie)
    bot.headers["X-Sroki-Request"] = "1"


def post_assignment(bot, chat, seq):
    return deliver(
        bot,
        {
            "update_id": seq,
            "message": {
                "date": 1800000000,
                "message_id": seq,
                "chat": {"id": chat, "type": "supergroup", "title": f"Семинар {chat}"},
                "text": f"Физика | Задание {seq} | 02.12.2099 23:00",
            },
        },
    ).json()


def test_dismiss_all_checks_each_chat_and_only_dismisses_confirmed_drafts(
    bot, chat_roles, approve_message
):
    a, b, other = -1201, -1202, -1203
    for i, (chat, owner) in enumerate([(a, 9101), (b, 9101), (other, 9102)]):
        chat_roles[chat, 700] = chat_roles[chat, owner] = "administrator"
        share_chat(bot, chat, 901 + i, user=owner)
        assert post_assignment(bot, chat, 904 + i)["status"] == "review"
    sign_in_registered(bot, 9102)
    foreign = bot.get("/api/review").json()[0]["id"]
    sign_in_registered(bot, 9101)
    post_assignment(bot, a, 907)
    snapshot = [d["id"] for d in bot.get("/api/review").json()]
    assert len(snapshot) == 3
    approve_message(bot, 907)
    post_assignment(bot, a, 908)
    endpoint = "/api/review/dismiss-all"
    payload = {"draft_ids": [*snapshot, foreign]}
    chat_roles[b, 9101] = "member"
    assert bot.post(endpoint, json=payload).status_code == 403
    chat_roles[b, 9101] = "administrator"
    assert {d["message_id"] for d in bot.get("/api/review").json()} == {904, 905, 908}
    assert bot.post(endpoint, json=payload).json() == {"dismissed": 2}
    assert bot.post(endpoint, json=payload).json() == {"dismissed": 0}
    assert [d["message_id"] for d in bot.get("/api/review").json()] == [908]
    assert [t["message_id"] for t in bot.get("/api/dashboard").json()["tasks"]] == [907]
    sign_in_registered(bot, 9102)
    assert [d["id"] for d in bot.get("/api/review").json()] == [foreign]


def test_personal_feed_and_forwarded_admin_link(bot, chat_roles, approve_message):
    a, b = -1101, -1102
    chat_roles.update(
        {
            (a, 700): "administrator",
            (b, 700): "administrator",
            (a, 9101): "creator",
            (b, 9101): "member",
            (b, 9102): "administrator",
        }
    )
    deliver(bot, dm("/start", 801))
    picker = deliver(bot, dm("/admin", 802)).json()["reply_markup"]["keyboard"]
    assert {row[0]["request_chat"]["chat_is_channel"] for row in picker} == {
        False,
        True,
    }
    reviewer_picker = picker[0][0]["request_chat"]["request_id"]
    admin = share_chat(bot, a, 803, picker=reviewer_picker)
    assert "?start=admin_-1101" in admin["text"] and admin["reply_markup"][
        "inline_keyboard"
    ][0][0]["web_app"]["url"].endswith("/?from=bot&view=review")
    assert "подключён" in share_chat(bot, b, 804)["text"]
    assert (
        "доступна администраторам"
        in deliver(bot, dm("/start admin_-1102", 805)).json()["text"]
    )
    assert (
        "не подтвердил ваше участие"
        in deliver(bot, dm("/start admin_-1101", 806, 9103)).json()["text"]
    )
    assert (
        "подключён" in deliver(bot, dm("/start admin_-1102", 807, 9102)).json()["text"]
    )
    assert post_assignment(bot, a, 811)["status"] == "review"
    assert post_assignment(bot, b, 812)["status"] == "review"
    sign_in_registered(bot, 9102)
    draft_b = bot.get("/api/review").json()[0]
    assert len(bot.get("/api/dashboard").json()["sources"]) == 1
    sign_in_registered(bot, 9101)
    assert [r["message_id"] for r in bot.get("/api/review").json()] == [811]
    assert bot.post(f"/api/review/{draft_b['id']}/dismiss").status_code == 404
    assert bot.get("/api/dashboard").json()["tasks"] == []
    chat_roles[a, 9101] = "member"
    draft = bot.get("/api/review").json()[0]
    assert (
        bot.post(
            f"/api/review/{draft['id']}/publish", json={"tasks": draft["fields"]}
        ).status_code
        == 403
    )
    chat_roles[a, 9101] = "administrator"
    approve_message(bot, 811)
    sign_in_registered(bot, 9102)
    approve_message(bot, 812)
    sign_in_registered(bot, 9101)
    tasks = bot.get("/api/dashboard").json()["tasks"]
    assert {t["message_id"] for t in tasks} == {811, 812}
    listing = deliver(bot, dm("/deadlines", 820)).json()["text"]
    assert all(t["title"] in listing for t in tasks)
    assert bot.put(
        f"/api/assignments/{tasks[0]['id']}/completion", json={"done": True}
    ).is_success
    assert tasks[0]["title"] not in deliver(bot, dm("/deadlines", 821)).json()["text"]
    sign_in_registered(bot, 9103)
    assert bot.get("/api/dashboard").json()["sources"] == []
    sign_in_registered(bot, 9101)
    assert bot.delete(f"/api/subscriptions/{b}").is_success
    assert [t["message_id"] for t in bot.get("/api/dashboard").json()["tasks"]] == [811]


def test_pending_promote_leave_and_bot_removal(bot, chat_roles):
    chat = -222

    def change(seq, person, status, own=False):
        chat_roles[chat, person] = status
        kind = "my_chat_member" if own else "chat_member"
        return deliver(
            bot,
            {
                "update_id": seq,
                kind: {
                    "chat": {"id": chat},
                    "new_chat_member": {"status": status, "user": {"id": person}},
                },
            },
        )

    assert "назначить администратором" in share_chat(bot, chat, 850)["text"]
    sign_in_registered(bot, 9101)
    dashboard = bot.get("/api/dashboard").json()
    assert (
        not dashboard["sources"] and dashboard["subscriptions"][0]["role"] == "pending"
    )
    assert post_assignment(bot, chat, 851)["status"] == "ignored"
    chat_roles[chat, 9101] = "administrator"
    assert change(852, 700, "administrator", True).is_success
    assert post_assignment(bot, chat, 853)["status"] == "review"
    assert len(bot.get("/api/review").json()) == 1
    assert change(854, 9101, "member").is_success
    assert bot.get("/api/review").status_code == 403
    assert not bot.get("/api/dashboard").json()["sources"][0]["can_review"]
    assert change(855, 700, "member", True).is_success
    assert post_assignment(bot, chat, 856)["status"] == "ignored"
    assert not bot.get("/api/dashboard").json()["sources"]
    assert change(857, 700, "administrator", True).is_success
    assert change(858, 9101, "left").is_success
    dashboard = bot.get("/api/dashboard").json()
    assert not dashboard["sources"] and not dashboard["subscriptions"]


def test_subscription_does_not_grant_other_legacy_chat(bot, monkeypatch, chat_roles):
    provision(monkeypatch, "group", "Старая группа")
    for chat in (-301, -302):
        provision(monkeypatch, "source", "Старая группа", str(chat), "Источник")
    chat_roles[-301, 700] = "administrator"
    chat_roles[-301, 9101] = "creator"
    share_chat(bot, -301, 860)
    post_assignment(bot, -301, 861)
    post_assignment(bot, -302, 862)
    sign_in_registered(bot, 9101)
    assert [s["chat_id"] for s in bot.get("/api/dashboard").json()["sources"]] == [-301]
    assert [d["message_id"] for d in bot.get("/api/review").json()] == [861]


def login_code(bot, update, command="/login", account=9101):
    packet = dm(command, update, account)
    answer = deliver(bot, packet).json()
    copy_row, site_row = answer["reply_markup"]["inline_keyboard"]
    code = copy_row[0]["copy_text"]["text"]
    assert (
        code in answer["text"]
        and site_row[0]["url"] == "https://study.example/?login=code"
    )
    assert answer["chat_id"] == account
    assert deliver(bot, packet).json() == {"status": "duplicate"}
    return code


def test_bot_code_private_issue_rotation_and_single_use(bot, chat_roles):
    chat_roles[-230, 700] = chat_roles[-230, 9101] = "administrator"
    share_chat(bot, -230, 950)
    with db() as cur:
        cur.execute("SELECT id FROM users WHERE telegram_id=9101")
        previous = cur.fetchone()["id"]
    group_command = dm("/login", 951)
    group_command["message"]["chat"] = {"id": -230, "type": "supergroup"}
    assert deliver(bot, group_command).json() == {"status": "ignored"}
    spoof = dm("/login", 952)
    spoof["message"]["from"]["id"] = 99999
    assert deliver(bot, spoof).json() == {"status": "ignored"}
    assert (
        bot.get("/api/bot/open?action=login", follow_redirects=False)
        .headers["location"]
        .endswith("?start=login")
    )
    old = login_code(bot, 953)
    current = login_code(bot, 954, "/start login")
    url = "/api/auth/bot-code"
    assert bot.post(url, json={"code": current}).status_code == 403
    headers = {"X-Sroki-Request": "1"}
    assert bot.post(url, json={"code": old}, headers=headers).status_code == 401
    with db() as cur:
        cur.execute("SELECT lookup,proof FROM bot_login_codes")
        assert all(len(v) == 64 for v in cur.fetchone().values())
    value = current.lower().replace("-", " ")

    def once(_):
        with TestClient(app, base_url="https://study.example", headers=headers) as c:
            reply = c.post(url, json={"code": value})
            if reply.is_success:
                assert (
                    "HttpOnly" in reply.headers["set-cookie"]
                    and "Secure" in reply.headers["set-cookie"]
                )
                me = c.get("/api/dashboard").json()["me"]
                assert me["user_id"] == previous and me["role"] == "reviewer"
            return reply.status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(once, range(2))) == [200, 401]
    assert bot.get("/api/dashboard").status_code == 401


def test_bot_code_expiry_attempts_and_new_account(bot):
    url = "/api/auth/bot-code"
    bot.headers["X-Sroki-Request"] = "1"
    code = login_code(bot, 960)
    wrong = code[:-1] + ("A" if code[-1] != "A" else "B")
    for _ in range(5):
        assert bot.post(url, json={"code": wrong}).status_code == 401
    assert bot.post(url, json={"code": code}).status_code == 401
    code = login_code(bot, 961)
    with db() as cur:
        cur.execute("UPDATE bot_login_codes SET expires=now() - interval '1 second'")
    assert bot.post(url, json={"code": code}).status_code == 401
    new = login_code(bot, 962)
    answer = bot.post(url, json={"code": new, "embedded": True})
    assert answer.status_code == 200 and "Partitioned" in answer.headers["set-cookie"]
    dashboard = bot.get("/api/dashboard").json()
    assert dashboard["me"]["role"] == "student" and dashboard["sources"] == []


def test_bot_code_disabled_in_demo(browser):
    assert (
        browser()
        .post("/api/auth/bot-code", json={"code": "TEST-TEST-TEST"})
        .status_code
        == 404
    )
