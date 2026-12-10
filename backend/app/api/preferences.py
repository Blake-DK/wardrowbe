from typing import Annotated
from urllib.parse import urlparse
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, status
from sqlalchemy import func, select, update

from app.config import get_settings
from app.database import DbSession
from app.models.item import ClothingItem
from app.models.user import User
from app.schemas.outfit import stored_occasion_or_default
from app.schemas.preference import (
    PreferenceResponse,
    PreferenceUpdate,
    StyleProfile,
    WashCategory,
    WashIntervalsUpdate,
    WashSettings,
    WashType,
)
from app.services.climate_service import thresholds_for
from app.services.preference_service import PreferenceService
from app.utils.ai_endpoints import endpoint_api_key, find_stored_endpoint, public_endpoint
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException
from app.utils.garment_vocabulary import (
    WASH_CATEGORIES,
    default_wash_interval,
    wash_category,
    wash_interval_for,
)
from app.utils.preference_defaults import (
    DEFAULT_LAYERING_PREFERENCE,
    DEFAULT_PREFER_UNDERUSED_ITEMS,
    DEFAULT_TEMPERATURE_SENSITIVITY,
    DEFAULT_TEMPERATURE_UNIT,
    DEFAULT_VARIETY_LEVEL,
)
from app.utils.scales import (
    DEFAULT_AVOID_REPEAT_DAYS,
    DEFAULT_COLD_THRESHOLD,
    DEFAULT_HOT_THRESHOLD,
)

router = APIRouter(prefix="/users/me/preferences", tags=["Preferences"])


async def _build_preference_response(preferences, user: User) -> PreferenceResponse:
    cold, hot, source = await thresholds_for(user, preferences)
    return PreferenceResponse(
        temperature_source=source,
        color_favorites=preferences.color_favorites
        if preferences.color_favorites is not None
        else [],
        color_avoid=preferences.color_avoid if preferences.color_avoid is not None else [],
        style_profile=preferences.style_profile
        if preferences.style_profile is not None
        else StyleProfile().model_dump(),
        default_occasion=stored_occasion_or_default(preferences.default_occasion),
        temperature_unit=preferences.temperature_unit
        if preferences.temperature_unit is not None
        else DEFAULT_TEMPERATURE_UNIT,
        temperature_sensitivity=preferences.temperature_sensitivity
        if preferences.temperature_sensitivity is not None
        else DEFAULT_TEMPERATURE_SENSITIVITY,
        cold_threshold=cold if cold is not None else DEFAULT_COLD_THRESHOLD,
        hot_threshold=hot if hot is not None else DEFAULT_HOT_THRESHOLD,
        layering_preference=preferences.layering_preference
        if preferences.layering_preference is not None
        else DEFAULT_LAYERING_PREFERENCE,
        avoid_repeat_days=preferences.avoid_repeat_days
        if preferences.avoid_repeat_days is not None
        else DEFAULT_AVOID_REPEAT_DAYS,
        prefer_underused_items=preferences.prefer_underused_items
        if preferences.prefer_underused_items is not None
        else DEFAULT_PREFER_UNDERUSED_ITEMS,
        variety_level=preferences.variety_level
        if preferences.variety_level is not None
        else DEFAULT_VARIETY_LEVEL,
        ai_endpoints=[
            public_endpoint(ep) for ep in (preferences.ai_endpoints or []) if isinstance(ep, dict)
        ],
        excluded_item_ids=preferences.excluded_item_ids
        if preferences.excluded_item_ids is not None
        else [],
        shop_country=preferences.shop_country,
    )


@router.get("", response_model=PreferenceResponse)
async def get_preferences(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> PreferenceResponse:
    service = PreferenceService(db)
    preferences = await service.get_or_create_preferences(current_user.id)
    return await _build_preference_response(preferences, current_user)


@router.patch("", response_model=PreferenceResponse)
async def update_preferences(
    data: PreferenceUpdate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> PreferenceResponse:
    service = PreferenceService(db)
    preferences = await service.update_preferences(current_user.id, data)
    return await _build_preference_response(preferences, current_user)


@router.post("/reset", response_model=PreferenceResponse)
async def reset_preferences(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> PreferenceResponse:
    service = PreferenceService(db)
    preferences = await service.reset_preferences(current_user.id)
    return await _build_preference_response(preferences, current_user)


async def _wash_settings(db, user_id: UUID, stored: dict) -> WashSettings:
    counts = await db.execute(
        select(ClothingItem.type, func.count())
        .where(ClothingItem.user_id == user_id, ClothingItem.is_archived.is_(False))
        .group_by(ClothingItem.type)
        .order_by(ClothingItem.type)
    )
    own_categories = stored.get("categories") or {}
    own_types = stored.get("types") or {}
    groups: dict[str | None, list[WashType]] = {}
    for item_type, n in counts.all():
        groups.setdefault(wash_category(item_type), []).append(
            WashType(
                type=item_type,
                default=default_wash_interval(item_type),
                own=own_types.get(item_type),
                items=n,
            )
        )
    order = [*WASH_CATEGORIES, None]
    return WashSettings(
        categories=[
            WashCategory(
                category=name,
                own=own_categories.get(name) if name else None,
                items=sum(t.items for t in groups[name]),
                types=groups[name],
            )
            for name in order
            if name in groups
        ]
    )


@router.get("/wash", response_model=WashSettings)
async def get_wash_settings(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WashSettings:
    preferences = await PreferenceService(db).get_or_create_preferences(current_user.id)
    return await _wash_settings(db, current_user.id, preferences.wash_intervals or {})


@router.patch("/wash", response_model=WashSettings)
async def set_wash_settings(
    data: WashIntervalsUpdate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> WashSettings:
    """Store the person's own wears before a wash and re-check which items need a wash."""
    user_id = current_user.id
    preferences = await PreferenceService(db).get_or_create_preferences(user_id)
    stored = {"categories": dict(data.categories), "types": dict(data.types)}
    preferences.wash_intervals = stored
    items = await db.execute(
        select(ClothingItem.id, ClothingItem.type, ClothingItem.wears_since_wash).where(
            ClothingItem.user_id == user_id, ClothingItem.wash_interval.is_(None)
        )
    )
    due: dict[bool, list[UUID]] = {True: [], False: []}
    for item_id, item_type, wears in items.all():
        limit = wash_interval_for(item_type, None, stored)
        due[(wears or 0) >= limit].append(item_id)
    for needs_wash, ids in due.items():
        if ids:
            await db.execute(
                update(ClothingItem).where(ClothingItem.id.in_(ids)).values(needs_wash=needs_wash)
            )
    await db.commit()
    # Items already loaded in this session carry the old numbers.
    db.expire_all()
    return await _wash_settings(db, user_id, stored)


@router.post("/excluded-items/{item_id}", response_model=dict)
async def add_excluded_item(
    item_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    service = PreferenceService(db)
    preferences = await service.add_excluded_item(current_user.id, item_id)
    return {"excluded_item_ids": [str(i) for i in preferences.excluded_item_ids]}


@router.delete("/excluded-items/{item_id}", response_model=dict)
async def remove_excluded_item(
    item_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    service = PreferenceService(db)
    preferences = await service.remove_excluded_item(current_user.id, item_id)
    return {"excluded_item_ids": [str(i) for i in preferences.excluded_item_ids]}


# Names that mark a model as able to read images, for sorting a server's model list in Settings.
VISION_MODEL_HINTS = ("moondream", "llava", "bakllava", "vision", "-vl", "pixtral")


def _sorted_models(model_names: list[str]) -> dict:
    vision_models = [m for m in model_names if any(v in m.lower() for v in VISION_MODEL_HINTS)]
    return {
        "status": "connected",
        "available_models": model_names,
        "vision_models": vision_models,
        "text_models": [m for m in model_names if m not in vision_models],
    }


KEY_REJECTED_STATUSES = (401, 403)


def _key_rejected(status_code: int) -> dict:
    return {
        "status": "error",
        "error": f"HTTP {status_code} - check the API key",
        "error_code": "AI_ENDPOINT_KEY_REJECTED",
        "params": {"status": status_code},
    }


@router.post("/test-ai-endpoint", response_model=dict)
async def test_ai_endpoint(
    data: dict,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    url = str(data.get("url") or "").rstrip("/")
    if not url:
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "URL_REQUIRED",
            "URL is required",
        )

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise CodedHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "URL_SCHEME_UNSUPPORTED",
            "Only HTTP and HTTPS URLs are allowed",
        )

    # A key typed into the form is tested as is, and an empty one (the saved key was removed in the
    # form) tests without a key. Otherwise the saved endpoint's key is used, but only while the form
    # still points at the URL that key was saved for.
    typed_key = data.get("api_key")
    api_key = (str(typed_key).strip() or None) if typed_key is not None else None
    if typed_key is None:
        preferences = await PreferenceService(db).get_or_create_preferences(current_user.id)
        stored = find_stored_endpoint(
            preferences.ai_endpoints, endpoint_id=data.get("id") or None, url=url
        )
        if stored is not None:
            api_key = endpoint_api_key(stored, get_settings().ai_api_key)
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            # OpenAI-compatible servers (vLLM, LM Studio, OpenAI, recent Ollama) list models here.
            response = await client.get(f"{url}/models", headers=headers)
            if response.status_code in KEY_REJECTED_STATUSES:
                return _key_rejected(response.status_code)
            if response.status_code == 200:
                try:
                    models = response.json().get("data")
                except ValueError:
                    models = None
                if isinstance(models, list):
                    return _sorted_models([m.get("id", "") for m in models if isinstance(m, dict)])

            # Older Ollama only lists its models on its own API.
            response = await client.get(url.replace("/v1", "/api/tags"), headers=headers)
            if response.status_code == 200:
                models = response.json().get("models", [])
                return _sorted_models([m.get("name", "") for m in models if isinstance(m, dict)])
            if response.status_code in KEY_REJECTED_STATUSES:
                return _key_rejected(response.status_code)
            return {
                "status": "error",
                "error": f"HTTP {response.status_code}",
                "error_code": "AI_ENDPOINT_HTTP_ERROR",
                "params": {"status": response.status_code},
            }
    except httpx.ConnectError:
        return {
            "status": "error",
            "error": "Connection refused - is the server running?",
            "error_code": "AI_ENDPOINT_REFUSED",
        }
    except httpx.TimeoutException:
        return {
            "status": "error",
            "error": "Connection timed out",
            "error_code": "AI_ENDPOINT_TIMEOUT",
        }
    except Exception as e:
        return {
            "status": "error",
            "error": str(e),
            "error_code": "AI_ENDPOINT_FAILED",
        }
