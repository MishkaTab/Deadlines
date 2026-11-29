import secrets
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from server import auth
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
    assert student.post("/api/demo/ingest", json={}).status_code == 403
    assert client().get("/api/dashboard").status_code == 401
    assert TestClient(app).post("/api/demo/login/anna").status_code == 403
    assert student.post("/api/logout").status_code == 200
    assert student.get("/api/dashboard").status_code == 401


def test_group_isolation_and_webhook(sandbox, monkeypatch):
    import os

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
            "text": "Физика | Колебания | 14.12.2026",
        },
    }
    url = "/api/telegram/webhook"
    assert a.post(url, json=msg).status_code == 403
    msg["message"]["chat"]["id"] = -999
    assert a.post(url, json=msg, headers=headers).status_code == 403
    msg["message"]["chat"]["id"] = -9001
    assert a.post(url, json=msg, headers=headers).json()["status"] == "published"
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
    now = int(datetime.now(timezone.utc).timestamp())
    signing = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    claims = {
        "iss": auth.ISSUER,
        "aud": "bad" if scenario == "wrong_audience" else "34567",
        "iat": now - 90,
        "exp": now - 10 if scenario == "expired" else now + 180,
        "sub": "subject",
        "id": 9002 if scenario == "unlisted" else 9001,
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
        assert c.get(callback).headers["location"] == "/?login=failed"
    else:
        assert res.headers["location"] == (
            "/?login=membership" if scenario == "unlisted" else "/?login=failed"
        )
        assert c.get("/api/dashboard").status_code == 401


def test_production_refuses_demo(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_MODE", "demo")
    with pytest.raises(RuntimeError, match="Production requires"):
        with TestClient(app):
            pass
