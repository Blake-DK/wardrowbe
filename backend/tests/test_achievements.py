"""Achievements: the rules in compute(), the page's endpoint and the badge message cron."""

import uuid
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.achievement import AchievementUnlock
from app.models.item import ClothingItem, ItemHistory, ItemStatus
from app.models.notification import NotificationStatus
from app.models.outfit import Outfit, OutfitSource, OutfitStatus, UserFeedback
from app.models.user import User
from app.services.achievements import BADGES, compute, level_for, local_date
from app.services.notification_providers import NotificationResult
from app.workers.achievements import _check_achievements_inner

TODAY = date(2026, 12, 9)


def days(*offsets: int) -> list[date]:
    return [TODAY - timedelta(days=o) for o in offsets]


def badge(result, badge_id):
    return next(b for b in result.badges if b.badge.id == badge_id)


class TestPoints:
    def test_each_action_and_each_active_day(self):
        result = compute(
            {
                "items_added": days(0, 0),  # 2 x 10
                "wears_logged": days(0),  # 5
                "outfits_worn": days(1),  # 15
                "suggestions_accepted": days(1),  # 20
                "feedback_given": days(2),  # 10
            },
            TODAY,
        )
        # 70 for the actions, and 3 active days x 5.
        assert result.points == 85
        assert result.counts["items_added"] == 2
        assert result.counts["active_days"] == 3

    def test_nothing_done(self):
        result = compute({}, TODAY)
        assert (result.points, result.level, result.current_streak) == (0, 1, 0)
        assert result.freezes_left == 2
        assert all(b.achieved_on is None for b in result.badges)

    def test_future_dates_are_ignored(self):
        result = compute({"outfits_worn": [TODAY + timedelta(days=3)]}, TODAY)
        assert result.points == 0


class TestLevels:
    @pytest.mark.parametrize(
        "points, level, start, next_at",
        [
            (0, 1, 0, 100),
            (99, 1, 0, 100),
            (100, 2, 100, 250),
            (249, 2, 100, 250),
            (250, 3, 250, 450),
            (449, 3, 250, 450),
            (450, 4, 450, 700),
        ],
    )
    def test_boundaries(self, points, level, start, next_at):
        assert level_for(points) == (level, start, next_at)


class TestStreaks:
    def test_consecutive_days(self):
        result = compute({"wears_logged": days(0, 1, 2)}, TODAY)
        assert (result.current_streak, result.longest_streak) == (3, 3)
        assert badge(result, "streak_3").achieved_on == TODAY

    def test_today_not_done_yet_does_not_break_it(self):
        result = compute({"wears_logged": days(1, 2, 3)}, TODAY)
        assert result.current_streak == 3
        assert result.freezes_left == 2

    def test_across_a_month_end(self):
        # 28 Nov to 3 Dec, every day.
        dates = [date(2026, 11, 28) + timedelta(days=i) for i in range(6)]
        result = compute({"items_added": dates}, date(2026, 12, 3))
        assert result.current_streak == 6
        assert badge(result, "streak_3").achieved_on == date(2026, 11, 30)

    def test_a_missed_day_uses_a_freeze(self):
        result = compute({"wears_logged": days(0, 2, 3)}, TODAY)
        assert result.current_streak == 3
        assert result.freezes_left == 1

    def test_freezes_run_out(self):
        # Active 1, 2, 4, 6, 8 Dec: 3, 5 and 7 Dec are missed; only two are covered.
        dates = [date(2026, 12, d) for d in (1, 2, 4, 6, 8)]
        result = compute({"wears_logged": dates}, date(2026, 12, 8))
        assert result.freezes_left == 0
        assert result.current_streak == 1
        assert result.longest_streak == 4

    def test_freezes_belong_to_the_month_of_the_missed_day(self):
        # 29 and 30 Nov missed (November's two), 2 Dec missed (one of December's).
        dates = [date(2026, 11, 28), date(2026, 12, 1), date(2026, 12, 3)]
        result = compute({"wears_logged": dates}, date(2026, 12, 3))
        assert result.current_streak == 3
        assert result.freezes_left == 1

    def test_no_freeze_spent_without_a_streak(self):
        result = compute({"wears_logged": days(0)}, TODAY)
        assert result.freezes_left == 2


class TestTimezone:
    def test_day_boundary(self):
        late_utc = datetime(2026, 12, 8, 22, 30, tzinfo=UTC)
        assert local_date(late_utc, ZoneInfo("Asia/Dubai")) == date(2026, 12, 9)
        assert local_date(late_utc, ZoneInfo("UTC")) == date(2026, 12, 8)
        assert local_date(late_utc.replace(tzinfo=None), ZoneInfo("Asia/Dubai")) == date(
            2026, 12, 9
        )


class TestBadges:
    def test_milestones_unlock_on_the_day_they_were_reached(self):
        items = days(*range(12))
        result = compute({"items_added": items}, TODAY)
        assert badge(result, "items_added_1").achieved_on == TODAY - timedelta(days=11)
        assert badge(result, "items_added_10").achieved_on == TODAY - timedelta(days=2)
        fifty = badge(result, "items_added_50")
        assert (fifty.progress, fifty.achieved_on) == (12, None)

    def test_an_active_month_needs_twelve_active_days(self):
        eleven = [date(2026, 11, d) for d in range(1, 22, 2)]
        result = compute({"wears_logged": eleven}, TODAY)
        assert result.counts["active_months"] == 0
        result = compute({"wears_logged": [*eleven, date(2026, 11, 30)]}, TODAY)
        assert badge(result, "active_months_1").achieved_on == date(2026, 11, 30)

    def test_every_badge_id_is_unique(self):
        ids = [b.id for b in BADGES]
        assert len(ids) == len(set(ids)) == 20


# ── endpoint and cron ──


async def _user(db: AsyncSession, tz: str = "UTC") -> User:
    uid = uuid.uuid4()
    user = User(
        id=uid,
        external_id=f"ach-{uid}",
        email=f"ach-{uid}@example.com",
        display_name="Achiever",
        timezone=tz,
        is_active=True,
    )
    db.add(user)
    await db.flush()
    return user


async def _item(db: AsyncSession, user: User, created: datetime) -> ClothingItem:
    item = ClothingItem(
        user_id=user.id,
        type="shirt",
        image_path="x.jpg",
        status=ItemStatus.ready,
        created_at=created,
    )
    db.add(item)
    await db.flush()
    return item


class TestEndpoint:
    @pytest.mark.asyncio
    async def test_reads_activity_and_stores_unlocks(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, auth_headers
    ):
        now = datetime.now(UTC)
        item = await _item(db_session, test_user, now)
        db_session.add(ItemHistory(item_id=item.id, worn_at=now.date(), created_at=now))
        outfit = Outfit(
            user_id=test_user.id,
            occasion="casual",
            status=OutfitStatus.accepted,
            source=OutfitSource.on_demand,
            responded_at=now,
        )
        db_session.add(outfit)
        await db_session.flush()
        db_session.add(UserFeedback(outfit_id=outfit.id, rating=4, worn_at=now.date()))
        await db_session.commit()

        response = await client.get("/api/v1/achievements", headers=auth_headers)
        assert response.status_code == 200
        body = response.json()
        assert body["counts"]["items_added"] == 1
        assert body["counts"]["wears_logged"] == 1
        assert body["counts"]["outfits_worn"] == 1
        assert body["counts"]["suggestions_accepted"] == 1
        assert body["counts"]["feedback_given"] == 1
        # 10 + 5 + 15 + 20 + 10, plus one active day.
        assert body["points"] == 65
        assert body["current_streak"] == 1
        first = next(b for b in body["badges"] if b["id"] == "items_added_1")
        assert first["unlocked_at"] and first["seen"] is False
        assert len(body["badges"]) == len(BADGES)

        stored = await db_session.execute(
            select(AchievementUnlock.badge_id).where(AchievementUnlock.user_id == test_user.id)
        )
        assert set(stored.scalars().all()) == {"items_added_1", "suggestions_accepted_1"}

        assert (
            await client.post("/api/v1/achievements/seen", headers=auth_headers)
        ).status_code == 204
        body = (await client.get("/api/v1/achievements", headers=auth_headers)).json()
        assert all(b["seen"] for b in body["badges"] if b["unlocked_at"])

    @pytest.mark.asyncio
    async def test_each_user_sees_only_their_own(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, auth_headers
    ):
        other = await _user(db_session)
        await _item(db_session, other, datetime.now(UTC))
        await db_session.commit()

        body = (await client.get("/api/v1/achievements", headers=auth_headers)).json()
        assert body["counts"]["items_added"] == 0
        assert body["points"] == 0

    @pytest.mark.asyncio
    async def test_needs_sign_in(self, client: AsyncClient):
        assert (await client.get("/api/v1/achievements")).status_code == 401


class TestCron:
    async def _run(self, db_session: AsyncSession, deliver: AsyncMock):
        with (
            patch("app.workers.achievements.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
            patch("app.workers.achievements.NotificationDispatcher.deliver", deliver),
        ):
            await _check_achievements_inner({})

    def _calls_for(self, deliver: AsyncMock, user: User) -> list:
        return [c for c in deliver.call_args_list if c.args[0] == user.id]

    @pytest.mark.asyncio
    async def test_one_message_for_new_badges_then_none(self, db_session: AsyncSession):
        user = await _user(db_session)
        await _item(db_session, user, datetime.now(UTC))
        await db_session.commit()
        sent = NotificationResult(channel="ntfy", status=NotificationStatus.sent)
        deliver = AsyncMock(side_effect=lambda uid, _msg: [sent] if uid == user.id else [])

        await self._run(db_session, deliver)
        calls = self._calls_for(deliver, user)
        assert len(calls) == 1
        assert calls[0].args[1].body == "You earned a new badge."

        deliver.reset_mock()
        await self._run(db_session, deliver)
        assert self._calls_for(deliver, user) == []

    @pytest.mark.asyncio
    async def test_old_badges_are_stored_quietly(self, db_session: AsyncSession):
        user = await _user(db_session)
        await _item(db_session, user, datetime.now(UTC) - timedelta(days=30))
        await db_session.commit()
        deliver = AsyncMock(return_value=[])

        await self._run(db_session, deliver)
        assert self._calls_for(deliver, user) == []
        stored = await db_session.execute(
            select(AchievementUnlock.badge_id).where(AchievementUnlock.user_id == user.id)
        )
        assert stored.scalars().all() == ["items_added_1"]
