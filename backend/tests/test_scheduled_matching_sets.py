"""A schedule can include family members: when it runs it makes a matching set, each person gets
their own look and their own notification, and anyone added can take themselves off."""

from datetime import UTC, datetime, time
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.notification import Notification, NotificationSettings
from app.models.outfit import Outfit, OutfitGroup, OutfitKind, OutfitSource
from app.models.schedule import Schedule, ScheduleMember
from app.services.outfit_group_service import GroupBrief
from app.services.outfit_model import create_outfit
from app.services.recommendation_service import InsufficientWardrobeError
from app.workers.notifications import process_scheduled_notification
from tests.test_outfit_groups import _family, _wardrobe

SUGGEST = "app.services.outfit_group_service.RecommendationService.generate_recommendation"
BRIEF = GroupBrief("smart-casual", ["navy", "white"], None)


def _fake_suggest(db_session, wardrobes, fail_for=()):
    async def suggest(
        *, user, occasion, scheduled_date, group_brief, group_id, source, palette=None
    ):
        if user.id in fail_for:
            raise InsufficientWardrobeError("few")
        outfit = await create_outfit(
            db_session,
            user_id=user.id,
            item_ids=[i.id for i in wardrobes[user.id]],
            occasion=occasion,
            source=source,
            kind=OutfitKind.suggestion,
            scheduled_for=scheduled_date,
            group_id=group_id,
        )
        await db_session.commit()
        return outfit

    return AsyncMock(side_effect=suggest)


def _channel(user_id, topic):
    return NotificationSettings(
        user_id=user_id,
        channel="ntfy",
        enabled=True,
        config={"server": "https://ntfy.sh", "topic": topic},
    )


async def _run(db_session, schedule_id, suggest):
    async def post(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url))

    sent = AsyncMock(side_effect=post)
    with (
        patch("app.workers.notifications.get_db_session", return_value=db_session),
        patch.object(db_session, "close", new_callable=AsyncMock),
        patch(SUGGEST, suggest),
        patch("app.services.outfit_group_service.propose_brief", AsyncMock(return_value=BRIEF)),
        patch.object(httpx.AsyncClient, "post", sent),
    ):
        result = await process_scheduled_notification({"job_try": 1}, str(schedule_id))
    return result, sorted(c.args[0] for c in sent.call_args_list)


async def _schedule_with(db_session, owner_id, member_id) -> Schedule:
    now = datetime.now(UTC)
    schedule = Schedule(
        user_id=owner_id,
        day_of_week=now.weekday(),
        notification_time=time(now.hour, now.minute),
        occasion="casual",
        enabled=True,
    )
    schedule.member_links = [ScheduleMember(user_id=member_id, added_by_id=owner_id)]
    db_session.add(schedule)
    await db_session.commit()
    return schedule


@pytest.mark.asyncio
async def test_a_scheduled_set_gives_each_member_a_look_and_their_own_notification(
    db_session, test_user
):
    member, _ = await _family(db_session, test_user)
    wardrobes = {
        test_user.id: await _wardrobe(db_session, test_user.id),
        member.id: await _wardrobe(db_session, member.id, "white"),
    }
    db_session.add_all([_channel(test_user.id, "owner-topic"), _channel(member.id, "member-topic")])
    schedule = await _schedule_with(db_session, test_user.id, member.id)

    result, posts = await _run(db_session, schedule.id, _fake_suggest(db_session, wardrobes))

    assert result["status"] == "sent", result
    assert sorted(result["notified"]) == sorted([str(test_user.id), str(member.id)])
    assert posts == ["https://ntfy.sh/member-topic", "https://ntfy.sh/owner-topic"]
    group = await db_session.get(OutfitGroup, UUID(result["group_id"]))
    assert group.schedule_id == schedule.id
    looks = (await db_session.execute(select(Outfit).where(Outfit.group_id == group.id))).scalars()
    by_owner = {o.user_id: o for o in looks}
    assert set(by_owner) == {test_user.id, member.id}
    assert all(o.source == OutfitSource.scheduled for o in by_owner.values())
    notified = (
        await db_session.execute(
            select(Notification.user_id, Notification.outfit_id).where(
                Notification.outfit_id.in_([o.id for o in by_owner.values()])
            )
        )
    ).all()
    # Each person is told about their own look only.
    assert sorted(notified) == sorted((uid, o.id) for uid, o in by_owner.items())


@pytest.mark.asyncio
async def test_one_half_failing_still_dresses_and_notifies_the_rest(
    client: AsyncClient, db_session, test_user, auth_headers
):
    member, _ = await _family(db_session, test_user)
    wardrobes = {test_user.id: await _wardrobe(db_session, test_user.id)}
    db_session.add_all([_channel(test_user.id, "owner-topic"), _channel(member.id, "member-topic")])
    schedule = await _schedule_with(db_session, test_user.id, member.id)

    result, posts = await _run(
        db_session, schedule.id, _fake_suggest(db_session, wardrobes, fail_for={member.id})
    )

    assert result["status"] == "sent", result
    assert result["failed"] == {str(member.id): "INSUFFICIENT_WARDROBE"}
    assert posts == ["https://ntfy.sh/owner-topic"]
    # The failure is shown on the set, as for a set started by hand.
    shown = await client.get(f"/api/v1/outfit-groups/{result['group_id']}", headers=auth_headers)
    looks = {look["member_id"]: look for look in shown.json()["looks"]}
    assert looks[str(test_user.id)]["outfit"] is not None
    assert looks[str(member.id)]["outfit"] is None
    assert looks[str(member.id)]["error_code"] == "INSUFFICIENT_WARDROBE"


@pytest.mark.asyncio
async def test_family_members_can_be_added_and_take_themselves_off(
    client: AsyncClient, db_session, test_user, auth_headers
):
    member, member_headers = await _family(db_session, test_user)

    created = await client.post(
        "/api/v1/notifications/schedules",
        json={
            "day_of_week": 5,
            "notification_time": "08:00",
            "occasion": "casual",
            "member_ids": [str(member.id), str(test_user.id)],
        },
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    # The owner is never listed as a member of their own schedule.
    assert created.json()["member_ids"] == [str(member.id)]
    schedule_id = created.json()["id"]

    joined = await client.get("/api/v1/notifications/schedules/joined", headers=member_headers)
    assert [(s["id"], s["owner_name"]) for s in joined.json()] == [(schedule_id, "Test User")]

    off = await client.delete(
        f"/api/v1/notifications/schedules/{schedule_id}/members/me", headers=member_headers
    )
    assert off.status_code == 200, off.text
    again = await client.delete(
        f"/api/v1/notifications/schedules/{schedule_id}/members/me", headers=member_headers
    )
    assert again.status_code == 404
    assert (
        await client.get("/api/v1/notifications/schedules/joined", headers=member_headers)
    ).json() == []
    mine = await client.get(f"/api/v1/notifications/schedules/{schedule_id}", headers=auth_headers)
    assert mine.json()["member_ids"] == []


@pytest.mark.asyncio
async def test_nobody_outside_the_family_can_be_added(
    client: AsyncClient, db_session, test_user, other_user, auth_headers
):
    await _family(db_session, test_user)
    body = {"day_of_week": 1, "notification_time": "07:30", "member_ids": [str(other_user.id)]}

    created = await client.post("/api/v1/notifications/schedules", json=body, headers=auth_headers)

    assert created.status_code == 403
    assert created.json()["error_code"] == "MEMBER_NOT_IN_FAMILY"
    plain = await client.post(
        "/api/v1/notifications/schedules",
        json={"day_of_week": 1, "notification_time": "07:30"},
        headers=auth_headers,
    )
    patched = await client.patch(
        f"/api/v1/notifications/schedules/{plain.json()['id']}",
        json={"member_ids": [str(other_user.id)]},
        headers=auth_headers,
    )
    assert patched.status_code == 403
    assert patched.json()["error_code"] == "MEMBER_NOT_IN_FAMILY"
