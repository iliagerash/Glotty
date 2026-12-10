from fastapi.testclient import TestClient
from typer.testing import CliRunner

from glotty import __version__
from glotty.api.app import app
from glotty.cli import app as cli
from glotty.config import Settings


def test_health_without_database(monkeypatch):
    monkeypatch.setattr("glotty.api.app.settings", lambda: Settings(DATABASE_URL=None))
    res = TestClient(app).get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "version": __version__, "database": "not configured"}


def test_health_reports_unreachable_database(monkeypatch):
    monkeypatch.setattr("glotty.api.app.settings", lambda: Settings(DATABASE_URL="postgresql+psycopg://x@db.invalid/x"))

    def fail():
        raise OSError("unreachable")

    monkeypatch.setattr("glotty.api.app.db.ping", fail)
    assert TestClient(app).get("/health").json()["database"] == "error"


def test_default_data_dir_is_the_repository_data():
    s = Settings()
    assert (s.data_dir / "languages" / "es" / "language.json").is_file()
    assert (s.prompts_dir / "evaluator").is_dir()


def test_cli_version():
    res = CliRunner().invoke(cli, ["version"])
    assert res.exit_code == 0
    assert res.output.strip() == __version__


def test_plain_postgres_urls_get_the_psycopg_driver():
    from glotty.db import sqlalchemy_url

    assert sqlalchemy_url("postgresql://u:p@h:5432/d") == "postgresql+psycopg://u:p@h:5432/d"
    assert sqlalchemy_url("postgres://u@h/d") == "postgresql+psycopg://u@h/d"
    assert sqlalchemy_url("postgresql+psycopg://u@h/d") == "postgresql+psycopg://u@h/d"
