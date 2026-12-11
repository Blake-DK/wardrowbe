"""Who really made a change when a family member switched to the owner (Switch person).

get_current_user puts the signed-in person's id in the request's database session when they act
as someone else, and None when they act as themself. The places that record a change (an
outfit's answer, feedback, a family rating, a wear or a wash) read it back with `acted_by` into a
nullable `..._by_id` column: None means the owner did it, so rows written before this existed,
and rows from workers, API keys and MCP, all read as the owner's own.

Learning reads only what the owner did themself: see `outfit_model.given_by_owner`.
"""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

ACTED_BY = "acted_by_id"


def set_acted_by(db: AsyncSession, real_user_id: UUID | None) -> None:
    db.info[ACTED_BY] = real_user_id


def acted_by(db: AsyncSession | Session | None) -> UUID | None:
    """The family member acting for the owner in this session's request, or None."""
    return db.info.get(ACTED_BY) if db is not None else None
