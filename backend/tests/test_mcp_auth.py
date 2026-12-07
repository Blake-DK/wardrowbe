from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.auth import create_access_token
from app.config import Settings
from app.mcp.auth import MCPAuthMiddleware, current_api_key_user, current_token
from app.schemas.api_key import ApiKeyCreateRequest
from app.services.api_key_service import ApiKeyService


async def _echo_app(scope, receive, send):
    token = current_token.get()
    key_user = current_api_key_user.get()
    body = (token.sub if token else str(key_user or "")).encode()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": body})


def _client() -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=MCPAuthMiddleware(_echo_app)),
        base_url="http://test",
    )


@pytest.fixture(autouse=True)
def _mcp_enabled(monkeypatch):
    monkeypatch.setattr("app.mcp.auth.get_settings", lambda: Settings(mcp_enabled=True))


@pytest.mark.asyncio
async def test_disabled_flag_returns_404(monkeypatch):
    monkeypatch.setattr("app.mcp.auth.get_settings", lambda: Settings(mcp_enabled=False))
    async with _client() as c:
        resp = await c.post("/")
    assert resp.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers", [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer bad"}]
)
async def test_rejects_missing_or_invalid_token(headers):
    async with _client() as c:
        resp = await c.post("/", headers=headers)
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"].startswith('Bearer resource_metadata="')
    assert resp.headers["www-authenticate"].endswith(
        '/.well-known/oauth-protected-resource/api/v1/mcp"'
    )


@pytest.mark.asyncio
async def test_valid_token_sets_contextvar_for_the_request_only():
    user_id = uuid4()
    token = create_access_token(user_id, uuid4())
    async with _client() as c:
        resp = await c.post("/", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.text == str(user_id)
    assert current_token.get() is None


async def _create_key(session_maker, user_id, scopes) -> tuple[str, object]:
    async with session_maker() as session:
        api_key, token = await ApiKeyService(session).create(
            user_id, ApiKeyCreateRequest(name="Home Assistant", scopes=scopes)
        )
        await session.commit()
    return token, api_key.id


@pytest.mark.asyncio
async def test_api_key_with_mcp_scope_authenticates(session_maker, test_user, monkeypatch):
    monkeypatch.setattr("app.mcp.auth.async_session_maker", session_maker)
    token, _ = await _create_key(session_maker, test_user.id, ["mcp"])
    async with _client() as c:
        resp = await c.post("/", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.text == str(test_user.id)
    assert current_api_key_user.get() is None


@pytest.mark.asyncio
async def test_api_key_without_mcp_scope_is_rejected(session_maker, test_user, monkeypatch):
    monkeypatch.setattr("app.mcp.auth.async_session_maker", session_maker)
    token, _ = await _create_key(session_maker, test_user.id, ["items:read", "items:write"])
    async with _client() as c:
        resp = await c.post("/", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_revoked_api_key_is_rejected(session_maker, test_user, monkeypatch):
    monkeypatch.setattr("app.mcp.auth.async_session_maker", session_maker)
    token, key_id = await _create_key(session_maker, test_user.id, ["mcp"])
    async with session_maker() as session:
        await ApiKeyService(session).revoke(test_user.id, key_id)
        await session.commit()
    async with _client() as c:
        resp = await c.post("/", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
