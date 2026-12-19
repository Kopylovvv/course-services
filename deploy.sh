#!/bin/sh
set -e

demo=false
for option in "$@"; do
    case "$option" in
        --build) docker compose build course-service ;;
        --demo) demo=true ;;
    esac
done

docker compose up --wait

if [ "$demo" = true ]; then
    docker compose exec -T course-service python -m scripts.demo
fi
