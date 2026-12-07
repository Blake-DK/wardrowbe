"""OAuth sign-in for MCP clients: register, approve, trade the code for an mcp API key."""

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient

from app.config import Settings

BASE = "/api/v1/oauth"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
VERIFIER = "v" * 64
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
)


@pytest.fixture
def mcp_on(monkeypatch):
    settings = Settings(mcp_enabled=True, app_url="https://wardrobe.example")
    monkeypatch.setattr("app.api.oauth.get_settings", lambda: settings)
    monkeypatch.setattr("app.mcp.auth.get_settings", lambda: settings)
    return settings


async def _register(client: AsyncClient, **extra) -> dict:
    response = await client.post(
        f"{BASE}/register", json={"redirect_uris": [REDIRECT], "client_name": "Claude", **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


def _params(client_id: str, **extra) -> dict:
    return {
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "xyz",
        "scope": "mcp",
        "resource": "https://wardrobe.example/api/v1/mcp",
        **extra,
    }


async def _code(client: AsyncClient, auth_headers, client_id: str) -> str:
    response = await client.post(
        f"{BASE}/authorize",
        headers=auth_headers,
        json={**_params(client_id), "decision": "allow"},
    )
    assert response.status_code == 200, response.text
    target = urlsplit(response.json()["redirect_to"])
    assert f"{target.scheme}://{target.netloc}{target.path}" == REDIRECT
    query = parse_qs(target.query)
    assert query["state"] == ["xyz"]
    return query["code"][0]


def _token_form(client_id: str, code: str, verifier: str = VERIFIER) -> dict:
    return {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT,
        "client_id": client_id,
        "code_verifier": verifier,
    }


@pytest.mark.asyncio
async def test_metadata_points_at_this_server(client: AsyncClient, mcp_on):
    server = (await client.get(f"{BASE}/metadata/authorization-server")).json()
    resource = (await client.get(f"{BASE}/metadata/protected-resource")).json()

    assert server["issuer"] == "https://wardrobe.example"
    assert server["authorization_endpoint"] == "https://wardrobe.example/oauth/authorize"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert resource["resource"] == "https://wardrobe.example/api/v1/mcp"
    assert resource["authorization_servers"] == ["https://wardrobe.example"]


@pytest.mark.asyncio
async def test_the_whole_sign_in_gives_a_working_revocable_mcp_key(
    client: AsyncClient, auth_headers, mcp_on, mcp_asgi_client
):
    client_id = (await _register(client))["client_id"]
    check = await client.post(
        f"{BASE}/authorize/check", headers=auth_headers, json=_params(client_id)
    )
    assert check.json() == {"client_name": "Claude", "redirect_host": "claude.ai"}
    code = await _code(client, auth_headers, client_id)

    response = await client.post(f"{BASE}/token", data=_token_form(client_id, code))

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["token_type"], body["scope"]) == ("Bearer", "mcp")
    assert response.headers["cache-control"] == "no-store"
    tools = await mcp_asgi_client.post(
        "/",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={
            "accept": "application/json, text/event-stream",
            "mcp-protocol-version": "2025-06-18",
            "Authorization": f"Bearer {body['access_token']}",
        },
    )
    assert tools.status_code == 200, tools.text
    keys = (await client.get("/api/v1/auth/api-keys", headers=auth_headers)).json()
    assert [(k["name"], k["scopes"]) for k in keys] == [("Claude (connected app)", ["mcp"])]

    # A code works once.
    again = await client.post(f"{BASE}/token", data=_token_form(client_id, code))
    assert again.status_code == 400
    assert again.json()["error"] == "invalid_grant"


@pytest.mark.asyncio
async def test_a_wrong_verifier_is_refused_and_uses_up_the_code(
    client: AsyncClient, auth_headers, mcp_on
):
    client_id = (await _register(client))["client_id"]
    code = await _code(client, auth_headers, client_id)

    wrong = await client.post(f"{BASE}/token", data=_token_form(client_id, code, "w" * 64))
    right = await client.post(f"{BASE}/token", data=_token_form(client_id, code))

    assert wrong.json()["error"] == "invalid_grant"
    assert right.json()["error"] == "invalid_grant"


@pytest.mark.asyncio
async def test_denying_sends_access_denied_back(client: AsyncClient, auth_headers, mcp_on):
    client_id = (await _register(client))["client_id"]

    response = await client.post(
        f"{BASE}/authorize", headers=auth_headers, json={**_params(client_id), "decision": "deny"}
    )

    query = parse_qs(urlsplit(response.json()["redirect_to"]).query)
    assert query == {"error": ["access_denied"], "state": ["xyz"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"redirect_uri": "https://evil.example/cb"},
        {"client_id": "not-a-client"},
        {"code_challenge_method": "plain"},
        {"resource": "https://other.example/api/v1/mcp"},
    ],
)
async def test_bad_requests_are_never_redirected(client: AsyncClient, auth_headers, mcp_on, change):
    client_id = (await _register(client))["client_id"]

    response = await client.post(
        f"{BASE}/authorize",
        headers=auth_headers,
        json={**_params(client_id), **change, "decision": "allow"},
    )

    assert response.status_code == 400
    assert "redirect_to" not in response.json()


@pytest.mark.asyncio
async def test_approving_needs_a_signed_in_owner(client: AsyncClient, mcp_on):
    client_id = (await _register(client))["client_id"]

    response = await client.post(
        f"{BASE}/authorize", json={**_params(client_id), "decision": "allow"}
    )

    assert response.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "uris", [["http://claude.ai/cb"], ["javascript:alert(1)"], ["https://a.example/cb#frag"]]
)
async def test_unsafe_redirects_cannot_register(client: AsyncClient, mcp_on, uris):
    response = await client.post(f"{BASE}/register", json={"redirect_uris": uris})

    assert response.status_code == 400
    assert response.json()["error"] == "invalid_redirect_uri"


@pytest.mark.asyncio
async def test_a_loopback_redirect_can_register(client: AsyncClient, mcp_on):
    response = await client.post(
        f"{BASE}/register", json={"redirect_uris": ["http://127.0.0.1:33418/callback"]}
    )

    assert response.status_code == 201
    assert response.json()["client_name"] == "127.0.0.1"


@pytest.mark.asyncio
async def test_everything_is_off_without_mcp(client: AsyncClient, monkeypatch):
    monkeypatch.setattr("app.api.oauth.get_settings", lambda: Settings(mcp_enabled=False))

    for response in (
        await client.get(f"{BASE}/metadata/authorization-server"),
        await client.post(f"{BASE}/register", json={"redirect_uris": [REDIRECT]}),
    ):
        assert response.status_code == 404
