"""
Settings from the environment (and the repository's .env, shared with the web
app). Only what the backend reads lives here; each phase adds its variables.
Secrets are never logged or returned by the API.
"""

import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/src/glotty/config.py -> the repository root
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    # Postgres, e.g. postgresql+psycopg://glotty_api:…@localhost:5432/glotty. Unset: no database (CLI-only use).
    database_url: str | None = Field(default=None, alias="DATABASE_URL")
    # The role migrations run as (the tables' owner, glotty_owner on the server). Default: DATABASE_URL.
    database_migration_url: str | None = Field(default=None, alias="DATABASE_MIGRATION_URL")
    # Language packs, taxonomy, anchors and corpora; prompts. Default: the repository's folders.
    data_dir: Path = Field(default=REPO_ROOT / "data", alias="GLOTTY_DATA_DIR")
    prompts_dir: Path = Field(default=REPO_ROOT / "prompts", alias="GLOTTY_PROMPTS_DIR")

    # The detector in the API process: device as measured (cpu, float32); preload loads its models at startup.
    detector_device: str = Field(default="cpu", alias="GLOTTY_DETECTOR_DEVICE")
    detector_preload: bool = Field(default=False, alias="GLOTTY_DETECTOR_PRELOAD")

    # Auth (glotty.auth). The signing key for access tokens: a long random string, never in the repo.
    jwt_secret: str | None = Field(default=None, alias="GLOTTY_JWT_SECRET")
    # The web app's origin: links in emails, and the only origin allowed to call the API with cookies.
    web_url: str = Field(default="http://localhost:3000", alias="GLOTTY_WEB_URL")
    # Secure cookies; browsers accept them on http://localhost too, so this stays on in development.
    cookie_secure: bool = Field(default=True, alias="GLOTTY_COOKIE_SECURE")
    # Email: "resend" sends through Resend (RESEND_API_KEY, GLOTTY_EMAIL_FROM); "console" prints
    # the message instead (development only). No default: unset fails when an email is due.
    email_backend: str | None = Field(default=None, alias="GLOTTY_EMAIL_BACKEND")
    resend_api_key: str | None = Field(default=None, alias="RESEND_API_KEY")
    email_from: str | None = Field(default=None, alias="GLOTTY_EMAIL_FROM")


@lru_cache
def settings() -> Settings:
    return Settings()


@lru_cache
def env() -> dict[str, str]:
    """
    The repository's .env overlaid with the process environment (which wins).
    Model routing and provider keys are read from here, so callers and tests
    can pass their own mapping instead.
    """
    from dotenv import dotenv_values

    values = {k: v for k, v in dotenv_values(REPO_ROOT / ".env").items() if v is not None}
    return values | dict(os.environ)
