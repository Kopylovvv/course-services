#!/bin/sh
set -eu

cd "$(dirname "$0")"

build=false
demo=false
for option in "$@"; do
    case "$option" in
        --build) build=true ;;
        --demo) demo=true ;;
        *) echo "запуск: ./deploy.sh [--build] [--demo]" >&2; exit 2 ;;
    esac
done

if ! docker info >/dev/null 2>&1; then
    echo "запусти docker desktop и дождись запуска движка" >&2
    exit 1
fi

if [ ! -e .env ] && [ -z "${COMPOSE_ENV_FILES:-}" ]; then
    db_password=$(openssl rand -hex 32)
    auth_key=$(openssl rand -hex 32)
    webhook_key=$(openssl rand -hex 32)
    (
        umask 077
        set -C
        printf 'POSTGRES_PASSWORD=%s\nAUTH__SECRET=%s\nWEBHOOK__SECRET=%s\n' \
            "$db_password" "$auth_key" "$webhook_key" > .env
    )
    echo "создан локальный .env для compose"
fi

docker compose config --quiet
if [ "$build" = true ]; then
    docker compose build course-service
fi

docker compose up -d --wait --wait-timeout 120
address=$(docker compose port course-service 8000)
printf 'сервис http://%s/service/\nдокументация http://%s/docs\n' "$address" "$address"

if [ "$demo" = true ]; then
    docker compose exec -T course-service sh -c '
        if [ "$CACHE__TTL" = 0 ]; then
            set -- --without-cache
        fi
        exec python -m scripts.demo "$@"
    '
fi
