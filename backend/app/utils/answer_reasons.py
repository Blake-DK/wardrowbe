"""Why a person accepted or dismissed an outfit: the short list of reasons, stored as codes.

A reason is optional. It is stored on the outfit's feedback (reason_code, reason_note and, for
dont_like_item, reason_item_id) and decides what pair learning takes from the answer: see
learning_service.answer_weight.
"""

from typing import Literal, get_args
from uuid import UUID

AcceptReason = Literal["go_well_together", "right_for_weather", "comfortable", "other"]
DismissReason = Literal[
    "dont_go_together",
    "not_my_style",
    "dont_like_item",
    "wrong_weather",
    "wrong_occasion",
    "item_unavailable",
    "other",
]

ACCEPT_REASONS: tuple[str, ...] = get_args(AcceptReason)
DISMISS_REASONS: tuple[str, ...] = get_args(DismissReason)
REASON_NOTE_MAX = 500


def reason_problem(
    accepted: bool | None,
    code: str | None,
    item_id: UUID | None,
    note: str | None,
) -> str | None:
    """What is wrong with this reason for this answer, or None when it fits."""
    if accepted is None:
        if code or item_id or note:
            return "a reason goes with an answer: set accepted to true or false"
        return None
    allowed = ACCEPT_REASONS if accepted else DISMISS_REASONS
    if code is not None and code not in allowed:
        return f"reason_code must be one of: {', '.join(allowed)}"
    if item_id is not None and code != "dont_like_item":
        return "reason_item_id goes only with reason_code dont_like_item"
    return None
