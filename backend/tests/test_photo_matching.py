"""The photo matching page: sections, keep, undo, and searching again with the owner's details."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.models.item import ClothingItem, ItemImage, ItemStatus
from app.models.photo_suggestion import (
    PhotoSearchHint,
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
)
from app.services import photo_search
from app.services.image_service import ImageService
from app.services.photo_search import find_clearer_photo, item_context
from app.services.photo_suggestion_service import (
    LABEL_ONLY,
    ApplyOutcome,
    apply_pending_for_item,
)
from app.workers import photo_search as photo_search_job
from app.workers.photo_search import photo_search_job_id, search_item_photo
from tests.test_photo_search import (
    CANDIDATE,
    _active_settings,
    _client,
    _exists,
    _jpeg,
    _pending_suggestion,
    _photo,
    _reply,
    _verdict,
)

BASE = "/api/v1/photo-matching"


@pytest.fixture
def matching_on(monkeypatch):
    settings = _active_settings()
    monkeypatch.setattr("app.api.photo_matching.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.photo_suggestions.get_settings", lambda: settings)
    return settings


@pytest.fixture
def queue(monkeypatch):
    redis = MagicMock(enqueue_job=AsyncMock(return_value=object()), aclose=AsyncMock())
    monkeypatch.setattr("app.api.photo_matching.create_pool", AsyncMock(return_value=redis))
    return redis


def _write(path: str, data: bytes = b"x") -> None:
    full = ImageService().get_image_path(path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(data)


async def _swapped(client, auth_headers, db_session, user, **kwargs):
    """A suggestion accepted through the route, with real files for every photo involved."""
    item, suggestion = await _pending_suggestion(
        db_session, user, files=True, views=[("front", 0.9), ("back", 0.85)], **kwargs
    )
    for path in (item.image_path, item.medium_path, item.thumbnail_path):
        _write(path)
    response = await client.post(
        f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
    )
    assert response.status_code == 200, response.text
    return item, suggestion


async def _plain_item(db_session, user, **fields):
    item = ClothingItem(
        user_id=user.id,
        type="t-shirt",
        name=f"Tee {uuid4().hex[:6]}",
        image_path=f"{user.id}/{uuid4().hex}.jpg",
        **{"status": ItemStatus.ready, **fields},
    )
    db_session.add(item)
    await db_session.commit()
    return item


async def _with_suggestion(db_session, user, status, **fields):
    item = await _plain_item(db_session, user, **fields)
    db_session.add(PhotoSuggestion(item_id=item.id, for_image_path=item.image_path, status=status))
    await db_session.commit()
    return item


class TestSections:
    @pytest.mark.asyncio
    async def test_each_section_lists_the_right_items(
        self, client: AsyncClient, auth_headers, test_user, other_user, db_session, matching_on
    ):
        swapped, swapped_suggestion = await _swapped(client, auth_headers, db_session, test_user)
        waiting, waiting_suggestion = await _pending_suggestion(db_session, test_user)
        failed = await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.failed)
        declined = await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.declined)
        never = await _plain_item(db_session, test_user)
        searching = await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.failed)
        db_session.add(PhotoSearchHint(item_id=searching.id, brand="Acme"))
        await _plain_item(db_session, test_user, is_archived=True)
        await _with_suggestion(db_session, other_user, PhotoSuggestionStatus.failed)
        await _pending_suggestion(db_session, other_user)
        await db_session.commit()

        summary = (await client.get(f"{BASE}/summary", headers=auth_headers)).json()
        assert summary == {
            "enabled": True,
            "swapped": 1,
            "waiting": 1,
            "not_found": 4,
            "searching": 1,
            "shop_sites": [],
        }

        matching_on.shop_search_sites = "next.ae, zara.com"
        summary = (await client.get(f"{BASE}/summary", headers=auth_headers)).json()
        assert summary["shop_sites"] == ["next.ae", "zara.com"]

        body = (await client.get(f"{BASE}/swapped", headers=auth_headers)).json()
        assert body["total"] == 1
        (row,) = body["rows"]
        assert row["suggestion_id"] == str(swapped_suggestion.id)
        assert row["item"]["id"] == str(swapped.id)
        assert "mine_medium.jpg" in row["original"]["medium_url"]
        assert [p["view"] for p in row["photos"]] == ["front", "back"]
        assert row["product_name"] == "Acme Logo Tee"
        assert row["source_url"] == "https://shop.example.com/p"

        body = (await client.get(f"{BASE}/waiting", headers=auth_headers)).json()
        assert [r["suggestion_id"] for r in body["rows"]] == [str(waiting_suggestion.id)]
        assert body["rows"][0]["item"]["id"] == str(waiting.id)
        assert "sig=" in body["rows"][0]["photos"][0]["image_url"]

        body = (await client.get(f"{BASE}/not-found", headers=auth_headers)).json()
        states = {r["item"]["id"]: r["state"] for r in body["rows"]}
        assert states == {
            str(failed.id): "failed",
            str(declined.id): "declined",
            str(never.id): "not_searched",
            str(searching.id): "searching",
        }
        (with_hint,) = [r for r in body["rows"] if r["hint"]]
        assert with_hint["hint"]["brand"] == "Acme"

    @pytest.mark.asyncio
    async def test_pages_and_caps(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        for _ in range(3):
            await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.failed)

        body = (await client.get(f"{BASE}/not-found?limit=2&offset=0", headers=auth_headers)).json()
        assert (len(body["rows"]), body["total"]) == (2, 3)
        body = (await client.get(f"{BASE}/not-found?limit=2&offset=2", headers=auth_headers)).json()
        assert len(body["rows"]) == 1

    @pytest.mark.asyncio
    async def test_needs_a_signed_in_user(self, client: AsyncClient):
        assert (await client.get(f"{BASE}/summary")).status_code == 401


class TestKeep:
    @pytest.mark.asyncio
    async def test_keep_marks_it_reviewed_and_it_leaves_the_list(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)

        response = await client.post(f"{BASE}/swapped/{suggestion.id}/keep", headers=auth_headers)

        assert response.status_code == 204
        await db_session.refresh(suggestion)
        assert suggestion.reviewed_at is not None
        assert suggestion.status == PhotoSuggestionStatus.accepted
        body = (await client.get(f"{BASE}/swapped", headers=auth_headers)).json()
        assert body["total"] == 0

    @pytest.mark.asyncio
    async def test_a_swap_of_a_tag_photo_deletes_the_tag_at_once(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _pending_suggestion(
            db_session, test_user, files=True, views=[("front", 0.9)]
        )
        suggestion.quality_issues = [LABEL_ONLY]
        await db_session.commit()
        tag_paths = (item.image_path, item.medium_path, item.thumbnail_path)
        for path in tag_paths:
            _write(path)

        accepted = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert accepted.status_code == 200, accepted.text
        # The tag has done its job: not kept among the extras, its files gone, and nothing
        # left to review in Swapped.
        kept = await _item_state(db_session, item.id)
        assert tag_paths[0] not in [image.image_path for image in kept.additional_images]
        assert kept.image_path != tag_paths[0]
        assert not any(_exists(path) for path in tag_paths)
        await db_session.refresh(suggestion)
        assert suggestion.reviewed_at is not None
        body = (await client.get(f"{BASE}/swapped", headers=auth_headers)).json()
        assert body["total"] == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("action", ["keep", "undo"])
    async def test_other_users_and_pending_suggestions_get_404(
        self, client: AsyncClient, auth_headers, test_user, other_user, db_session, action
    ):
        _, theirs = await _pending_suggestion(db_session, other_user)
        theirs.status = PhotoSuggestionStatus.accepted
        _, pending = await _pending_suggestion(db_session, test_user)
        await db_session.commit()

        for suggestion in (theirs, pending):
            response = await client.post(
                f"{BASE}/swapped/{suggestion.id}/{action}", headers=auth_headers
            )
            assert response.status_code == 404
            assert response.json()["error_code"] == "PHOTO_SUGGESTION_NOT_FOUND"


async def _item_state(db_session, item_id):
    db_session.expire_all()
    return await db_session.scalar(
        select(ClothingItem)
        .where(ClothingItem.id == item_id)
        .options(selectinload(ClothingItem.additional_images))
    )


class TestListingDetails:
    """A used match brings the listing's details: its name, its link and tags from its photo."""

    @pytest.mark.asyncio
    async def test_a_used_match_names_links_and_tags_the_item_again(
        self, client: AsyncClient, auth_headers, test_user, db_session, tag_again_queue
    ):
        item, _ = await _swapped(client, auth_headers, db_session, test_user)

        item = await _item_state(db_session, item.id)
        assert item.name == "Acme Logo Tee"
        assert item.tags["source_url"] == "https://shop.example.com/p"
        assert (item.status, item.ai_job_id) == (ItemStatus.processing, "tag-again")
        tag_again_queue.enqueue_job.assert_awaited_once()
        args, kwargs = tag_again_queue.enqueue_job.call_args
        assert args[:2] == ("tag_item_image", str(item.id))
        assert args[2].endswith(item.image_path)
        assert (
            kwargs["replace"],
            kwargs["listing"],
            kwargs["follow_ups"],
            kwargs["then_remove_background"],
        ) == (True, "Acme Logo Tee", False, True)

    @pytest.mark.asyncio
    async def test_the_owners_name_and_link_are_kept(
        self, client: AsyncClient, auth_headers, test_user, db_session
    ):
        item, _ = await _swapped(
            client,
            auth_headers,
            db_session,
            test_user,
            name="My gym top",
            tags={"source_url": "https://mine.example.com"},
        )

        item = await _item_state(db_session, item.id)
        assert item.name == "My gym top"
        assert item.tags["source_url"] == "https://mine.example.com"

    @pytest.mark.asyncio
    async def test_undo_takes_the_listing_details_off_and_tags_from_the_owners_photo(
        self, client: AsyncClient, auth_headers, test_user, db_session, tag_again_queue
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)
        item_id, suggestion_id, uid = item.id, suggestion.id, test_user.id
        tag_again_queue.enqueue_job.reset_mock()

        response = await client.post(f"{BASE}/swapped/{suggestion_id}/undo", headers=auth_headers)

        assert response.status_code == 200, response.text
        item = await _item_state(db_session, item_id)
        assert item.name is None
        assert "source_url" not in item.tags
        args, kwargs = tag_again_queue.enqueue_job.call_args
        assert args[2].endswith(f"{uid}/mine.jpg")
        assert (kwargs["listing"], kwargs["follow_ups"], kwargs["then_remove_background"]) == (
            None,
            False,
            False,
        )

    @pytest.mark.asyncio
    async def test_a_queue_failure_still_uses_the_match(
        self, client: AsyncClient, auth_headers, test_user, db_session, monkeypatch
    ):
        monkeypatch.setattr(
            "app.services.photo_suggestion_service.create_pool",
            AsyncMock(side_effect=ConnectionError("down")),
        )

        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)

        item = await _item_state(db_session, item.id)
        assert item.status == ItemStatus.ready
        assert item.name == "Acme Logo Tee"
        await db_session.refresh(suggestion)
        assert suggestion.status == PhotoSuggestionStatus.accepted


class TestUndo:
    @pytest.mark.asyncio
    async def test_undo_restores_the_item_exactly_and_deletes_the_found_photos(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user, extras=1)
        item_id, suggestion_id, uid = item.id, suggestion.id, test_user.id
        found = [f"{uid}/found-front-0.jpg", f"{uid}/found-back-1.jpg"]

        response = await client.post(f"{BASE}/swapped/{suggestion_id}/undo", headers=auth_headers)

        assert response.status_code == 200, response.text
        item = await _item_state(db_session, item_id)
        assert (item.image_path, item.medium_path, item.thumbnail_path, item.image_hash) == (
            f"{uid}/mine.jpg",
            f"{uid}/mine_medium.jpg",
            f"{uid}/mine_thumb.jpg",
            "1111222233334444",
        )
        assert [img.image_path for img in item.additional_images] == [f"{uid}/extra0.jpg"]
        assert all(_exists(path) for path in (f"{uid}/mine.jpg", f"{uid}/mine_thumb.jpg"))
        assert not any(_exists(path) for path in found)
        suggestion = await db_session.get(PhotoSuggestion, suggestion_id)
        assert suggestion.status == PhotoSuggestionStatus.declined
        assert suggestion.reviewed_at is not None
        assert suggestion.images == []

        # Never applied again, and gone from the Swapped list.
        assert await apply_pending_for_item(db_session, item_id) == ApplyOutcome.not_found
        body = (await client.get(f"{BASE}/swapped", headers=auth_headers)).json()
        assert body["total"] == 0

    @pytest.mark.asyncio
    async def test_undo_drops_the_found_photos_background_backup(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)
        suggestion_id = suggestion.id
        item = await _item_state(db_session, item.id)
        backup = item.image_path.rsplit(".", 1)[0] + "_orig.jpg"
        _write(backup)
        await db_session.execute(
            update(ClothingItem)
            .where(ClothingItem.id == item.id)
            .values(original_image_path=backup)
        )
        await db_session.commit()

        response = await client.post(f"{BASE}/swapped/{suggestion_id}/undo", headers=auth_headers)

        assert response.status_code == 200, response.text
        item = await _item_state(db_session, item.id)
        assert item.original_image_path is None
        assert not _exists(backup)

    @pytest.mark.asyncio
    async def test_undo_of_a_swap_applied_before_undo_was_tracked(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, tmp_path
    ):
        storage = ImageService()
        owner = await storage.process_and_store(test_user.id, _photo(3), "owner.jpg")
        found = await storage.process_and_store(test_user.id, _photo(4), "found.jpg")
        back = await storage.process_and_store(test_user.id, _photo(5), "back.jpg")
        item = ClothingItem(
            user_id=test_user.id,
            type="t-shirt",
            image_path=found["image_path"],
            medium_path=found["medium_path"],
            thumbnail_path=found["thumbnail_path"],
            image_hash=found["image_hash"],
            status=ItemStatus.ready,
        )
        db_session.add(item)
        await db_session.flush()
        db_session.add_all(
            [
                ItemImage(item_id=item.id, image_path=f"{test_user.id}/own-extra.jpg", position=0),
                ItemImage(
                    item_id=item.id,
                    image_path=owner["image_path"],
                    medium_path=owner["medium_path"],
                    thumbnail_path=owner["thumbnail_path"],
                    position=1,
                ),
                ItemImage(
                    item_id=item.id,
                    image_path=back["image_path"],
                    medium_path=back["medium_path"],
                    thumbnail_path=back["thumbnail_path"],
                    position=2,
                ),
            ]
        )
        suggestion = PhotoSuggestion(
            item_id=item.id,
            for_image_path=owner["image_path"],
            status=PhotoSuggestionStatus.accepted,
            decided_at=datetime.now(UTC),
            images=[
                PhotoSuggestionImage(
                    image_path=paths["image_path"],
                    medium_path=paths["medium_path"],
                    thumbnail_path=paths["thumbnail_path"],
                    view=view,
                    position=position,
                )
                for position, (paths, view) in enumerate([(found, "front"), (back, "back")])
            ],
        )
        db_session.add(suggestion)
        await db_session.commit()
        item_id, uid = item.id, test_user.id
        expected_hash = storage.compute_phash_from_path(storage.get_image_path(owner["image_path"]))

        response = await client.post(f"{BASE}/swapped/{suggestion.id}/undo", headers=auth_headers)

        assert response.status_code == 200, response.text
        item = await _item_state(db_session, item_id)
        assert (item.image_path, item.medium_path, item.thumbnail_path) == (
            owner["image_path"],
            owner["medium_path"],
            owner["thumbnail_path"],
        )
        assert item.image_hash == expected_hash
        assert [img.image_path for img in item.additional_images] == [f"{uid}/own-extra.jpg"]
        assert _exists(owner["image_path"]) and _exists(owner["thumbnail_path"])
        assert not _exists(found["image_path"]) and not _exists(back["medium_path"])

    @pytest.mark.asyncio
    async def test_photos_changed_by_hand_since_the_swap_are_left_alone(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)
        suggestion_id, uid = suggestion.id, test_user.id
        item = await _item_state(db_session, item.id)
        item.image_path = f"{uid}/brand-new.jpg"
        await db_session.commit()

        response = await client.post(f"{BASE}/swapped/{suggestion_id}/undo", headers=auth_headers)

        assert response.status_code == 409
        assert response.json()["error_code"] == "PHOTO_SWAP_CHANGED"
        suggestion = await db_session.get(PhotoSuggestion, suggestion_id)
        assert suggestion.status == PhotoSuggestionStatus.accepted

    @pytest.mark.asyncio
    async def test_a_busy_item_is_not_undone(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)
        suggestion_id = suggestion.id
        item = await _item_state(db_session, item.id)
        item.status, item.processing_kind = ItemStatus.processing, "rotate"
        await db_session.commit()

        response = await client.post(f"{BASE}/swapped/{suggestion_id}/undo", headers=auth_headers)

        assert response.status_code == 409
        assert response.json()["error_code"] == "ITEM_BUSY"


class TestSearchAgain:
    @pytest.mark.asyncio
    async def test_stores_the_details_and_label_and_queues_a_new_search(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item = await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.failed)
        item_id, image_path = item.id, item.image_path

        response = await client.post(
            f"{BASE}/items/{item_id}/search",
            headers=auth_headers,
            data={
                "brand": " Acme ",
                "shop": "Shop Co",
                "product_name": "Logo tee AC-123",
                "product_url": "https://shop.example.com/p/ac-123",
                "notes": "Bought in 2024",
            },
            files={"label": ("label.jpg", _jpeg(), "image/jpeg")},
        )

        assert response.status_code == 202, response.text
        assert response.json() == {"state": "searching"}
        hint = await db_session.scalar(
            select(PhotoSearchHint).where(PhotoSearchHint.item_id == item_id)
        )
        assert (hint.brand, hint.shop, hint.product_name, hint.notes) == (
            "Acme",
            "Shop Co",
            "Logo tee AC-123",
            "Bought in 2024",
        )
        assert hint.product_url == "https://shop.example.com/p/ac-123"
        assert hint.label_image_path and _exists(hint.label_image_path)
        assert hint.finished_at is None
        remaining = await db_session.scalar(
            select(PhotoSuggestion.id).where(PhotoSuggestion.item_id == item_id)
        )
        assert remaining is None
        args, kwargs = queue.enqueue_job.call_args
        assert args[:3] == ("search_item_photo", str(item_id), image_path)
        assert kwargs["_job_id"] == photo_search_job_id(item_id, image_path)

        body = (await client.get(f"{BASE}/not-found", headers=auth_headers)).json()
        (row,) = [r for r in body["rows"] if r["item"]["id"] == str(item_id)]
        assert row["state"] == "searching"
        assert "sig=" in row["hint"]["label"]["thumbnail_url"]

        again = await client.post(
            f"{BASE}/items/{item_id}/search", headers=auth_headers, data={"brand": "Acme"}
        )
        assert again.status_code == 409
        assert again.json()["error_code"] == "PHOTO_SEARCH_RUNNING"
        assert queue.enqueue_job.await_count == 1

    @pytest.mark.asyncio
    async def test_searching_again_without_a_label_reuses_the_last_one(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item = await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.failed)
        item_id = item.id
        db_session.add(
            PhotoSearchHint(
                item_id=item_id,
                brand="Acme",
                label_image_path=f"{test_user.id}/label.jpg",
                label_thumbnail_path=f"{test_user.id}/label_thumb.jpg",
                requested_at=datetime.now(UTC) - timedelta(days=1),
                finished_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        await db_session.commit()

        response = await client.post(
            f"{BASE}/items/{item_id}/search", headers=auth_headers, data={"brand": "Acme"}
        )

        assert response.status_code == 202, response.text
        latest = await db_session.scalar(
            select(PhotoSearchHint)
            .where(PhotoSearchHint.item_id == item_id, PhotoSearchHint.finished_at.is_(None))
            .limit(1)
        )
        assert latest.label_image_path == f"{test_user.id}/label.jpg"
        assert latest.label_thumbnail_path == f"{test_user.id}/label_thumb.jpg"

    @pytest.mark.asyncio
    async def test_an_empty_request_repeats_the_last_search(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item = await _plain_item(db_session, test_user)
        item_id = item.id
        db_session.add(
            PhotoSuggestion(
                item_id=item_id,
                for_image_path=item.image_path,
                status=PhotoSuggestionStatus.failed,
                quality_issues=["label only"],
            )
        )
        db_session.add(
            PhotoSearchHint(
                item_id=item_id,
                brand="Acme",
                product_url="https://shop.example.com/p/ac-123",
                notes="Article number: 123456",
                requested_at=datetime.now(UTC) - timedelta(days=1),
                finished_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        await db_session.commit()

        response = await client.post(f"{BASE}/items/{item_id}/search", headers=auth_headers)

        assert response.status_code == 202, response.text
        latest = await db_session.scalar(
            select(PhotoSearchHint).where(
                PhotoSearchHint.item_id == item_id, PhotoSearchHint.finished_at.is_(None)
            )
        )
        assert (latest.brand, latest.product_url, latest.notes) == (
            "Acme",
            "https://shop.example.com/p/ac-123",
            "Article number: 123456",
        )
        args, _ = queue.enqueue_job.call_args
        assert args[3] == ["label only"]

    @pytest.mark.asyncio
    async def test_an_old_unfinished_request_does_not_block(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item = await _plain_item(db_session, test_user)
        db_session.add(
            PhotoSearchHint(item_id=item.id, requested_at=datetime.now(UTC) - timedelta(hours=1))
        )
        await db_session.commit()

        response = await client.post(f"{BASE}/items/{item.id}/search", headers=auth_headers)

        assert response.status_code == 202

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("data", "files", "code"),
        [
            ({"product_url": "javascript:alert(1)"}, None, "INVALID_PRODUCT_URL"),
            ({"product_url": "ftp://shop.example.com/p"}, None, "INVALID_PRODUCT_URL"),
            ({}, {"label": ("label.jpg", b"not an image", "image/jpeg")}, "INVALID_IMAGE"),
            ({}, {"label": ("label.gif", b"GIF89a", "image/gif")}, "INVALID_IMAGE"),
        ],
    )
    async def test_bad_details_are_refused(
        self,
        client: AsyncClient,
        auth_headers,
        test_user,
        db_session,
        matching_on,
        queue,
        data,
        files,
        code,
    ):
        item = await _with_suggestion(db_session, test_user, PhotoSuggestionStatus.failed)

        response = await client.post(
            f"{BASE}/items/{item.id}/search", headers=auth_headers, data=data, files=files
        )

        assert response.status_code == 400
        assert response.json()["error_code"] == code
        queue.enqueue_job.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_too_long_details_are_refused(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item = await _plain_item(db_session, test_user)

        response = await client.post(
            f"{BASE}/items/{item.id}/search", headers=auth_headers, data={"brand": "x" * 101}
        )

        assert response.status_code == 422
        queue.enqueue_job.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_items_with_found_photos_cannot_be_searched_again(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        waiting, _ = await _pending_suggestion(db_session, test_user)
        swapped, _ = await _swapped(client, auth_headers, db_session, test_user)

        for item in (waiting, swapped):
            response = await client.post(f"{BASE}/items/{item.id}/search", headers=auth_headers)
            assert response.status_code == 409
            assert response.json()["error_code"] == "PHOTO_SEARCH_NOT_AVAILABLE"

    @pytest.mark.asyncio
    async def test_other_users_items_get_404(
        self, client: AsyncClient, auth_headers, other_user, db_session, matching_on, queue
    ):
        item = await _with_suggestion(db_session, other_user, PhotoSuggestionStatus.failed)

        response = await client.post(f"{BASE}/items/{item.id}/search", headers=auth_headers)

        assert response.status_code == 404
        assert response.json()["error_code"] == "ITEM_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_refused_while_the_feature_is_off(
        self, client: AsyncClient, auth_headers, test_user, db_session, monkeypatch, queue
    ):
        off = _active_settings(photo_search_enabled=False)
        monkeypatch.setattr("app.api.photo_matching.get_settings", lambda: off)
        item = await _plain_item(db_session, test_user)

        response = await client.post(f"{BASE}/items/{item.id}/search", headers=auth_headers)

        assert response.status_code == 409
        assert response.json()["error_code"] == "PHOTO_SEARCH_DISABLED"

    @pytest.mark.asyncio
    async def test_a_queue_failure_ends_the_request(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, monkeypatch
    ):
        monkeypatch.setattr(
            "app.api.photo_matching.create_pool", AsyncMock(side_effect=ConnectionError("down"))
        )
        item = await _plain_item(db_session, test_user)
        item_id = item.id

        response = await client.post(f"{BASE}/items/{item_id}/search", headers=auth_headers)

        assert response.status_code == 503
        assert response.json()["error_code"] == "PHOTO_SEARCH_QUEUE_FAILED"
        db_session.expire_all()
        hint = await db_session.scalar(
            select(PhotoSearchHint).where(PhotoSearchHint.item_id == item_id)
        )
        assert hint.finished_at is not None


class TestHintsInTheSearch:
    def test_context_carries_the_owners_details(self):
        item = ClothingItem(type="t-shirt", name="Tee", brand=None, colors=[])
        hint = PhotoSearchHint(
            brand="Acme",
            shop="Shop Co",
            product_name="AC-123",
            product_url="https://shop.example.com/p",
            notes="Bought in 2024",
        )

        context = item_context(item, hint)

        assert "- brand (from the owner): Acme" in context
        assert "- shop or retailer it was bought from: Shop Co" in context
        assert "- product name or code: AC-123" in context
        assert (
            "- product page the owner gave (start from it): https://shop.example.com/p" in context
        )
        assert "- owner's notes for this search: Bought in 2024" in context

    @pytest.mark.asyncio
    async def test_the_job_uses_the_latest_details_and_ends_the_request(
        self, db_session, test_user, monkeypatch
    ):
        item = await _plain_item(db_session, test_user, brand=None)
        db_session.add_all(
            [
                PhotoSearchHint(
                    item_id=item.id,
                    brand="Old",
                    requested_at=datetime.now(UTC) - timedelta(days=1),
                    finished_at=datetime.now(UTC) - timedelta(days=1),
                ),
                PhotoSearchHint(
                    item_id=item.id,
                    brand="Acme",
                    product_name="AC-123",
                    product_url="https://shop.example.com/p",
                    label_image_path=f"{test_user.id}/label.jpg",
                ),
            ]
        )
        await db_session.commit()
        item_id = item.id
        finder = AsyncMock(return_value=[])
        monkeypatch.setattr(photo_search_job, "get_settings", _active_settings)
        monkeypatch.setattr(photo_search_job, "find_clearer_photo", finder)
        with (
            patch("app.workers.photo_search.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await search_item_photo({}, str(item_id), item.image_path)

        assert result["status"] == PhotoSuggestionStatus.failed
        args, kwargs = finder.await_args
        assert "brand (from the owner): Acme" in args[2]
        assert "Old" not in args[2]
        assert str(kwargs["label_photo"]).endswith(f"{test_user.id}/label.jpg")
        assert kwargs["product_url"] == "https://shop.example.com/p"
        assert kwargs["product_name"] == "AC-123"
        db_session.expire_all()
        unfinished = await db_session.scalar(
            select(PhotoSearchHint.id).where(
                PhotoSearchHint.item_id == item_id, PhotoSearchHint.finished_at.is_(None)
            )
        )
        assert unfinished is None

    @pytest.mark.asyncio
    async def test_a_qr_code_on_the_tag_photo_gives_the_product_page(
        self, db_session, test_user, monkeypatch
    ):
        from tests.test_label_scan import PAGE, _tag_with_codes

        item = await _plain_item(db_session, test_user, brand=None)
        label_path = f"{test_user.id}/qr-label.jpg"
        stored = ImageService().get_image_path(label_path)
        stored.parent.mkdir(parents=True, exist_ok=True)
        stored.write_bytes(_tag_with_codes(PAGE))
        db_session.add(PhotoSearchHint(item_id=item.id, label_image_path=label_path))
        await db_session.commit()
        finder = AsyncMock(return_value=[])
        monkeypatch.setattr(photo_search_job, "get_settings", _active_settings)
        monkeypatch.setattr(photo_search_job, "find_clearer_photo", finder)
        try:
            with (
                patch("app.workers.photo_search.get_db_session", return_value=db_session),
                patch.object(db_session, "close", new_callable=AsyncMock),
            ):
                await search_item_photo({}, str(item.id), item.image_path)
        finally:
            stored.unlink()

        args, kwargs = finder.await_args
        assert kwargs["product_url"] == PAGE
        assert f"product page from the tag's QR code (start from it): {PAGE}" in args[2]

    @pytest.mark.asyncio
    async def test_a_tag_with_an_article_number_starts_from_the_brands_page(
        self, db_session, test_user, monkeypatch
    ):
        item = await _plain_item(
            db_session, test_user, brand="Pullandbear", notes="Article number: 7232/742/401"
        )
        finder = AsyncMock(return_value=[])
        monkeypatch.setattr(
            photo_search_job,
            "get_settings",
            lambda: _active_settings(shop_search_country="United Arab Emirates"),
        )
        monkeypatch.setattr(photo_search_job, "find_clearer_photo", finder)
        with (
            patch("app.workers.photo_search.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            await search_item_photo({}, str(item.id), item.image_path)

        page = "https://www.pullandbear.com/ae/x-l07232742?cS=401"
        assert finder.await_args.kwargs["product_url"] == page
        assert f"the brand's page for the tag's article number: {page}" in finder.await_args.args[2]

    async def _with_a_given_page(self, monkeypatch, tmp_path, replies):
        storage = ImageService(storage_path=str(tmp_path))
        owner = await storage.process_and_store(uuid4(), _photo(1), "owner.jpg")
        label = await storage.process_and_store(uuid4(), _photo(2), "label.jpg")
        client, create = _client(*replies)
        pages = AsyncMock(
            side_effect=[
                ('<meta property="og:image" content="/front.jpg">', "https://shop.example.com/p"),
                ('<meta property="og:image" content="/other.jpg">', "https://other.example.com/p"),
            ]
        )
        monkeypatch.setattr(photo_search, "fetch_page", pages)
        monkeypatch.setattr(
            photo_search,
            "download_image",
            AsyncMock(side_effect=[(_photo(9), ".jpg"), (_photo(10), ".jpg")]),
        )
        monkeypatch.setattr(photo_search, "get_settings", _active_settings)

        found = await find_clearer_photo(
            uuid4(),
            storage.get_image_path(owner["image_path"]),
            "- brand: Acme",
            label_photo=storage.get_image_path(label["image_path"]),
            product_url="https://shop.example.com/p",
            product_name="AC-123",
            client=client,
            image_service=storage,
        )
        return found, create, pages

    @pytest.mark.asyncio
    async def test_a_given_product_page_that_matches_needs_no_web_search(
        self, monkeypatch, tmp_path
    ):
        found, create, pages = await self._with_a_given_page(
            monkeypatch, tmp_path, [_reply(_verdict("front"))]
        )

        # The one model call is the check of the page's photo.
        assert create.await_count == 1
        assert [call.args[0] for call in pages.await_args_list] == ["https://shop.example.com/p"]
        assert [(p.source_url, p.product_name) for p in found] == [
            ("https://shop.example.com/p", "AC-123")
        ]

    @pytest.mark.asyncio
    async def test_the_web_is_searched_when_the_given_page_does_not_match(
        self, monkeypatch, tmp_path
    ):
        other = {**CANDIDATE, "product_page_url": "https://other.example.com/p", "image_urls": []}
        found, create, pages = await self._with_a_given_page(
            monkeypatch,
            tmp_path,
            [
                _reply(_verdict("front", 0.95, same_item=False)),
                _reply({"candidates": [other]}),
                _reply(_verdict("front")),
            ],
        )

        content = create.await_args_list[1].kwargs["messages"][0]["content"]
        assert [block["type"] for block in content] == ["image", "text", "image", "text"]
        assert "label or logo" in content[1]["text"]
        # The given page is not read a second time.
        assert [call.args[0] for call in pages.await_args_list] == [
            "https://shop.example.com/p",
            "https://other.example.com/p",
        ]
        assert [p.source_url for p in found] == ["https://other.example.com/p"]


async def _options(db_session, user, count=3, **item_fields):
    """A search that left one photo of each of `count` products that might be the item."""
    item, suggestion = await _pending_suggestion(
        db_session, user, files=True, views=[("front", 0.5)] * count, **item_fields
    )
    suggestion.status = PhotoSuggestionStatus.options
    suggestion.source_url = suggestion.product_name = None
    for index, image in enumerate(suggestion.images):
        image.source_url = f"https://shop.example.com/p{index}"
        image.product_name = f"Tee {index}"
    await db_session.commit()
    for path in (item.image_path, item.medium_path, item.thumbnail_path):
        _write(path)
    return item, suggestion


class TestSearchLog:
    @pytest.mark.asyncio
    async def test_the_owner_reads_the_last_searchs_log(
        self, client: AsyncClient, auth_headers, test_user, other_user, db_session
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user)
        suggestion.search_log = "03:15:29 Reading the given product page first"
        theirs, other = await _pending_suggestion(db_session, other_user)
        other.search_log = "not yours"
        never = await _plain_item(db_session, test_user)
        await db_session.commit()

        async def log(item_id):
            url = f"{BASE}/items/{item_id}/search-log"
            return (await client.get(url, headers=auth_headers)).json()

        assert (await log(item.id))["log"] == suggestion.search_log
        assert (await log(item.id))["searched_at"] is not None
        assert await log(never.id) == {"log": None, "searched_at": None}
        assert await log(theirs.id) == {"log": None, "searched_at": None}


class TestOptions:
    @pytest.mark.asyncio
    async def test_options_are_listed_in_waiting_in_their_order(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        _, suggestion = await _options(db_session, test_user)

        summary = (await client.get(f"{BASE}/summary", headers=auth_headers)).json()
        assert (summary["waiting"], summary["not_found"]) == (1, 0)
        (row,) = (await client.get(f"{BASE}/waiting", headers=auth_headers)).json()["rows"]
        assert row["suggestion_id"] == str(suggestion.id)
        assert row["kind"] == "options"
        assert [(p["product_name"], p["source_url"]) for p in row["photos"]] == [
            (f"Tee {i}", f"https://shop.example.com/p{i}") for i in range(3)
        ]

    @pytest.mark.asyncio
    async def test_choosing_one_uses_it_and_deletes_the_others(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _options(db_session, test_user)
        item_id, suggestion_id, uid = item.id, suggestion.id, test_user.id
        chosen, *others = sorted(suggestion.images, key=lambda i: -i.position)
        chosen_path, chosen_id = chosen.image_path, chosen.id
        other_paths = [o.image_path for o in others]

        response = await client.post(
            f"{BASE}/waiting/{suggestion_id}/choose",
            headers=auth_headers,
            json={"photo_id": str(chosen_id)},
        )

        assert response.status_code == 200, response.text
        item = await _item_state(db_session, item_id)
        assert item.image_path == chosen_path
        extras = await db_session.scalars(
            select(ItemImage.image_path).where(ItemImage.item_id == item_id)
        )
        assert extras.all() == [f"{uid}/mine.jpg"]
        assert _exists(chosen_path)
        assert not any(_exists(path) for path in other_paths)
        suggestion = await db_session.get(PhotoSuggestion, suggestion_id)
        assert suggestion.status == PhotoSuggestionStatus.accepted
        assert (suggestion.product_name, suggestion.source_url) == (
            "Tee 2",
            "https://shop.example.com/p2",
        )
        assert suggestion.reviewed_at is not None
        # Chosen by the owner, so it is not shown again in Swapped to be confirmed.
        body = (await client.get(f"{BASE}/swapped", headers=auth_headers)).json()
        assert body["total"] == 0

    @pytest.mark.asyncio
    async def test_none_of_these_declines_them_all(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on
    ):
        item, suggestion = await _options(db_session, test_user)
        suggestion_id = suggestion.id
        paths = [image.image_path for image in suggestion.images]

        response = await client.post(f"{BASE}/waiting/{suggestion_id}/none", headers=auth_headers)

        assert response.status_code == 204
        db_session.expire_all()
        suggestion = await db_session.get(PhotoSuggestion, suggestion_id)
        assert suggestion.status == PhotoSuggestionStatus.declined
        assert suggestion.images == []
        assert not any(_exists(path) for path in paths)
        summary = (await client.get(f"{BASE}/summary", headers=auth_headers)).json()
        assert (summary["waiting"], summary["not_found"]) == (0, 1)

    @pytest.mark.asyncio
    async def test_other_users_matches_and_unknown_photos_get_404(
        self, client: AsyncClient, auth_headers, test_user, other_user, db_session, matching_on
    ):
        _, theirs = await _options(db_session, other_user)
        _, match = await _pending_suggestion(db_session, test_user)
        _, mine = await _options(db_session, test_user)

        for suggestion in (theirs, match):
            for action in ("choose", "none"):
                response = await client.post(
                    f"{BASE}/waiting/{suggestion.id}/{action}",
                    headers=auth_headers,
                    json={"photo_id": str(suggestion.images[0].id)},
                )
                assert response.status_code == 404, (action, response.text)
        response = await client.post(
            f"{BASE}/waiting/{mine.id}/choose",
            headers=auth_headers,
            json={"photo_id": str(theirs.images[0].id)},
        )
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_searching_again_replaces_the_options(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item, suggestion = await _options(db_session, test_user)
        item_id, suggestion_id = item.id, suggestion.id
        paths = [image.image_path for image in suggestion.images]

        response = await client.post(
            f"{BASE}/items/{item_id}/search", headers=auth_headers, data={"brand": "Acme"}
        )

        assert response.status_code == 202, response.text
        db_session.expire_all()
        assert await db_session.get(PhotoSuggestion, suggestion_id) is None
        assert not any(_exists(path) for path in paths)


class TestSearchingOnTheItem:
    @pytest.mark.asyncio
    async def test_items_show_when_their_photo_search_is_running(
        self, client: AsyncClient, auth_headers, test_user, db_session
    ):
        searching = await _plain_item(db_session, test_user)
        finished = await _plain_item(db_session, test_user)
        lost = await _plain_item(db_session, test_user)
        db_session.add_all(
            [
                PhotoSearchHint(item_id=searching.id),
                PhotoSearchHint(item_id=finished.id, finished_at=datetime.now(UTC)),
                PhotoSearchHint(
                    item_id=lost.id, requested_at=datetime.now(UTC) - timedelta(hours=1)
                ),
            ]
        )
        await db_session.commit()

        listed = (await client.get("/api/v1/items", headers=auth_headers)).json()["items"]
        started = {i["id"]: i["photo_search_started_at"] for i in listed}
        one = (await client.get(f"/api/v1/items/{searching.id}", headers=auth_headers)).json()

        assert started[str(searching.id)] is not None
        assert started[str(finished.id)] is None
        assert started[str(lost.id)] is None
        assert one["photo_search_started_at"] is not None


class TestRematchFromLink:
    """A wrong match is dropped and the item searched again from the link the owner gives."""

    URL = "https://shop.example.com/p/right-one"

    @pytest.mark.asyncio
    async def test_a_used_match_is_undone_and_searched_from_the_link(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)
        item_id, suggestion_id, uid = item.id, suggestion.id, test_user.id

        response = await client.post(
            f"{BASE}/items/{item_id}/rematch",
            headers=auth_headers,
            data={"product_url": self.URL, "notes": "Navy, not black"},
        )

        assert response.status_code == 202, response.text
        item = await _item_state(db_session, item_id)
        assert item.image_path == f"{uid}/mine.jpg"
        assert not _exists(f"{uid}/found-front-0.jpg")
        assert await db_session.get(PhotoSuggestion, suggestion_id) is None
        hint = await db_session.scalar(
            select(PhotoSearchHint).where(PhotoSearchHint.item_id == item_id)
        )
        assert (hint.product_url, hint.notes) == (self.URL, "Navy, not black")
        assert item.tags["source_url"] == self.URL
        args, _ = queue.enqueue_job.call_args
        assert args[:3] == ("search_item_photo", str(item_id), f"{uid}/mine.jpg")

    @pytest.mark.asyncio
    async def test_without_the_owners_photo_the_item_keeps_its_photos(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)
        item_id, suggestion_id = item.id, suggestion.id
        # A tag photo is deleted once the swap is kept, so there is nothing to undo to.
        item = await _item_state(db_session, item_id)
        owner = next(i for i in item.additional_images if i.image_path.endswith("mine.jpg"))
        item.additional_images.remove(owner)
        await db_session.commit()
        main = item.image_path

        response = await client.post(
            f"{BASE}/items/{item_id}/rematch", headers=auth_headers, data={"product_url": self.URL}
        )

        assert response.status_code == 202, response.text
        item = await _item_state(db_session, item_id)
        assert item.image_path == main
        assert _exists(main)
        suggestion = await db_session.get(PhotoSuggestion, suggestion_id)
        assert suggestion.status == PhotoSuggestionStatus.declined
        assert suggestion.images == []
        args, _ = queue.enqueue_job.call_args
        assert args[:3] == ("search_item_photo", str(item_id), main)

    @pytest.mark.asyncio
    async def test_a_waiting_match_is_dropped_too(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user)
        item_id, suggestion_id = item.id, suggestion.id

        response = await client.post(
            f"{BASE}/items/{item_id}/rematch", headers=auth_headers, data={"product_url": self.URL}
        )

        assert response.status_code == 202, response.text
        assert await db_session.get(PhotoSuggestion, suggestion_id) is None
        queue.enqueue_job.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_bad_link_changes_nothing(
        self, client: AsyncClient, auth_headers, test_user, db_session, matching_on, queue
    ):
        item, suggestion = await _swapped(client, auth_headers, db_session, test_user)

        response = await client.post(
            f"{BASE}/items/{item.id}/rematch",
            headers=auth_headers,
            data={"product_url": "ftp://nope"},
        )

        assert response.status_code == 400
        assert response.json()["error_code"] == "INVALID_PRODUCT_URL"
        await db_session.refresh(suggestion)
        assert suggestion.status == PhotoSuggestionStatus.accepted
        queue.enqueue_job.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_another_users_item_is_not_found(
        self, client: AsyncClient, auth_headers, other_user, db_session, matching_on, queue
    ):
        item = await _plain_item(db_session, other_user)

        response = await client.post(
            f"{BASE}/items/{item.id}/rematch", headers=auth_headers, data={"product_url": self.URL}
        )

        assert response.status_code == 404
