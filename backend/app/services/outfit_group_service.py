"""Matching outfits across family members: one shared brief, then each person's own look.

A set is an OutfitGroup (occasion, day and the brief: a formality, two or three colours and a
style word) plus one outfit row per person, owned by its wearer and built only from their own
wardrobe, location and weather by the usual Suggest, with "the group's brief" added to the
prompt. Every look goes through the same rules as any suggestion (outfit_model / PR 97). Each
person answers, rates and wears their own look; nobody answers for another.
"""

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem, ItemStatus
from app.models.outfit import Outfit, OutfitGroup, OutfitSource, OutfitStatus
from app.models.preference import UserPreference
from app.models.user import User
from app.services.ai_service import AIService, require_internal_ai
from app.services.recommendation_service import RecommendationService
from app.services.studio_service import load_full_outfit
from app.utils.acting import acted_by
from app.utils.ai_json import parse_ai_json
from app.utils.errors import Coded
from app.utils.garment_vocabulary import COLORS, FORMALITY, canonical_primary_color
from app.utils.outfit_rules import occasion_range

logger = logging.getLogger(__name__)

MAX_MEMBERS = 6
PALETTE_SIZE = (2, 3)
STYLE_WORD_LENGTH = 40

BRIEF_PROMPT = """Family members will dress for the same occasion together and want their outfits
to match without being identical. From what is in each person's wardrobe, propose one shared
brief they can all meet.

Occasion: {occasion}
Formality levels, least to most formal: {formalities}
Colour names to use: {colours}

Wardrobes (most common colours and formality first):
{wardrobes}

Answer only with JSON: {{"formality": one of the formality levels, "palette": two or three
colour names that every wardrobe has something in, "style_word": one or two words for the
mood}}"""

UNANSWERED = (OutfitStatus.pending, OutfitStatus.sent, OutfitStatus.viewed)

BRIEF_SECTION = """

THE GROUP'S BRIEF:
This outfit is one of a matching set worn together by family members. Keep to the brief so the
looks go together: formality {formality}; colours from {palette}{style}. Build the look from
pieces in these colours, with neutrals (black, white, gray, navy, beige) where none fits; leave
out pieces in other colours. Never break the styling rules below to meet the brief."""


@dataclass(frozen=True)
class GroupBrief:
    formality: str | None
    palette: list[str]
    style_word: str | None

    @classmethod
    def clean(cls, formality, palette, style_word) -> "GroupBrief":
        """Keep only what the vocabulary knows: a formality level and two or three colours."""
        level = (formality or "").strip().lower()
        colours = []
        for colour in palette or []:
            name = canonical_primary_color(str(colour))
            if name in COLORS and name not in colours:
                colours.append(name)
        word = (style_word or "").strip()[:STYLE_WORD_LENGTH] or None
        return cls(
            formality=level if level in FORMALITY else None,
            palette=colours[: PALETTE_SIZE[1]],
            style_word=word,
        )

    def prompt_section(self) -> str:
        style = f"; style: {self.style_word}" if self.style_word else ""
        return BRIEF_SECTION.format(
            formality=self.formality or "as the occasion allows",
            palette=", ".join(self.palette) or "any",
            style=style.replace("<", "(").replace(">", ")"),
        )


class GroupMemberError(Coded, Exception):
    code = "GROUP_MEMBER_NOT_IN_FAMILY"


async def wardrobe_summary(db: AsyncSession, user_id: UUID) -> dict:
    """The most common colours and formality levels of a person's ready items."""
    rows = (
        await db.execute(
            select(ClothingItem.primary_color, ClothingItem.formality).where(
                ClothingItem.user_id == user_id,
                ClothingItem.status == ItemStatus.ready,
                ClothingItem.is_archived.is_(False),
                ClothingItem.deleted_at.is_(None),
            )
        )
    ).all()
    colours = Counter(canonical_primary_color(c or "") for c, _ in rows if c)
    formality = Counter((f or "").lower() for _, f in rows if f)
    return {
        "colours": [c for c, _ in colours.most_common(6) if c],
        "formality": [f for f, _ in formality.most_common(3) if f],
    }


def fallback_brief(summaries: list[dict], occasion: str) -> GroupBrief:
    """A brief worked out in code: the middle of the occasion's formality range and the colours
    most wardrobes share."""
    shared = Counter(c for s in summaries for c in s["colours"])
    palette = [c for c, _ in shared.most_common(PALETTE_SIZE[1])]
    levels = occasion_range(occasion)
    return GroupBrief.clean(levels[len(levels) // 2], palette, None)


async def propose_brief(
    db: AsyncSession, starter: User, members: list[User], occasion: str
) -> GroupBrief:
    """One small model call from the wardrobe summaries; the code's own brief if it fails."""
    summaries = [await wardrobe_summary(db, m.id) for m in members]
    fallback = fallback_brief(summaries, occasion)
    wardrobes = "\n".join(
        f"- Person {n}: colours {', '.join(s['colours']) or 'unknown'}; "
        f"formality {', '.join(s['formality']) or 'unknown'}"
        for n, s in enumerate(summaries, 1)
    )
    prompt = BRIEF_PROMPT.format(
        occasion=occasion,
        formalities=", ".join(FORMALITY),
        colours=", ".join(COLORS),
        wardrobes=wardrobes,
    )
    # Read directly: the starter may come without preferences loaded.
    endpoints = await db.scalar(
        select(UserPreference.ai_endpoints).where(UserPreference.user_id == starter.id)
    )
    try:
        answer = await AIService(endpoints=endpoints).generate_text(prompt)
        data = parse_ai_json(answer if isinstance(answer, str) else answer.content)
        brief = GroupBrief.clean(data.get("formality"), data.get("palette"), data.get("style_word"))
    except Exception as e:
        logger.warning(f"Group brief proposal failed, using the worked-out one: {e}")
        return fallback
    if len(brief.palette) < PALETTE_SIZE[0]:
        brief = GroupBrief(brief.formality, fallback.palette, brief.style_word)
    return GroupBrief(brief.formality or fallback.formality, brief.palette, brief.style_word)


def group_brief(group: OutfitGroup) -> GroupBrief:
    return GroupBrief(group.formality, list(group.palette or []), group.style_word)


class OutfitGroupService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def members(self, current_user: User, member_ids: list[UUID]) -> list[User]:
        """The people asked for, each checked to be in the starter's family."""
        ids = list(dict.fromkeys(member_ids))
        if current_user.family_id is None:
            raise GroupMemberError("Join a family to match outfits", code="NOT_IN_FAMILY")
        result = await self.db.execute(
            select(User)
            .where(
                User.id.in_(ids),
                User.family_id == current_user.family_id,
                User.is_active.is_(True),
            )
            .options(selectinload(User.preferences))
        )
        found = {u.id: u for u in result.scalars().all()}
        if len(found) != len(ids):
            raise GroupMemberError("Everyone in a matching set must be in your family")
        return [found[i] for i in ids]

    async def get(self, current_user: User, group_id: UUID) -> OutfitGroup | None:
        if current_user.family_id is None:
            return None
        return await self.db.scalar(
            select(OutfitGroup).where(
                OutfitGroup.id == group_id, OutfitGroup.family_id == current_user.family_id
            )
        )

    async def start(
        self,
        current_user: User,
        members: list[User],
        occasion: str,
        day: date,
        brief: GroupBrief | None,
        source: OutfitSource = OutfitSource.on_demand,
        schedule_id: UUID | None = None,
    ) -> tuple[OutfitGroup, dict[UUID, str]]:
        """Make the set and a look for each member; returns the error code of any that failed.

        A schedule's set (schedule_id) is made by the worker, so it starts as the schedule's
        owner."""
        require_internal_ai("text")
        if brief is None:
            brief = await propose_brief(self.db, current_user, members, occasion)
        group = OutfitGroup(
            family_id=current_user.family_id,
            # The person who really started it, also when switched to a family member.
            created_by=acted_by(self.db) or current_user.id,
            occasion=occasion,
            day=day,
            formality=brief.formality,
            palette=brief.palette,
            style_word=brief.style_word,
            schedule_id=schedule_id,
        )
        self.db.add(group)
        await self.db.commit()
        return group, await self.suggest(group, members, source=source)

    async def suggest(
        self,
        group: OutfitGroup,
        members: list[User],
        source: OutfitSource = OutfitSource.on_demand,
    ) -> dict[UUID, str]:
        """A new look for each member against the set's brief. One person's failure (no
        location, too few clothes) does not stop the others; their error codes come back and
        are kept on the set (failed_members), replacing these members' earlier ones."""
        require_internal_ai("text")
        section = group_brief(group).prompt_section()
        failed: dict[UUID, str] = {}
        for member in members:
            try:
                look = await RecommendationService(self.db).generate_recommendation(
                    user=member,
                    occasion=group.occasion,
                    scheduled_date=group.day,
                    group_brief=section,
                    group_id=group.id,
                    source=source,
                    palette=group_brief(group).palette,
                )
                # The new look replaces this person's unanswered one in the set; it would
                # otherwise stay waiting on their day as a second look.
                await self.db.execute(
                    update(Outfit)
                    .where(
                        Outfit.group_id == group.id,
                        Outfit.user_id == member.id,
                        Outfit.id != look.id,
                        Outfit.status.in_(UNANSWERED),
                    )
                    .values(status=OutfitStatus.skipped)
                )
                await self.db.commit()
            # Suggest's errors (no location, too few clothes, the AI) come before anything is
            # written, so the next person can still be dressed.
            except Exception as e:
                code = getattr(e, "code", None) or "AI_SERVICE_UNAVAILABLE"
                logger.warning(f"Matching look for {member.id} failed: {code}")
                failed[member.id] = code
                # A database error leaves the session unusable for the next person; each
                # person's look is committed on its own, so only this person's work is undone.
                if not self.db.is_active:
                    await self.db.rollback()
                    await self.db.refresh(group)
        asked = {str(m.id) for m in members}
        kept = {k: v for k, v in (group.failed_members or {}).items() if k not in asked}
        group.failed_members = {**kept, **{str(k): v for k, v in failed.items()}} or None
        await self.db.commit()
        return failed

    def failures(self, group: OutfitGroup) -> dict[UUID, str]:
        """The error code of each person the set's last try could not dress."""
        return {UUID(k): v for k, v in (group.failed_members or {}).items()}

    async def accepted_members(self, group: OutfitGroup) -> set[UUID]:
        """Who has accepted their newest look in the set; a new look is not made for them."""
        rows = await self.db.execute(
            select(Outfit.user_id, Outfit.status)
            .where(Outfit.group_id == group.id)
            .order_by(Outfit.created_at.desc())
        )
        newest: dict[UUID, OutfitStatus] = {}
        for user_id, status in rows.all():
            newest.setdefault(user_id, status)
        return {user_id for user_id, status in newest.items() if status == OutfitStatus.accepted}

    async def looks(self, group: OutfitGroup) -> list[Outfit]:
        """Every look made for the set, newest first."""
        ids = (
            await self.db.execute(
                select(Outfit.id)
                .where(Outfit.group_id == group.id)
                .order_by(Outfit.created_at.desc())
            )
        ).scalars()
        return [await load_full_outfit(self.db, outfit_id) for outfit_id in ids]
