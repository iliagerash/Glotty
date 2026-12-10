"""
The HTTP API. Run with:

    uv run uvicorn glotty.api.app:app --reload
"""

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from glotty import __version__, db
from glotty.api.detect import detector_for
from glotty.api.detect import router as detect_router
from glotty.api.items import router as items_router
from glotty.auth.routes import router as auth_router
from glotty.config import settings


@asynccontextmanager
async def lifespan(_: FastAPI):
    # GLOTTY_DETECTOR_PRELOAD: load the models in the background at startup, not on the first request.
    if settings().detector_preload:
        threading.Thread(target=lambda: detector_for("es").load(), daemon=True).start()
    yield


app = FastAPI(title="Glotty API", version=__version__, lifespan=lifespan)
# Only the web app may call the API from a browser, with its cookie.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings().web_url],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(auth_router)
app.include_router(detect_router)
app.include_router(items_router)


@app.get("/health")
def health() -> dict:
    """Liveness, and whether the database answers. Never exposes configuration values."""
    database = "not configured"
    if settings().database_url:
        try:
            database = "ok" if db.ping() else "error"
        except Exception:
            database = "error"
    return {"status": "ok", "version": __version__, "database": database}
