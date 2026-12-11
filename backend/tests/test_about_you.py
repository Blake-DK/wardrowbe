"""Settings -> About you: gender, Adult / Child and birth year, and what they change."""

from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import TimeOfDay
from app.models.wardrobe_want import WardrobeWant
from app.services.recommendation_service import RecommendationService, suggestion_context
from app.services.shop_search import want_context
from app.services.wardrobe_gaps import guess_staples_set
from app.services.weather_service import WeatherData
from app.utils.person import (
    child_band,
    current_year,
    person_key,
    person_lines,
    shop_department,
    suits_child,
)

ME = "/api/v1/users/me"


def _person(**fields) -> SimpleNamespace:
    return SimpleNamespace(**{"gender": None, "life_stage": None, "birth_year": None, **fields})


def _born(age: int) -> int:
    return current_year() - age


class TestPerson:
    def test_nothing_set_says_nothing(self):
        assert person_lines(_person()) == []
        assert child_band(_person(birth_year=_born(8))) is None  # not guessed from the age

    @pytest.mark.parametrize(("age", "band"), [(3, "under-5"), (8, "5-12"), (15, "13-17")])
    def test_child_age_bands(self, age, band):
        assert child_band(_person(life_stage="child", birth_year=_born(age))) == band

    def test_child_without_age(self):
        assert child_band(_person(life_stage="child")) == "child"

    def test_child_lines_carry_the_person_and_the_rules(self):
        lines = person_lines(_person(gender="woman", life_stage="child", birth_year=_born(8)))
        assert lines[0] == "- The person: a girl, about 8"
        assert "school-age child" in lines[1]
        assert "Never suggest business or office wear, heels" in lines[1]

    def test_adult_lines(self):
        assert person_lines(_person(gender="man", birth_year=_born(34))) == [
            "- The person: a man, about 34"
        ]
        assert person_lines(_person(life_stage="adult")) == ["- The person: an adult"]

    def test_heels_and_business_wear_never_suit_a_child(self):
        for band in ("under-5", "5-12", "13-17", "child"):
            assert not suits_child("heels", "casual", band)
            assert not suits_child("shirt", "business-casual", band)
            assert suits_child("t-shirt", "casual", band)
        assert not suits_child("camisole", "casual", "5-12")
        assert suits_child("camisole", "casual", "13-17")
        assert suits_child("heels", "business-casual", None)

    def test_key_changes_with_stage_and_age(self):
        keys = {
            person_key(_person()),
            person_key(_person(life_stage="child", birth_year=_born(4))),
            person_key(_person(life_stage="child", birth_year=_born(9))),
            person_key(_person(life_stage="adult", birth_year=_born(9))),
            person_key(_person(life_stage="adult", birth_year=_born(30))),
            person_key(_person(gender="woman", life_stage="adult", birth_year=_born(30))),
        }
        assert len(keys) == 6

    def test_shop_department(self):
        assert shop_department(_person(gender="man")) is None
        assert (
            shop_department(_person(gender="man", life_stage="child", birth_year=_born(7)))
            == "boys' department (age 7 sizes)"
        )
        assert shop_department(_person(life_stage="child")) == "children's department"

    def test_gender_decides_the_staples_guess(self):
        dresses = [ClothingItem(type="dress"), ClothingItem(type="skirt")]
        assert guess_staples_set(dresses) == "womenswear"
        assert guess_staples_set(dresses, "man") == "menswear"
        assert guess_staples_set([], "woman") == "womenswear"

    def test_shop_search_asks_for_the_childrens_department(self):
        want = WardrobeWant(title="Rain coat", type="coat")
        text = want_context(want, "mixed", [], "girls' department (age 8 sizes)")
        assert "- shop in the: girls' department (age 8 sizes)" in text


class TestSuggestions:
    def test_prompt_carries_the_person(self):
        service = RecommendationService.__new__(RecommendationService)
        person = person_lines(_person(gender="man", life_stage="child", birth_year=_born(15)))
        text = service._format_preferences_for_prompt(None, person=person)
        assert "- The person: a boy, about 15" in text
        assert "teenager" in text

    def test_cache_key_changes_when_age_or_stage_changes(self):
        weather = WeatherData(
            temperature=20,
            feels_like=20,
            humidity=50,
            precipitation_chance=0,
            precipitation_mm=0,
            wind_speed=10,
            condition="clear",
            condition_code=0,
            is_day=True,
            uv_index=5,
            timestamp=datetime(2026, 3, 8, 12, 0),
        )

        def ctx(**fields):
            return suggestion_context(
                weather, TimeOfDay("morning"), None, None, person_key(_person(**fields))
            )

        adult = ctx(life_stage="adult", birth_year=_born(30))
        assert ctx(life_stage="child", birth_year=_born(30)) != adult
        assert ctx(life_stage="child", birth_year=_born(8)) != ctx(
            life_stage="child", birth_year=_born(14)
        )

    @pytest.mark.asyncio
    async def test_a_child_never_gets_the_filtered_items(self, db_session: AsyncSession, test_user):
        kept = []
        for item_type, formality in [
            ("heels", "casual"),
            ("shirt", "business-casual"),
            ("camisole", "casual"),
            ("t-shirt", "casual"),
            ("jeans", "casual"),
        ]:
            item = ClothingItem(
                user_id=test_user.id,
                type=item_type,
                formality=formality,
                image_path=f"{uuid4()}.jpg",
                status=ItemStatus.ready,
            )
            db_session.add(item)
            if item_type in ("t-shirt", "jeans"):
                kept.append(item)
        test_user.life_stage = "child"
        test_user.birth_year = _born(8)
        await db_session.commit()

        service = RecommendationService(db_session)
        items = await service.get_candidate_items(test_user, None, "casual", None, [])
        assert {i.type for i in items} == {"t-shirt", "jeans"}

        test_user.life_stage = "adult"
        items = await service.get_candidate_items(test_user, None, "casual", None, [])
        assert len(items) == 5


class TestProfileApi:
    @pytest.mark.asyncio
    async def test_saves_and_shows_the_worked_out_age(
        self, client: AsyncClient, test_user, auth_headers
    ):
        year = _born(9)
        response = await client.patch(
            ME,
            json={"gender": "woman", "life_stage": "child", "birth_year": year},
            headers=auth_headers,
        )
        assert response.status_code == 200
        body = response.json()
        assert (body["gender"], body["life_stage"], body["birth_year"], body["age"]) == (
            "woman",
            "child",
            year,
            9,
        )

        # A child cannot lift the child limits on themself.
        refused = await client.patch(ME, json={"life_stage": None}, headers=auth_headers)
        assert refused.status_code == 403
        assert refused.json()["error_code"] == "LIFE_STAGE_LOCKED"

        response = await client.patch(
            ME, json={"gender": None, "birth_year": None}, headers=auth_headers
        )
        body = response.json()
        assert (body["gender"], body["life_stage"], body["birth_year"], body["age"]) == (
            None,
            "child",
            None,
            None,
        )

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "payload",
        [
            {"gender": "other"},
            {"life_stage": "teen"},
            {"birth_year": 1800},
            {"birth_year": "1990x"},
        ],
    )
    async def test_refuses_bad_values(self, client: AsyncClient, test_user, auth_headers, payload):
        response = await client.patch(ME, json=payload, headers=auth_headers)
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_refuses_a_future_birth_year(self, client: AsyncClient, test_user, auth_headers):
        response = await client.patch(
            ME, json={"birth_year": current_year() + 1}, headers=auth_headers
        )
        assert response.status_code == 422
        assert response.json()["error_code"] == "INVALID_BIRTH_YEAR"

    @pytest.mark.asyncio
    async def test_try_on_is_off_for_a_child(
        self, client: AsyncClient, test_user, auth_headers, db_session: AsyncSession, monkeypatch
    ):
        monkeypatch.setattr(get_settings(), "tryon_comfyui_url", "http://comfy.test")
        test_user.life_stage = "child"
        await db_session.commit()
        response = await client.put(
            f"{ME}/try-on-photo",
            files={"image": ("me.jpg", b"not read", "image/jpeg")},
            headers=auth_headers,
        )
        assert response.status_code == 403
        assert response.json()["error_code"] == "TRY_ON_NOT_FOR_CHILDREN"
