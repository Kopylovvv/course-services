"""Отправка подписанного уведомления в локальный course-service."""

import argparse
import json
from pathlib import Path
from time import time

import httpx

from src.core.config import WebhookSettings, get_settings
from src.web.signature import sign_webhook

URL = "http://127.0.0.1:8888/webhooks/checker"


def send(body: bytes, settings: WebhookSettings) -> httpx.Response:
    """Подписать уведомление и передать его локальному серверу."""
    secret = settings.secret.get_secret_value().encode()
    if len(secret) < 32:
        raise SystemExit("Укажите WEBHOOK__SECRET длиной от 32 байт в .env")
    timestamp = str(int(time()))
    headers = {
        "Content-Type": "application/json",
        "X-Timestamp": timestamp,
        "X-Signature": sign_webhook(secret, timestamp, body),
    }
    return httpx.post(URL, content=body, headers=headers, trust_env=False)


def main() -> None:
    """Отправить JSON из файла без изменения пробелов и переводов строк."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, help="Файл с уведомлением в формате JSON")
    args = parser.parse_args()
    try:
        body = args.file.read_bytes()
        json.loads(body.decode("utf-8"))
    except (OSError, ValueError) as exc:
        parser.error(f"Не удалось прочитать JSON из файла. {exc}")

    try:
        response = send(body, get_settings().webhook)
    except httpx.HTTPError as exc:
        raise SystemExit(f"Не удалось отправить уведомление. {exc}") from exc
    print(response.status_code, response.text)
    if not response.is_success:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
