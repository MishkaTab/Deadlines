from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .db import db
from .ingest import TaskFields, ingest, publish_review

DEMO_CHAT = -10124001
PEOPLE = [
    ("reviewer", "Алина Морозова", "reviewer"),
    ("anna", "Анна Лебедева", "student"),
    ("ivan", "Иван Соколов", "student"),
]
SUBJECTS = [
    ("Алгоритмы и структуры данных", "#168cff"),
    ("Математический анализ", "#81cf30"),
    ("Дискретная математика", "#ad53df"),
    ("История ИТ", "#ff7952"),
    ("Программирование", "#8c9dbb"),
]


def seed():
    with db() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(720902)")
        cur.execute("SELECT id FROM study_groups WHERE is_demo")
        if cur.fetchone():
            return
        cur.execute(
            "INSERT INTO study_groups(name,is_demo) VALUES ('ИВТ-1-24',true) RETURNING id"
        )
        group = cur.fetchone()["id"]
        people = []
        for key, name, role in PEOPLE:
            cur.execute(
                "INSERT INTO users(demo_key,name) VALUES(%s,%s) RETURNING id",
                (key, name),
            )
            user = cur.fetchone()["id"]
            people.append(user)
            cur.execute("INSERT INTO memberships VALUES(%s,%s,%s)", (group, user, role))
        cur.execute(
            "INSERT INTO sources(group_id,chat_id,label) VALUES(%s,%s,%s)",
            (group, DEMO_CHAT, "Объявления ИВТ-1-24"),
        )
        for name, color in SUBJECTS:
            cur.execute(
                "INSERT INTO subjects(group_id,name,color) VALUES(%s,%s,%s)",
                (group, name, color),
            )
        now = datetime.now(ZoneInfo("Europe/Moscow"))
        today = now.date()
        monday = today - timedelta(days=today.weekday())
        rows = [
            (
                3,
                "Эссе: история вычислительной техники",
                today - timedelta(days=1),
                "18:00",
                "Выберите одно из поколений вычислительной техники. Расскажите, какие инженерные решения определили его развитие. Объём — 2–3 страницы.",
            ),
            (
                0,
                "Лабораторная № 4 — методы сортировки",
                today,
                "23:59",
                "Реализуйте сортировки вставками, слиянием и быструю сортировку. Сравните время работы на трёх наборах данных. Приложите код и краткий отчёт.",
            ),
            (
                1,
                "Задачи 5.1–5.8",
                today,
                "23:59",
                "Решите задачи 5.1–5.8 из пятого раздела задачника. Покажите промежуточные вычисления.",
            ),
            (
                2,
                "Контрольная по дискретной математике",
                today + timedelta(days=3),
                "10:00",
                "Повторите отношения, графы и комбинаторику. Подготовьте решения тренировочного варианта.",
            ),
            (
                1,
                "Практика: интегралы",
                today + timedelta(days=5),
                "23:59",
                "Вычислите определённые интегралы из своего варианта. Укажите использованные подстановки.",
            ),
            (
                4,
                "Курсовой проект: этап 1",
                today + timedelta(days=13),
                "",
                "Согласуйте тему курсового проекта и сдайте план работы с описанием предметной области.",
            ),
            (
                0,
                "Разбор сложности алгоритмов",
                monday,
                "",
                "Оцените временную сложность пяти алгоритмов.",
            ),
            (
                4,
                "Практикум по Python",
                min(today, monday + timedelta(days=2)),
                "",
                "Сдайте решения заданий по коллекциям.",
            ),
            (
                2,
                "Таблицы истинности",
                today,
                "",
                "Постройте таблицы истинности для формул из семинара.",
            ),
        ]
        for i, (subject, title, due, clock, description) in enumerate(rows, 1):
            if (
                due == today
                and clock == "23:59"
                and now.hour == 23
                and now.minute == 59
            ):
                clock = ""
            text = f"Дедлайны:\n{SUBJECTS[subject][0]} | {title} | {due:%d.%m.%Y} {clock}".strip()
            packet = {
                "update_id": i,
                "message": {
                    "chat": {"id": DEMO_CHAT, "type": "group"},
                    "message_id": i,
                    "date": int(
                        min(
                            now,
                            now.replace(year=due.year, month=due.month, day=due.day),
                        ).timestamp()
                    ),
                    "text": text,
                },
            }
            ingest(cur, packet, group)
            cur.execute(
                "SELECT id,message_id,fields FROM review_drafts WHERE group_id=%s AND update_id=%s",
                (group, i),
            )
            draft = cur.fetchone()
            fields = TaskFields(**{**draft["fields"][0], "description": description})
            publish_review(cur, group, draft["id"], draft["message_id"], [fields])
            cur.execute(
                "SELECT assignment_id FROM message_tasks WHERE message_id=%s",
                (draft["message_id"],),
            )
            task = cur.fetchone()["assignment_id"]
            if i >= 7:
                for user in people[:2]:
                    cur.execute(
                        "INSERT INTO completions VALUES(%s,%s,%s,%s)",
                        (group, task, user, now - timedelta(hours=(9 - i) * 7)),
                    )
        packet["update_id"] = 10
        packet["message"].update(
            message_id=10,
            text="Дискретная математика: сдайте задание по обходу графа завтра.\nПодготовьте примеры деревьев к следующему семинару.",
        )
        ingest(cur, packet, group)
