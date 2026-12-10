"""Auth: one test per rule in the plan's Auth design (Backend split section)."""

import uuid
from datetime import timedelta

import jwt
import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from glotty import db as database
from glotty.api.app import app
from glotty.auth import email as mail
from glotty.auth import security
from glotty.auth.ratelimit import LOGIN_PER_ACCOUNT, limiter
from glotty.config import settings
from glotty.models import OneTimeToken, RefreshToken, User

pytestmark = pytest.mark.db
SECRET = "test-secret-" + "x" * 40
PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("GLOTTY_JWT_SECRET", SECRET)
    monkeypatch.setenv("GLOTTY_EMAIL_BACKEND", "console")
    settings.cache_clear()
    limiter.reset()
    yield
    settings.cache_clear()


@pytest.fixture
def outbox(monkeypatch) -> list[mail.Email]:
    sent: list[mail.Email] = []
    monkeypatch.setattr(mail, "send", sent.append)
    return sent


@pytest.fixture
def client(db, outbox) -> TestClient:
    app.dependency_overrides[database.get_session] = lambda: db
    # https, so the client sends the Secure cookie back.
    yield TestClient(app, base_url="https://testserver")
    app.dependency_overrides.clear()


def register(http, email="ana@example.com", password=PASSWORD, **kw):
    return http.post("/v1/auth/register", json={"email": email, "password": password, **kw})


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def link_token(message: mail.Email) -> str:
    return message.text.split("token=")[1].split()[0]


# --- registration and passwords ---------------------------------------------------


def test_register_signs_in_sets_the_refresh_cookie_and_sends_a_verification_link(client, db, outbox):
    r = register(client, name="Ana")
    assert r.status_code == 201
    body = r.json()
    assert body["user"]["email_verified"] is False and body["refresh_token"] is None
    cookie = r.headers["set-cookie"]
    assert "glotty_refresh=" in cookie and "HttpOnly" in cookie and "Secure" in cookie
    assert "SameSite=strict" in cookie and "Path=/v1/auth" in cookie
    assert len(outbox) == 1 and "/verify-email?token=" in outbox[0].text
    user = db.scalar(select(User).where(User.email == "ana@example.com"))
    assert user.password_hash.startswith("$argon2id$")


def test_emails_are_unique_regardless_of_case_and_passwords_have_a_minimum(client):
    assert register(client).status_code == 201
    assert register(client, email="ANA@example.com").status_code == 409
    assert register(client, email="bo@example.com", password="short").status_code == 422


def test_a_wrong_email_and_a_wrong_password_get_the_same_answer(client):
    register(client)
    wrong_password = client.post("/v1/auth/login", json={"email": "ana@example.com", "password": "nope nope nope"})
    unknown = client.post("/v1/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert wrong_password.status_code == unknown.status_code == 401
    assert wrong_password.json() == unknown.json()


def test_a_hash_with_old_parameters_is_replaced_at_sign_in(client, db):
    register(client)
    user = db.scalar(select(User).where(User.email == "ana@example.com"))
    user.password_hash = PasswordHasher(time_cost=1, memory_cost=8192).hash(PASSWORD)
    db.commit()
    old = user.password_hash
    assert client.post("/v1/auth/login", json={"email": "ana@example.com", "password": PASSWORD}).status_code == 200
    db.refresh(user)
    assert user.password_hash != old and not security.needs_rehash(user.password_hash)


def test_login_is_rate_limited_per_account(client):
    register(client)
    attempts = [
        client.post("/v1/auth/login", json={"email": "ana@example.com", "password": "wrong password!"}).status_code
        for _ in range(LOGIN_PER_ACCOUNT[0] + 1)
    ]
    assert attempts[-1] == 429 and set(attempts[:-1]) == {401}


# --- access tokens ----------------------------------------------------------------


def test_the_access_token_identifies_the_user(client):
    token = register(client).json()["access_token"]
    assert client.get("/v1/auth/me", headers=bearer(token)).json()["email"] == "ana@example.com"
    assert client.get("/v1/auth/me").status_code == 401


def test_forged_expired_or_outdated_access_tokens_are_refused(client, db):
    body = register(client).json()
    user_id = body["user"]["id"]
    now = security.now()
    claims = {"sub": user_id, "ver": 0, "typ": "access", "iat": now, "exp": now + timedelta(minutes=5)}
    forged = jwt.encode(claims, "another-secret-" + "y" * 40, algorithm="HS256")
    expired = jwt.encode({**claims, "exp": now - timedelta(seconds=1)}, SECRET, algorithm="HS256")
    other_user = jwt.encode({**claims, "sub": str(uuid.uuid4())}, SECRET, algorithm="HS256")
    not_access = jwt.encode({**claims, "typ": "refresh"}, SECRET, algorithm="HS256")
    unsigned = jwt.encode(claims, None, algorithm="none")
    for token in (forged, expired, other_user, not_access, unsigned):
        assert client.get("/v1/auth/me", headers=bearer(token)).status_code == 401
    # A bumped token version (password change, reset) retires every earlier access token.
    user = db.get(User, uuid.UUID(user_id))
    user.token_version += 1
    db.commit()
    assert client.get("/v1/auth/me", headers=bearer(body["access_token"])).status_code == 401


def test_the_api_ignores_a_user_id_in_the_request(client):
    ana = register(client).json()
    bo = register(client, email="bo@example.com").json()
    r = client.get(f"/v1/auth/me?user_id={bo['user']['id']}", headers=bearer(ana["access_token"]))
    assert r.json()["id"] == ana["user"]["id"]


# --- refresh tokens ---------------------------------------------------------------


def test_refresh_tokens_are_stored_only_as_hashes(client, db):
    token = register(client, client="mobile").json()["refresh_token"]
    stored = db.scalars(select(RefreshToken.token_hash)).all()
    assert token not in stored and security.token_hash(token) in stored


def test_every_refresh_rotates_the_token(client):
    first = register(client, client="mobile").json()["refresh_token"]
    r = client.post("/v1/auth/refresh", json={"refresh_token": first})
    assert r.status_code == 200
    second = r.json()["refresh_token"]
    assert second and second != first
    assert client.post("/v1/auth/refresh", json={"refresh_token": second}).status_code == 200


def test_reusing_a_refresh_token_revokes_its_whole_family(client):
    first = register(client, client="mobile").json()["refresh_token"]
    second = client.post("/v1/auth/refresh", json={"refresh_token": first}).json()["refresh_token"]
    # The old token again: someone has a copy. Both it and the current one stop working.
    assert client.post("/v1/auth/refresh", json={"refresh_token": first}).status_code == 401
    assert client.post("/v1/auth/refresh", json={"refresh_token": second}).status_code == 401


def test_an_expired_refresh_token_is_refused(client, db):
    token = register(client, client="mobile").json()["refresh_token"]
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == security.token_hash(token)))
    row.expires_at = security.now() - timedelta(seconds=1)
    db.commit()
    assert client.post("/v1/auth/refresh", json={"refresh_token": token}).status_code == 401


def test_the_web_refreshes_with_its_cookie(client):
    register(client)
    r = client.post("/v1/auth/refresh", json={})
    assert r.status_code == 200 and r.json()["refresh_token"] is None and "glotty_refresh=" in r.headers["set-cookie"]


def test_logout_revokes_the_session_and_clears_the_cookie(client):
    token = register(client, client="mobile").json()["refresh_token"]
    r = client.post("/v1/auth/logout", json={"refresh_token": token})
    assert r.status_code == 204 and 'glotty_refresh=""' in r.headers["set-cookie"]
    assert client.post("/v1/auth/refresh", json={"refresh_token": token}).status_code == 401


def test_a_password_change_signs_out_every_device(client):
    body = register(client, client="mobile").json()
    change = {"current_password": PASSWORD, "new_password": "a brand new passphrase"}
    assert (
        client.post(
            "/v1/auth/password/change",
            json={**change, "current_password": "wrong one!!"},
            headers=bearer(body["access_token"]),
        ).status_code
        == 403
    )
    assert client.post("/v1/auth/password/change", json=change, headers=bearer(body["access_token"])).status_code == 204
    assert client.get("/v1/auth/me", headers=bearer(body["access_token"])).status_code == 401
    assert client.post("/v1/auth/refresh", json={"refresh_token": body["refresh_token"]}).status_code == 401
    assert (
        client.post(
            "/v1/auth/login", json={"email": "ana@example.com", "password": "a brand new passphrase"}
        ).status_code
        == 200
    )


# --- email links ------------------------------------------------------------------


def test_a_verification_link_works_once(client, outbox):
    register(client)
    token = link_token(outbox[0])
    r = client.post("/v1/auth/email/verify", json={"token": token})
    assert r.status_code == 200 and r.json()["email_verified"] is True
    assert client.post("/v1/auth/email/verify", json={"token": token}).status_code == 400


def test_one_time_tokens_expire_and_are_stored_only_as_hashes(client, db, outbox):
    register(client)
    token = link_token(outbox[0])
    row = db.scalar(select(OneTimeToken))
    assert row.token_hash == security.token_hash(token)
    row.expires_at = security.now() - timedelta(seconds=1)
    db.commit()
    assert client.post("/v1/auth/email/verify", json={"token": token}).status_code == 400


def test_forgot_password_answers_the_same_for_unknown_emails(client, outbox):
    register(client)
    outbox.clear()
    assert client.post("/v1/auth/password/forgot", json={"email": "nobody@example.com"}).status_code == 202
    assert outbox == []
    assert client.post("/v1/auth/password/forgot", json={"email": "ana@example.com"}).status_code == 202
    assert len(outbox) == 1 and "/reset-password?token=" in outbox[0].text


def test_a_password_reset_works_once_and_signs_out_every_device(client, outbox):
    old = register(client, client="mobile").json()
    client.post("/v1/auth/password/forgot", json={"email": "ana@example.com"})
    token = link_token(outbox[-1])
    new = "another fine passphrase"
    assert client.post("/v1/auth/password/reset", json={"token": token, "password": new}).status_code == 204
    assert client.post("/v1/auth/password/reset", json={"token": token, "password": new}).status_code == 400
    assert client.post("/v1/auth/refresh", json={"refresh_token": old["refresh_token"]}).status_code == 401
    assert client.get("/v1/auth/me", headers=bearer(old["access_token"])).status_code == 401
    assert client.post("/v1/auth/login", json={"email": "ana@example.com", "password": new}).status_code == 200


def test_a_new_link_retires_the_previous_one(client, outbox):
    register(client)
    client.post("/v1/auth/password/forgot", json={"email": "ana@example.com"})
    client.post("/v1/auth/password/forgot", json={"email": "ana@example.com"})
    first, second = link_token(outbox[-2]), link_token(outbox[-1])
    assert (
        client.post("/v1/auth/password/reset", json={"token": first, "password": "yet another passphrase"}).status_code
        == 400
    )
    assert (
        client.post("/v1/auth/password/reset", json={"token": second, "password": "yet another passphrase"}).status_code
        == 204
    )


# --- account deletion -------------------------------------------------------------


def _event(db, user_id: uuid.UUID) -> None:
    db.execute(
        text(
            "INSERT INTO events (user_id, session_id, language, l1_languages, concept_ids, activity_type, evaluation,"
            " evaluator_version, eval_path, policy_action, policy_candidates, propensity, is_exploration,"
            " exposure_context, evidence_weight) VALUES (:u, gen_random_uuid(), 'es', '{en}', '{x}', 'cloze',"
            " 'correct', 't', 'sync', 'review', '[]', 1, false, 'drill', 1)"
        ),
        {"u": user_id},
    )


def test_deleting_the_account_erases_the_learners_events(client, db):
    body = register(client).json()
    user_id = uuid.UUID(body["user"]["id"])
    _event(db, user_id)
    db.commit()
    headers = bearer(body["access_token"])
    assert (
        client.request("DELETE", "/v1/auth/me", json={"password": "not my password"}, headers=headers).status_code
        == 403
    )
    assert client.request("DELETE", "/v1/auth/me", json={"password": PASSWORD}, headers=headers).status_code == 204
    assert db.get(User, user_id) is None
    assert db.execute(text("SELECT count(*) FROM events WHERE user_id = :u"), {"u": user_id}).scalar() == 0


def test_events_are_append_only(client, db):
    user_id = uuid.UUID(register(client).json()["user"]["id"])
    _event(db, user_id)
    db.commit()
    for statement in ("UPDATE events SET evaluation = 'incorrect'", "DELETE FROM events"):
        with pytest.raises(Exception, match="append-only"), db.begin_nested():
            db.execute(text(statement))
