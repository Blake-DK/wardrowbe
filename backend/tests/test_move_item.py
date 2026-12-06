"""Moving an item to another family member's wardrobe."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.family import Family
from app.models.item import ClothingItem, ItemStatus
from app.models.learning import ItemPairScore
from app.models.user import User


def _member(family_id) -> User:
    return User(
        id=uuid4(),
        external_id=f"member-{uuid4()}",
        email=f"member-{uuid4()}@example.com",
        display_name="owly",
        timezone="UTC",
        is_active=True,
        family_id=family_id,
    )


def _item(user_id) -> ClothingItem:
    return ClothingItem(
        user_id=user_id,
        type="shirt",
        image_path=f"{user_id}/{uuid4().hex}.jpg",
        status=ItemStatus.ready,
    )


async def _family(db_session, user) -> User:
    family = Family(name="Home", invite_code=f"FAM{uuid4().hex[:6]}", created_by=user.id)
    db_session.add(family)
    await db_session.flush()
    user.family_id = family.id
    member = _member(family.id)
    db_session.add(member)
    await db_session.commit()
    return member


@pytest.mark.asyncio
async def test_an_item_moves_to_a_family_member_and_leaves_its_pairings_behind(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    shirt, trousers = _item(test_user.id), _item(test_user.id)
    db_session.add_all([shirt, trousers])
    await db_session.flush()
    first, second = sorted([shirt.id, trousers.id])
    db_session.add(ItemPairScore(user_id=test_user.id, item1_id=first, item2_id=second))
    await db_session.commit()

    response = await client.post(
        f"/api/v1/items/{shirt.id}/move", headers=auth_headers, json={"user_id": str(member.id)}
    )

    assert response.status_code == 200, response.text
    await db_session.refresh(shirt)
    assert shirt.user_id == member.id
    left = await db_session.scalars(
        select(ItemPairScore).where(
            ItemPairScore.item1_id == first, ItemPairScore.item2_id == second
        )
    )
    assert left.all() == []
    # It has left the owner's wardrobe.
    response = await client.get(f"/api/v1/items/{shirt.id}", headers=auth_headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_no_one_outside_the_family_can_be_given_an_item(
    client: AsyncClient, test_user, other_user, auth_headers, db_session
):
    await _family(db_session, test_user)
    shirt = _item(test_user.id)
    db_session.add(shirt)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/items/{shirt.id}/move", headers=auth_headers, json={"user_id": str(other_user.id)}
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "MEMBER_NOT_IN_FAMILY"
    await db_session.refresh(shirt)
    assert shirt.user_id == test_user.id


@pytest.mark.asyncio
async def test_only_your_own_items_can_be_moved(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    theirs = _item(member.id)
    db_session.add(theirs)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/items/{theirs.id}/move", headers=auth_headers, json={"user_id": str(member.id)}
    )

    assert response.status_code == 404
