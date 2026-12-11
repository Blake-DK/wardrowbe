"""Fixes after the review of the 2026-12-11 pieces: a child cannot lift the child limits, someone
else's answer stays theirs, a reason decides what the style profile learns, a scheduled set
survives a retry and a departed member, and a dead outfit try-on does not stay running."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.outfit import Outfit, OutfitGroup, OutfitStatus
from app.models.try_on import OutfitTryOn
from app.services.learning_service import LearningService, _disliked_item
from app.workers import outfit_try_on as outfit_worker
from app.workers.notifications import process_scheduled_notification
from tests.test_outfit_groups import _family, _wardrobe
from tests.test_outfit_try_on import _no_lock, _reload, _row, storage  # noqa: F401
from tests.test_outfit_try_on import _outfit as _try_on_outfit
from tests.test_scheduled_matching_sets import (
    BRIEF,
    SUGGEST,
    _channel,
    _fake_suggest,
    _schedule_with,
)
from tests.test_switch_person import _as, _family_with_member
from tests.test_switch_person_attribution import _outfit
from tests.test_try_on import enabled  # noqa: F401


@pytest.mark.asyncio
async def test_a_child_cannot_lift_their_own_life_stage_but_an_adult_switched_to_them_can(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    member.life_stage = "child"
    test_user.life_stage = "child"
    await db_session.commit()

    own = await client.patch("/api/v1/users/me", json={"life_stage": None}, headers=auth_headers)
    assert own.status_code == 403
    assert own.json()["error_code"] == "LIFE_STAGE_LOCKED"

    test_user.life_stage = "adult"
    await db_session.commit()
    by_adult = await client.patch(
        "/api/v1/users/me",
        json={"life_stage": "adult"},
        headers=_as(auth_headers, member.id),
    )
    assert by_adult.status_code == 200, by_adult.text
    assert by_adult.json()["life_stage"] == "adult"


@pytest.mark.asyncio
async def test_the_owners_later_answer_does_not_take_over_someone_elses(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member, member_headers = await _family(db_session, test_user)
    outfit = await _outfit(db_session, member.id)

    switched = await client.post(
        f"/api/v1/outfits/{outfit.id}/accept", headers=_as(auth_headers, member.id)
    )
    assert switched.status_code == 200, switched.text

    # The owner answers again later, signed in as themself.
    own = await client.post(f"/api/v1/outfits/{outfit.id}/reject", headers=member_headers)

    assert own.status_code == 200, own.text
    assert own.json()["answered_by_id"] == str(test_user.id)
    assert own.json()["feedback"]["given_by_id"] == str(test_user.id)


def _signal_outfit(reason_code, reason_item_id=None):
    feedback = SimpleNamespace(
        rating=None,
        worn_at=None,
        actually_worn=None,
        worn_with_modifications=False,
        wore_instead_items=None,
        reason_code=reason_code,
        reason_item_id=reason_item_id,
    )
    return SimpleNamespace(status=OutfitStatus.rejected, feedback=feedback)


@pytest.mark.parametrize(
    "reason, counts",
    [
        (None, True),
        ("dont_go_together", True),
        ("not_my_style", True),
        ("dont_like_item", True),
        ("wrong_weather", False),
        ("wrong_occasion", False),
        ("item_unavailable", False),
        ("other", False),
    ],
)
def test_a_dismiss_reason_decides_whether_the_style_profile_is_marked_down(reason, counts):
    signal = LearningService(db=None)._get_outfit_signal(_signal_outfit(reason))
    assert (signal < 0) is counts


def test_i_dont_like_one_item_names_only_that_item():
    item_id = uuid4()
    assert _disliked_item(_signal_outfit("dont_like_item", item_id)) == item_id
    assert _disliked_item(_signal_outfit("not_my_style")) is None


@pytest.mark.asyncio
async def test_a_retry_dresses_the_people_an_earlier_try_did_not_reach(db_session, test_user):
    member, _ = await _family(db_session, test_user)
    wardrobes = {
        test_user.id: await _wardrobe(db_session, test_user.id),
        member.id: await _wardrobe(db_session, member.id, "white"),
    }
    db_session.add_all([_channel(test_user.id, "owner-topic"), _channel(member.id, "member-topic")])
    schedule = await _schedule_with(db_session, test_user.id, member.id)
    enqueued = datetime.now(UTC) - timedelta(minutes=1)
    # The first try made the set and the owner's look, then died.
    group = OutfitGroup(
        family_id=test_user.family_id,
        created_by=test_user.id,
        occasion="casual",
        day=enqueued.date(),
        formality=BRIEF.formality,
        palette=BRIEF.palette,
        schedule_id=schedule.id,
    )
    db_session.add(group)
    await db_session.commit()
    suggest = _fake_suggest(db_session, wardrobes)
    await suggest(
        user=test_user,
        occasion="casual",
        scheduled_date=group.day,
        group_brief="",
        group_id=group.id,
        source=None,
    )
    suggest.reset_mock()

    async def post(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("POST", url))

    with (
        patch("app.workers.notifications.get_db_session", return_value=db_session),
        patch.object(db_session, "close", new_callable=AsyncMock),
        patch(SUGGEST, suggest),
        patch("app.services.outfit_group_service.propose_brief", AsyncMock(return_value=BRIEF)),
        patch.object(httpx.AsyncClient, "post", AsyncMock(side_effect=post)),
    ):
        result = await process_scheduled_notification(
            {"job_try": 2, "enqueue_time": enqueued}, str(schedule.id)
        )

    assert result["status"] == "sent", result
    assert result["group_id"] == str(group.id)
    assert [c.kwargs["user"].id for c in suggest.call_args_list] == [member.id]
    looks = (
        await db_session.scalars(select(Outfit.user_id).where(Outfit.group_id == group.id))
    ).all()
    assert sorted(looks) == sorted([test_user.id, member.id])


@pytest.mark.asyncio
async def test_the_owner_can_still_edit_members_after_one_left_the_family(
    client: AsyncClient, db_session, test_user, auth_headers
):
    member, _ = await _family(db_session, test_user)
    schedule = await _schedule_with(db_session, test_user.id, member.id)
    member.family_id = None
    await db_session.commit()

    patched = await client.patch(
        f"/api/v1/notifications/schedules/{schedule.id}",
        json={"member_ids": [str(member.id)], "occasion": "formal"},
        headers=auth_headers,
    )

    assert patched.status_code == 200, patched.text


@pytest.mark.usefixtures("enabled")
async def test_an_unexpected_error_marks_the_outfit_try_on_failed(
    db_session,
    session_maker,
    test_user,
    make_item,
    storage,  # noqa: F811
    monkeypatch,
):
    outfit, _ = await _try_on_outfit(db_session, test_user, make_item, storage, ["jeans"])
    row_id = (await _row(db_session, test_user, outfit)).id

    async def broken(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(outfit_worker.try_on_service, "render", broken)

    with pytest.raises(RuntimeError):
        await outfit_worker.generate_outfit_try_on(
            {"db_session_factory": session_maker}, str(row_id)
        )

    row = await _reload(db_session, row_id)
    assert (row.status, row.error_code) == ("failed", "TRY_ON_FAILED")


@pytest.mark.usefixtures("enabled")
async def test_a_try_on_whose_job_died_shows_as_failed(
    client: AsyncClient,
    db_session,
    test_user,
    make_item,
    storage,  # noqa: F811
    auth_headers,
):
    outfit, _ = await _try_on_outfit(db_session, test_user, make_item, storage, ["jeans"])
    row = await _row(db_session, test_user, outfit)
    row.status = "processing"
    row.created_at = datetime.now(UTC) - timedelta(
        seconds=outfit_worker.outfit_try_on_job_timeout_seconds() + 120
    )
    await db_session.commit()

    shown = await client.get(f"/api/v1/try-on/outfits/{outfit.id}", headers=auth_headers)

    assert shown.status_code == 200, shown.text
    assert (shown.json()["status"], shown.json()["error_code"]) == ("failed", "TRY_ON_TIMED_OUT")
    stored = await db_session.get(OutfitTryOn, row.id)
    assert stored.status == "failed"
