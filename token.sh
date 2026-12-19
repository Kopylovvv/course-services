#!/bin/sh

exec docker compose exec -T course-service python - "${1:-admin}" <<'PY'
from sys import argv
from uuid import uuid4

from scripts.demo import auth, user_id
from src.core.config import get_settings

settings = get_settings()
role = argv[1]
uid = uuid4() if role == "admin" else user_id(settings, role)
print(auth(settings, uid, role)["Authorization"].removeprefix("Bearer "))
PY
