"""обработка транзакционной очереди в отдельном воркере Celery"""

from asyncio import Runner
from functools import lru_cache

from celery import Celery, signals  # type: ignore[import-untyped]
from httpx import AsyncClient
from sqlalchemy.exc import OperationalError

from src.application.checks import Dispatcher
from src.core.checker import Checker
from src.core.config import Settings, get_settings
from src.db.database import SqlDatabase

TASK_NAME = "course_service.process_outbox"


def create_celery(config: Settings) -> Celery:
    """настроить брокер и периодический подбор исходящих задач"""
    app = Celery("course_service", broker=config.celery.broker_url or "memory://")
    interval = config.checker.poll_interval
    app.conf.update(
        accept_content=["json"],
        task_serializer="json",
        task_ignore_result=True,
        worker_prefetch_multiplier=1,
        beat_schedule={
            "process-outbox": {
                "task": TASK_NAME,
                "schedule": interval,
                "options": {"expires": interval},
            }
        },
    )
    return app


celery_app = create_celery(get_settings())


class Worker:
    """общие ресурсы одного процесса Celery"""

    def __init__(self, config: Settings) -> None:
        self.loop = Runner()
        self.database = SqlDatabase(config.database_url)
        self.client = AsyncClient(timeout=None, trust_env=False)
        self.dispatcher = Dispatcher(
            self.database,
            Checker(self.client, config.checker),
            config.checker.lease,
        )

    def process(self) -> None:
        self.loop.run(self.dispatcher.recover())

    async def _close(self) -> None:
        try:
            await self.client.aclose()
        finally:
            await self.database.close()

    def close(self) -> None:
        try:
            self.loop.run(self._close())
        finally:
            self.loop.close()


@lru_cache(maxsize=1)
def active_worker() -> Worker:
    config = get_settings()
    if not config.database_url:
        raise ValueError("Для воркера Celery требуется DATABASE_URL")
    return Worker(config)


def close_worker(**_context: object) -> None:
    if active_worker.cache_info().currsize:  # pylint: disable=too-many-function-args
        try:
            active_worker().close()
        finally:
            active_worker.cache_clear()


signals.worker_shutdown.connect(close_worker)
signals.worker_process_shutdown.connect(close_worker)


@celery_app.task(  # type: ignore[untyped-decorator]
    name=TASK_NAME,
    acks_late=True,
    autoretry_for=(OperationalError, OSError),
    max_retries=3,
    retry_backoff=True,
    retry_backoff_max=10,
)
def process_outbox() -> None:
    active_worker().process()
