"""Each test owns a new schema; the runner may use either PostgreSQL or PGlite."""

import os
from uuid import uuid4

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2 import sql

from server.app import app
from server.db import migrate
from server.seed import seed


@pytest.fixture
def sandbox(monkeypatch):
    dsn = os.environ["DATABASE_URL"]
    schema = "test_" + uuid4().hex
    connect = psycopg2.connect
    admin = connect(dsn)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    admin.close()

    def scoped(*args, **kwargs):
        conn = connect(*args, **kwargs)
        with conn, conn.cursor() as cur:
            cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        return conn

    monkeypatch.setattr(psycopg2, "connect", scoped)
    monkeypatch.setenv("APP_MODE", "demo")
    migrate()
    seed()
    yield
    admin = connect(dsn)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        cur.execute("RESET search_path")
    admin.close()


@pytest.fixture
def browser(sandbox):
    clients = []

    def login(key="reviewer"):
        client = TestClient(
            app, base_url="https://testserver", headers={"X-Sroki-Request": "1"}
        )
        clients.append(client)
        response = client.post("/api/demo/login/" + key)
        assert response.status_code == 200, response.text
        return client

    yield login
    for client in clients:
        client.close()


@pytest.fixture
def approve_message():
    def approve(reviewer, message_id, **extra):
        drafts = reviewer.get("/api/review").json()
        (draft,) = [d for d in drafts if d["message_id"] == message_id]
        response = reviewer.post(
            f"/api/review/{draft['id']}/publish",
            json={"tasks": draft["fields"], **extra},
            headers={"X-Sroki-Request": "1"},
        )
        assert response.status_code == 200, response.text
        return draft

    return approve
