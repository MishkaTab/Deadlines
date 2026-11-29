import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timezone
from pathlib import Path

from server.app import cutoff
from server.db import db, migrate
from server.ingest import extract, source_link
from server.seed import seed

PACKETS = Path(__file__).resolve().parents[1] / "fixtures"


def fixture(name):
    return json.loads((PACKETS / f"{name}.json").read_text())


def send(client, packet):
    response = client.post("/api/demo/ingest", json=packet)
    assert response.status_code == 200, response.text
    return response.json()["status"]


def tasks(client):
    response = client.get("/api/dashboard")
    assert response.status_code == 200, response.text
    return response.json()["tasks"]


def test_retries_edit_history_and_personal_state(browser):
    reviewer, anna, ivan = browser(), browser("anna"), browser("ivan")
    data = fixture("structured")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: send(reviewer, data), range(4)))
    assert sorted(results) == ["duplicate"] * 3 + ["published"]
    matched = [t for t in tasks(anna) if t["message_id"] == 701]
    assert len(matched) == 1
    task = matched[0]
    endpoint = f"/api/assignments/{task['id']}/completion"
    saved = anna.put(endpoint, json={"done": True}).json()["completed_at"]
    assert (
        saved
        and anna.put(endpoint, json={"done": True}).json()["completed_at"] == saved
    )
    assert send(reviewer, fixture("edit")) == "published"
    updated = [t for t in tasks(anna) if t["message_id"] == 701]
    assert len(updated) == 1
    changed = updated[0]
    assert changed["id"] == task["id"] and changed["completed_at"] == saved
    assert changed["due_date"] == "2026-12-16" and changed["due_time"] is None
    assert changed["changes"][0]["old_date"] == "2026-12-04"
    assert next(t for t in tasks(ivan) if t["id"] == task["id"])["completed_at"] is None
    assert (
        next(t for t in tasks(browser("anna")) if t["id"] == task["id"])["completed_at"]
        == saved
    )
    assert anna.put(endpoint, json={"done": False}).json()["completed_at"] is None
    data["update_id"] += 10
    assert send(reviewer, data) == "stale"


def test_ambiguous_split_publish_once_and_dismiss(browser):
    r, student = browser(), browser("anna")
    original = len(tasks(student))
    assert send(r, fixture("review")) == "review"
    assert len(tasks(student)) == original
    drafts = r.get("/api/review").json()
    draft = drafts[-1]
    assert draft["body"] == fixture("review")["message"]["text"]
    assert draft["fields"][0]["due_date"] == ""
    fields = [
        dict(subject="Программирование", title=title, due_date="2026-12-09")
        for title in ("Схема базы", "Отчёт по практике")
    ]
    path = f"/api/review/{draft['id']}/publish"
    assert r.post(path, json={"tasks": fields}).status_code == 200
    assert r.post(path, json={"tasks": fields}).status_code == 409
    published = [t for t in tasks(student) if t["message_id"] == 702]
    assert [t["title"] for t in published] == [f["title"] for f in fields]
    assert all(t["due_time"] is None for t in published)
    assert r.post(f"/api/review/{drafts[0]['id']}/dismiss").status_code == 200
    assert r.get("/api/review").json() == []


def test_uncertain_edit_and_link_rescheduling(browser):
    r = browser()
    data = fixture("structured")
    lines = ["Физика | Лабораторная | 11.12.2026", "Физика | Практика | 12.12.2026"]
    data["channel_post"]["text"] = "\n".join(lines)
    assert send(r, data) == "published"
    initial = [t for t in tasks(r) if t["message_id"] == 701]
    edit = fixture("edit")
    edit["edited_channel_post"]["text"] = "\n".join(reversed(lines))
    assert send(r, edit) == "review"
    draft = r.get("/api/review").json()[-1]
    assert [f["target"] for f in draft["fields"]] == [
        initial[1]["id"],
        initial[0]["id"],
    ]
    assert (
        r.post(
            f"/api/review/{draft['id']}/publish", json={"tasks": draft["fields"]}
        ).status_code
        == 200
    )
    assert len([t for t in tasks(r) if t["message_id"] == 701]) == 2
    notice = fixture("review")
    notice["message"]["text"] = "Перенос лабораторной на 18.12.2026."
    assert send(r, notice) == "review"
    d = r.get("/api/review").json()[-1]
    old = next(t for t in tasks(r) if t["id"] == initial[0]["id"])
    f = {
        **d["fields"][0],
        "target": old["id"],
        "revision": old["revision"],
        "title": old["title"],
        "subject": "Физика",
    }
    path = f"/api/review/{d['id']}/publish"
    assert r.post(path, json={"tasks": [{**f, "revision": 0}]}).status_code == 409
    assert r.post(path, json={"tasks": [f]}).status_code == 200
    moved = next(t for t in tasks(r) if t["id"] == old["id"])
    assert (
        moved["due_date"] == "2026-12-18"
        and moved["changes"][0]["old_date"] == old["due_date"]
    )
    # An edit to the separate rescheduling notice still addresses the original assignment.
    notice["update_id"] += 100
    notice["edited_message"] = notice.pop("message")
    notice["edited_message"].update(
        edit_date=1795950000, text="Физика | Лабораторная | 20.12.2026"
    )
    assert send(r, notice) == "published"
    assert next(t for t in tasks(r) if t["id"] == old["id"])["due_date"] == "2026-12-20"


def test_time_boundaries_and_parser():
    # Sunday 21:00 UTC is Monday midnight in Moscow.
    sent = datetime(2026, 11, 29, 21, 0, tzinfo=timezone.utc)
    for label, expected in [
        ("сегодня", "2026-11-30"),
        ("завтра", "2026-12-01"),
        ("послезавтра", "2026-12-02"),
    ]:
        fields, auto = extract("Физика | Отчёт | " + label, sent, "Europe/Moscow", [])
        assert (
            not auto
            and fields[0]["due_date"] == expected
            and fields[0]["due_time"] is None
        )
    assert cutoff(date(2026, 11, 29), None, "Europe/Moscow") == sent
    assert cutoff(date(2026, 11, 30), time(0, 0), "Europe/Moscow") == sent
    for text in [
        "A | B | 31.02.2026",
        "A | B | 04/05/26",
        "A | B | 07.12.2026 25:00",
        "Перенос | B | 07.12.2026",
    ]:
        assert not extract(text, sent, "Europe/Moscow", [])[1]
    assert source_link({"id": -1, "type": "group"}, 77) is None
    assert (
        source_link({"id": -100123, "type": "supergroup"}, 77)
        == "https://t.me/c/123/77"
    )
    assert (
        source_link({"id": -100123, "username": "study_club"}, 77)
        == "https://t.me/study_club/77"
    )


def test_caption_revisions_keep_provenance(browser):
    r = browser()
    msg = fixture("structured")
    post = msg["channel_post"]
    post["caption"] = post.pop("text")
    assert send(r, msg) == "published"
    edit = fixture("edit")
    edit["edited_channel_post"]["caption"] = "Физика: задание на завтра"
    del edit["edited_channel_post"]["text"]
    assert send(r, edit) == "review"
    with db() as cur:
        cur.execute(
            "SELECT update_id,body,sent_at FROM deliveries WHERE message_id=701 ORDER BY update_id"
        )
        old, new = cur.fetchall()
    assert old["body"] == post["caption"] and new["sent_at"] == old["sent_at"]
    assert new["update_id"] == edit["update_id"]


def test_fresh_migrations_and_seed_are_repeatable(browser):
    r = browser()
    before = tasks(r)
    migrate()
    seed()
    assert tasks(r) == before
    with db() as cur:
        cur.execute("SELECT count(*) AS n FROM schema_versions")
        assert cur.fetchone()["n"] == len(
            list((PACKETS.parent / "server" / "migrations").glob("*.sql"))
        )


def test_uncertain_edit_requires_explicit_identity_decision(browser):
    r = browser()
    original = fixture("structured")
    original["channel_post"]["text"] = (
        "Физика | Отчёт | 04.12.2026\nФизика | Доклад | 05.12.2026"
    )
    send(r, original)
    edit = fixture("edit")
    edit["edited_channel_post"]["text"] = "Физика | Новый вариант | 06.12.2026"
    assert send(r, edit) == "review"
    draft = r.get("/api/review").json()[-1]
    assert draft["has_existing"]
    url = f"/api/review/{draft['id']}/publish"
    assert r.post(url, json={"tasks": draft["fields"]}).status_code == 422
    prior = [t for t in tasks(r) if t["message_id"] == 701]
    fields = {
        **draft["fields"][0],
        "target": prior[0]["id"],
        "revision": prior[0]["revision"],
    }
    assert r.post(url, json={"tasks": [fields]}).status_code == 200
    after = [t for t in tasks(r) if t["message_id"] == 701]
    assert {t["id"] for t in prior} == {t["id"] for t in after}
