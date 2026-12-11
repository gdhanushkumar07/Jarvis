from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from jarvis.core.discovery import Runtime
from jarvis.core.scheduler import Background
from jarvis.integrations.telegram_bot import OwnerBot


@asynccontextmanager
async def lifespan(app):
    rt = Runtime(Path.cwd())
    service = Background(rt, OwnerBot(rt))
    service.start()
    try:
        yield
    finally:
        await service.stop()
        rt.close()


app = FastAPI(title="JARVIS", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok", "phase": 1}
