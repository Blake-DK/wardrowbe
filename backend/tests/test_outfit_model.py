"""The one outfit model: create, check, answer, count and expire outfits the same way everywhere."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import insert, select, update

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import (
    Outfit,
    OutfitItem,
    OutfitKind,
    OutfitSource,
    OutfitStatus,
    UserFeedback,
)
from app.services.outfit_model import (
    accepted_clause,
    average_rating,
    check_outfit,
    create_outfit,
    expire_unanswered_suggestions,
    outfit_accepted,
    rejected_clause,
    set_status,
)
from tests.migration_helpers import alembic


def _item(user_id, item_type, **fields) -> ClothingItem:
    return ClothingItem(
        id=uuid4(),
        user_id=user_id,
        type=item_type,
        image_path=f"test/{uuid4()}.jpg",
        status=ItemStatus.ready,
        **fields,
    )


async def _wardrobe(db_session, user_id):
    items = {
        "shirt": _item(user_id, "shirt", formality="casual", season=["summer"]),
        "jeans": _item(user_id, "jeans", formality="casual", season=["summer", "spring"]),
        "coat": _item(user_id, "coat", formality="casual", season=["winter"]),
        "sneakers": _item(user_id, "sneakers", formality="casual"),
    }
    db_session.add_all(items.values())
    await db_session.commit()
    return items


def test_the_check_is_the_outfit_rules_plus_the_outfits_own_labels():
    user_id = uuid4()
    shirt = _item(user_id, "shirt", formality="casual", season=["summer"])
    jeans = _item(user_id, "jeans", formality="casual", season=["summer"])
    coat = _item(user_id, "coat", formality="casual", season=["winter"])

    good = check_outfit([shirt, jeans], "casual", footwear_available=False)
    assert good.problems == []
    assert (good.formality, good.season) == ("casual", "summer")

    mixed = check_outfit([shirt, jeans, coat], "casual", footwear_available=True)
    assert any("fall/winter" in p for p in mixed.problems)
    assert any("no footwear" in p for p in mixed.problems)


def test_accepted_means_accepted_a_yes_or_worn():
    def outfit(status=OutfitStatus.pending, **feedback):
        o = Outfit(status=status)
        o.feedback = UserFeedback(**feedback) if feedback else None
        return o

    assert outfit_accepted(outfit()) is None
    assert outfit_accepted(outfit(OutfitStatus.accepted)) is True
    assert outfit_accepted(outfit(accepted=True)) is True
    assert outfit_accepted(outfit(worn_at=date(2026, 10, 1))) is True
    assert outfit_accepted(outfit(worn_at=date(2026, 10, 1), actually_worn=False)) is None
    assert outfit_accepted(outfit(OutfitStatus.rejected)) is False
    assert outfit_accepted(outfit(accepted=False)) is False
    assert outfit_accepted(outfit(OutfitStatus.skipped)) is None


def test_average_rating_skips_unrated():
    assert average_rating([4, None, 2]) == 3
    assert average_rating([None]) is None


def test_set_status_records_when_a_person_answered_but_not_an_expiry():
    answered = Outfit(status=OutfitStatus.pending)
    set_status(answered, OutfitStatus.skipped)
    assert answered.status == OutfitStatus.skipped
    assert answered.responded_at is not None

    expired = Outfit(status=OutfitStatus.pending)
    set_status(expired, OutfitStatus.expired)
    assert expired.status == OutfitStatus.expired
    assert expired.responded_at is None


@pytest.mark.asyncio
async def test_create_outfit_fills_labels_unless_given_and_records_the_kind(db_session, test_user):
    items = await _wardrobe(db_session, test_user.id)
    pieces = [items["shirt"], items["jeans"]]

    filled = await create_outfit(
        db_session,
        user_id=test_user.id,
        item_ids=[i.id for i in pieces],
        items=pieces,
        occasion="casual",
        source=OutfitSource.manual,
        kind=OutfitKind.saved,
    )
    given = await create_outfit(
        db_session,
        user_id=test_user.id,
        item_ids=[i.id for i in pieces],
        items=pieces,
        occasion="casual",
        source=OutfitSource.external,
        kind=OutfitKind.suggestion,
        formality="smart-casual",
    )
    await db_session.commit()

    assert (filled.kind, filled.formality, filled.season) == ("saved", "casual", "summer")
    assert (given.kind, given.formality, given.season) == ("suggestion", "smart-casual", "summer")
    positions = (
        await db_session.execute(
            select(OutfitItem.item_id, OutfitItem.position)
            .where(OutfitItem.outfit_id == filled.id)
            .order_by(OutfitItem.position)
        )
    ).all()
    assert [row.item_id for row in positions] == [items["shirt"].id, items["jeans"].id]


@pytest.mark.asyncio
async def test_a_hand_built_outfit_is_saved_with_the_rules_as_warnings(
    client: AsyncClient, db_session, test_user, auth_headers
):
    items = await _wardrobe(db_session, test_user.id)

    response = await client.post(
        "/api/v1/outfits/studio",
        json={
            "items": [str(items[k].id) for k in ("shirt", "jeans", "coat")],
            "occasion": "casual",
        },
        headers=auth_headers,
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["kind"] == "saved"
    assert body["formality"] == "casual"
    assert any("no footwear" in w for w in body["warnings"])
    assert any("fall/winter" in w for w in body["warnings"])
    # The same problems as codes, for Studio to translate.
    assert {w["code"] for w in body["warning_codes"]} == {"NO_FOOTWEAR", "SEASON_MIX"}


@pytest.mark.asyncio
async def test_studio_can_check_the_rules_before_saving(
    client: AsyncClient, db_session, test_user, auth_headers
):
    items = await _wardrobe(db_session, test_user.id)

    response = await client.post(
        "/api/v1/outfits/rules-check",
        json={
            "items": [str(items["shirt"].id), str(items["jeans"].id), str(uuid4())],
            "occasion": "casual",
        },
        headers=auth_headers,
    )

    assert response.status_code == 200, response.text
    # An item that is not the person's is left out, so only the missing shoes are flagged.
    assert response.json()["warnings"] == [{"code": "NO_FOOTWEAR", "params": {}}]


@pytest.mark.asyncio
async def test_an_mcp_outfit_carries_the_same_warnings(call_tool, db_session, test_user):
    items = await _wardrobe(db_session, test_user.id)

    body = await call_tool(
        "create_outfit_suggestion",
        {"items": [str(items["shirt"].id), str(items["jeans"].id)], "occasion": "casual"},
    )

    assert body["kind"] == "suggestion"
    assert body["season"] == "summer"
    assert body["warnings"] == ["it has no footwear although the wardrobe has some"]


@pytest.mark.asyncio
async def test_the_clauses_agree_with_outfit_accepted(db_session, test_user):
    rows = {
        "accepted": (OutfitStatus.accepted, None),
        "yes": (OutfitStatus.pending, {"accepted": True}),
        "worn": (OutfitStatus.pending, {"worn_at": date(2026, 10, 1)}),
        "dismissed": (OutfitStatus.rejected, None),
        "worn_after_all": (OutfitStatus.rejected, {"worn_at": date(2026, 10, 1)}),
        "open": (OutfitStatus.pending, None),
    }
    ids = {}
    for name, (status, feedback) in rows.items():
        outfit = Outfit(
            user_id=test_user.id,
            occasion="casual",
            source=OutfitSource.on_demand,
            status=status,
        )
        db_session.add(outfit)
        await db_session.flush()
        if feedback:
            db_session.add(UserFeedback(outfit_id=outfit.id, **feedback))
        ids[name] = outfit.id
    await db_session.commit()

    async def names(clause):
        found = set(
            (
                await db_session.execute(
                    select(Outfit.id).where(Outfit.user_id == test_user.id, clause)
                )
            ).scalars()
        )
        return {name for name, outfit_id in ids.items() if outfit_id in found}

    assert await names(accepted_clause()) == {"accepted", "yes", "worn", "worn_after_all"}
    assert await names(rejected_clause()) == {"dismissed"}


@pytest.mark.asyncio
async def test_unanswered_suggestions_expire_after_a_day_and_stay(db_session, test_user):
    two_days_ago = datetime.now(UTC) - timedelta(days=2)

    async def outfit(source, status=OutfitStatus.pending, created_at=two_days_ago, rated=False):
        row = Outfit(user_id=test_user.id, occasion="casual", source=source, status=status)
        db_session.add(row)
        await db_session.flush()
        await db_session.execute(
            update(Outfit).where(Outfit.id == row.id).values(created_at=created_at)
        )
        if rated:
            db_session.add(UserFeedback(outfit_id=row.id, rating=4))
        return row.id

    ids = {
        "old": await outfit(OutfitSource.on_demand),
        "old_sent": await outfit(OutfitSource.scheduled, OutfitStatus.sent),
        "recent": await outfit(OutfitSource.on_demand, created_at=datetime.now(UTC)),
        "chosen": await outfit(OutfitSource.on_demand, OutfitStatus.accepted),
        "rated": await outfit(OutfitSource.on_demand, rated=True),
        "pairing": await outfit(OutfitSource.pairing),
        "hand_built": await outfit(OutfitSource.manual),
    }
    await db_session.commit()

    assert await expire_unanswered_suggestions(db_session) >= 2
    await db_session.commit()

    db_session.expire_all()
    statuses = {
        name: (await db_session.get(Outfit, outfit_id)).status for name, outfit_id in ids.items()
    }
    assert statuses == {
        "old": OutfitStatus.expired,
        "old_sent": OutfitStatus.expired,
        "recent": OutfitStatus.pending,
        "chosen": OutfitStatus.accepted,
        "rated": OutfitStatus.pending,
        "pairing": OutfitStatus.pending,
        "hand_built": OutfitStatus.pending,
    }


@pytest.mark.asyncio
async def test_the_migration_fills_kind_from_source_status_and_wears(db_session, test_user):
    user_id = test_user.id
    await db_session.commit()
    alembic("downgrade", "e2a4c6b8d0f1")
    try:

        async def add(**values):
            outfit_id = uuid4()
            await db_session.execute(
                insert(Outfit.__table__).values(
                    id=outfit_id,
                    user_id=user_id,
                    occasion="casual",
                    status=OutfitStatus.pending,
                    **values,
                )
            )
            return outfit_id

        ids = {
            "suggestion": await add(source=OutfitSource.on_demand),
            "pairing": await add(source=OutfitSource.pairing),
            "authored": await add(source=OutfitSource.external),
            "saved": await add(source=OutfitSource.manual),
            "planned": await add(source=OutfitSource.manual, scheduled_for=date(2026, 10, 2)),
            "worn": await add(source=OutfitSource.manual, scheduled_for=date(2026, 10, 1)),
        }
        ids["replacement"] = await add(
            source=OutfitSource.manual, replaces_outfit_id=ids["suggestion"]
        )
        await db_session.execute(
            insert(UserFeedback.__table__).values(
                id=uuid4(), outfit_id=ids["worn"], accepted=True, worn_at=date(2026, 10, 1)
            )
        )
        await db_session.commit()
    finally:
        alembic("upgrade", "head")

    db_session.expire_all()
    kinds = {
        name: (await db_session.get(Outfit, outfit_id)).kind for name, outfit_id in ids.items()
    }
    assert kinds == {
        "suggestion": "suggestion",
        "pairing": "suggestion",
        "authored": "suggestion",
        "saved": "saved",
        "planned": "saved",
        "worn": "worn",
        "replacement": "replacement",
    }
