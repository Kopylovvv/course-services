# syntax=docker/dockerfile:1
FROM python:3.14-slim AS builder

ARG UV_VERSION=0.14.0
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy
WORKDIR /app

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install "uv==${UV_VERSION}"
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

FROM python:3.14-slim AS runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

RUN groupadd --gid 10001 course && \
    useradd --uid 10001 --gid course --no-create-home course
COPY --from=builder /app/.venv ./.venv
COPY alembic.ini log-config.yaml ./
COPY generated ./generated
COPY migrations ./migrations
COPY scripts ./scripts
COPY src ./src

USER course
EXPOSE 8000
CMD ["uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "8000"]
