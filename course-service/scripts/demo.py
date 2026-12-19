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


def checked(response: httpx.Response, status: int, step: str) -> httpx.Response:
    if response.status_code != status:
        raise RuntimeError(
            f"{step}: ждали {status}, получили {response.status_code}: {response.text}"
        )
    return response


def auth(settings: Settings, user: UUID, role: Role) -> dict[str, str]:
    secret = settings.auth.secret.get_secret_value()
    if len(secret.encode()) < 32:
        raise RuntimeError("укажи AUTH__SECRET длиной не менее 32 байт")
    token = jwt.encode(
        {
            "sub": str(user),
            "role": role,
            "iss": settings.auth.issuer,
            "aud": settings.auth.audience,
            "exp": int(time()) + 300,
        },
        secret,
        algorithm="HS256",
    )
    return {"Authorization": f"Bearer {token}"}


def with_key(headers: dict[str, str]) -> dict[str, str]:
    return {**headers, "Idempotency-Key": str(uuid4())}


def prepare_assignment(
    client: httpx.Client, settings: Settings, cache_enabled: bool
) -> tuple[str, dict[str, str]]:
    teacher = next(
        (key for key, user in settings.users.items() if user.role == "professor"), None
    )
    student = next(
        (key for key, user in settings.users.items() if user.role == "student"), None
    )
    if teacher is None or student is None:
        raise RuntimeError("укажи одного преподавателя и одного студента в USERS")
    admin_headers = auth(settings, uuid4(), "admin")
    student_headers = auth(settings, student, "student")

    path = "/api/v1/courses"
    checked(client.get(path), 401, "запрос без токена")
    payload = {
        "title": f"курс для защиты {uuid4().hex[:8]}",
        "description": "демонстрация приёма и проверки решения студента",
        "teacher_id": str(teacher),
        "status": "ACTIVE",
    }
    checked(
        client.post(path, json=payload, headers=with_key(student_headers)),
        403,
        "создание курса от студента",
    )
    course = checked(
        client.post(path, json=payload, headers=with_key(admin_headers)),
        201,
        "создание курса",
    ).json()
    course_path = f"{path}/{course['id']}"
    first = checked(
        client.get(path, headers=admin_headers), 200, "первое чтение курсов"
    )
    second = checked(
        client.get(path, headers=admin_headers), 200, "повторное чтение курсов"
    )
    if first.json() != second.json():
        raise RuntimeError("два чтения одного списка вернули разные данные")

    title = payload["title"] + " обновлён"
    checked(
        client.patch(course_path, json={"title": title}, headers=admin_headers),
        200,
        "изменение курса",
    )
    updated = checked(
        client.get(path, headers=admin_headers), 200, "чтение после изменения"
    )
    if not any(
        item["id"] == course["id"] and item["title"] == title
        for item in updated.json()["data"]
    ):
        raise RuntimeError("в списке отсутствует обновлённое название курса")

    cache_results = [
        result.headers.get("X-Cache") for result in (first, second, updated)
    ]
    expected_cache = ["MISS", "HIT", "MISS"] if cache_enabled else ["BYPASS"] * 3
    if cache_results != expected_cache:
        raise RuntimeError(f"кеш: ждали {expected_cache}, получили {cache_results}")

    print("без токена 401, создание курса студентом 403", flush=True)
    print(f"кеш списка курсов — {' → '.join(cache_results)}", flush=True)

    checked(
        client.post(
            f"{course_path}/students/{student}", headers=with_key(admin_headers)
        ),
        201,
        "зачисление студента",
    )
    today = datetime.now(settings.timezone).date()
    task = checked(
        client.post(
            "/api/v1/assignments",
            headers=with_key(auth(settings, teacher, "professor")),
            json={
                "course_id": course["id"],
                "title": "демонстрационное задание",
                "description": "отправить решение на асинхронную проверку",
                "date_start": today.isoformat(),
                "date_end": (today + timedelta(days=1)).isoformat(),
            },
        ),
        201,
        "создание задания",
    ).json()
    return str(task["id"]), student_headers


def submit_for_check(
    client: httpx.Client, task: str, headers: dict[str, str], timeout: float
) -> tuple[str, str]:
    payload = {
        "assignment_id": task,
        "repository_url": "https://example.org/student-solution",
    }
    path = "/api/v1/submissions"
    post_headers = with_key(headers)
    first = checked(
        client.post(path, json=payload, headers=post_headers), 201, "приём сдачи"
    )
    second = checked(
        client.post(path, json=payload, headers=post_headers), 201, "повтор сдачи"
    )
    if (
        first.json() != second.json()
        or first.headers["Location"] != second.headers["Location"]
    ):
        raise RuntimeError("повторный POST изменил сохранённый ответ")
    item_path = first.headers["Location"]
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        state = checked(
            client.get(item_path, headers=headers), 200, "чтение сдачи"
        ).json()["status"]
        if state == "PROCESSING":
            print(
                f"сдача 201, повтор вернул тот же id {first.json()['id']} — PROCESSING",
                flush=True,
            )
            return item_path, str(first.json()["id"])
        if state != "SUBMITTED":
            raise RuntimeError(f"неожиданное состояние сдачи: {state}")
        sleep(1)
    raise RuntimeError("за отведённое время фоновая проверка не началась")


def receive_result(
    client: httpx.Client,
    item_path: str,
    submission_id: str,
    headers: dict[str, str],
    settings: Settings,
) -> None:
    secret = settings.webhook.secret.get_secret_value().encode()
    if len(secret) < 32:
        raise RuntimeError("укажи WEBHOOK__SECRET длиной не менее 32 байт")
    body = json.dumps(
        {
            "event_id": str(uuid4()),
            "submission_id": submission_id,
            "status": "COMPLETED",
            "review": {
                "feedback": "демонстрация завершена",
                "mark": 9,
                "status": "PASSED",
            },
        },
        ensure_ascii=False,
    ).encode()
    timestamp = str(int(time()))
    signed_headers = {
        "Content-Type": "application/json",
        "X-Timestamp": timestamp,
        "X-Signature": sign_webhook(secret, timestamp, body),
    }
    webhook_path = "/webhooks/checker"
    checked(
        client.post(webhook_path, content=body, headers=signed_headers), 204, "вебхук"
    )
    review_path = f"{item_path}/review"
    before = checked(
        client.get(review_path, headers=headers), 200, "чтение оценки"
    ).json()
    checked(
        client.post(webhook_path, content=body, headers=signed_headers),
        204,
        "повтор вебхука",
    )
    after = checked(
        client.get(review_path, headers=headers), 200, "чтение оценки после повтора"
    ).json()
    submission = checked(
        client.get(item_path, headers=headers), 200, "чтение результата"
    ).json()
    if (
        before != after
        or after["mark"] != 9
        or submission["status"] != "COMPLETED"
        or submission["review_id"] != after["id"]
    ):
        raise RuntimeError("сдача или оценка не совпала с ожидаемым результатом")
    print(
        f"вебхук 204, повтор 204, сдача {submission['status']}, одна оценка {after['mark']:g}",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--without-cache", action="store_true")
    parser.add_argument("--wait", default=30, type=float)
    args = parser.parse_args()
    settings = get_settings()
    with httpx.Client(base_url=args.url, timeout=5, trust_env=False) as client:
        health = checked(client.get("/service/"), 200, "Healthcheck")
        if health.json() != {"healthy": True}:
            raise RuntimeError("сервис вернул неожиданный ответ на проверку запуска")
        print("сервис 200, healthy=true", flush=True)
        task, headers = prepare_assignment(client, settings, not args.without_cache)
        path, submission_id = submit_for_check(client, task, headers, args.wait)
        receive_result(client, path, submission_id, headers, settings)


if __name__ == "__main__":
    main()
