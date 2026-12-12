from datetime import UTC, datetime, timedelta

import jwt
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from tests.conftest import PASSWORD

REGISTER = "/api/v1/auth/register"
LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/users/me"
CHANGE_PW = "/api/v1/users/me/password"


async def test_register_returns_profile_without_secrets(client: AsyncClient):
    resp = await client.post(REGISTER, json={"email": "New@Example.com", "password": PASSWORD})
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "new@example.com"  # normalised
    assert {"id", "created_at", "updated_at"} <= body.keys()
    assert "password" not in body and "hashed_password" not in body


async def test_password_is_stored_hashed(client: AsyncClient, db_session: AsyncSession):
    await client.post(REGISTER, json={"email": "a@example.com", "password": PASSWORD})
    user = (await db_session.execute(select(User))).scalar_one()
    assert user.hashed_password != PASSWORD
    assert user.hashed_password.startswith("$argon2id$")


async def test_duplicate_email_rejected_case_insensitively(client: AsyncClient):
    await client.post(REGISTER, json={"email": "dup@example.com", "password": PASSWORD})
    resp = await client.post(REGISTER, json={"email": "DUP@example.com", "password": PASSWORD})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"


async def test_register_validation(client: AsyncClient):
    cases = [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": "a@example.com", "password": "short1"},
        {"email": "a@example.com", "password": "onlyletters"},
        {"email": "a@example.com", "password": "12345678"},
        {"email": "a@example.com"},
        {"email": "a@example.com", "password": PASSWORD, "id": 1},  # unknown field
        {"email": "a@example.com", "password": PASSWORD, "is_admin": True},
    ]
    for payload in cases:
        resp = await client.post(REGISTER, json=payload)
        assert resp.status_code == 422, payload
        assert resp.json()["error"]["code"] == "validation_error"


async def test_login_returns_jwt(client: AsyncClient, settings):
    await client.post(REGISTER, json={"email": "a@example.com", "password": PASSWORD})
    resp = await client.post(LOGIN, json={"email": "A@example.com", "password": PASSWORD})
    assert resp.status_code == 200
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.access_token_expire_minutes * 60
    claims = jwt.decode(body["access_token"], settings.secret_key, algorithms=["HS256"])
    assert {"sub", "jti", "iat", "exp"} <= claims.keys()


async def test_invalid_credentials_are_indistinguishable(client: AsyncClient):
    await client.post(REGISTER, json={"email": "a@example.com", "password": PASSWORD})
    wrong_pw = await client.post(LOGIN, json={"email": "a@example.com", "password": "Wrong-pass1"})
    no_user = await client.post(LOGIN, json={"email": "ghost@example.com", "password": PASSWORD})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json()["error"]["message"] == no_user.json()["error"]["message"]
    assert wrong_pw.headers["www-authenticate"] == "Bearer"


async def test_protected_endpoint_requires_token(client: AsyncClient):
    resp = await client.get(ME)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "not_authenticated"


async def test_malformed_and_foreign_tokens_rejected(client: AsyncClient, settings):
    for header in ["Bearer garbage", "Basic abc", "Bearer ", "Token xyz"]:
        resp = await client.get(ME, headers={"Authorization": header})
        assert resp.status_code == 401, header

    forged = jwt.encode(
        {
            "sub": "1",
            "jti": "x" * 16,
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        "a-different-secret-that-is-long-enough-123456",
        algorithm="HS256",
    )
    resp = await client.get(ME, headers={"Authorization": f"Bearer {forged}"})
    assert resp.status_code == 401


async def test_expired_token_rejected(client: AsyncClient, alice, settings):
    me = (await client.get(ME, headers=alice)).json()
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(me["id"]),
            "jti": "e" * 16,
            "tv": 0,
            "iat": now - timedelta(hours=2),
            "exp": now - timedelta(hours=1),
        },
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    resp = await client.get(ME, headers={"Authorization": f"Bearer {expired}"})
    assert resp.status_code == 401
    assert "expired" in resp.json()["error"]["message"].lower()


async def test_unsigned_alg_none_token_rejected(client: AsyncClient):
    token = jwt.encode(
        {
            "sub": "1",
            "jti": "n" * 16,
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        key=None,
        algorithm="none",
    )
    resp = await client.get(ME, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


async def test_logout_invalidates_only_that_token(client: AsyncClient, alice):
    second = await client.post(LOGIN, json={"email": "alice@example.com", "password": PASSWORD})
    second_headers = {"Authorization": f"Bearer {second.json()['access_token']}"}

    assert (await client.post(LOGOUT, headers=alice)).status_code == 204
    after = await client.get(ME, headers=alice)
    assert after.status_code == 401
    assert "revoked" in after.json()["error"]["message"].lower()
    assert (await client.post(LOGOUT, headers=alice)).status_code == 401  # can't log out twice
    assert (await client.get(ME, headers=second_headers)).status_code == 200  # other session lives


async def test_change_password_flow(client: AsyncClient, alice):
    new_password = "Brand-new-pass-42"
    resp = await client.post(
        CHANGE_PW, json={"current_password": PASSWORD, "new_password": new_password}, headers=alice
    )
    assert resp.status_code == 204

    # every previously issued token is now invalid
    assert (await client.get(ME, headers=alice)).status_code == 401
    old = await client.post(LOGIN, json={"email": "alice@example.com", "password": PASSWORD})
    assert old.status_code == 401
    new = await client.post(LOGIN, json={"email": "alice@example.com", "password": new_password})
    assert new.status_code == 200
    token = new.json()["access_token"]
    assert (await client.get(ME, headers={"Authorization": f"Bearer {token}"})).status_code == 200


async def test_change_password_rejections(client: AsyncClient, alice):
    wrong = await client.post(
        CHANGE_PW,
        json={"current_password": "nope-nope-1", "new_password": "Another-pass-9"},
        headers=alice,
    )
    assert wrong.status_code == 400
    same = await client.post(
        CHANGE_PW, json={"current_password": PASSWORD, "new_password": PASSWORD}, headers=alice
    )
    assert same.status_code == 400
    weak = await client.post(
        CHANGE_PW, json={"current_password": PASSWORD, "new_password": "weak"}, headers=alice
    )
    assert weak.status_code == 422
    assert (await client.get(ME, headers=alice)).status_code == 200  # still logged in
    anon = await client.post(
        CHANGE_PW, json={"current_password": PASSWORD, "new_password": "Another-pass-9"}
    )
    assert anon.status_code == 401
