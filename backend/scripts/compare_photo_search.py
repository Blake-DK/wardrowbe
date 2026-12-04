#!/usr/bin/env python3
"""
Compare photo-search setups (models, screening, effort) on items whose answer is known.

Items whose found photos the owner kept (accepted) are the known matches: a setup "finds" one
when it returns a photo of the same picture or from the same product page. Items where the
search found nothing (failed) show whether a setup now finds something; check those by hand.
Nothing is saved: every photo a run downloads is deleted again, and suggestions are untouched.
Each run spends Anthropic API credit; the cost is printed per setup.

Usage:
    docker compose exec backend python scripts/compare_photo_search.py \\
        --setups current,sonnet-haiku --known 24 --unknown 10 [--user USER_ID] [--out FILE]
"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import async_session_maker  # noqa: E402
from app.models.item import ClothingItem  # noqa: E402
from app.models.photo_suggestion import (  # noqa: E402
    PhotoSearchHint,
    PhotoSuggestion,
    PhotoSuggestionStatus,
)
from app.services import photo_search  # noqa: E402
from app.services.image_service import ImageService  # noqa: E402

SETUPS = {
    # What runs today: one model for everything at its default effort.
    "current": {},
    # The checks on a cheap screen first; Opus still decides every match.
    "opus-haiku": {"PHOTO_SEARCH_SCREEN_MODEL": "claude-haiku-5-5"},
    # Sonnet searches and decides, Haiku screens, checks at low effort.
    "sonnet-haiku": {
        "PHOTO_SEARCH_MODEL": "claude-sonnet-5-5",
        "PHOTO_SEARCH_VERIFY_MODEL": "claude-sonnet-5-5",
        "PHOTO_SEARCH_SCREEN_MODEL": "claude-haiku-5-5",
        "PHOTO_SEARCH_VERIFY_EFFORT": "low",
    },
    # Sonnet searches, Opus decides after a Haiku screen.
    "sonnet-search": {
        "PHOTO_SEARCH_MODEL": "claude-sonnet-5-5",
        "PHOTO_SEARCH_VERIFY_MODEL": "claude-opus-5-5",
        "PHOTO_SEARCH_SCREEN_MODEL": "claude-haiku-5-5",
    },
    # The search on the API whatever PHOTO_SEARCH_BACKEND says.
    "api": {"PHOTO_SEARCH_BACKEND": "api"},
    # The search on the claude-search service (a Claude plan), checks on the API. A failed CLI
    # search falls back to the API, which shows as search cost in the result.
    "cli": {"PHOTO_SEARCH_BACKEND": "cli", "CLAUDE_SEARCH_MODEL": "sonnet"},
    "cli-opus": {"PHOTO_SEARCH_BACKEND": "cli", "CLAUDE_SEARCH_MODEL": "opus"},
}
OVERRIDDEN = sorted({key for setup in SETUPS.values() for key in setup})
SAME_PICTURE = 6


def _page(url: str | None) -> str:
    if not url:
        return ""
    parts = urlsplit(url)
    return f"{parts.hostname or ''}{parts.path.rstrip('/')}".lower().removeprefix("www.")


def _apply(setup: dict[str, str], baseline: dict[str, str | None]) -> None:
    for key in OVERRIDDEN:
        value = setup.get(key, baseline[key])
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    get_settings.cache_clear()


async def _cases(user: UUID | None, known: int, unknown: int) -> list[dict]:
    cases: list[dict] = []
    async with async_session_maker() as db:
        for status, limit in (
            (PhotoSuggestionStatus.accepted, known),
            (PhotoSuggestionStatus.failed, unknown),
        ):
            query = (
                select(PhotoSuggestion, ClothingItem)
                .join(ClothingItem, ClothingItem.id == PhotoSuggestion.item_id)
                .where(PhotoSuggestion.status == status)
                .order_by(PhotoSuggestion.created_at)
                .limit(limit)
            )
            if user is not None:
                query = query.where(ClothingItem.user_id == user)
            for suggestion, item in (await db.execute(query)).all():
                hint = await db.scalar(
                    select(PhotoSearchHint).where(PhotoSearchHint.item_id == item.id)
                )
                cases.append(
                    {
                        "item_id": str(item.id),
                        "user_id": item.user_id,
                        "known": status == PhotoSuggestionStatus.accepted,
                        "photo": suggestion.for_image_path,
                        "context": photo_search.item_context(item, hint),
                        "pages": {_page(suggestion.source_url)}
                        | {_page(image.source_url) for image in suggestion.images},
                        "hashes": [
                            image.image_hash for image in suggestion.images if image.image_hash
                        ],
                    }
                )
    return cases


def _matches(case: dict, found: list) -> bool:
    for photo in found:
        if _page(photo.source_url) in case["pages"] - {""}:
            return True
        image_hash = photo.paths.get("image_hash")
        if image_hash and any(
            ImageService.hash_distance(image_hash, known) <= SAME_PICTURE
            for known in case["hashes"]
        ):
            return True
    return False


async def _run_case(case: dict, image_service: ImageService) -> dict:
    owner = image_service.get_image_path(case["photo"])
    result = {"item_id": case["item_id"], "known": case["known"]}
    if not owner.exists():
        return {**result, "outcome": "skipped (photo gone)", "usd": 0.0}
    started = time.monotonic()
    with photo_search.track_spend() as spend:
        try:
            found = await photo_search.find_clearer_photo(
                case["user_id"], owner, case["context"], image_service=image_service
            )
        except Exception as e:
            found, error = [], f"{type(e).__name__}: {str(e)[:150]}"
        else:
            error = ""
    try:
        if error:
            outcome = f"error ({error})"
        elif not found:
            outcome = "nothing found"
        elif not case["known"]:
            outcome = "found (check by hand)"
        else:
            outcome = "same as kept" if _matches(case, found) else "different product?"
        return {
            **result,
            "outcome": outcome,
            "usd": round(spend.usd, 4),
            "seconds": round(time.monotonic() - started),
            "cost": spend.summary(),
            "found": [
                {"page": photo.source_url, "view": photo.view, "confidence": photo.confidence}
                for photo in found
            ],
        }
    finally:
        for photo in found:
            image_service.delete_images(photo_search.stored_files(photo.paths))


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--setups", default="current,sonnet-haiku")
    parser.add_argument("--known", type=int, default=24)
    parser.add_argument("--unknown", type=int, default=10)
    parser.add_argument("--user", type=UUID)
    parser.add_argument("--parallel", type=int, default=3)
    parser.add_argument("--out", default="/tmp/photo-search-compare.jsonl")
    args = parser.parse_args()
    names = [name.strip() for name in args.setups.split(",") if name.strip()]
    unknown_names = [name for name in names if name not in SETUPS]
    if unknown_names:
        parser.error(f"unknown setup(s) {unknown_names}; choose from {sorted(SETUPS)}")

    baseline = {key: os.environ.get(key) for key in OVERRIDDEN}
    cases = await _cases(args.user, args.known, args.unknown)
    print(f"{len(cases)} item(s): {sum(c['known'] for c in cases)} known match(es)")
    image_service = ImageService()
    limit = asyncio.Semaphore(args.parallel)

    async def guarded(case: dict) -> dict:
        async with limit:
            return await _run_case(case, image_service)

    summary = []
    with open(args.out, "a") as out:
        for name in names:
            _apply(SETUPS[name], baseline)
            results = await asyncio.gather(*(guarded(case) for case in cases))
            for row in results:
                out.write(json.dumps({"setup": name, **row}, default=str) + "\n")
            known = [r for r in results if r["known"]]
            unknown = [r for r in results if not r["known"]]
            usd = sum(r["usd"] for r in results)
            summary.append(
                (
                    name,
                    sum(r["outcome"] == "same as kept" for r in known),
                    len(known),
                    sum(r["outcome"] == "different product?" for r in known),
                    sum(r["outcome"].startswith("found") for r in unknown),
                    len(unknown),
                    sum(r["outcome"].startswith("error") for r in results),
                    usd,
                    usd / len(results) if results else 0.0,
                )
            )
            print(f"{name}: done, ${usd:.2f}")
    _apply({}, baseline)
    print(
        f"\n{'setup':<14} {'kept found':>10} {'other':>6} {'new finds':>10} {'errors':>7} "
        f"{'total $':>8} {'$/item':>7}"
    )
    for name, hit, known, other, new, unknown, errors, usd, per in summary:
        print(
            f"{name:<14} {f'{hit}/{known}':>10} {other:>6} {f'{new}/{unknown}':>10} "
            f"{errors:>7} {usd:>8.2f} {per:>7.3f}"
        )
    print(f"\nPer item: {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
