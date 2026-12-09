"""Точка запуска приложения."""

import logging.config

import yaml

from src.core.config import get_settings
from src.web.app import create_app
from src.web.assignments import router as assignments_router
from src.web.courses import router as courses_router
from src.web.lifespans import lifespan_app
from src.web.routers import service_router
from src.web.submissions import router as submissions_router
from src.web.webhooks import router as webhooks_router

if __name__ == "src.main":
    with open("log-config.yaml", encoding="UTF-8") as f:
        log_config = yaml.safe_load(f)
        logging.config.dictConfig(log_config)
    settings = get_settings()
    routers = (
        service_router,
        courses_router,
        assignments_router,
        submissions_router,
        webhooks_router,
    )
    app = create_app(settings, routers, lifespan=lifespan_app)
