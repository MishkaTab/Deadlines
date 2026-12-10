import os
import secrets
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from server import admin, auth
from server.app import app
from server.auth import digest
from server.db import db


def client():
    return TestClient(
        app,
        base_url="https://testserver",
        headers={"X-Sroki-Request": "1"},
        follow_redirects=False,
    )


def connected(monkeypatch):
    monkeypatch.setenv("APP_MODE", "connected")
    for key in (
        "TELEGRAM_CLIENT_SECRET",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_WEBHOOK_SECRET",
    ):
        monkeypatch.setenv(key, secrets.token_urlsafe(32))
    monkeypatch.setenv("TELEGRAM_CLIENT_ID", "34567")
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://testserver")


def provision(cur, name, number):
    cur.execute("INSERT INTO study_groups(name) VALUES(%s) RETURNING id", (name,))
    group = cur.fetchone()["id"]
    cur.execute(
        "INSERT INTO users(name,telegram_id) VALUES(%s,%s) RETURNING id",
        ("Редактор", number),
    )
    user = cur.fetchone()["id"]
    cur.execute("INSERT INTO memberships VALUES(%s,%s,'reviewer')", (group, user))
    cur.execute(
        "INSERT INTO sources(group_id,chat_id,label) VALUES(%s,%s,%s)",
        (group, -number, name),
    )
    token = secrets.token_urlsafe(32)
    cur.execute(
        "INSERT INTO sessions(digest,group_id,user_id) VALUES(%s,%s,%s)",
        (digest(token), group, user),
    )
    return token


def test_student_review_and_csrf(browser):
    student = browser("anna")
    r = browser()
    draft = r.get("/api/review").json()[0]["id"]
    task = {"title": "Задача", "subject": "Алгебра", "due_date": "2026-12-10"}
    assert student.get("/api/review").status_code == 403
    assert (
        student.post(f"/api/review/{draft}/publish", json={"tasks": [task]}).status_code
        == 403
    )
    assert student.post(f"/api/review/{draft}/dismiss").status_code == 403
    assert (
        student.post("/api/review/dismiss-all", json={"draft_ids": [draft]}).status_code
        == 403
    )
    assert student.post("/api/demo/ingest", json={}).status_code == 403
    assert client().get("/api/dashboard").status_code == 401
    assert TestClient(app).post("/api/demo/login/anna").status_code == 403
    assert student.post("/api/logout").status_code == 200
    assert student.get("/api/dashboard").status_code == 401


def test_group_isolation_and_webhook(sandbox, monkeypatch, approve_message):
    connected(monkeypatch)
    with db() as cur:
        first = provision(cur, "Группа А", 9001)
        second = provision(cur, "Группа Б", 9002)
    a, b = client(), client()
    a.cookies.set("sid", first)
    b.cookies.set("sid", second)
    headers = {"X-Telegram-Bot-Api-Secret-Token": os.environ["TELEGRAM_WEBHOOK_SECRET"]}
    msg = {
        "update_id": 840,
        "message": {
            "date": 1795942800,
            "message_id": 89,
            "chat": {"id": -9001, "type": "group"},
            "text": "Дедлайны:\nФизика | Колебания | 14.12.2026",
        },
    }
    url = "/api/telegram/webhook"
    assert a.post(url, json=msg).status_code == 403
    msg["message"]["chat"]["id"] = -999
    assert a.post(url, json=msg, headers=headers).json() == {"status": "ignored"}
    msg["message"]["chat"]["id"] = -9001
    assert a.post(url, json=msg, headers=headers).json()["status"] == "review"
    assert a.get("/api/dashboard").json()["tasks"] == []
    approve_message(a, 89)
    task = a.get("/api/dashboard").json()["tasks"][0]
    assert b.get("/api/dashboard").json()["tasks"] == []
    assert (
        b.put(
            f"/api/assignments/{task['id']}/completion", json={"done": True}
        ).status_code
        == 404
    )
    msg["update_id"] += 1
    msg["message"].update(message_id=90, text="Сдать отчёт к пятнице")
    assert a.post(url, json=msg, headers=headers).json()["status"] == "review"
    draft = a.get("/api/review").json()[0]["id"]
    fields = {"title": "Отчёт", "subject": "Физика", "due_date": "2026-12-10"}
    assert b.get("/api/review").json() == []
    assert b.post(f"/api/review/{draft}/dismiss").status_code == 404
    assert (
        b.post(f"/api/review/{draft}/publish", json={"tasks": [fields]}).status_code
        == 404
    )
    msg["update_id"] += 1
    msg["message"]["chat"]["id"] = -9002
    b.post(url, json=msg, headers=headers)
    own = b.get("/api/review").json()[0]["id"]
    assert (
        b.post(
            f"/api/review/{own}/publish",
            json={"tasks": [{**fields, "target": task["id"], "revision": 1}]},
        ).status_code
        == 404
    )
    assert a.post("/api/demo/login/anna").status_code == 404
    assert a.post("/api/demo/ingest", json=msg).status_code == 404
    assert a.post("/api/demo/replay/review").status_code == 404
    with db() as cur:
        cur.execute(
            "DELETE FROM memberships WHERE group_id=(SELECT id FROM study_groups WHERE name='Группа Б')"
        )
    assert b.get("/api/dashboard").status_code == 401


def mock_telegram(monkeypatch, account, *, audience="34567", expired=False):
    now = int(datetime.now(timezone.utc).timestamp())
    signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {
        "iss": auth.ISSUER,
        "aud": audience,
        "iat": now - 90,
        "exp": now - 10 if expired else now + 180,
        "sub": "subject",
        "id": account,
        "name": "Анна Соколова",
    }
    token = jwt.encode(claims, signing, algorithm="RS256")
    monkeypatch.setattr(
        auth.keys,
        "get_signing_key_from_jwt",
        lambda t: SimpleNamespace(key=signing.public_key()),
    )

    def exchange(url, **kwargs):
        assert url == auth.ISSUER + "/token" and kwargs["data"]["code_verifier"]
        return httpx.Response(
            200, json={"id_token": token}, request=httpx.Request("POST", url)
        )

    monkeypatch.setattr(auth.httpx, "post", exchange)


@pytest.mark.parametrize(
    "scenario", ["valid", "wrong_audience", "unlisted", "expired", "wrong_browser"]
)
def test_oidc_callback(sandbox, monkeypatch, scenario):
    connected(monkeypatch)
    with db() as cur:
        provision(cur, "Группа А", 9001)
    c = client()
    redirect = c.get("/api/auth/telegram")
    params = parse_qs(urlparse(redirect.headers["location"]).query)
    assert params["code_challenge_method"] == ["S256"]
    mock_telegram(
        monkeypatch,
        9002 if scenario == "unlisted" else 9001,
        audience="bad" if scenario == "wrong_audience" else "34567",
        expired=scenario == "expired",
    )
    callback = "/api/auth/callback?code=local-test&state=" + params["state"][0]
    if scenario == "wrong_browser":
        c = client()
    res = c.get(callback)
    assert res.status_code == 303
    if scenario == "valid":
        assert (
            res.headers["location"] == "/"
            and "HttpOnly" in res.headers["set-cookie"]
            and "Secure" in res.headers["set-cookie"]
        )
        assert c.get("/api/dashboard").json()["me"]["group_name"] == "Группа А"
        assert c.get(callback).headers["location"] == "/?login=browser"
    elif scenario == "unlisted":
        assert res.headers["location"] == "/"
        dashboard = c.get("/api/dashboard").json()
        assert dashboard["tasks"] == [] and dashboard["sources"] == []
    else:
        assert res.headers["location"] == (
            "/?login=browser" if scenario == "wrong_browser" else "/?login=identity"
        )
        assert c.get("/api/dashboard").status_code == 401


def test_production_refuses_demo(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_MODE", "demo")
    with pytest.raises(RuntimeError, match="Production requires"):
        with TestClient(app):
            pass


def invite(monkeypatch, capsys, group):
    monkeypatch.setattr(sys, "argv", ["admin", "invite", group])
    admin.main()
    url = urlparse(capsys.readouterr().out.strip())
    assert (
        url.scheme == "https"
        and url.netloc == "testserver"
        and url.path == "/"
        and not url.query
    )
    return parse_qs(url.fragment)["join"][0]


def start_invitation(c, token):
    response = c.post("/api/invites/start", json={"token": token})
    assert response.status_code == 200
    url = response.json()["url"]
    assert url.startswith(auth.ISSUER + "/auth?") and token not in url
    return (
        "/api/auth/callback?code=local-test&state="
        + parse_qs(urlparse(url).query)["state"][0]
    )


def test_enrollment_and_group_deadlines(sandbox, monkeypatch, capsys, approve_message):
    connected(monkeypatch)
    with db() as cur:
        reviewer_sessions = {
            7001: provision(cur, "Первая группа", 7001),
            7002: provision(cur, "Вторая группа", 7002),
        }
    c = client()
    headers = {"X-Telegram-Bot-Api-Secret-Token": os.environ["TELEGRAM_WEBHOOK_SECRET"]}
    for number, title in [(7001, "Чужая работа"), (7002, "Сдать отчёт")]:
        packet = {
            "update_id": number,
            "channel_post": {
                "date": 1800000000,
                "message_id": 1,
                "chat": {"id": -number, "type": "channel"},
                "text": f"Дедлайны:\nФизика | {title} | 11.03.2099 18:00",
            },
        }
        assert (
            c.post("/api/telegram/webhook", headers=headers, json=packet).json()[
                "status"
            ]
            == "review"
        )
        editor = client()
        editor.cookies.set("sid", reviewer_sessions[number])
        approve_message(editor, 1)
    token = invite(monkeypatch, capsys, "Вторая группа")
    assert c.post("/api/invites/preview", json={"token": token}).json() == {
        "group_name": "Вторая группа"
    }
    callback = start_invitation(c, token)
    assert c.get("/api/dashboard").status_code == 401
    mock_telegram(monkeypatch, 7010)
    assert c.get(callback).headers["location"] == "/"
    assert c.get(callback).headers["location"] == "/?login=browser"
    dashboard = c.get("/api/dashboard").json()
    me = dashboard["me"]
    assert (me["name"], me["role"], me["group_name"]) == (
        "Анна Соколова",
        "student",
        "Вторая группа",
    )
    assert [t["title"] for t in dashboard["tasks"]] == ["Сдать отчёт"]
    assert c.get("/api/review").status_code == 403
    task = dashboard["tasks"][0]
    cmd = {
        "update_id": 7013,
        "message": {
            "date": 1800000000,
            "message_id": 3,
            "chat": {"type": "private", "id": 7010},
            "from": {"id": 7010, "is_bot": False},
            "text": "/deadlines",
        },
    }
    reply = c.post("/api/telegram/webhook", headers=headers, json=cmd).json()["text"]
    assert "Сдать отчёт" in reply and "Чужая работа" not in reply
    assert c.put(
        f"/api/assignments/{task['id']}/completion", json={"done": True}
    ).is_success
    assert c.get(start_invitation(c, token)).headers["location"] == "/"
    repeated = c.get("/api/dashboard").json()
    assert (
        repeated["me"]["user_id"] == me["user_id"]
        and repeated["tasks"][0]["completed_at"]
    )
    for account in (7001, 7002):
        existing = client()
        mock_telegram(monkeypatch, account)
        assert (
            existing.get(start_invitation(existing, token)).headers["location"] == "/"
        )
        result = existing.get("/api/dashboard").json()
        assert result["me"]["role"] == "reviewer" and result["me"]["name"] == "Редактор"
        assert result["tasks"][0]["completed_at"] is None
    monkeypatch.setattr(sys, "argv", ["admin", "revoke-invite", "Вторая группа"])
    admin.main()
    assert c.get("/api/dashboard").json()["me"] == me
    fresh = client()
    mock_telegram(monkeypatch, 7001)
    location = fresh.get("/api/auth/telegram").headers["location"]
    state = parse_qs(urlparse(location).query)["state"][0]
    assert (
        fresh.get(
            "/api/auth/callback", params={"state": state, "code": "local-test"}
        ).headers["location"]
        == "/"
    )
    assert fresh.get("/api/dashboard").json()["me"]["group_name"] == "Вторая группа"


@pytest.mark.parametrize(
    "invalidation", ["expiry", "rotation", "revocation", "bad_identity"]
)
def test_invite_rechecked_at_callback(sandbox, monkeypatch, capsys, invalidation):
    connected(monkeypatch)
    with db() as cur:
        provision(cur, "Физфак", 7100)
    token = invite(monkeypatch, capsys, "Физфак")
    c = client()
    callback = start_invitation(c, token)
    mock_telegram(monkeypatch, 7101, expired=invalidation == "bad_identity")
    if invalidation == "rotation":
        new_token = invite(monkeypatch, capsys, "Физфак")
        assert new_token != token
        assert c.post("/api/invites/preview", json={"token": new_token}).is_success
    elif invalidation == "revocation":
        monkeypatch.setattr(sys, "argv", ["admin", "revoke-invite", "Физфак"])
        admin.main()
    elif invalidation == "expiry":
        with db() as cur:
            cur.execute(
                "UPDATE group_invites SET expires_at=now() - interval '1 second' WHERE digest=%s",
                (digest(token),),
            )
    if invalidation != "bad_identity":
        for endpoint in ["preview", "start"]:
            assert (
                c.post("/api/invites/" + endpoint, json={"token": token}).status_code
                == 410
            )
    expected = "/?login=identity" if invalidation == "bad_identity" else "/#join="
    assert c.get(callback).headers["location"] == expected
    assert c.get("/api/dashboard").status_code == 401
    with db() as cur:
        cur.execute("SELECT 1 FROM users WHERE telegram_id=7101")
        assert cur.fetchone() is None


def test_no_invite_enrollment_in_demo(sandbox):
    for endpoint in ["preview", "start"]:
        assert (
            client()
            .post("/api/invites/" + endpoint, json={"token": "example"})
            .status_code
            == 404
        )


def test_independent_oidc_tabs(sandbox, monkeypatch):
    connected(monkeypatch)
    c = client()
    starts = [c.get("/api/auth/telegram").headers["location"] for _ in range(2)]
    mock_telegram(monkeypatch, 7911)
    for url in starts:
        state = parse_qs(urlparse(url).query)["state"][0]
        result = c.get("/api/auth/callback", params={"code": "test", "state": state})
        assert result.headers["location"] == "/"
    assert c.get("/api/dashboard").json()["me"]["name"] == "Анна Соколова"


def test_miniapp_login_and_freshness(sandbox, monkeypatch):
    import base64
    import json
    import time
    from urllib.parse import urlencode
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from server import miniapp

    connected(monkeypatch)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "34567:local-test")
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(miniapp, "TELEGRAM_KEY", key.public_key())

    def launch(issued, bot="34567"):
        fields = {
            "user": json.dumps(
                {"id": 7337, "first_name": "Анна", "last_name": "Петрова"},
                ensure_ascii=False,
            ),
            "auth_date": str(issued),
            "query_id": "local-test",
        }
        check = "\n".join(
            [f"{bot}:WebAppData", *(f"{k}={fields[k]}" for k in sorted(fields))]
        )
        sig = base64.urlsafe_b64encode(key.sign(check.encode())).decode().rstrip("=")
        return {"init_data": urlencode({**fields, "signature": sig, "hash": "unused"})}

    now = int(time.time())
    c = client()
    for invalid in (launch(now - 610), launch(now + 120), launch(now, "98765")):
        assert c.post("/api/auth/miniapp", json=invalid).status_code == 401
    raw = launch(now)
    preview = c.post("/api/auth/miniapp/preview", json=raw)
    assert preview.json() == {"name": "Анна Петрова"}
    assert c.get("/api/dashboard").status_code == 401
    result = c.post("/api/auth/miniapp", json={**raw, "embedded": True})
    assert result.status_code == 200 and "Partitioned" in result.headers["set-cookie"]
    dashboard = c.get("/api/dashboard").json()
    assert dashboard["me"]["name"] == "Анна Петрова" and dashboard["sources"] == []
    assert c.post("/api/logout").is_success
    assert c.get("/api/dashboard").status_code == 401
    assert client().post("/api/auth/miniapp", json=raw).status_code == 409
