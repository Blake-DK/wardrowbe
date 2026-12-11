"""Switch person records who really acted, keeps it out of the owner's learning, and is refused
to a child."""

from datetime import date

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.item import ItemHistory, WashHistory
from app.models.learning import ItemPairScore
from app.models.outfit import (
    FamilyOutfitRating,
    Outfit,
    OutfitItem,
    OutfitSource,
    OutfitStatus,
    UserFeedback,
)
from tests.test_family_wardrobe import _item, _user
from tests.test_switch_person import _as, _family_with_member


async def _outfit(db_session, user_id, status=OutfitStatus.pending, scheduled_for=None) -> Outfit:
    items = [_item(user_id, "Plain top"), _item(user_id, "Dark jeans")]
    db_session.add_all(items)
    outfit = Outfit(
        user_id=user_id,
        occasion="casual",
        status=status,
        source=OutfitSource.on_demand,
        scheduled_for=scheduled_for,
    )
    db_session.add(outfit)
    await db_session.flush()
    for position, item in enumerate(items):
        db_session.add(OutfitItem(outfit_id=outfit.id, item_id=item.id, position=position))
    await db_session.commit()
    # Each request loads its own copy, as it would in its own session.
    db_session.expunge_all()
    return outfit


@pytest.mark.asyncio
async def test_an_answer_while_switched_records_the_real_person_and_the_owner_records_none(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    outfit = await _outfit(db_session, member.id)

    switched = await client.post(
        f"/api/v1/outfits/{outfit.id}/reject", headers=_as(auth_headers, member.id)
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["answered_by_id"] == str(test_user.id)

    mine = await _outfit(db_session, test_user.id)
    own = await client.post(f"/api/v1/outfits/{mine.id}/accept", headers=auth_headers)
    assert own.status_code == 200, own.text
    assert own.json()["answered_by_id"] is None


@pytest.mark.asyncio
async def test_feedback_while_switched_records_the_real_person_and_teaches_the_owner_nothing(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    on_behalf = await _outfit(db_session, member.id)

    response = await client.post(
        f"/api/v1/outfits/{on_behalf.id}/feedback",
        headers=_as(auth_headers, member.id),
        json={"accepted": True, "rating": 5, "comment": "Looks smart"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["given_by_id"] == str(test_user.id)
    db_session.expire_all()
    feedback = await db_session.scalar(
        select(UserFeedback).where(UserFeedback.outfit_id == on_behalf.id)
    )
    assert feedback.given_by_id == test_user.id
    pairs = await db_session.scalars(
        select(ItemPairScore).where(ItemPairScore.user_id == member.id)
    )
    assert list(pairs) == []
    outfit = await client.get(
        f"/api/v1/outfits/{on_behalf.id}", headers=_as(auth_headers, member.id)
    )
    assert outfit.json()["status"] == "accepted"
    assert outfit.json()["answered_by_id"] == str(test_user.id)
    assert outfit.json()["feedback"]["given_by_id"] == str(test_user.id)


@pytest.mark.asyncio
async def test_the_owners_own_feedback_records_none_and_reaches_their_learning(
    client: AsyncClient, test_user, auth_headers, db_session
):
    own = await _outfit(db_session, test_user.id)

    response = await client.post(
        f"/api/v1/outfits/{own.id}/feedback",
        headers=auth_headers,
        json={"accepted": True, "rating": 5},
    )

    assert response.status_code == 200, response.text
    assert response.json()["given_by_id"] is None
    db_session.expire_all()
    pairs = await db_session.scalars(
        select(ItemPairScore).where(ItemPairScore.user_id == test_user.id)
    )
    assert len(list(pairs)) == 1


@pytest.mark.asyncio
async def test_wears_and_washes_logged_while_switched_record_the_real_person(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    theirs = _item(member.id, "Wool jumper")
    mine = _item(test_user.id, "Cotton shirt")
    db_session.add_all([theirs, mine])
    await db_session.commit()
    db_session.expunge_all()
    headers = _as(auth_headers, member.id)

    wore = await client.post(f"/api/v1/items/{theirs.id}/wear", headers=headers, json={})
    washed = await client.post(f"/api/v1/items/{theirs.id}/wash", headers=headers, json={})
    own = await client.post(f"/api/v1/items/{mine.id}/wear", headers=auth_headers, json={})
    history = await client.get(f"/api/v1/items/{theirs.id}/history", headers=headers)
    washes = await client.get(f"/api/v1/items/{theirs.id}/wash-history", headers=headers)

    assert (wore.status_code, washed.status_code, own.status_code) == (200, 200, 200)
    assert history.json()[0]["logged_by_id"] == str(test_user.id)
    assert washes.json()[0]["logged_by_id"] == str(test_user.id)
    db_session.expire_all()
    own_wear = await db_session.scalar(select(ItemHistory).where(ItemHistory.item_id == mine.id))
    assert own_wear.logged_by_id is None
    wash = await db_session.scalar(select(WashHistory).where(WashHistory.item_id == theirs.id))
    assert wash.logged_by_id == test_user.id


@pytest.mark.asyncio
async def test_a_family_rating_given_while_switched_records_the_real_person(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    other = _user(test_user.family_id)
    db_session.add(other)
    await db_session.flush()
    outfit = await _outfit(
        db_session, other.id, status=OutfitStatus.accepted, scheduled_for=date.today()
    )

    response = await client.post(
        f"/api/v1/outfits/{outfit.id}/family-rating",
        headers=_as(auth_headers, member.id),
        json={"rating": 4, "comment": "Nice colours"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["user_id"] == str(member.id)
    assert response.json()["given_by_id"] == str(test_user.id)
    db_session.expire_all()
    rating = await db_session.scalar(
        select(FamilyOutfitRating).where(FamilyOutfitRating.outfit_id == outfit.id)
    )
    assert rating.given_by_id == test_user.id


@pytest.mark.asyncio
async def test_a_child_is_refused_switching_and_the_switch_is_cleared(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    test_user.life_stage = "child"
    await db_session.commit()

    refused = await client.get("/api/v1/items", headers=_as(auth_headers, member.id))
    own = await client.get("/api/v1/users/me", headers=auth_headers)

    assert refused.status_code == 403
    assert refused.json()["error_code"] == "ACT_AS_CHILD"
    assert "Max-Age=0" in refused.headers["set-cookie"]
    assert own.status_code == 200
    assert own.json()["id"] == str(test_user.id)


@pytest.mark.asyncio
async def test_an_adult_may_switch_to_a_child(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    member.life_stage = "child"
    await db_session.commit()

    me = await client.get("/api/v1/users/me", headers=_as(auth_headers, member.id))
    family = await client.get("/api/v1/families/me", headers=auth_headers)

    assert me.status_code == 200, me.text
    assert me.json()["id"] == str(member.id)
    stages = {m["id"]: m["life_stage"] for m in family.json()["members"]}
    assert stages[str(member.id)] == "child"
