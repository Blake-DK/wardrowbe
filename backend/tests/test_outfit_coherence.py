"""Suggested outfits hang together: formality, season, suits, shoes and cooler-weather swaps."""

import json
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import TimeOfDay
from app.services.recommendation_service import AIRecommendationError, RecommendationService
from app.utils.outfit_rules import (
    cooler_swap_ok,
    outfit_issues,
    outfit_labels,
    outfit_problems,
    prefilter_candidates,
    suit_subtype_from_text,
)
from tests.test_recommendation_service import _weather


def _item(type_="t-shirt", formality="casual", season=None, colour="black", **extra):
    return ClothingItem(
        id=uuid4(),
        user_id=uuid4(),
        type=type_,
        formality=formality,
        season=season or ["all-season"],
        primary_color=colour,
        image_path="x.jpg",
        status=ItemStatus.ready,
        **extra,
    )


def _bad_outfit():
    """Shaped like the outfit that started this: a suit jacket over a tee with summer trousers."""
    tee = _item("t-shirt", "casual", ["spring", "summer"], "white")
    jacket = _item("blazer", "business-casual", ["fall", "winter"], subtype="suit-jacket")
    trousers = _item(
        "pants", "smart-casual", ["spring", "summer"], "light-blue", subtype="trousers"
    )
    return tee, jacket, trousers


class TestTheOutfitThatStartedThis:
    def test_it_is_rejected_for_a_casual_occasion(self):
        tee, jacket, trousers = _bad_outfit()
        problems = outfit_problems([tee, jacket, trousers], "casual", footwear_available=False)
        text = " ".join(problems)
        assert "suit-jacket is worn without its matching suit piece" in text
        assert "range from casual to business-casual" in text
        assert "fall/winter" in text

    def test_the_suit_jacket_never_reaches_a_casual_prompt(self):
        tee, jacket, trousers = _bad_outfit()
        kept = prefilter_candidates([tee, jacket, trousers], "casual", "mild")
        assert jacket not in kept
        assert {tee.id, trousers.id} == {i.id for i in kept}


class TestSuits:
    def test_tagging_reads_suit_from_the_name_or_description(self):
        assert suit_subtype_from_text("blazer", "Navy suit jacket") == "suit-jacket"
        assert (
            suit_subtype_from_text("pants", None, "Trousers from a grey suit.") == "suit-trousers"
        )
        assert suit_subtype_from_text("blazer", "Suiting blazer") == "suit-jacket"
        assert suit_subtype_from_text("blazer", "Pursuit jacket") is None
        assert suit_subtype_from_text("t-shirt", "Suit-print tee") is None

    def test_a_matched_suit_stays_even_where_its_formality_is_outside_the_occasion(self):
        jacket = _item("blazer", "business-casual", subtype="suit-jacket", colour="navy")
        trousers = _item("pants", "business-casual", subtype="suit-trousers", colour="navy")
        other = _item("pants", "business-casual", subtype="suit-trousers", colour="grey")
        kept = prefilter_candidates([jacket, trousers, other], "casual", None)
        assert {i.id for i in kept} == {jacket.id, trousers.id}

    def test_a_lone_suit_piece_is_kept_from_business_casual_up(self):
        jacket = _item("blazer", "business-casual", subtype="suit-jacket")
        assert prefilter_candidates([jacket], "office", None) == [jacket]
        assert prefilter_candidates([jacket], "brunch", None) == []

    def test_a_matched_suit_passes_the_check(self):
        jacket = _item("blazer", "business-casual", subtype="suit-jacket", colour="navy")
        trousers = _item("pants", "business-casual", subtype="suit-trousers", colour="navy")
        shirt = _item("shirt", "smart-casual")
        assert outfit_problems([shirt, jacket, trousers], "casual", footwear_available=False) == []

    def test_a_piece_the_person_asked_for_is_never_filtered_or_blamed(self):
        jacket = _item("blazer", "business-casual", subtype="suit-jacket")
        tee = _item("t-shirt", "casual")
        assert prefilter_candidates([jacket], "casual", None, keep_ids={jacket.id}) == [jacket]
        assert outfit_problems([jacket, tee], "casual", False, keep_ids={jacket.id}) == []


class TestFormality:
    def test_items_outside_the_occasion_range_are_removed(self):
        tee = _item("t-shirt", "casual")
        gown = _item("dress", "very-formal")
        unknown = _item("dress", None)
        assert prefilter_candidates([tee, gown, unknown], "casual", None) == [tee, unknown]

    def test_pieces_more_than_one_step_apart_fail(self):
        tee = _item("t-shirt", "very-casual")
        chinos = _item("pants", "smart-casual")
        assert outfit_problems([tee, chinos], "casual", False) == [
            "pieces range from very-casual to smart-casual; keep them within one step of each other"
        ]
        assert outfit_problems([tee, _item("pants", "casual")], "casual", False) == []


class TestSeasonByTemperature:
    def test_a_hot_day_drops_cold_only_items_and_keeps_all_season(self):
        coat = _item("coat", "casual", ["fall", "winter"])
        any_time = _item("jeans", "casual", ["all-season"])
        untagged = _item("jeans", "casual", [])
        assert prefilter_candidates([coat, any_time, untagged], "casual", "hot") == [
            any_time,
            untagged,
        ]

    def test_a_cold_day_drops_warm_only_items(self):
        linen = _item("pants", "casual", ["spring", "summer"])
        cords = _item("pants", "casual", ["fall", "winter"])
        wool = _item("sweater", "casual", ["fall", "winter"])
        assert prefilter_candidates([linen, cords, wool], "casual", "cold") == [cords, wool]

    def test_a_cold_day_keeps_summer_tops_when_there_is_no_other_top(self):
        # Every top tagged for summer on a cool day: the jacket must not go out over nothing.
        tee = _item("t-shirt", "casual", ["spring", "summer"])
        shirt = _item("shirt", "smart-casual", ["spring", "summer"])
        jacket = _item("jacket", "casual", ["spring", "fall"], subtype="denim-jacket")
        chinos = _item("pants", "smart-casual", ["all-season"], subtype="chinos")
        kept = prefilter_candidates([tee, shirt, jacket, chinos], "casual", "cold")
        assert {i.id for i in kept} == {tee.id, shirt.id, jacket.id, chinos.id}

    def test_a_mild_day_keeps_both_but_never_in_one_outfit(self):
        linen = _item("pants", "casual", ["spring", "summer"])
        wool = _item("sweater", "casual", ["fall", "winter"])
        assert prefilter_candidates([linen, wool], "casual", "mild") == [linen, wool]
        assert outfit_problems([linen, wool], "casual", False) == [
            "it mixes pieces tagged only for fall/winter with pieces tagged only for spring/summer"
        ]


class TestFootwearAndLabels:
    def test_no_footwear_fails_only_when_the_wardrobe_has_some(self):
        tee, jeans = _item("t-shirt"), _item("jeans")
        assert outfit_problems([tee, jeans], "casual", footwear_available=False) == []
        assert outfit_problems([tee, jeans], "casual", footwear_available=True) == [
            "it has no footwear although the wardrobe has some"
        ]
        shoes = _item("sneakers")
        assert outfit_problems([tee, jeans, shoes], "casual", footwear_available=True) == []

    def test_the_outfit_formality_and_season_are_filled_from_its_items(self):
        labels = outfit_labels(
            [
                _item("t-shirt", "casual", ["summer"]),
                _item("jeans", "casual", ["all-season"]),
                _item("sneakers", "smart-casual", ["spring", "summer"]),
            ],
            "hot",
        )
        assert (labels.formality, labels.season) == ("casual", "summer")
        assert outfit_labels([_item("jeans", None, ["all-season"])], None).season == "all-season"


class TestCoolerSwap:
    def test_an_outer_layer_replaces_the_one_worn(self):
        tee = _item("t-shirt", "casual")
        denim = _item("jacket", "casual")
        bomber = _item("jacket", "casual")
        assert cooler_swap_ok([tee, denim], bomber, "casual")

    def test_a_swap_that_would_not_hold_together_is_refused(self):
        tee = _item("t-shirt", "casual", ["spring", "summer"])
        light = _item("jacket", "casual", ["spring", "summer"])
        parka = _item("coat", "casual", ["fall", "winter"])
        assert not cooler_swap_ok([tee, light], parka, "casual")


class TestSuggestFlow:
    async def _suggest(self, db_session, user, answers, kinds, count=1, occasion="casual"):
        items = [
            ClothingItem(
                user_id=user.id,
                type=type_,
                formality=formality,
                season=season,
                primary_color="black",
                image_path=f"test/{uuid4()}.jpg",
                status=ItemStatus.ready,
            )
            for type_, formality, season in kinds
        ]
        db_session.add_all(items)
        await db_session.commit()
        number_map = {n: item.id for n, item in enumerate(items, start=1)}
        user.preferences = None
        replies = [
            MagicMock(
                content=json.dumps(
                    {"outfits": [{"items": o, "headline": f"AI {n}"} for n, o in enumerate(a, 1)]}
                ),
                model="m",
                endpoint="e",
            )
            for a in answers
        ]
        ai = MagicMock()
        ai.generate_text = AsyncMock(side_effect=replies)
        self.ai = ai
        service = RecommendationService(db_session)
        with (
            patch("app.services.recommendation_service.AIService", return_value=ai),
            patch(
                "app.services.recommendation_service.pop_suggestion", AsyncMock(return_value=None)
            ),
            patch("app.services.recommendation_service.push_suggestions", AsyncMock()),
            patch.object(service, "_format_items_for_prompt", return_value=("", number_map)),
            patch.object(service, "_get_today_rejected_item_ids", AsyncMock(return_value=set())),
        ):
            outfits = await service.generate_recommendations(
                user=user,
                occasion=occasion,
                weather_override=_weather(temp=22),
                time_of_day=TimeOfDay.afternoon,
                count=count,
            )
        return items, outfits

    WARDROBE = (
        ("t-shirt", "very-casual", ["all-season"]),
        ("pants", "smart-casual", ["all-season"]),
        ("pants", "very-casual", ["all-season"]),
    )

    @pytest.mark.asyncio
    async def test_a_failing_answer_is_asked_again_once_with_the_reason(
        self, db_session, test_user
    ):
        items, outfits = await self._suggest(
            db_session, test_user, [[[1, 2]], [[1, 3]]], self.WARDROBE
        )
        assert self.ai.generate_text.await_count == 2
        retry_prompt = self.ai.generate_text.call_args_list[1].args[0]
        assert "YOUR PREVIOUS ANSWER BROKE THESE RULES" in retry_prompt
        assert "range from very-casual to smart-casual" in retry_prompt
        assert [{oi.item_id for oi in o.items} for o in outfits] == [{items[0].id, items[2].id}]
        assert (outfits[0].formality, outfits[0].season) == ("very-casual", "all-season")

    @pytest.mark.asyncio
    async def test_an_outfit_that_still_fails_is_dropped_not_shown(self, db_session, test_user):
        with pytest.raises(AIRecommendationError) as exc:
            await self._suggest(db_session, test_user, [[[1, 2]], [[1, 2]]], self.WARDROBE)
        assert exc.value.code == "RECOMMENDATION_INCOHERENT"
        assert self.ai.generate_text.await_count == 2

    @pytest.mark.asyncio
    async def test_no_retry_when_enough_options_pass(self, db_session, test_user):
        items, outfits = await self._suggest(
            db_session, test_user, [[[1, 2], [1, 3], [1, 2]]], self.WARDROBE
        )
        assert self.ai.generate_text.await_count == 1
        assert [{oi.item_id for oi in o.items} for o in outfits] == [{items[0].id, items[2].id}]

    @pytest.mark.asyncio
    async def test_fewer_outfits_rather_than_a_bad_one(self, db_session, test_user):
        items, outfits = await self._suggest(
            db_session, test_user, [[[1, 2], [1, 3]], [[1, 2]]], self.WARDROBE, count=2
        )
        assert self.ai.generate_text.await_count == 2
        assert [{oi.item_id for oi in o.items} for o in outfits] == [{items[0].id, items[2].id}]

    @pytest.mark.asyncio
    async def test_the_prompt_never_lists_items_the_occasion_rules_out(self, db_session, test_user):
        items = [
            ClothingItem(
                user_id=test_user.id,
                type=type_,
                subtype=subtype,
                formality=formality,
                season=season,
                primary_color="black",
                image_path=f"test/{uuid4()}.jpg",
                status=ItemStatus.ready,
            )
            for type_, subtype, formality, season in (
                ("t-shirt", None, "casual", ["spring", "summer"]),
                ("blazer", "suit-jacket", "business-casual", ["fall", "winter"]),
                ("pants", "trousers", "smart-casual", ["spring", "summer"]),
                ("jeans", None, "casual", ["all-season"]),
            )
        ]
        db_session.add_all(items)
        await db_session.commit()
        test_user.preferences = None
        service = RecommendationService(db_session)
        candidates = await service.get_candidate_items(
            test_user, _weather(temp=22), "casual", None, []
        )
        assert items[1].id in {i.id for i in candidates}
        kept = prefilter_candidates(candidates, "casual", "mild")
        assert items[1].id not in {i.id for i in kept}


@pytest.mark.asyncio
async def test_a_suit_subtype_set_by_hand_is_saved_and_locked(
    client, test_user, auth_headers, db_session
):
    item = ClothingItem(
        user_id=test_user.id, type="blazer", image_path="x.jpg", status=ItemStatus.ready
    )
    db_session.add(item)
    await db_session.commit()

    response = await client.patch(
        f"/api/v1/items/{item.id}", json={"subtype": "suit-jacket"}, headers=auth_headers
    )

    assert response.status_code == 200, response.text
    assert response.json()["subtype"] == "suit-jacket"
    await db_session.refresh(item)
    assert "subtype" in item.tags["user_edited_keys"]


class TestIssueCodes:
    def test_each_problem_has_a_code_with_its_values_and_keeps_its_sentence(self):
        tee, jacket, trousers = _bad_outfit()
        issues = outfit_issues([tee, jacket, trousers], "casual", footwear_available=True)
        by_code = {issue.code: issue for issue in issues}
        assert set(by_code) >= {"SUIT_PIECE_ALONE", "SEASON_MIX", "NO_FOOTWEAR"}
        assert by_code["SUIT_PIECE_ALONE"].params == {
            "subtype": "suit-jacket",
            "occasion": "casual",
        }
        assert [i.sentence for i in issues] == outfit_problems(
            [tee, jacket, trousers], "casual", footwear_available=True
        )

    def test_a_formal_piece_at_a_casual_occasion_names_its_type_and_formality(self):
        tee, gown = _item("t-shirt"), _item("dress", "formal")
        codes = outfit_issues([tee, gown], "casual", footwear_available=False)
        outside = [i for i in codes if i.code == "OUTSIDE_OCCASION"]
        assert outside[0].params == {"type": "dress", "formality": "formal", "occasion": "casual"}
