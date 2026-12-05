"""Family members can look at each other's wardrobes; nobody else can."""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.models.family import Family
from app.models.item import ClothingItem, ItemStatus
from app.models.user import User


def _user(family_id=None) -> User:
    return User(
        id=uuid4(),
        external_id=f"member-{uuid4()}",
        email=f"member-{uuid4()}@example.com",
        display_name="Bramble",
        timezone="UTC",
        is_active=True,
        family_id=family_id,
    )


def _item(user_id, name: str) -> ClothingItem:
    return ClothingItem(
        user_id=user_id,
        type="leggings",
        name=name,
        image_path=f"{user_id}/{uuid4().hex}.jpg",
        status=ItemStatus.ready,
    )


@pytest.mark.asyncio
async def test_a_family_member_sees_the_others_wardrobe(
    client: AsyncClient, test_user, auth_headers, db_session
):
    family = Family(name="Home", invite_code=f"FAM{uuid4().hex[:6]}", created_by=test_user.id)
    db_session.add(family)
    await db_session.flush()
    test_user.family_id = family.id
    member = _user(family.id)
    db_session.add(member)
    await db_session.flush()
    db_session.add_all([_item(member.id, "Wide leggings"), _item(test_user.id, "My shirt")])
    await db_session.commit()

    response = await client.get(
        "/api/v1/items", headers=auth_headers, params={"family_member_id": str(member.id)}
    )

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == ["Wide leggings"]


@pytest.mark.asyncio
async def test_someone_outside_the_family_is_refused(
    client: AsyncClient, test_user, auth_headers, db_session
):
    stranger = _user()
    db_session.add(stranger)
    await db_session.flush()
    db_session.add(_item(stranger.id, "Not yours"))
    await db_session.commit()

    response = await client.get(
        "/api/v1/items", headers=auth_headers, params={"family_member_id": str(stranger.id)}
    )

    assert response.status_code == 403
