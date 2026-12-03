#!/usr/bin/env python3
"""
Apply the found-photo suggestions that are still waiting, as PHOTO_SEARCH_AUTO_APPLY does for
new ones: the best front becomes the main photo and the owner's photo is kept as an extra one.
A suggestion that cannot be applied (no room for the owner's photo, the photo is being edited)
stays pending for the owner to decide in the item dialog.

Usage:
    docker compose exec backend python scripts/apply_photo_suggestions.py [--user USER_ID]
"""

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.database import async_session_maker  # noqa: E402
from app.services.photo_suggestion_service import apply_pending_suggestions  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--user", type=UUID, help="only this user's items")
    args = parser.parse_args()
    counts = asyncio.run(apply_pending_suggestions(async_session_maker, user_id=args.user))
    for outcome, count in counts.items():
        print(f"{outcome}: {count}")


if __name__ == "__main__":
    main()
