# course-services

Учебный проект системы управления курсами, заданиями, сдачами и проверками кода.
Лабораторная работа № 1 создаёт основу backend-приложения: структуру проекта,
настройки, служебный HTTP-маршрут, логирование, тесты и проверки качества.

## Сервисы и архитектура

- **course-service** — курсы, задания, сдачи и оценки; запуск проверок кода и анализа
  сходства. Реализованы HTTP API и отправка сдач на проверку.
- **bff** — взаимодействие с клиентами, сессии и адаптация API. Пока каталог-заготовка.
- **code-coordinator** — получение кода, запуск проверок и сбор результатов.
  Пока каталог-заготовка.
- **plagiarism-service** — анализ сходства снимков кода. Пока каталог-заготовка.

По архитектуре предполагаются PostgreSQL, Keycloak, Kafka и хранилища материалов,
снимков кода и результатов. Их интеграции в лабораторной № 1 ещё не реализованы.

## Окружение

Нужны Git, Python 3.14+ и uv. В методичке указана версия uv 0.12.17.
Версии библиотек закреплены в `pyproject.toml` и `uv.lock`.

Все команды ниже выполняются из каталога `course-service`:

```bash
cd course-service
python3 -m venv .tools/uv-0.12.17
.tools/uv-0.12.17/bin/python -m pip install uv==0.12.17
export PATH="$PWD/.tools/uv-0.12.17/bin:$PATH"
uv --version
uv sync --locked --group dev
cp .env.example .env
```

Версия uv устанавливается локально в игнорируемую папку `.tools`, без замены
глобального инструмента. В новом терминале снова добавьте её каталог в `PATH`
командой `export` выше.

Группа `dev` включает группы `test` и `lint`, поэтому зависимости для тестирования
и анализа устанавливаются вместе с окружением разработки.

## Настройки

Файл `.env` содержит локальные настройки и исключён из Git. Для воспроизводимого
запуска в репозиторий включён `.env.example` без секретов.

```dotenv
APP__TITLE="Course service"
APP__DESCRIPTION="Course service description"
APP__SUMMARY="Course service summary"
APP__VERSION="0.1.0"
APP__DEBUG=false
```

`BaseSettings` загружает значения, а `env_nested_delimiter="__"` связывает
`APP__TITLE` с полем `settings.app.title`. Поле `app` обязательно: при отсутствии
данных для него запуск завершится ошибкой валидации. Значения остальных полей
вложенной модели могут браться по умолчанию.

При стандартных источниках явно переданные аргументы имеют приоритет перед
окружением процесса, затем идёт `.env`, а затем значения по умолчанию.
Настройки кешируются функцией `get_settings`; после изменения конфигурации
работающий процесс следует перезапустить.

## Локальный запуск

```bash
uv run uvicorn src.main:app \
  --host 127.0.0.1 \
  --port 8888 \
  --env-file .env \
  --workers 1 \
  --log-level info \
  --no-access-log \
  --log-config log-config.yaml
```

`src.main:app` указывает модуль и объект FastAPI. Сервер Uvicorn принимает
HTTP-запросы и передаёт их приложению. Для остановки нажмите Ctrl+C.

Для автоматического перезапуска при изменении Python-файлов можно добавить
`--reload` и убрать `--workers`. Эти режимы совместно не используются.
Для эксперимента с портом замените `--port 8888` на `--port 8889` и обновите адрес
в браузере или Postman.

## Проверка API

| Метод и путь | Результат |
|---|---|
| `GET /` | 404, `{"detail": "Not Found"}` |
| `GET /service/` | 200, `{"healthy": true}` |
| `GET /service` | 307 на `/service/`, затем 200 при следовании перенаправлению |
| `GET /docs` | 200, HTML-страница Swagger UI |
| `GET /openapi.json` | 200, описание API в JSON, OpenAPI 3.1.0 |

Откройте `http://127.0.0.1:8888/service/`, `/docs` и `/openapi.json` в браузере.
Повторите GET-запросы в Postman и сравните статус, Content-Type и тело ответа.
Браузер отображает HTML как страницу, а клиент API позволяет рассмотреть
HTTP-ответ. Для сравнения 307 и 200 отключите автоматическое следование
перенаправлениям в клиенте API.

## Тесты

```bash
uv run pytest
```

Пять тестовых случаев проверяют служебный маршрут, отсутствие корневого маршрута,
OpenAPI, Swagger UI и создание приложения через `src.main`.
Фикстуры в `tests/conftest.py` подготавливают настройки, приложение и TestClient.
Контекстный менеджер TestClient выполняет запуск и завершение жизненного цикла.
Отдельный сервер Uvicorn для этих тестов не требуется.

Включено покрытие строк и ветвлений; минимальный порог — 80%.

## Проверки качества

```bash
uv run pylint src --rcfile pyproject.toml
uv run mypy src --config-file pyproject.toml
uv run ruff check src --config pyproject.toml
uv run black --check --verbose src tests
uv run isort src tests --check
uv run radon hal src
uv run radon cc src -s
uv run radon mi src -s
```

Pylint и Ruff проверяют код, mypy — аннотации типов, Black форматирует код,
isort упорядочивает импорты, Radon рассчитывает метрики сложности.
Mypy использует плагин Pydantic и пакет `types-PyYAML`.

Для автоматического исправления форматирования:

```bash
uv run ruff check src tests --fix
uv run isort src tests
uv run black src tests
```

## Структура первой лабораторной

```text
course-service/
├── .env.example
├── log-config.yaml
├── pyproject.toml
├── uv.lock
├── src/
│   ├── __init__.py
│   ├── main.py
│   ├── core/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   └── services.py
│   └── web/
│       ├── __init__.py
│       ├── app.py
│       ├── lifespans.py
│       ├── routers.py
│       └── schemas.py
└── tests/
    ├── __init__.py
    ├── conftest.py
    └── test_app.py
```

Локальный `.env` создаётся из `.env.example` и не попадает в репозиторий.

## Лабораторная работа № 2: HTTP и REST API

В `course-service/openapi.yaml` описаны курсы, задания, сдачи и проверки:
адреса запросов, схемы данных, права доступа, пагинация и ошибки.
Описание сервиса, основные правила и таблица кодов ответов находятся в начале файла.
Примеры запросов собраны в `course-service/requests.http`.

Команды выполняются из каталога `course-service`.

Проверка спецификации и тесты:

```bash
uv sync --locked --group dev
uv run --locked openapi-spec-validator openapi.yaml
uv run --locked pytest
```

Генерация моделей Pydantic v2 и обработчиков FastAPI:

```bash
uv run --locked python scripts/generate_api.py
```

Скрипт запускает `fastapi-codegen` с параметрами `--input openapi.yaml`,
`--output generated` и `--output-model-type pydantic_v2.BaseModel`,
затем форматирует полученные файлы.
Генератор установлен в группе `codegen` и запускается отдельно от анализаторов
из-за несовместимых требований к версии isort.

Запуск сгенерированного приложения:

```bash
uv run --locked uvicorn generated.main:app --host 127.0.0.1 --port 8888
```

Документация доступна по адресу `http://127.0.0.1:8888/docs`.
Полная спецификация хранится в `openapi.yaml`; её можно открыть в Swagger Editor.
В `generated/` находятся модели и заготовки второй лабораторной.

## Лабораторная работа № 3: реализация API

Рабочее приложение запускается через `src.main:app`. Курсы, задания, сдачи и
проверки хранятся в памяти, поэтому сервис запускается с одним worker. При
перезапуске записи сбрасываются. `X-Request-ID` возвращается в ответе и
передаётся сервису проверки. Для повторных POST используется `Idempotency-Key`.

В `.env` задайте `AUTH__SECRET` длиной от 32 байт и заполните `USERS` по примеру.
Токен подписывается HS256 и содержит `sub` (UUID), `role`, `exp`, `iss` и `aud`.
Для локальной проверки можно выпустить токены из каталога `course-service`:

```bash
uv run --locked python - <<'PY'
from time import time
from uuid import uuid4

import jwt

from src.core.config import get_settings

settings = get_settings()
secret = settings.auth.secret.get_secret_value()
assert len(secret.encode()) >= 32, "Заполните AUTH__SECRET в .env"
accounts = {uuid4(): "admin", **{key: user.role for key, user in settings.users.items()}}
for user_id, role in accounts.items():
    claims = dict(sub=str(user_id), role=role, exp=int(time()) + 3600,
                  iss=settings.auth.issuer, aud=settings.auth.audience)
    print(role, jwt.encode(claims, secret, algorithm="HS256"))
PY
```

При приёме сдачи сервис сразу возвращает `201` со статусом `SUBMITTED`.
Затем он отправляет JSON с `submission_id` и `repository_url` на `CHECKER__URL`.
Проверяющий сервис возвращает JSON с необязательными `review` (`feedback`,
`mark`, `status`) и `artifacts_url`. Настройки `CHECKER__TIMEOUT` и
`CHECKER__CONCURRENCY` задают таймаут в секундах и лимит одновременных вызовов.
При сбое проверки сдача получает статус `FAILED`.

`uv run --locked pytest` проверяет все операции API. Для проверки лимита и
таймаута отдельно: `uv run --locked pytest -k checker`.

## Лабораторная работа № 4. Архитектура приложения

### ADR 1. Где проверять правила и начинать транзакцию

**Решение принято.** В третьей работе обработчик POST сам считал попытки,
сохранял сдачу и запускал проверку. Если процесс останавливался между записью
и запуском, восстановить список неотправленных сдач было трудно.

MVC подходит для разделения представления и контроллера. MVP и MVVM помогают
управлять состоянием интерфейса, которого у HTTP-сервиса нет. Обычные слои
разделяют обработчики, логику и хранение, но сами по себе не задают, кто
определяет интерфейс хранилища. Взяли из гексагональной архитектуры порты
и адаптеры, а из Clean Architecture — разделение сценариев и инфраструктуры.

- В `src/web` FastAPI разбирает запрос, проверяет токен и формирует HTTP-ответ.
- В `src/application` сценарии проверяют права, сроки и число попыток.
  Интерфейсы хранилищ описаны через `Protocol` в `ports.py`.
- В `src/infrastructure/memory.py` транзакция работает с копией данных под
  блокировкой. При исключении копия отбрасывается. Для больших объёмов такая
  схема слишком затратна, зато тестам не нужен сервер БД.

Из GoF здесь пригодился Adapter. Клиент `Checker` переводит ответ внешнего
сервиса в `CheckResult` или ошибку `CheckFailed`. В тестах на его место
можно передать объект с тем же методом `check`.

### Что происходит при сдаче

Сценарий открывает Unit of Work через `async with db()`. В эту транзакцию
входят сдача, ответ для повторного POST и событие в очереди (Transactional
Outbox). Ошибка в любой записи отменяет все три изменения.

Диспетчер отмечает начало обработки, закрывает транзакцию и отправляет запрос.
Следующей транзакцией сохраняет результат и удаляет событие. Если диспетчер
прервался, очередь проверяется каждые `CHECKER__POLL_INTERVAL` секунд.
Событие снова доступно после `CHECKER__LEASE` секунд. Повторная отправка
возможна, поэтому ключ запроса к проверяющему сервису совпадает с UUID сдачи.
В памяти очередь живёт до остановки процесса.

Тесты `uv run pytest tests/test_use_cases.py --no-cov` воспроизводят ошибку
при добавлении события и прерывание обработки после захвата события.
