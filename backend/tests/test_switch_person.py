"""Family members can switch to each other: the app then acts as that member."""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.models.family import Family
from app.utils.auth import ACT_AS_COOKIE
from tests.test_family_wardrobe import _item, _user


async def _family_with_member(db_session, test_user):
    family = Family(name="Home", invite_code=f"FAM{uuid4().hex[:6]}", created_by=test_user.id)
    db_session.add(family)
    await db_session.flush()
    test_user.family_id = family.id
    member = _user(family.id)
    db_session.add(member)
    await db_session.flush()
    return member


def _as(headers: dict, member_id) -> dict:
    return {**headers, "Cookie": f"{ACT_AS_COOKIE}={member_id}"}


@pytest.mark.asyncio
async def test_switched_to_a_family_member_you_see_and_change_their_wardrobe(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    theirs = _item(member.id, "Wide leggings")
    db_session.add_all([theirs, _item(test_user.id, "My shirt")])
    await db_session.commit()
    item_id = theirs.id

    listed = await client.get("/api/v1/items", headers=_as(auth_headers, member.id))
    renamed = await client.patch(
        f"/api/v1/items/{item_id}",
        headers=_as(auth_headers, member.id),
        json={"name": "Black leggings"},
    )
    own = await client.get("/api/v1/items", headers=auth_headers)

    assert [item["name"] for item in listed.json()["items"]] == ["Wide leggings"]
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Black leggings"
    assert [item["name"] for item in own.json()["items"]] == ["My shirt"]


@pytest.mark.asyncio
async def test_switching_to_someone_outside_the_family_falls_back_to_yourself(
    client: AsyncClient, test_user, auth_headers, db_session
):
    stranger = _user()
    db_session.add_all(
        [stranger, _item(stranger.id, "Their coat"), _item(test_user.id, "My shirt")]
    )
    await db_session.commit()

    response = await client.get("/api/v1/items", headers=_as(auth_headers, stranger.id))

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == ["My shirt"]
    assert f'{ACT_AS_COOKIE}=""' in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["not-a-uuid", "left-family"])
async def test_a_stale_switch_cookie_is_cleared_and_you_stay_yourself(
    client: AsyncClient, test_user, auth_headers, db_session, value
):
    if value == "left-family":
        member = await _family_with_member(db_session, test_user)
        member.family_id = None
        value = str(member.id)
    db_session.add(_item(test_user.id, "My shirt"))
    await db_session.commit()

    response = await client.get("/api/v1/items", headers=_as(auth_headers, value))
    me = await client.get("/api/v1/users/me", headers=_as(auth_headers, value))

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()["items"]] == ["My shirt"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert me.status_code == 200
    assert me.json()["id"] == str(test_user.id)


@pytest.mark.asyncio
async def test_family_and_account_changes_need_you_to_switch_back(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    await db_session.commit()

    leave = await client.post("/api/v1/families/me/leave", headers=_as(auth_headers, member.id))
    keys = await client.get("/api/v1/auth/api-keys", headers=_as(auth_headers, member.id))

    assert leave.status_code == 403
    assert leave.json()["error_code"] == "ACT_AS_BLOCKED"
    assert keys.status_code == 403


@pytest.mark.asyncio
async def test_outfit_suggestions_work_while_switched_to_a_family_member(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    await db_session.commit()

    # No occasion, so the member's preferences are read for the default; no location, so it stops there.
    response = await client.post(
        "/api/v1/outfits/suggest-options", headers=_as(auth_headers, member.id), json={}
    )

    assert response.status_code == 400, response.text
    assert response.json()["error_code"] == "LOCATION_NOT_SET"
