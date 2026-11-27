"""Сохранение попыток и результатов проверки."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from sqlalchemy.sql.functions import count as sql_count

from generated.models import Review, Submission
from src.db import models as db


@dataclass
class Submissions:
    """Сдачи и подсчёт попыток."""

    session: AsyncSession

    async def get(self, submission_id: UUID) -> Submission | None:
        """Загрузить сдачу и идентификатор проверки одним запросом."""
        query = (
            select(db.Submission)
            .options(joinedload(db.Submission.review).load_only(db.Review.id))
            .where(db.Submission.id == submission_id)
        )
        row = await self.session.scalar(query)
        return Submission.model_validate(row, from_attributes=True) if row else None

    async def save(self, submission: Submission) -> None:
        """Ссылка на проверку хранится на стороне reviews."""
        fields = submission.model_dump(exclude={"review_id"})
        fields["repository_url"] = str(submission.repository_url)
        if submission.artifacts_url is not None:
            fields["artifacts_url"] = str(submission.artifacts_url)
        await self.session.merge(db.Submission(**fields))

    async def attempts(self, assignment_id: UUID, student_id: UUID) -> int:
        """Сколько попыток уже использовал студент."""
        query = select(sql_count(db.Submission.id)).where(
            db.Submission.assignment_id == assignment_id,
            db.Submission.student_id == student_id,
        )
        return await self.session.scalar(query) or 0

    async def max_attempts(self, assignment_id: UUID) -> int:
        """Найти максимум использованных попыток среди всех студентов."""
        count = sql_count(db.Submission.id)
        query = (
            select(count)
            .where(db.Submission.assignment_id == assignment_id)
            .group_by(db.Submission.student_id)
            .order_by(count.desc())
            .limit(1)
        )
        return await self.session.scalar(query) or 0


@dataclass
class Reviews:
    """Автоматические и ручные проверки."""

    session: AsyncSession

    async def get(self, submission_id: UUID) -> Review | None:
        """Прочитать проверку по идентификатору сдачи."""
        query = select(db.Review).where(db.Review.submission_id == submission_id)
        row = await self.session.scalar(query)
        return Review.model_validate(row, from_attributes=True) if row else None

    async def save(self, review: Review) -> None:
        """Записать результат и проверить связь со сдачей."""
        await self.session.merge(db.Review(**review.model_dump()))
        await self.session.flush()
