"""Cold and hot come from each person's location unless they set their own."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.services import climate_service
from app.services.climate_service import (
    thresholds_for,
    thresholds_from_daily_means,
    with_climate_thresholds,
)
from app.services.item_scorer import temperature_band


def _year(low: float, high: float) -> list[float]:
    """A year of daily means rising evenly from low to high."""
    return [low + (high - low) * day / 364 for day in range(365)]


class TestBandsFromAYear:
    def test_the_coolest_and_warmest_quarters_set_cold_and_hot(self):
        assert thresholds_from_daily_means(_year(18, 38)) == (23, 33)
        assert thresholds_from_daily_means(_year(2, 22)) == (7, 17)

    def test_a_place_with_hardly_any_seasons_still_gets_a_usable_spread(self):
        cold, hot = thresholds_from_daily_means(_year(26, 28))
        assert hot - cold >= climate_service.MIN_BAND_GAP

    def test_too_little_data_gives_nothing(self):
        assert thresholds_from_daily_means([20.0] * 10) is None


def _user(lat=25.2, lon=55.3):
    return SimpleNamespace(location_lat=lat, location_lon=lon)


def _prefs(cold=None, hot=None, sensitivity="normal"):
    return SimpleNamespace(
        cold_threshold=cold, hot_threshold=hot, temperature_sensitivity=sensitivity
    )


class TestWhoseTemperatures:
    @pytest.mark.asyncio
    async def test_twenty_degrees_is_cold_in_a_hot_place_and_hot_in_a_cool_one(self):
        with patch.object(climate_service, "climate_thresholds", AsyncMock(return_value=(23, 33))):
            hot_place = await with_climate_thresholds(_user(), _prefs())
        with patch.object(climate_service, "climate_thresholds", AsyncMock(return_value=(8, 18))):
            cool_place = await with_climate_thresholds(_user(51.5, -0.1), _prefs())
        assert temperature_band(20, hot_place) == "cold"
        assert temperature_band(20, cool_place) == "hot"

    @pytest.mark.asyncio
    async def test_the_persons_own_values_win(self):
        prefs = _prefs(cold=20, hot=35)
        with patch.object(climate_service, "climate_thresholds", AsyncMock(return_value=(8, 18))):
            assert await thresholds_for(_user(), prefs) == (20, 35, "own")
            assert await with_climate_thresholds(_user(), prefs) is prefs

    @pytest.mark.asyncio
    async def test_without_a_location_the_defaults_apply(self):
        prefs = _prefs()
        assert await thresholds_for(_user(None, None), prefs) == (None, None, "default")
        assert await with_climate_thresholds(_user(None, None), prefs) is prefs

    @pytest.mark.asyncio
    async def test_other_preferences_pass_through(self):
        with patch.object(climate_service, "climate_thresholds", AsyncMock(return_value=(23, 33))):
            prefs = await with_climate_thresholds(_user(), _prefs(sensitivity="high"))
        assert prefs.temperature_sensitivity == "high"
        # High sensitivity still moves the location's values by 5 (cold below 28, hot above 28).
        assert temperature_band(27, prefs) == "cold"
        assert temperature_band(29, prefs) == "hot"


class TestSettings:
    @pytest.mark.asyncio
    async def test_settings_show_the_locations_temperatures_and_where_they_come_from(
        self, client: AsyncClient, test_user, auth_headers, db_session
    ):
        test_user.location_lat, test_user.location_lon = 25.2, 55.3
        await db_session.commit()
        with patch.object(climate_service, "climate_thresholds", AsyncMock(return_value=(23, 33))):
            shown = (await client.get("/api/v1/users/me/preferences", headers=auth_headers)).json()
            own = await client.patch(
                "/api/v1/users/me/preferences",
                json={"cold_threshold": 18, "hot_threshold": 30},
                headers=auth_headers,
            )
            back = await client.patch(
                "/api/v1/users/me/preferences",
                json={"use_location_temperatures": True},
                headers=auth_headers,
            )

        assert (shown["cold_threshold"], shown["hot_threshold"]) == (23, 33)
        assert shown["temperature_source"] == "location"
        assert own.json()["temperature_source"] == "own"
        assert (own.json()["cold_threshold"], own.json()["hot_threshold"]) == (18, 30)
        assert back.status_code == 200, back.text
        assert back.json()["temperature_source"] == "location"
        assert (back.json()["cold_threshold"], back.json()["hot_threshold"]) == (23, 33)
