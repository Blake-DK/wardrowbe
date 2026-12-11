"""Matching outfits across family members: a shared brief, then each person's own look."""

from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.api.auth import create_access_token
from app.models.family import Family
from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import Outfit, OutfitKind, OutfitSource, OutfitStatus
from app.models.user import User
from app.services.outfit_group_service import GroupBrief, fallback_brief, propose_brief
from app.services.outfit_model import create_outfit
from app.services.recommendation_service import InsufficientWardrobeError
from app.utils.timezone import get_user_today
from tests.identity_helpers import add_users_with_identities

BRIEF = {"formality": "smart-casual", "palette": ["navy", "white"], "style_word": "crisp"}


async def _family(db_session, test_user):
    family = Family(name="Family", invite_code=f"FAM{uuid4().hex[:6]}", created_by=test_user.id)
    db_session.add(family)
    await db_session.flush()
    test_user.family_id = family.id
    member = User(
        id=uuid4(),
        external_id=f"member-{uuid4()}",
        email=f"member-{uuid4()}@example.com",
        display_name="Member",
        timezone="UTC",
        is_active=True,
        family_id=family.id,
    )
    (identity,) = await add_users_with_identities(db_session, member)
    await db_session.commit()
    token = create_access_token(member.id, identity.id)
    return member, {"Authorization": f"Bearer {token}"}


async def _wardrobe(db_session, user_id, colour="navy"):
    items = [
        ClothingItem(
            id=uuid4(),
            user_id=user_id,
            type=item_type,
            image_path=f"test/{uuid4()}.jpg",
            status=ItemStatus.ready,
            primary_color=colour,
        )
        for item_type in ("t-shirt", "jeans")
    ]
    db_session.add_all(items)
    await db_session.commit()
    return items


def _fake_suggest(db_session, wardrobes, fail_for=()):
    """Stands in for Suggest: one look per person from their own items, in the set."""

    async def suggest(
        *, user, occasion, scheduled_date, group_brief, group_id, source=None, palette=None
    ):
        if user.id in fail_for:
            raise InsufficientWardrobeError("few")
        outfit = await create_outfit(
            db_session,
            user_id=user.id,
            item_ids=[i.id for i in wardrobes[user.id]],
            occasion=occasion,
            source=OutfitSource.on_demand,
            kind=OutfitKind.suggestion,
            scheduled_for=scheduled_date,
            group_id=group_id,
        )
        await db_session.commit()
        return outfit

    return AsyncMock(side_effect=suggest)


def test_the_brief_keeps_only_known_formality_and_colours():
    brief = GroupBrief.clean(
        "Smart-Casual", ["Navy", "sparkly", "white", "navy", "grey"], "  crisp "
    )
    assert brief == GroupBrief("smart-casual", ["navy", "white", "gray"], "crisp")
    assert GroupBrief.clean("very fancy", [], "").formality is None
    section = brief.prompt_section()
    assert "THE GROUP'S BRIEF" in section
    assert "navy, white, gray" in section


def test_the_worked_out_brief_uses_the_colours_most_wardrobes_share():
    summaries = [
        {"colours": ["navy", "white", "red"], "formality": []},
        {"colours": ["navy", "white", "green"], "formality": []},
    ]
    brief = fallback_brief(summaries, "casual")
    assert brief.palette[:2] == ["navy", "white"]
    assert brief.formality == "casual"


@pytest.mark.asyncio
async def test_a_proposed_brief_falls_back_when_the_model_fails(db_session, test_user):
    await _wardrobe(db_session, test_user.id, "navy")
    with patch(
        "app.services.outfit_group_service.AIService.generate_text",
        AsyncMock(side_effect=RuntimeError("down")),
    ):
        brief = await propose_brief(db_session, test_user, [test_user], "casual")
    assert brief.palette == ["navy"]
    assert brief.formality == "casual"

    with patch(
        "app.services.outfit_group_service.AIService.generate_text",
        AsyncMock(
            return_value='{"formality": "casual", "palette": ["navy", "beige"], "style_word": "easy"}'
        ),
    ):
        brief = await propose_brief(db_session, test_user, [test_user], "casual")
    assert brief == GroupBrief("casual", ["navy", "beige"], "easy")


@pytest.mark.asyncio
async def test_a_set_gives_each_person_their_own_look_against_the_brief(
    client: AsyncClient, db_session, test_user, auth_headers
):
    member, member_headers = await _family(db_session, test_user)
    wardrobes = {
        test_user.id: await _wardrobe(db_session, test_user.id),
        member.id: await _wardrobe(db_session, member.id, "white"),
    }
    suggest = _fake_suggest(db_session, wardrobes)

    with patch(
        "app.services.outfit_group_service.RecommendationService.generate_recommendation", suggest
    ):
        response = await client.post(
            "/api/v1/outfit-groups",
            json={
                "member_ids": [str(test_user.id), str(member.id)],
                "occasion": "casual",
                "brief": BRIEF,
            },
            headers=auth_headers,
        )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["brief"] == BRIEF
    assert body["day"] == get_user_today(test_user).isoformat()
    looks = {look["member_id"]: look for look in body["looks"]}
    assert looks[str(test_user.id)]["is_you"] is True
    assert looks[str(member.id)]["is_you"] is False
    # Each look is built from the wearer's own wardrobe and owned by them.
    member_items = {str(i.id) for i in wardrobes[member.id]}
    assert {i["id"] for i in looks[str(member.id)]["outfit"]["items"]} == member_items
    assert [c.kwargs["user"].id for c in suggest.call_args_list] == [test_user.id, member.id]
    assert all("navy, white" in c.kwargs["group_brief"] for c in suggest.call_args_list)

    # Nobody answers for another: the member's look cannot be accepted by the starter.
    member_outfit = looks[str(member.id)]["outfit"]["id"]
    refused = await client.post(f"/api/v1/outfits/{member_outfit}/accept", headers=auth_headers)
    assert refused.status_code == 404
    accepted = await client.post(f"/api/v1/outfits/{member_outfit}/accept", headers=member_headers)
    assert accepted.status_code == 200

    # The member sees the same set.
    shown = await client.get(f"/api/v1/outfit-groups/{body['id']}", headers=member_headers)
    assert {look["member_id"] for look in shown.json()["looks"]} == set(looks)


@pytest.mark.asyncio
async def test_one_person_failing_does_not_stop_the_others_and_can_be_asked_again(
    client: AsyncClient, db_session, test_user, auth_headers
):
    member, _ = await _family(db_session, test_user)
    wardrobes = {
        test_user.id: await _wardrobe(db_session, test_user.id),
        member.id: await _wardrobe(db_session, member.id),
    }

    with patch(
        "app.services.outfit_group_service.RecommendationService.generate_recommendation",
        _fake_suggest(db_session, wardrobes, fail_for={member.id}),
    ):
        started = await client.post(
            "/api/v1/outfit-groups",
            json={
                "member_ids": [str(test_user.id), str(member.id)],
                "occasion": "casual",
                "brief": BRIEF,
            },
            headers=auth_headers,
        )
    looks = {look["member_id"]: look for look in started.json()["looks"]}
    assert looks[str(member.id)]["outfit"] is None
    assert looks[str(member.id)]["error_code"] == "INSUFFICIENT_WARDROBE"

    group_id = started.json()["id"]
    edited = await client.patch(
        f"/api/v1/outfit-groups/{group_id}",
        json={"brief": {"formality": "casual", "palette": ["white", "beige"], "style_word": None}},
        headers=auth_headers,
    )
    assert edited.json()["brief"]["palette"] == ["white", "beige"]

    again = _fake_suggest(db_session, wardrobes)
    with patch(
        "app.services.outfit_group_service.RecommendationService.generate_recommendation", again
    ):
        redone = await client.post(
            f"/api/v1/outfit-groups/{group_id}/again",
            json={"member_ids": [str(member.id)]},
            headers=auth_headers,
        )
    assert [c.kwargs["user"].id for c in again.call_args_list] == [member.id]
    assert "white, beige" in again.call_args.kwargs["group_brief"]
    looks = {look["member_id"]: look for look in redone.json()["looks"]}
    assert looks[str(member.id)]["outfit"] is not None


@pytest.mark.asyncio
async def test_suggest_again_replaces_the_unanswered_look_and_keeps_an_accepted_one(
    client: AsyncClient, db_session, test_user, auth_headers
):
    member, member_headers = await _family(db_session, test_user)
    wardrobes = {
        test_user.id: await _wardrobe(db_session, test_user.id),
        member.id: await _wardrobe(db_session, member.id),
    }
    with patch(
        "app.services.outfit_group_service.RecommendationService.generate_recommendation",
        _fake_suggest(db_session, wardrobes),
    ):
        started = await client.post(
            "/api/v1/outfit-groups",
            json={
                "member_ids": [str(test_user.id), str(member.id)],
                "occasion": "casual",
                "brief": BRIEF,
            },
            headers=auth_headers,
        )
    group_id = started.json()["id"]
    first = {look["member_id"]: look["outfit"]["id"] for look in started.json()["looks"]}
    member_look = first[str(member.id)]
    accepted = await client.post(f"/api/v1/outfits/{member_look}/accept", headers=member_headers)
    assert accepted.status_code == 200

    again = _fake_suggest(db_session, wardrobes)
    with patch(
        "app.services.outfit_group_service.RecommendationService.generate_recommendation", again
    ):
        await client.post(
            f"/api/v1/outfit-groups/{group_id}/again",
            json={"member_ids": [str(test_user.id), str(member.id)]},
            headers=auth_headers,
        )

    # Only the person who had not accepted gets a new look, against the brief's colours.
    assert [c.kwargs["user"].id for c in again.call_args_list] == [test_user.id]
    assert again.call_args.kwargs["palette"] == ["navy", "white"]
    statuses = dict(
        (
            await db_session.execute(
                select(Outfit.id, Outfit.status).where(Outfit.group_id == UUID(group_id))
            )
        ).all()
    )
    assert statuses[UUID(first[str(test_user.id)])] == OutfitStatus.skipped
    assert statuses[UUID(member_look)] == OutfitStatus.accepted


@pytest.mark.asyncio
async def test_only_family_members_can_be_in_a_set(
    client: AsyncClient, db_session, test_user, auth_headers
):
    await _family(db_session, test_user)
    stranger = User(
        id=uuid4(),
        external_id=f"stranger-{uuid4()}",
        email=f"stranger-{uuid4()}@example.com",
        display_name="Stranger",
        timezone="UTC",
        is_active=True,
    )
    await add_users_with_identities(db_session, stranger)
    await db_session.commit()

    response = await client.post(
        "/api/v1/outfit-groups",
        json={"member_ids": [str(stranger.id)], "occasion": "casual", "brief": BRIEF},
        headers=auth_headers,
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "MEMBER_NOT_IN_FAMILY"
    missing = await client.get(f"/api/v1/outfit-groups/{uuid4()}", headers=auth_headers)
    assert missing.json()["error_code"] == "OUTFIT_GROUP_NOT_FOUND"
