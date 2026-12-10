"""POST /v1/detect, with a detector whose models are fakes (glotty.detect is tested in test_detect)."""

import pytest
from fastapi.testclient import TestClient
from test_detect import SENTENCE, FakeScorer

from glotty import db as database
from glotty.api.app import app
from glotty.api.detect import get_detector
from glotty.auth import email as mail
from glotty.config import settings
from glotty.detect import Detector
from glotty.detect.rule import BETO, QWEN

pytestmark = pytest.mark.db


class FakeDetector(Detector):
    """The real rule and pairs, fake model scores, and the test sentence's tokens for any response."""

    def detect(self, response: str, concept: str):
        return self.detect_tokens(SENTENCE, concept)


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setenv("GLOTTY_JWT_SECRET", "test-secret-" + "x" * 40)
    monkeypatch.setenv("GLOTTY_EMAIL_BACKEND", "console")
    monkeypatch.setattr(mail, "send", lambda m: None)
    settings.cache_clear()
    fake = FakeDetector("es")
    original, era, llovio = (
        "Fue una noche. Llovía para horas.",
        "Era una noche. Llovía para horas.",
        "Fue una noche. Llovió para horas.",
    )
    fake._scorers[QWEN] = FakeScorer({original: -50.0, era: -45.0, llovio: -40.0})
    fake._scorers[BETO] = FakeScorer(
        {original: -60.0, era: -56.0, llovio: -61.0, "Fue una noche. Llovía por horas.": -55.0}
    )
    app.dependency_overrides[database.get_session] = lambda: db
    app.dependency_overrides[get_detector] = lambda: lambda language: fake
    yield TestClient(app, base_url="https://testserver")
    app.dependency_overrides.clear()
    settings.cache_clear()


def signed_in(client) -> dict:
    token = client.post(
        "/v1/auth/register", json={"email": "ana@example.com", "password": "correct horse battery"}
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_detect_needs_a_signed_in_user(client):
    assert client.post("/v1/detect", json={"response": "Fue una noche.", "concept": "pret_imp"}).status_code == 401


def test_detect_returns_the_flag_and_every_form(client):
    r = client.post(
        "/v1/detect",
        json={"response": "Fue una noche. Llovía para horas.", "concept": "pret_imp"},
        headers=signed_in(client),
    )
    assert r.status_code == 200
    body = r.json()
    assert body["evaluation"] == "incorrect" and body["rule_version"] == "lm-rule/v1"
    assert (body["flag"]["form"], body["flag"]["alternative"]) == ("Fue", "Era")
    assert body["flag"]["margins"] == {QWEN.slug: 5.0, BETO.slug: 4.0}
    assert [f["flagged"] for f in body["forms"]] == [True, False]


def test_detect_rejects_an_unknown_concept_or_language(client):
    headers = signed_in(client)
    assert (
        client.post("/v1/detect", json={"response": "Hola.", "concept": "subjunctive"}, headers=headers).status_code
        == 422
    )
    assert client.post("/v1/detect", json={"response": "", "concept": "pret_imp"}, headers=headers).status_code == 422
