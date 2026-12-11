"""Accept or Dismiss with an optional reason: what is stored, and what pair learning takes."""

from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.learning import ItemPairScore
from app.models.outfit import (
    Outfit,
    OutfitItem,
    OutfitKind,
    OutfitSource,
    OutfitStatus,
    UserFeedback,
)
from app.services.learning_service import (
    FULL_ANSWER_WEIGHT,
    PLAIN_ANSWER_WEIGHT,
    LearningService,
    _PairTally,
    answer_weight,
)
from app.services.style_insights import outfit_line
from tests.test_family_wardrobe import _item
from tests.test_switch_person import _as, _family_with_member


async def _outfit(db_session, user_id, items=None) -> tuple[Outfit, list]:
    if items is None:
        items = [_item(user_id, "Plain top"), _item(user_id, "Dark jeans"), _item(user_id, "Boots")]
        db_session.add_all(items)
    outfit = Outfit(
        user_id=user_id,
        occasion="casual",
        status=OutfitStatus.pending,
        source=OutfitSource.on_demand,
        kind=OutfitKind.suggestion.value,
    )
    db_session.add(outfit)
    await db_session.flush()
    for position, item in enumerate(items):
        db_session.add(OutfitItem(outfit_id=outfit.id, item_id=item.id, position=position))
    await db_session.commit()
    ids = [item.id for item in items]
    db_session.expunge_all()
    return outfit, ids


async def _pairs(db_session, user_id) -> dict[frozenset, ItemPairScore]:
    db_session.expire_all()
    rows = await db_session.scalars(select(ItemPairScore).where(ItemPairScore.user_id == user_id))
    return {frozenset((row.item1_id, row.item2_id)): row for row in rows}


async def _feedback(db_session, outfit_id) -> UserFeedback:
    db_session.expire_all()
    return await db_session.scalar(select(UserFeedback).where(UserFeedback.outfit_id == outfit_id))


@pytest.mark.asyncio
async def test_answering_without_a_reason_works_as_before_and_teaches_a_weak_yes(
    client: AsyncClient, test_user, auth_headers, db_session
):
    outfit, ids = await _outfit(db_session, test_user.id)

    response = await client.post(f"/api/v1/outfits/{outfit.id}/accept", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "accepted"
    feedback = await _feedback(db_session, outfit.id)
    assert (feedback.accepted, feedback.reason_code, feedback.reason_note) == (True, None, None)
    pairs = await _pairs(db_session, test_user.id)
    assert len(pairs) == 3
    assert all((p.times_paired, p.times_accepted) == (1, 1) for p in pairs.values())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "counted"),
    [
        pytest.param(None, "all", id="no-reason"),
        pytest.param({"reason_code": "dont_go_together"}, "all", id="dont_go_together"),
        pytest.param({"reason_code": "not_my_style"}, "all", id="not_my_style"),
        pytest.param({"reason_code": "dont_like_item"}, "none", id="dont_like_item-no-item"),
        pytest.param({"reason_code": "dont_like_item", "item": 0}, "first", id="dont_like_item"),
        pytest.param({"reason_code": "wrong_weather"}, "none", id="wrong_weather"),
        pytest.param({"reason_code": "wrong_occasion"}, "none", id="wrong_occasion"),
        pytest.param({"reason_code": "item_unavailable"}, "none", id="item_unavailable"),
        pytest.param({"reason_code": "other", "reason_note": "Too warm"}, "none", id="other"),
    ],
)
async def test_each_dismiss_reason_counts_against_the_right_pairs(
    client: AsyncClient, test_user, auth_headers, db_session, body, counted
):
    outfit, ids = await _outfit(db_session, test_user.id)
    if body and "item" in body:
        body = {**body, "reason_item_id": str(ids[body.pop("item")])}

    response = await client.post(
        f"/api/v1/outfits/{outfit.id}/reject", headers=auth_headers, json=body
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"
    feedback = await _feedback(db_session, outfit.id)
    assert feedback.accepted is False
    assert feedback.reason_code == (body or {}).get("reason_code")
    pairs = await _pairs(db_session, test_user.id)
    expected = {
        "all": {frozenset(p) for p in [(ids[0], ids[1]), (ids[0], ids[2]), (ids[1], ids[2])]},
        "first": {frozenset((ids[0], ids[1])), frozenset((ids[0], ids[2]))},
        "none": set(),
    }[counted]
    assert set(pairs) == expected
    assert all((p.times_paired, p.times_rejected) == (1, 1) for p in pairs.values())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", ["go_well_together", "right_for_weather", "comfortable", "other", None]
)
async def test_every_accept_reason_counts_for_every_pair(
    client: AsyncClient, test_user, auth_headers, db_session, code
):
    outfit, _ = await _outfit(db_session, test_user.id)

    response = await client.post(
        f"/api/v1/outfits/{outfit.id}/accept",
        headers=auth_headers,
        json={"reason_code": code, "reason_note": "  Felt good  "},
    )

    assert response.status_code == 200, response.text
    feedback = await _feedback(db_session, outfit.id)
    assert (feedback.reason_code, feedback.reason_note) == (code, "Felt good")
    pairs = await _pairs(db_session, test_user.id)
    assert len(pairs) == 3
    assert all(p.times_accepted == 1 for p in pairs.values())


@pytest.mark.asyncio
async def test_a_later_answer_replaces_the_reason_and_what_it_taught(
    client: AsyncClient, test_user, auth_headers, db_session
):
    outfit, _ = await _outfit(db_session, test_user.id)
    url = f"/api/v1/outfits/{outfit.id}/reject"

    await client.post(url, headers=auth_headers)
    assert len(await _pairs(db_session, test_user.id)) == 3
    await client.post(url, headers=auth_headers, json={"reason_code": "item_unavailable"})

    assert await _pairs(db_session, test_user.id) == {}
    assert (await _feedback(db_session, outfit.id)).reason_code == "item_unavailable"


@pytest.mark.asyncio
async def test_two_plain_accepts_give_the_pair_only_a_weak_score(
    client: AsyncClient, test_user, auth_headers, db_session
):
    items = [_item(test_user.id, "Plain top"), _item(test_user.id, "Dark jeans")]
    db_session.add_all(items)
    await db_session.commit()
    outfits = [(await _outfit(db_session, test_user.id, items))[0] for _ in range(2)]

    for outfit in outfits:
        response = await client.post(f"/api/v1/outfits/{outfit.id}/accept", headers=auth_headers)
        assert response.status_code == 200, response.text

    [pair] = (await _pairs(db_session, test_user.id)).values()
    assert (pair.times_paired, pair.times_accepted) == (2, 2)
    # A plain yes on its own moves the score by 0.6 * PLAIN_ANSWER_WEIGHT, not the full 0.6.
    assert pair.compatibility_score == Decimal(str(round(0.6 * PLAIN_ANSWER_WEIGHT, 4)))


def test_answer_weights():
    plain = Outfit(kind=OutfitKind.suggestion.value)
    studio = Outfit(kind=OutfitKind.saved.value)
    a, b = sorted([uuid4(), uuid4()])

    assert answer_weight(plain, UserFeedback(accepted=True), (a, b)) == PLAIN_ANSWER_WEIGHT
    assert answer_weight(plain, UserFeedback(accepted=True, rating=4), (a, b)) == 1.0
    assert answer_weight(studio, UserFeedback(accepted=True), (a, b)) == FULL_ANSWER_WEIGHT
    assert answer_weight(plain, UserFeedback(accepted=None, rating=4), (a, b)) == 0.0
    dislike = UserFeedback(accepted=False, reason_code="dont_like_item", reason_item_id=a)
    assert answer_weight(plain, dislike, (a, b)) == PLAIN_ANSWER_WEIGHT
    dislike.reason_item_id = None
    assert answer_weight(plain, dislike, (a, b)) == 0.0
    weather = UserFeedback(accepted=False, reason_code="wrong_weather", rating=2)
    assert answer_weight(plain, weather, (a, b)) == 0.0


def test_weak_answers_score_less_than_ratings_and_full_answers():
    service = LearningService(None)
    plain_yes = _PairTally(
        times_paired=2, times_accepted=2, accepted_weight=2 * PLAIN_ANSWER_WEIGHT
    )
    full_yes = _PairTally(times_paired=2, times_accepted=2, accepted_weight=2.0)
    rated_four = _PairTally(times_paired=2, total_rating_sum=8, rating_count=2)
    plain_no = _PairTally(times_paired=2, times_rejected=2, rejected_weight=2 * PLAIN_ANSWER_WEIGHT)
    rated_two = _PairTally(times_paired=2, total_rating_sum=4, rating_count=2)

    score = service._compute_pair_compatibility
    assert 0 < score(plain_yes) < score(rated_four) < score(full_yes)
    assert score(rated_two) < score(plain_no) < 0
    # Full answers keep the score they always had: accepted / answered.
    assert score(full_yes) == Decimal("0.6")


@pytest.mark.asyncio
async def test_an_answer_with_a_reason_given_while_switched_teaches_nothing(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    outfit, _ = await _outfit(db_session, member.id)

    response = await client.post(
        f"/api/v1/outfits/{outfit.id}/reject",
        headers=_as(auth_headers, member.id),
        json={"reason_code": "dont_go_together", "reason_note": "Clashing colours"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["answered_by_id"] == str(test_user.id)
    feedback = await _feedback(db_session, outfit.id)
    assert (feedback.reason_code, feedback.given_by_id) == ("dont_go_together", test_user.id)
    assert await _pairs(db_session, member.id) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "body"),
    [
        pytest.param("accept", {"reason_code": "wrong_weather"}, id="dismiss-code-on-accept"),
        pytest.param("reject", {"reason_code": "comfortable"}, id="accept-code-on-dismiss"),
        pytest.param("reject", {"reason_code": "not_my_style", "item": 0}, id="item-wrong-code"),
        pytest.param("reject", {"reason_note": "x" * 501}, id="note-too-long"),
    ],
)
async def test_a_reason_that_does_not_fit_is_refused(
    client: AsyncClient, test_user, auth_headers, db_session, path, body
):
    outfit, ids = await _outfit(db_session, test_user.id)
    if "item" in body:
        body = {**body, "reason_item_id": str(ids[body.pop("item")])}

    response = await client.post(
        f"/api/v1/outfits/{outfit.id}/{path}", headers=auth_headers, json=body
    )

    assert response.status_code == 422, response.text
    assert await _feedback(db_session, outfit.id) is None


@pytest.mark.asyncio
async def test_a_disliked_item_must_be_in_the_outfit(
    client: AsyncClient, test_user, auth_headers, db_session
):
    outfit, _ = await _outfit(db_session, test_user.id)
    elsewhere = _item(test_user.id, "Scarf")
    db_session.add(elsewhere)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/outfits/{outfit.id}/reject",
        headers=auth_headers,
        json={"reason_code": "dont_like_item", "reason_item_id": str(elsewhere.id)},
    )

    assert response.status_code == 400, response.text
    assert response.json()["error_code"] == "REASON_ITEM_NOT_IN_OUTFIT"


def test_the_owners_reason_reaches_their_style_summary():
    outfit = Outfit(occasion="work", status=OutfitStatus.rejected, items=[])
    outfit.feedback = UserFeedback(
        accepted=False, reason_code="dont_go_together", reason_note="Too   many stripes"
    )

    line = outfit_line(outfit)

    assert line["reason"] == "dont_go_together"
    assert line["reason_note"] == "Too many stripes"
