"""Записи для повторной отправки и идемпотентного ответа."""

from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.ports import Event, Receipt, Replay, Scope
from src.db import models as db


@dataclass
class Replays:
    """Снимки ответов до истечения ключей идемпотентности."""

    session: AsyncSession

    async def find(self, scope: Scope, at: datetime) -> Replay | None:
        """Удалить устаревшие ключи перед поиском совпадения."""
        await self.session.execute(delete(db.Replay).where(db.Replay.expires <= at))
        row = await self.session.get(db.Replay, scope)
        if row is None:
            return None
        return Replay(row.payload, row.response, row.expires)

    async def save(self, scope: Scope, replay: Replay) -> None:
        """Связать ответ с пользователем, операцией и ключом."""
        user_id, operation, key = scope
        self.session.add(
            db.Replay(user_id=user_id, operation=operation, key=key, **asdict(replay))
        )


@dataclass
class Outbox:
    """Очередь отправки сдач на проверку."""

    session: AsyncSession

    async def save(self, event: Event) -> None:
        """Добавить запись или обновить время начала обработки."""
        row = db.Outbox(**asdict(event))
        await self.session.merge(row)

    async def get(self, submission_id: UUID) -> Event | None:
        """Прочитать состояние отправки конкретной сдачи."""
        row = await self.session.get(db.Outbox, submission_id)
        if row is None:
            return None
        return Event(row.submission_id, row.request_id, row.claimed_at)

    async def pending(self, before: datetime) -> list[UUID]:
        """Выбрать новые записи и задания с истёкшей арендой."""
        claim = db.Outbox.claimed_at
        query = select(db.Outbox.submission_id).where(
            or_(claim.is_(None), claim < before)
        )
        return list(await self.session.scalars(query))

    async def remove(self, submission_id: UUID) -> None:
        """Удалить обработанную запись из очереди."""
        query = delete(db.Outbox).where(db.Outbox.submission_id == submission_id)
        await self.session.execute(query)


@dataclass
class Inbox:
    """События, на которые сервис уже ответил подтверждением."""

    session: AsyncSession

    async def get(self, event_id: UUID) -> Receipt | None:
        """Проверить повторную доставку, в том числе после перезапуска."""
        row = await self.session.get(db.Inbox, event_id)
        if row is None:
            return None
        return Receipt(row.event_id, row.submission_id, row.digest, row.received_at)

    async def add(self, receipt: Receipt) -> None:
        """Записать идентификатор и отпечаток события в текущей транзакции."""
        self.session.add(db.Inbox(**asdict(receipt)))
        await self.session.flush()
