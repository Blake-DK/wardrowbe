"""A clearer photo found online for an item, offered to its owner to accept or decline."""

import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, PrivateAttr, computed_field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import DbSession
from app.models.item import MAX_ADDITIONAL_IMAGES, ClothingItem
from app.models.photo_suggestion import (
    PhotoSuggestionStatus,
)
from app.models.user import User
from app.schemas.item import ItemResponse
from app.services.image_service import ImageService
from app.services.item_service import ItemService
from app.services.photo_search import arrange, parse_view
from app.services.photo_suggestion_service import (
    ApplyOutcome,
    apply_suggestion,
    pending_suggestion,
    suggestion_files,
)
from app.utils.auth import can_include_signed_image_urls, get_current_user
from app.utils.errors import CodedHTTPException
from app.utils.rate_limit import rate_limit_by_user
from app.utils.signed_urls import sign_optional

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/items", tags=["Items"])

DECISIONS_PER_MINUTE = 30


class PhotoSuggestionImageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    _image_urls_enabled: bool = PrivateAttr(default=True)

    id: UUID
    view: str
    confidence: float | None = None
    source_url: str | None = None
    image_path: str
    thumbnail_path: str | None = None
    medium_path: str | None = None

    @computed_field
    @property
    def image_url(self) -> str | None:
        return sign_optional(self.image_path) if self._image_urls_enabled else None

    @computed_field
    @property
    def medium_url(self) -> str | None:
        return sign_optional(self.medium_path) if self._image_urls_enabled else None

    @computed_field
    @property
    def thumbnail_url(self) -> str | None:
        return sign_optional(self.thumbnail_path) if self._image_urls_enabled else None


class PhotoSuggestionResponse(BaseModel):
    id: UUID
    item_id: UUID
    source_url: str | None = None
    product_name: str | None = None
    quality_issues: list[str] = []
    created_at: datetime
    # In the order accepting uses them: the first becomes the main photo.
    images: list[PhotoSuggestionImageResponse]


def _not_found() -> CodedHTTPException:
    return CodedHTTPException(
        status.HTTP_404_NOT_FOUND, "PHOTO_SUGGESTION_NOT_FOUND", "No photo suggestion to decide on"
    )


async def _owned_item(
    db: AsyncSession, item_id: UUID, user: User, *, for_update: bool = False
) -> ClothingItem:
    service = ItemService(db)
    getter = service.get_by_id_for_update if for_update else service.get_by_id
    item = await getter(item_id, user.id)
    if item is None:
        raise CodedHTTPException(status.HTTP_404_NOT_FOUND, "ITEM_NOT_FOUND", "Item not found")
    return item


@router.get("/{item_id}/photo-suggestion", response_model=PhotoSuggestionResponse | None)
async def get_photo_suggestion(
    item_id: UUID,
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> PhotoSuggestionResponse | None:
    """The pending photos found for the item's current main photo, or null."""
    item = await _owned_item(db, item_id, current_user)
    if not get_settings().photo_search_active:
        return None
    suggestion = await pending_suggestion(db, item)
    if suggestion is None:
        return None
    urls_enabled = can_include_signed_image_urls(request)
    images = []
    for image in arrange(list(suggestion.images)):
        shown = PhotoSuggestionImageResponse.model_validate(image)
        shown.view = parse_view(image.view)
        shown._image_urls_enabled = urls_enabled
        images.append(shown)
    return PhotoSuggestionResponse(
        id=suggestion.id,
        item_id=suggestion.item_id,
        source_url=suggestion.source_url,
        product_name=suggestion.product_name,
        quality_issues=suggestion.quality_issues or [],
        created_at=suggestion.created_at,
        images=images,
    )


@router.post("/{item_id}/photo-suggestion/accept", response_model=ItemResponse)
async def accept_photo_suggestion(
    item_id: UUID,
    request: Request,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> ItemResponse:
    """Use the found photos: the best front becomes the main photo, the owner's photo is kept
    as an extra one, then the back and other views fill the extra slots that are left."""
    await rate_limit_by_user(
        current_user.id, "photo-suggestion", max_requests=DECISIONS_PER_MINUTE, window_seconds=60
    )
    item = await _owned_item(db, item_id, current_user, for_update=True)
    suggestion = await pending_suggestion(db, item, for_update=True)
    if suggestion is None:
        raise _not_found()
    outcome = await apply_suggestion(db, item, suggestion)
    if outcome == ApplyOutcome.busy:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "ITEM_BUSY", "Item has a background job in progress"
        )
    if outcome == ApplyOutcome.extras_full:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "PHOTO_SUGGESTION_EXTRAS_FULL",
            "Remove one extra photo first: the current photo is kept as an extra one",
            {"limit": MAX_ADDITIONAL_IMAGES},
        )

    return ItemResponse.model_validate(item).set_image_urls_enabled(
        can_include_signed_image_urls(request)
    )


@router.post("/{item_id}/photo-suggestion/decline", status_code=status.HTTP_204_NO_CONTENT)
async def decline_photo_suggestion(
    item_id: UUID,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    """Keep the owner's photo and delete the found ones. The photo is never searched again."""
    await rate_limit_by_user(
        current_user.id, "photo-suggestion", max_requests=DECISIONS_PER_MINUTE, window_seconds=60
    )
    item = await _owned_item(db, item_id, current_user)
    suggestion = await pending_suggestion(db, item, for_update=True)
    if suggestion is None:
        raise _not_found()

    files = [suggestion_files(image) for image in suggestion.images]
    # A suggestion from before several photos also names its photo in its own columns.
    files.append(suggestion_files(suggestion))
    suggestion.status = PhotoSuggestionStatus.declined
    suggestion.decided_at = datetime.now(UTC)
    suggestion.image_path = suggestion.medium_path = suggestion.thumbnail_path = None
    suggestion.images.clear()
    await db.commit()
    image_service = ImageService()
    for paths in files:
        image_service.delete_images(paths)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
