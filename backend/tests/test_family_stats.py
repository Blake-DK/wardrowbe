"""Insights and the family feed's stats come from the same definitions, and the feed's are only
for the family."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.models.family import Family
from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import (
    FamilyOutfitRating,
    Outfit,
    OutfitItem,
    OutfitSource,
    OutfitStatus,
    UserFeedback,
)
from tests.test_family_wardrobe import _user

LONG_AGO = datetime.now(UTC) - timedelta(days=400)


def _item(user_id, name, wear_count=0, last_worn_at=None, **extra) -> ClothingItem:
    item = ClothingItem(
        user_id=user_id,
        type="shirt",
        name=name,
        image_path=f"{user_id}/{uuid4().hex}.jpg",
        status=ItemStatus.ready,
        wear_count=wear_count,
        last_worn_at=last_worn_at,
        created_at=LONG_AGO,
    )
    for key, value in extra.items():
        setattr(item, key, value)
    return item


def _look(user_id, item, status, source=OutfitSource.on_demand, **feedback) -> Outfit:
    outfit = Outfit(user_id=user_id, occasion="casual", status=status, source=source)
    outfit.items = [OutfitItem(item=item, position=0)]
    if feedback:
        outfit.feedback = UserFeedback(**feedback)
    return outfit


async def _person_with_history(db_session, user_id) -> dict:
    """Two answered suggestions, a hand-built look, worn, rated, deleted and archived items."""
    today = date.today()
    favourite = _item(user_id, "Plain tee", wear_count=9, last_worn_at=today)
    forgotten = _item(
        user_id, "Linen shirt", wear_count=1, last_worn_at=today - timedelta(days=200)
    )
    deleted = _item(
        user_id,
        "Old hoodie",
        wear_count=20,
        last_worn_at=today - timedelta(days=300),
        deleted_at=datetime.now(UTC),
    )
    archived = _item(
        user_id,
        "Spare jumper",
        wear_count=5,
        last_worn_at=today - timedelta(days=300),
        status=ItemStatus.archived,
        is_archived=True,
    )
    new = _item(user_id, "New shirt")
    new.created_at = datetime.now(UTC)
    db_session.add_all([favourite, forgotten, deleted, archived, new])
    db_session.add_all(
        [
            _look(user_id, favourite, OutfitStatus.accepted, rating=4, worn_at=today),
            _look(user_id, forgotten, OutfitStatus.rejected, rating=2),
            _look(user_id, favourite, OutfitStatus.accepted, source=OutfitSource.manual),
        ]
    )
    await db_session.flush()
    return {"favourite": favourite.id, "forgotten": forgotten.id, "deleted": deleted.id,
            "archived": archived.id, "new": new.id}  # fmt: skip


async def _family(db_session, test_user):
    family = Family(name="Home", invite_code=f"FAM{uuid4().hex[:6]}", created_by=test_user.id)
    db_session.add(family)
    await db_session.flush()
    test_user.family_id = family.id
    member = _user(family.id)
    db_session.add(member)
    await db_session.flush()
    return member


@pytest.mark.asyncio
async def test_insights_and_the_family_feed_agree_and_leave_deleted_items_out(
    client: AsyncClient, test_user, auth_headers, db_session
):
    await _family(db_session, test_user)
    ids = await _person_with_history(db_session, test_user.id)
    user_id = str(test_user.id)
    await db_session.commit()
    db_session.expunge_all()

    insights = (await client.get("/api/v1/analytics", headers=auth_headers)).json()
    family = await client.get("/api/v1/analytics/family", headers=auth_headers)

    assert family.status_code == 200, family.text
    mine = next(m for m in family.json()["members"] if m["user_id"] == user_id)
    wardrobe = insights["wardrobe"]
    assert mine["acceptance_rate"] == wardrobe["acceptance_rate"] == 50.0
    assert mine["average_rating"] == wardrobe["average_rating"] == 3.0
    assert mine["looks_worn"] == wardrobe["looks_worn"] == 1
    assert [i["id"] for i in mine["most_worn"]] == [i["id"] for i in insights["most_worn"]]
    assert [i["id"] for i in mine["not_worn_lately"]] == [
        i["id"] for i in insights["not_worn_lately"]
    ]
    # Archived items count for history but not for "not worn lately"; a new item is not listed.
    assert [i["id"] for i in insights["most_worn"]] == [
        str(ids["favourite"]),
        str(ids["archived"]),
        str(ids["forgotten"]),
    ]
    assert [i["id"] for i in insights["not_worn_lately"]] == [str(ids["forgotten"])]
    every_listed = {
        i["id"] for m in family.json()["members"] for i in m["most_worn"] + m["not_worn_lately"]
    }
    assert str(ids["deleted"]) not in every_listed


@pytest.mark.asyncio
async def test_rankings_order_by_stars_and_this_months_wears(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    mine = _item(test_user.id, "Plain tee")
    theirs = _item(member.id, "Wide leggings")
    db_session.add_all([mine, theirs])
    my_look = _look(test_user.id, mine, OutfitStatus.accepted, rating=5, worn_at=date.today())
    their_look = _look(member.id, theirs, OutfitStatus.accepted, rating=4)
    db_session.add_all([my_look, their_look])
    await db_session.flush()
    # A family rating of 3 brings their look's average stars to 3.5.
    db_session.add(FamilyOutfitRating(outfit_id=their_look.id, user_id=test_user.id, rating=3))
    expected = [str(my_look.id), str(their_look.id)]
    user_id, member_id = str(test_user.id), str(member.id)
    await db_session.commit()
    db_session.expunge_all()

    body = (await client.get("/api/v1/analytics/family", headers=auth_headers)).json()

    assert [look["outfit_id"] for look in body["top_rated_looks"]] == expected
    assert [look["average_rating"] for look in body["top_rated_looks"]] == [5.0, 3.5]
    assert body["most_worn_this_month"] == [{"user_id": user_id, "value": 1.0}]
    assert [e["user_id"] for e in body["best_rating_this_month"]] == [user_id, member_id]


@pytest.mark.asyncio
async def test_family_stats_are_refused_outside_the_family(
    client: AsyncClient, test_user, other_user, auth_headers, db_session
):
    alone = await client.get("/api/v1/analytics/family", headers=auth_headers)
    assert alone.status_code == 403
    assert alone.json()["error_code"] == "NOT_IN_FAMILY"

    await _family(db_session, test_user)
    other_id = other_user.id
    await db_session.commit()
    db_session.expunge_all()

    outsider = await client.get(
        f"/api/v1/analytics/family?member_id={other_id}", headers=auth_headers
    )
    assert outsider.status_code == 403
    assert outsider.json()["error_code"] == "MEMBER_NOT_IN_FAMILY"
