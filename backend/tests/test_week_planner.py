"""The Week view: Suggest for a day ahead, saved looks put on a day, and what each day holds."""

from datetime import time, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import OutfitKind, OutfitSource, OutfitStatus
from app.models.schedule import Schedule
from app.services.outfit_model import create_outfit
from app.services.recommendation_service import RecommendationService
from app.services.weather_service import WeatherServiceError
from app.utils.errors import CodedValueError
from app.utils.timezone import get_user_today


async def _items(db_session, user_id):
    items = [
        ClothingItem(
            id=uuid4(),
            user_id=user_id,
            type=item_type,
            image_path=f"test/{uuid4()}.jpg",
            status=ItemStatus.ready,
        )
        for item_type in ("t-shirt", "jeans", "sneakers")
    ]
    db_session.add_all(items)
    await db_session.commit()
    return items


async def _outfit(db_session, user_id, items, **fields):
    return await create_outfit(
        db_session,
        user_id=user_id,
        item_ids=[i.id for i in items],
        occasion=fields.pop("occasion", "casual"),
        source=fields.pop("source", OutfitSource.on_demand),
        kind=fields.pop("kind", OutfitKind.suggestion),
        **fields,
    )


@pytest.mark.asyncio
async def test_suggest_refuses_a_day_outside_the_week(client: AsyncClient, test_user, auth_headers):
    too_far = get_user_today(test_user) + timedelta(days=7)

    response = await client.post(
        "/api/v1/outfits/suggest",
        json={"occasion": "casual", "target_date": too_far.isoformat()},
        headers=auth_headers,
    )

    assert response.status_code == 400
    assert response.json()["error_code"] == "PLAN_DATE_OUT_OF_RANGE"


@pytest.mark.asyncio
async def test_a_day_ahead_is_dressed_for_that_days_forecast(db_session, test_user):
    test_user.location_lat = 51.5
    test_user.location_lon = -0.1
    await db_session.commit()
    service = RecommendationService(db_session)
    day = get_user_today(test_user) + timedelta(days=3)

    with (
        patch.object(
            service.weather_service,
            "get_day_weather",
            AsyncMock(side_effect=WeatherServiceError("down")),
        ) as forecast,
        patch.object(service.weather_service, "get_current_weather", AsyncMock()) as current,
        pytest.raises(CodedValueError) as caught,
    ):
        await service.generate_recommendation(user=test_user, occasion="casual", scheduled_date=day)

    assert caught.value.code == "WEATHER_UNAVAILABLE"
    assert forecast.call_args.args == (51.5, -0.1, 3)
    current.assert_not_called()


@pytest.mark.asyncio
async def test_the_week_holds_suggestions_plans_and_scheduled_slots(
    client: AsyncClient, db_session, test_user, auth_headers
):
    items = await _items(db_session, test_user.id)
    today = get_user_today(test_user)
    open_one = await _outfit(db_session, test_user.id, items, scheduled_for=today + timedelta(1))
    chosen = await _outfit(
        db_session,
        test_user.id,
        items,
        scheduled_for=today,
        status=OutfitStatus.accepted,
        occasion="office",
    )
    await _outfit(
        db_session, test_user.id, items, scheduled_for=today, status=OutfitStatus.rejected
    )
    look = await _outfit(
        db_session,
        test_user.id,
        items,
        source=OutfitSource.manual,
        kind=OutfitKind.saved,
        name="Saved look",
    )
    db_session.add(
        Schedule(
            user_id=test_user.id,
            day_of_week=(today + timedelta(3)).weekday(),
            notification_time=time(7, 0),
            occasion="office",
        )
    )
    await db_session.commit()

    planned = await client.post(
        f"/api/v1/outfits/{look.id}/plan",
        json={"day": (today + timedelta(2)).isoformat()},
        headers=auth_headers,
    )
    assert planned.status_code == 200, planned.text
    assert planned.json()["planned_for"] == (today + timedelta(2)).isoformat()

    response = await client.get("/api/v1/outfits/week", headers=auth_headers)
    assert response.status_code == 200, response.text
    days = response.json()["days"]

    assert [d["day"] for d in days] == [(today + timedelta(n)).isoformat() for n in range(7)]
    parts = [[(o["part"], o["outfit"]["id"]) for o in d["outfits"]] for d in days]
    assert parts[0] == [("planned", str(chosen.id))]
    assert parts[1] == [("suggestion", str(open_one.id))]
    assert parts[2] == [("planned", str(look.id))]
    assert days[3]["scheduled_occasions"] == ["office"]
    assert all(not d["outfits"] for d in days[3:])

    cleared = await client.delete(f"/api/v1/outfits/{look.id}/plan", headers=auth_headers)
    assert cleared.status_code == 200
    assert cleared.json()["planned_for"] is None


@pytest.mark.asyncio
async def test_only_a_saved_look_goes_on_a_day_and_only_this_week(
    client: AsyncClient, db_session, test_user, auth_headers
):
    items = await _items(db_session, test_user.id)
    today = get_user_today(test_user)
    dated = await _outfit(db_session, test_user.id, items, scheduled_for=today)
    look = await _outfit(
        db_session, test_user.id, items, source=OutfitSource.manual, kind=OutfitKind.saved
    )
    await db_session.commit()

    response = await client.post(
        f"/api/v1/outfits/{dated.id}/plan",
        json={"day": today.isoformat()},
        headers=auth_headers,
    )
    assert response.json()["error_code"] == "OUTFIT_NOT_TEMPLATE"

    response = await client.post(
        f"/api/v1/outfits/{look.id}/plan",
        json={"day": (today - timedelta(days=1)).isoformat()},
        headers=auth_headers,
    )
    assert response.json()["error_code"] == "PLAN_DATE_OUT_OF_RANGE"

    response = await client.post(
        f"/api/v1/outfits/{uuid4()}/plan",
        json={"day": today.isoformat()},
        headers=auth_headers,
    )
    assert response.status_code == 404
