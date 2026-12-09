import logging
from datetime import timedelta

from sqlalchemy import select

from app.config import get_settings
from app.models.user import User
from app.services.achievements import achievements_for
from app.services.notification_providers import NotificationMessage
from app.services.notification_service import NotificationDispatcher
from app.utils.redis_lock import distributed_lock
from app.utils.timezone import get_user_today
from app.workers.db import get_db_session

logger = logging.getLogger(__name__)


def badge_message(count: int) -> NotificationMessage:
    body = "You earned a new badge." if count == 1 else f"You earned {count} new badges."
    return NotificationMessage(
        title="New badge",
        body=body,
        url=get_settings().app_link("/dashboard/achievements"),
        url_label="View achievements",
        tags=["trophy"],
        data={"screen": "achievements"},
    )


async def check_achievements(ctx: dict) -> dict:
    try:
        async with distributed_lock("achievements-cron", timeout=600, blocking_timeout=0):
            return await _check_achievements_inner(ctx)
    except TimeoutError:
        return {"notified": 0, "skipped": "lock_held"}


async def _check_achievements_inner(ctx: dict) -> dict:
    """Store new unlocks for every active user and send one message per user about badges
    reached in the last day. A badge the page stored first was already seen there, and older
    badges found for the first time (the first run after this shipped) are stored quietly."""
    db = get_db_session(ctx)
    notified = 0
    try:
        users = (await db.execute(select(User).where(User.is_active.is_(True)))).scalars().all()
        dispatcher = NotificationDispatcher(db)
        for user in users:
            today = get_user_today(user)
            result, _, new_ids = await achievements_for(db, user, today)
            await db.commit()
            fresh = [
                b.badge.id
                for b in result.badges
                if b.badge.id in new_ids and b.achieved_on >= today - timedelta(days=1)
            ]
            if not fresh:
                continue
            try:
                results = await dispatcher.deliver(user.id, badge_message(len(fresh)))
                if results:
                    dispatcher.record_attempts(
                        user.id, results, {"type": "achievement", "badges": fresh}
                    )
                    await db.commit()
                    notified += 1
            except Exception:
                logger.exception("Could not send the badge message to user %s", user.id)
                await db.rollback()
    finally:
        await db.close()
    return {"notified": notified}
