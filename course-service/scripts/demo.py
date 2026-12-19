"""системная проверка развёрнутого сервиса через HTTP"""

import argparse
import json
from datetime import datetime, timedelta
from time import monotonic, sleep, time
from uuid import UUID, uuid4

import httpx
import jwt

from src.core.config import Role, Settings, get_settings
from src.web.signature import sign_webhook

COURSES = "/api/v1/courses"
SUBMISSIONS = "/api/v1/submissions"


def checked(response: httpx.Response, status: int = 200) -> httpx.Response:
    if response.status_code != status:
        request = response.request
        raise RuntimeError(
            f"{request.method} {request.url.path}: ждали {status}, "
            f"получили {response.status_code}: {response.text}"
        )
    return response


def user_id(settings: Settings, role: Role) -> UUID:
    for uid, user in settings.users.items():
        if user.role == role:
            return uid
    raise RuntimeError(f"в USERS нет пользователя с ролью {role}")


def auth(settings: Settings, user: UUID, role: Role) -> dict[str, str]:
    secret = settings.auth.secret.get_secret_value()
    if len(secret.encode()) < 32:
        raise RuntimeError("укажи AUTH__SECRET длиной не менее 32 байт")
    claims = {
        "sub": str(user),
        "role": role,
        "iss": settings.auth.issuer,
        "aud": settings.auth.audience,
        "exp": int(time()) + 300,
    }
    token = jwt.encode(claims, secret, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


def with_key(headers: dict[str, str]) -> dict[str, str]:
    return {**headers, "Idempotency-Key": str(uuid4())}


def check_cache(
    client: httpx.Client, admin: dict[str, str], course_id: str, enabled: bool
) -> None:
    first = checked(client.get(COURSES, headers=admin))
    second = checked(client.get(COURSES, headers=admin))
    if first.json() != second.json():
        raise RuntimeError("два чтения одного списка вернули разные данные")

    title = f"курс для защиты {course_id[:8]} обновлён"
    checked(
        client.patch(f"{COURSES}/{course_id}", json={"title": title}, headers=admin)
    )
    updated = checked(client.get(COURSES, headers=admin))
    titles = {item["id"]: item["title"] for item in updated.json()["data"]}
    if titles.get(course_id) != title:
        raise RuntimeError("в списке отсутствует обновлённое название курса")

    actual = [r.headers.get("X-Cache", "") for r in (first, second, updated)]
    expected = ["MISS", "HIT", "MISS"] if enabled else ["BYPASS"] * 3
    if actual != expected:
        raise RuntimeError(f"кеш: ждали {expected}, получили {actual}")
    print(f"кеш списка курсов — {' → '.join(actual)}", flush=True)


def prepare_assignment(
    client: httpx.Client, settings: Settings, cache_enabled: bool
) -> tuple[str, dict[str, str]]:
    teacher_id = user_id(settings, "professor")
    student_id = user_id(settings, "student")
    admin = auth(settings, uuid4(), "admin")
    teacher = auth(settings, teacher_id, "professor")
    student = auth(settings, student_id, "student")

    course = {
        "title": f"курс для защиты {uuid4().hex[:8]}",
        "description": "демонстрация приёма и проверки решения студента",
        "teacher_id": str(teacher_id),
        "status": "ACTIVE",
    }
    checked(client.get(COURSES), 401)
    checked(client.post(COURSES, json=course, headers=with_key(student)), 403)
    print("без токена 401, создание курса студентом 403", flush=True)

    created = checked(client.post(COURSES, json=course, headers=with_key(admin)), 201)
    course_id = created.json()["id"]
    check_cache(client, admin, course_id, cache_enabled)
    enrollment = f"{COURSES}/{course_id}/students/{student_id}"
    checked(client.post(enrollment, headers=with_key(admin)), 201)

    today = datetime.now(settings.timezone).date()
    task = {
        "course_id": course_id,
        "title": "демонстрационное задание",
        "description": "отправить решение на асинхронную проверку",
        "date_start": today.isoformat(),
        "date_end": (today + timedelta(days=1)).isoformat(),
    }
    response = client.post("/api/v1/assignments", headers=with_key(teacher), json=task)
    return checked(response, 201).json()["id"], student


def submit_for_check(
    client: httpx.Client, task: str, student: dict[str, str], timeout: float
) -> tuple[str, str]:
    payload = {
        "assignment_id": task,
        "repository_url": "https://example.org/student-solution",
    }
    headers = with_key(student)
    first = checked(client.post(SUBMISSIONS, json=payload, headers=headers), 201)
    second = checked(client.post(SUBMISSIONS, json=payload, headers=headers), 201)
    path = first.headers["Location"]
    if first.json() != second.json() or path != second.headers["Location"]:
        raise RuntimeError("повторный POST изменил сохранённый ответ")

    submission_id = first.json()["id"]
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        state = checked(client.get(path, headers=student)).json()["status"]
        if state == "PROCESSING":
            print(
                f"сдача 201, повтор вернул тот же id {submission_id} — PROCESSING",
                flush=True,
            )
            return path, submission_id
        if state != "SUBMITTED":
            raise RuntimeError(f"неожиданное состояние сдачи: {state}")
        sleep(1)
    raise RuntimeError("за отведённое время фоновая проверка не началась")


def receive_result(
    client: httpx.Client,
    path: str,
    submission_id: str,
    student: dict[str, str],
    settings: Settings,
) -> None:
    secret = settings.webhook.secret.get_secret_value().encode()
    if len(secret) < 32:
        raise RuntimeError("укажи WEBHOOK__SECRET длиной не менее 32 байт")
    event = {
        "event_id": str(uuid4()),
        "submission_id": submission_id,
        "status": "COMPLETED",
        "review": {"feedback": "демонстрация завершена", "mark": 9, "status": "PASSED"},
    }
    body = json.dumps(event, ensure_ascii=False).encode()
    timestamp = str(int(time()))
    headers = {
        "Content-Type": "application/json",
        "X-Timestamp": timestamp,
        "X-Signature": sign_webhook(secret, timestamp, body),
    }

    reviews = []
    for _ in range(2):
        checked(client.post("/webhooks/checker", content=body, headers=headers), 204)
        review = checked(client.get(f"{path}/review", headers=student))
        reviews.append(review.json())

    first, second = reviews
    if first != second or second["mark"] != 9:
        raise RuntimeError("после двух вебхуков должна остаться одна оценка 9")
    submission = checked(client.get(path, headers=student)).json()
    if submission["status"] != "COMPLETED" or submission["review_id"] != second["id"]:
        raise RuntimeError("проверка не завершена или оценка не привязана к сдаче")
    print(
        f"вебхук 204, повтор 204, сдача {submission['status']}, одна оценка {second['mark']:g}",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--without-cache", action="store_true")
    parser.add_argument("--wait", default=30, type=float)
    args = parser.parse_args()
    settings = get_settings()
    cache_enabled = settings.cache.ttl > 0 and not args.without_cache

    with httpx.Client(base_url=args.url, timeout=5, trust_env=False) as client:
        health = checked(client.get("/service/"))
        if health.json() != {"healthy": True}:
            raise RuntimeError("сервис вернул неожиданный ответ на проверку запуска")
        print("сервис 200, healthy=true", flush=True)
        task, student = prepare_assignment(client, settings, cache_enabled)
        path, submission_id = submit_for_check(client, task, student, args.wait)
        receive_result(client, path, submission_id, student, settings)


if __name__ == "__main__":
    main()
