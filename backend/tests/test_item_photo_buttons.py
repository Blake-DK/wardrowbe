import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item import ItemImage
from app.models.photo_suggestion import (
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
)
from app.services.image_service import ImageService
from tests.test_image_undo_replace import _jpeg_bytes, _make_item


async def _extra_photo(db_session: AsyncSession, item) -> ItemImage:
    paths = await ImageService().process_and_store(
        user_id=item.user_id, image_data=_jpeg_bytes(), original_filename="extra.jpg"
    )
    image = ItemImage(
        item_id=item.id,
        image_path=paths["image_path"],
        medium_path=paths["medium_path"],
        thumbnail_path=paths["thumbnail_path"],
        position=0,
    )
    db_session.add(image)
    await db_session.commit()
    await db_session.refresh(image)
    return image


class TestDeletePhoto:
    @pytest.mark.asyncio
    async def test_deletes_the_files_of_an_own_photo(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        item = await _make_item(db_session, test_user)
        extra = await _extra_photo(db_session, item)
        path = ImageService().get_image_path(extra.image_path)

        response = await client.delete(
            f"/api/v1/items/{item.id}/images/{extra.id}", headers=auth_headers
        )

        assert response.status_code == 204
        assert not path.exists()

    @pytest.mark.asyncio
    async def test_keeps_the_files_its_search_result_still_uses(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        item = await _make_item(db_session, test_user)
        extra = await _extra_photo(db_session, item)
        suggestion = PhotoSuggestion(
            item_id=item.id,
            for_image_path="owner.jpg",
            status=PhotoSuggestionStatus.accepted,
        )
        db_session.add(suggestion)
        await db_session.flush()
        db_session.add(
            PhotoSuggestionImage(
                suggestion_id=suggestion.id, image_path=extra.image_path, view="worn_front"
            )
        )
        await db_session.commit()
        path = ImageService().get_image_path(extra.image_path)

        response = await client.delete(
            f"/api/v1/items/{item.id}/images/{extra.id}", headers=auth_headers
        )

        assert response.status_code == 204
        assert await db_session.get(ItemImage, extra.id) is None
        assert path.exists()


class TestMakeMainPhoto:
    @pytest.mark.asyncio
    async def test_drops_the_old_main_photos_background_backup(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        item = await _make_item(db_session, test_user)
        service = ImageService()
        backup = item.image_path.replace(".jpg", "_orig.jpg")
        service.get_image_path(backup).write_bytes(_jpeg_bytes())
        item.original_image_path = backup
        await db_session.commit()
        extra = await _extra_photo(db_session, item)

        response = await client.post(
            f"/api/v1/items/{item.id}/images/{extra.id}/set-primary", headers=auth_headers
        )

        assert response.status_code == 200
        assert response.json()["original_image_path"] is None
        assert not service.get_image_path(backup).exists()
        restore = await client.post(
            f"/api/v1/items/{item.id}/restore-original", headers=auth_headers
        )
        assert restore.status_code == 400
