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


def test_retries_edit_history_and_personal_state(browser, approve_message):
    reviewer, anna, ivan = browser(), browser("anna"), browser("ivan")
    data = fixture("structured")
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: send(reviewer, data), range(4)))
    assert sorted(results) == ["duplicate"] * 3 + ["review"]
    assert not any(t["message_id"] == 701 for t in tasks(anna))
    approve_message(reviewer, 701)
    matched = [t for t in tasks(anna) if t["message_id"] == 701]
    assert len(matched) == 1
    task = matched[0]
    endpoint = f"/api/assignments/{task['id']}/completion"
    saved = anna.put(endpoint, json={"done": True}).json()["completed_at"]
    assert (
        saved
        and anna.put(endpoint, json={"done": True}).json()["completed_at"] == saved
    )
    assert send(reviewer, fixture("edit")) == "review"
    unchanged = next(t for t in tasks(anna) if t["id"] == task["id"])
    assert unchanged["due_date"] == task["due_date"] and not unchanged["changes"]
    approve_message(reviewer, 701)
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


def test_uncertain_edit_and_link_rescheduling(browser, approve_message):
    r = browser()
    data = fixture("structured")
    lines = ["Физика | Лабораторная | 11.12.2026", "Физика | Практика | 12.12.2026"]
    data["channel_post"]["text"] = "\n".join(lines)
    assert send(r, data) == "review"
    approve_message(r, 701)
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
    assert send(r, notice) == "review"
    approve_message(r, 702)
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


def test_caption_revisions_keep_provenance(browser, approve_message):
    r = browser()
    msg = fixture("structured")
    post = msg["channel_post"]
    post["caption"] = post.pop("text")
    assert send(r, msg) == "review"
    approve_message(r, 701)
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


def test_uncertain_edit_requires_explicit_identity_decision(browser, approve_message):
    r = browser()
    original = fixture("structured")
    original["channel_post"]["text"] = (
        "Физика | Отчёт | 04.12.2026\nФизика | Доклад | 05.12.2026"
    )
    assert send(r, original) == "review"
    approve_message(r, 701)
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


def test_topic_provenance_on_draft_task_and_edit(browser, approve_message):
    reviewer, student = browser(), browser("anna")
    chat = {
        "id": -10124001,
        "type": "supergroup",
        "title": "Поток ИВТ",
        "username": "study_club",
        "is_forum": True,
    }

    def packet(seq, message, **content):
        return {
            "update_id": 80000 + seq,
            "message": {
                "message_id": message,
                "date": 1795942800 + seq,
                "chat": chat,
                "message_thread_id": 80,
                "is_topic_message": True,
                **content,
            },
        }

    original = packet(1, 701, text="Физика | Отчёт | 15.12.2026")
    assert send(reviewer, original) == "review"
    draft = reviewer.get("/api/review").json()[-1]
    assert draft["label"] == "Поток ИВТ · Тема №80"
    assert draft["link"] == "https://t.me/study_club/701?thread=80"
    created = packet(2, 80, forum_topic_created={"name": "Лабораторные"})
    assert send(reviewer, created) == "ignored"
    draft = approve_message(reviewer, 701, topic_name="Устаревший ввод")
    assert draft["label"] == "Поток ИВТ · Лабораторные"
    rename = packet(3, 702, forum_topic_edited={"name": "Лабораторные по физике"})
    assert send(reviewer, rename) == "ignored"
    quoted = packet(
        4,
        703,
        text="Физика | Семинар | 21.12.2026",
        reply_to_message=created["message"],
    )
    assert send(reviewer, quoted) == "review"
    draft = reviewer.get("/api/review").json()[-1]
    assert draft["topic_name"] == "Лабораторные по физике"
    assert reviewer.post(f"/api/review/{draft['id']}/dismiss").is_success
    edit = packet(5, 701, text="Физика | Отчёт | 18.12.2026", edit_date=1795942900)
    edit["edited_message"] = edit.pop("message")
    assert send(reviewer, edit) == "review"
    task = next(t for t in tasks(student) if t["message_id"] == 701)
    assert (
        task["source"] == "Поток ИВТ · Лабораторные по физике"
        and task["due_date"] == "2026-12-15"
    )
    approve_message(reviewer, 701)
    updated = next(t for t in tasks(student) if t["id"] == task["id"])
    assert updated["changes"][0]["source"] == updated["source"] == task["source"]
    assert updated["due_date"] == "2026-12-18"


def test_unseen_topic_name_and_replaced_draft(browser, approve_message):
    r, student = browser(), browser("anna")
    data = fixture("structured")
    post = data["channel_post"]
    post.update(message_thread_id=41, is_topic_message=True)
    post["chat"].update(type="supergroup", title="Чат потока")
    assert send(r, data) == "review"
    old = r.get("/api/review").json()[-1]
    data["update_id"] += 150
    data["edited_message"] = data.pop("channel_post")
    post.update(edit_date=post["date"] + 60, text="Физика | Новая версия | 10.12.2026")
    assert send(r, data) == "review"
    path = f"/api/review/{old['id']}/publish"
    assert r.post(path, json={"tasks": old["fields"]}).status_code == 409
    assert not any(t["message_id"] == 701 for t in tasks(student))
    approve_message(r, 701, topic_name="Семинары")
    (task,) = [t for t in tasks(student) if t["message_id"] == 701]
    assert task["original_text"] == post["text"]
    assert (task["title"], task["source"]) == ("Новая версия", "Чат потока · Семинары")
    with db() as cur:
        cur.execute("SELECT id FROM sources WHERE chat_id=%s", (post["chat"]["id"],))
        source = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO sources(group_id,chat_id,label) SELECT group_id,123456,'Другой чат' FROM sources WHERE id=%s RETURNING id",
            (source,),
        )
        other = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO telegram_topics(source_id,thread_id,name) VALUES(%s,41,'Чужая тема')",
            (other,),
        )
    assert (
        next(t for t in tasks(student) if t["id"] == task["id"])["source"]
        == task["source"]
    )
