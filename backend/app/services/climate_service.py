"""What counts as cold and hot where a person lives, from that place's own last year of weather.

20°C is a cold day in Dubai and a hot one in London, so a person who has not set their own cold
and hot temperatures gets them from their location: the coolest quarter of the last year's days
there is cold, the warmest quarter is hot (daily mean temperatures from Open-Meteo's archive).
Values a person sets in Settings always win. One archive call per place, cached for 30 days.
"""

import json
import logging
import statistics
from datetime import date, timedelta
from typing import Any

import httpx
import redis.asyncio as aioredis

from app.config import get_settings
from app.utils.redis_lock import get_redis
from app.utils.scales import (
    COLD_THRESHOLD_MAX,
    COLD_THRESHOLD_MIN,
    HOT_THRESHOLD_MAX,
    HOT_THRESHOLD_MIN,
)

logger = logging.getLogger(__name__)

CLIMATE_CACHE_PREFIX = "climate:"
CLIMATE_CACHE_TTL = 60 * 60 * 24 * 30
CLIMATE_FAILURE_TTL = 60 * 60
# The archive runs a few days behind, so the year ends a week ago.
ARCHIVE_LAG_DAYS = 7
# Where a year barely changes (near the equator) the quarters sit close together; they are spread
# around their middle so that cold and hot are at least this far apart.
MIN_BAND_GAP = 6


def thresholds_from_daily_means(daily_means: list[float]) -> tuple[int, int] | None:
    """Cold below the coolest quarter of days, hot above the warmest quarter."""
    values = sorted(v for v in daily_means if v is not None)
    if len(values) < 30:
        return None
    lower, _, upper = statistics.quantiles(values, n=4)
    if upper - lower < MIN_BAND_GAP:
        middle = (upper + lower) / 2
        lower, upper = middle - MIN_BAND_GAP / 2, middle + MIN_BAND_GAP / 2
    cold = min(max(round(lower), COLD_THRESHOLD_MIN), COLD_THRESHOLD_MAX)
    hot = min(max(round(upper), HOT_THRESHOLD_MIN), HOT_THRESHOLD_MAX)
    return (cold, hot) if hot > cold else None


def _cache_key(lat: float, lon: float) -> str:
    return f"{CLIMATE_CACHE_PREFIX}{round(lat, 1)},{round(lon, 1)}"


async def climate_thresholds(lat: float | None, lon: float | None) -> tuple[int, int] | None:
    """(cold, hot) for a place, or None when there is no location or the archive is unavailable."""
    if lat is None or lon is None:
        return None
    key = _cache_key(float(lat), float(lon))
    try:
        redis = await get_redis()
        raw = await redis.get(key)
    except aioredis.RedisError:
        redis, raw = None, None
    if raw is not None:
        cached = json.loads(raw)
        return tuple(cached) if cached else None

    result = await _fetch(float(lat), float(lon))
    if redis is not None:
        try:
            await redis.set(
                key,
                json.dumps(list(result) if result else []),
                ex=CLIMATE_CACHE_TTL if result else CLIMATE_FAILURE_TTL,
            )
        except aioredis.RedisError:
            logger.debug("Redis unavailable for climate cache write")
    return result


async def _fetch(lat: float, lon: float) -> tuple[int, int] | None:
    end = date.today() - timedelta(days=ARCHIVE_LAG_DAYS)
    params: dict[str, Any] = {
        "latitude": round(lat, 2),
        "longitude": round(lon, 2),
        "start_date": (end - timedelta(days=364)).isoformat(),
        "end_date": end.isoformat(),
        "daily": "temperature_2m_mean",
        "timezone": "auto",
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{get_settings().openmeteo_archive_url}/archive", params=params
            )
            response.raise_for_status()
            means = response.json()["daily"]["temperature_2m_mean"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        logger.warning(f"Climate lookup failed, using the default temperatures: {e}")
        return None
    return thresholds_from_daily_means(means)


class WithClimateThresholds:
    """A person's preferences with cold and hot filled from their location where they set none.

    Read-only stand-in passed to the scorer; nothing is written back to the stored row.
    """

    def __init__(self, preferences, cold: int | None, hot: int | None):
        self._preferences = preferences
        self.cold_threshold = cold
        self.hot_threshold = hot

    def __getattr__(self, name: str):
        return getattr(self._preferences, name)


async def thresholds_for(user, preferences) -> tuple[int | None, int | None, str]:
    """(cold, hot, source): the person's own values, their location's, or None for the defaults."""
    own_cold = getattr(preferences, "cold_threshold", None)
    own_hot = getattr(preferences, "hot_threshold", None)
    if own_cold is not None and own_hot is not None:
        return own_cold, own_hot, "own"
    climate = await climate_thresholds(
        getattr(user, "location_lat", None), getattr(user, "location_lon", None)
    )
    if climate is None:
        return (
            own_cold,
            own_hot,
            "own" if own_cold is not None or own_hot is not None else "default",
        )
    return (
        own_cold if own_cold is not None else climate[0],
        own_hot if own_hot is not None else climate[1],
        "location",
    )


async def with_climate_thresholds(user, preferences):
    """The preferences the scorer should use: unchanged when the person set both temperatures."""
    if preferences is None:
        return None
    cold, hot, source = await thresholds_for(user, preferences)
    if source != "location":
        return preferences
    return WithClimateThresholds(preferences, cold, hot)
