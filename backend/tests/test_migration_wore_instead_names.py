import os
import subprocess
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.models.outfit import Outfit, OutfitSource, OutfitStatus

PREVIOUS = "921b8d3bc2b8"


def _alembic(*args: str) -> None:
    env = {**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"]}
    subprocess.run(["python", "-m", "alembic", *args], env=env, check=True, capture_output=True)


@pytest.mark.asyncio
async def test_clears_only_generated_wore_instead_names(db_session: AsyncSession, test_user: User):
    user_id = test_user.id
    await db_session.commit()
    _alembic("downgrade", PREVIOUS)
    try:
        # Core inserts name only the columns this old schema has; the ORM would list every
        # column of today's model, including ones added after PREVIOUS.
        async def add(**values) -> UUID:
            outfit_id = uuid4()
            await db_session.execute(
                insert(Outfit.__table__).values(
                    id=outfit_id,
                    user_id=user_id,
                    source=OutfitSource.manual,
                    status=OutfitStatus.pending,
                    **values,
                )
            )
            return outfit_id

        original = await add(occasion="casual")

        async def wore_instead(occasion: str, name: str) -> UUID:
            return await add(occasion=occasion, replaces_outfit_id=original, name=name)

        ids = {
            "generated": await wore_instead("casual", "Casual (wore instead)"),
            "multiword": await wore_instead("date_night", "Date_Night (wore instead)"),
            "renamed": await wore_instead("casual", "My favourite look"),
            "kept": await add(occasion="casual", name="Casual (wore instead)"),
        }
        await db_session.commit()
    finally:
        _alembic("upgrade", "head")

    db_session.expire_all()
    assert (await db_session.get(Outfit, ids["generated"])).name is None
    assert (await db_session.get(Outfit, ids["multiword"])).name is None
    assert (await db_session.get(Outfit, ids["renamed"])).name == "My favourite look"
    assert (await db_session.get(Outfit, ids["kept"])).name == "Casual (wore instead)"
