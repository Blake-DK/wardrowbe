"""OAuth 2.1 for the built-in MCP server, so apps such as claude.ai and Home Assistant can connect
with a sign-in instead of a pasted key.

Apps register themselves (RFC 7591) and get a signed client id holding their redirect URIs, so
nothing is stored for them. The owner approves the app on the frontend's /oauth/authorize page,
which asks this API for a one-time code (kept in Redis). The app trades the code, with its PKCE
verifier, for an ordinary API key of scope "mcp": it shows up under API keys in Settings and is
revoked there like any other.
"""

import base64
import hashlib
import json
import secrets
import time
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, Form, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from app.config import get_settings
from app.database import DbSession
from app.models.user import User
from app.schemas.api_key import ApiKeyCreateRequest
from app.services.api_key_service import ApiKeyService
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException
from app.utils.rate_limit import rate_limit_by_ip

router = APIRouter(prefix="/oauth", tags=["oauth"])

MCP_PATH = "/api/v1/mcp"
SCOPE = "mcp"
CODE_TTL_SECONDS = 600
CLIENT_KIND = "wardrowbe-oauth-client"
MAX_REDIRECT_URIS = 10


def _require_mcp() -> None:
    if not get_settings().mcp_enabled:
        raise CodedHTTPException(
            status.HTTP_404_NOT_FOUND, "OAUTH_DISABLED", "MCP sign-in is turned off"
        )


def _base() -> str:
    return get_settings().app_url


def _client_key() -> str:
    # Its own key, so a client id can never pass for a session token or the other way round.
    return hashlib.sha256(f"{get_settings().secret_key}:{CLIENT_KIND}".encode()).hexdigest()


def _redirect_allowed(uri: str) -> bool:
    """https anywhere, or http on the loopback address of a desktop app."""
    parts = urlsplit(uri)
    if parts.fragment or not parts.hostname:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")


class Client(BaseModel):
    name: str
    redirect_uris: list[str]


def _decode_client(client_id: str) -> Client | None:
    try:
        payload = jwt.decode(client_id, _client_key(), algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("kind") != CLIENT_KIND:
        return None
    return Client(name=payload["name"], redirect_uris=payload["redirect_uris"])


def _oauth_error(error: str, description: str, code: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=code)


@router.get("/metadata/authorization-server")
async def authorization_server_metadata() -> dict:
    """RFC 8414, served at /.well-known/oauth-authorization-server by the frontend."""
    _require_mcp()
    base = _base()
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/api/v1/oauth/token",
        "registration_endpoint": f"{base}/api/v1/oauth/register",
        "scopes_supported": [SCOPE],
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
    }


@router.get("/metadata/protected-resource")
async def protected_resource_metadata() -> dict:
    """RFC 9728, served at /.well-known/oauth-protected-resource by the frontend."""
    _require_mcp()
    base = _base()
    return {
        "resource": f"{base}{MCP_PATH}",
        "authorization_servers": [base],
        "scopes_supported": [SCOPE],
        "bearer_methods_supported": ["header"],
        "resource_name": "Wardrowbe",
    }


class RegisterIn(BaseModel):
    redirect_uris: list[str] = Field(min_length=1, max_length=MAX_REDIRECT_URIS)
    client_name: str | None = Field(None, max_length=100)
    token_endpoint_auth_method: str | None = None


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_client(body: RegisterIn, request: Request) -> JSONResponse:
    """Dynamic client registration: the client id is a signed copy of what was registered."""
    _require_mcp()
    await rate_limit_by_ip(request, "oauth_register", 20, 3600)
    if not all(_redirect_allowed(uri) and len(uri) <= 2048 for uri in body.redirect_uris):
        return _oauth_error(
            "invalid_redirect_uri", "Redirect URIs must use https, or http on localhost"
        )
    if body.token_endpoint_auth_method not in (None, "none"):
        return _oauth_error("invalid_client_metadata", "Only public clients (PKCE) are supported")
    name = (body.client_name or "").strip() or urlsplit(body.redirect_uris[0]).hostname or "App"
    issued = int(time.time())
    client_id = jwt.encode(
        {"kind": CLIENT_KIND, "name": name, "redirect_uris": body.redirect_uris, "iat": issued},
        _client_key(),
        algorithm="HS256",
    )
    return JSONResponse(
        {
            "client_id": client_id,
            "client_id_issued_at": issued,
            "client_name": name,
            "redirect_uris": body.redirect_uris,
            "grant_types": ["authorization_code"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        status_code=status.HTTP_201_CREATED,
    )


class AuthorizeParams(BaseModel):
    client_id: str = Field(max_length=8192)
    redirect_uri: str = Field(max_length=2048)
    response_type: str
    code_challenge: str = Field(min_length=43, max_length=128)
    code_challenge_method: str = "S256"
    state: str | None = Field(None, max_length=2048)
    scope: str | None = Field(None, max_length=200)
    resource: str | None = Field(None, max_length=2048)


def _checked(params: AuthorizeParams) -> Client:
    """The client, when the request may be shown to the owner at all. An unknown client or
    redirect must not be redirected to, so those fail here rather than at the redirect."""
    client = _decode_client(params.client_id)
    if client is None or params.redirect_uri not in client.redirect_uris:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST, "OAUTH_INVALID_CLIENT", "Unknown app or redirect address"
        )
    if (
        params.response_type != "code"
        or params.code_challenge_method != "S256"
        or (params.scope and SCOPE not in params.scope.split())
        or (params.resource and params.resource.rstrip("/") != f"{_base()}{MCP_PATH}")
    ):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST, "OAUTH_INVALID_REQUEST", "This sign-in request is invalid"
        )
    return client


class ClientInfo(BaseModel):
    client_name: str
    redirect_host: str


@router.post("/authorize/check", response_model=ClientInfo)
async def check_authorization(
    params: AuthorizeParams, _: Annotated[User, Depends(get_current_user)]
) -> ClientInfo:
    """What the approval page shows: the app's name and where it sends the owner back to."""
    _require_mcp()
    client = _checked(params)
    return ClientInfo(
        client_name=client.name, redirect_host=urlsplit(params.redirect_uri).hostname or ""
    )


class Decision(AuthorizeParams):
    decision: Literal["allow", "deny"]


class Redirect(BaseModel):
    redirect_to: str


@router.post("/authorize", response_model=Redirect)
async def authorize(
    body: Decision, current_user: Annotated[User, Depends(get_current_user)]
) -> Redirect:
    """The owner allowed or denied the app; where to send the browser next."""
    _require_mcp()
    _checked(body)
    answer: dict[str, str] = {}
    if body.decision == "allow":
        code = secrets.token_urlsafe(32)
        record = {
            "user_id": str(current_user.id),
            "client_id": body.client_id,
            "redirect_uri": body.redirect_uri,
            "code_challenge": body.code_challenge,
        }
        async with Redis.from_url(get_settings().redis_url) as redis:
            await redis.set(f"oauth:code:{code}", json.dumps(record), ex=CODE_TTL_SECONDS)
        answer["code"] = code
    else:
        answer["error"] = "access_denied"
    if body.state is not None:
        answer["state"] = body.state
    separator = "&" if "?" in body.redirect_uri else "?"
    return Redirect(redirect_to=f"{body.redirect_uri}{separator}{urlencode(answer)}")


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


@router.post("/token")
async def token(
    request: Request,
    db: DbSession,
    grant_type: Annotated[str, Form()],
    code: Annotated[str, Form(max_length=200)],
    redirect_uri: Annotated[str, Form(max_length=2048)],
    client_id: Annotated[str, Form(max_length=8192)],
    code_verifier: Annotated[str, Form(min_length=43, max_length=128)],
) -> JSONResponse:
    """Trade a one-time code for an API key of scope "mcp"."""
    _require_mcp()
    await rate_limit_by_ip(request, "oauth_token", 30, 60)
    if grant_type != "authorization_code":
        return _oauth_error("unsupported_grant_type", "Only authorization_code is supported")
    # GETDEL: a code works once, even when two requests race.
    async with Redis.from_url(get_settings().redis_url) as redis:
        raw = await redis.getdel(f"oauth:code:{code}")
    record = json.loads(raw) if raw else None
    if (
        record is None
        or record["client_id"] != client_id
        or record["redirect_uri"] != redirect_uri
        or not secrets.compare_digest(record["code_challenge"], _s256(code_verifier))
    ):
        return _oauth_error("invalid_grant", "The code is invalid, used or expired")
    client = _decode_client(client_id)
    if client is None:
        return _oauth_error("invalid_client", "Unknown app")
    _, key = await ApiKeyService(db).create(
        UUID(record["user_id"]),
        ApiKeyCreateRequest(name=f"{client.name} (connected app)"[:100], scopes=[SCOPE]),
    )
    await db.commit()
    return JSONResponse(
        {"access_token": key, "token_type": "Bearer", "scope": SCOPE},
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
