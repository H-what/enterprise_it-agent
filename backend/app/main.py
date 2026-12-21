"""FastAPI 应用入口。"""

from contextlib import asynccontextmanager
from threading import Event, Thread

from fastapi import FastAPI

from app.api import auth, chat, conversations, documents, health, tickets
from app.core.config import settings
from app.core.logging import setup_logging
from app.services.recovery import recovery_loop


@asynccontextmanager
async def lifespan(app):
    stop = Event()
    worker = Thread(target=recovery_loop, args=(stop,), daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join(timeout=1)


def create_app() -> FastAPI:
    setup_logging(settings.log_level)
    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.include_router(auth.router)
    app.include_router(conversations.router)
    app.include_router(health.router)
    app.include_router(chat.router)
    app.include_router(documents.router)
    app.include_router(tickets.router)
    return app


app = create_app()
