import json
from functools import partial
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import PHOTO_BACKGROUND, get_settings
from app.models.item import ClothingItem, ItemImage, ItemStatus, ProcessingKind
from app.services.ai_service import (
    AIDisabledError,
    AIResponseTruncatedError,
    AIUnusableResponseError,
    ClothingTags,
    _AIProviderResponseError,
)
from app.services.image_service import ImageService
from app.workers import tagging
from app.workers.queues import IMAGE_QUEUE
from app.workers.tagging import (
    analysis_failure,
    orient_item_image,
    tag_item_image,
    update_item_status_to_error,
)
from tests.test_error_codes import ERRORS_EN, icu_arguments

FAILURE = {"error": "boom", "error_code": "AI_ANALYSIS_FAILED", "error_params": {}}
AI_REQUEST = httpx.Request("POST", "http://ai.test/v1/chat/completions")
PHOTO = Path("/data/images/u/x.jpg")


async def _get_item(db_session: AsyncSession, item_id) -> ClothingItem:
    result = await db_session.execute(select(ClothingItem).where(ClothingItem.id == item_id))
    return result.scalar_one()


class TestUpdateItemStatusToError:
    @pytest.mark.asyncio
    async def test_flips_processing_item_to_error(self, db_session: AsyncSession, test_user):
        item = ClothingItem(
            user_id=test_user.id,
            type="shirt",
            image_path="test/a.jpg",
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()

        ctx: dict = {}
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            await update_item_status_to_error(ctx, str(item.id), FAILURE)

        refreshed = await _get_item(db_session, item.id)
        assert refreshed.status == ItemStatus.error
        assert refreshed.ai_raw_response == FAILURE

    @pytest.mark.asyncio
    async def test_noop_when_item_already_moved_past_processing(
        self, db_session: AsyncSession, test_user
    ):
        item = ClothingItem(
            user_id=test_user.id,
            type="shirt",
            image_path="test/b.jpg",
            status=ItemStatus.ready,
        )
        db_session.add(item)
        await db_session.commit()

        ctx: dict = {}
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            await update_item_status_to_error(ctx, str(item.id), FAILURE)

        refreshed = await _get_item(db_session, item.id)
        assert refreshed.status == ItemStatus.ready
        assert refreshed.ai_raw_response is None


FAILURES = [
    (
        AIResponseTruncatedError("cut off", retryable=False, max_tokens=4096),
        "AI_RESPONSE_EMPTY",
        {"max_tokens": 4096},
    ),
    (_AIProviderResponseError("model qwen2.5vl not found"), "AI_PROVIDER_ERROR", {}),
    (AIUnusableResponseError("AI returned nothing usable"), "AI_RESPONSE_UNUSABLE", {}),
    (
        httpx.HTTPStatusError(
            "404 Not Found", request=AI_REQUEST, response=httpx.Response(404, request=AI_REQUEST)
        ),
        "AI_HTTP_ERROR",
        {"status": 404},
    ),
    (httpx.ReadTimeout("timed out", request=AI_REQUEST), "AI_TIMEOUT", {}),
    (httpx.DecodingError("bad gzip", request=AI_REQUEST), "AI_RESPONSE_UNUSABLE", {}),
    (httpx.ConnectError("refused", request=AI_REQUEST), "AI_UNREACHABLE", {}),
    (TimeoutError(), "ANALYSIS_TIMED_OUT", {}),
    (
        FileNotFoundError(2, "No such file or directory", str(PHOTO)),
        "IMAGE_FILE_MISSING",
        {},
    ),
    (AIDisabledError("Internal AI is disabled"), "AI_VISION_DISABLED", {}),
    (ValueError("boom"), "AI_ANALYSIS_FAILED", {}),
]


class TestAnalysisFailure:
    @pytest.mark.parametrize(
        ("exc", "code", "params"), FAILURES, ids=[code for _, code, _ in FAILURES]
    )
    def test_each_failure_gets_a_code_with_its_message_arguments(self, exc, code, params):
        catalog = json.loads(ERRORS_EN.read_text())

        failure = analysis_failure(exc, PHOTO)

        assert failure["error_code"] == code
        assert failure["error_params"] == params
        assert set(params) == icu_arguments(catalog[code])
        assert failure["error"]

    def test_provider_reply_stays_in_the_english_text(self):
        failure = analysis_failure(_AIProviderResponseError("model qwen2.5vl not found"), PHOTO)

        assert failure["error"] == "model qwen2.5vl not found"

    def test_empty_message_falls_back_to_the_exception_name(self):
        assert analysis_failure(TimeoutError(), PHOTO)["error"] == "TimeoutError"

    def test_missing_photo_does_not_store_its_path(self):
        failure = analysis_failure(FileNotFoundError(2, "No such file", str(PHOTO)), PHOTO)

        assert failure["error"] == "Image not found"

    def test_another_missing_file_is_not_reported_as_the_photo(self):
        failure = analysis_failure(
            FileNotFoundError(2, "No such file", "/etc/ssl/missing-ca.pem"), PHOTO
        )

        assert failure["error_code"] == "AI_ANALYSIS_FAILED"

    def test_result_is_json_serializable(self):
        for exc, _, _ in FAILURES:
            json.dumps(analysis_failure(exc, PHOTO))


class TestMissingPhoto:
    @pytest.mark.asyncio
    async def test_stores_coded_failure_without_the_path(
        self, db_session: AsyncSession, test_user, tmp_path
    ):
        missing = tmp_path / "gone.jpg"
        item = ClothingItem(
            user_id=test_user.id,
            type="shirt",
            image_path="test/gone.jpg",
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()

        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            await tag_item_image({"job_try": 1}, str(item.id), str(missing))

        refreshed = await _get_item(db_session, item.id)
        assert refreshed.status == ItemStatus.error
        assert refreshed.ai_raw_response == {
            "error": "Image not found",
            "error_code": "IMAGE_FILE_MISSING",
            "error_params": {},
        }


class TestAutoRotation:
    async def _tag(self, db_session, test_user, monkeypatch, *, rotation, auto_rotate, redis):
        item = ClothingItem(
            user_id=test_user.id,
            type="unknown",
            image_path="test/sideways.jpg",
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()

        class _StubAI:
            def __init__(self, endpoints=None):
                pass

            async def analyze_image(self, path, locale="en", notes=None):
                return ClothingTags(type="pants", primary_color="blue", rotation=rotation)

        settings = get_settings().model_copy(update={"ai_auto_rotate": auto_rotate})
        monkeypatch.setattr(tagging, "AIService", _StubAI)
        monkeypatch.setattr(tagging, "get_settings", lambda: settings)
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await tag_item_image({"redis": redis}, str(item.id), __file__)
        assert result["status"] == "success"
        assert "rotation" not in result["tags"]
        return await _get_item(db_session, item.id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("degrees", "direction"), [(90, "cw"), (180, "180"), (270, "ccw")])
    async def test_queues_the_image_worker_rotate_job(
        self, db_session: AsyncSession, test_user, monkeypatch, degrees, direction
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))

        item = await self._tag(
            db_session, test_user, monkeypatch, rotation=degrees, auto_rotate=True, redis=redis
        )

        redis.enqueue_job.assert_awaited_once()
        args, kwargs = redis.enqueue_job.call_args
        assert args == ("rotate_item_image_job", str(item.id), direction)
        assert kwargs["_queue_name"] == IMAGE_QUEUE
        assert kwargs["_job_id"] == item.ai_job_id
        assert kwargs["final_status"] == ItemStatus.ready
        assert item.status == ItemStatus.processing
        assert item.processing_kind == ProcessingKind.rotate
        assert item.type == "pants"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("rotation", "auto_rotate"), [(90, False), (0, True)])
    async def test_nothing_queued_when_off_or_upright(
        self, db_session: AsyncSession, test_user, monkeypatch, rotation, auto_rotate
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))

        item = await self._tag(
            db_session,
            test_user,
            monkeypatch,
            rotation=rotation,
            auto_rotate=auto_rotate,
            redis=redis,
        )

        redis.enqueue_job.assert_not_awaited()
        assert item.status == ItemStatus.ready
        assert item.processing_kind is None

    @pytest.mark.asyncio
    async def test_enqueue_failure_keeps_tagging_and_releases_the_claim(
        self, db_session: AsyncSession, test_user, monkeypatch
    ):
        redis = MagicMock(enqueue_job=AsyncMock(side_effect=ConnectionError("redis down")))

        item = await self._tag(
            db_session, test_user, monkeypatch, rotation=90, auto_rotate=True, redis=redis
        )

        redis.enqueue_job.assert_awaited_once()
        assert item.status == ItemStatus.ready
        assert item.processing_kind is None
        assert item.type == "pants"


class TestAutoBackgroundRemoval:
    async def _tag(
        self,
        db_session,
        test_user,
        monkeypatch,
        *,
        rotation,
        auto_bg,
        redis,
        already_removed=False,
        provider_ok=True,
    ):
        item = ClothingItem(
            user_id=test_user.id,
            type="unknown",
            image_path="test/photo.jpg",
            original_image_path="test/original.jpg" if already_removed else None,
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()

        class _StubAI:
            def __init__(self, endpoints=None):
                pass

            async def analyze_image(self, path, locale="en", notes=None):
                return ClothingTags(type="top", primary_color="red", rotation=rotation)

        def _provider():
            if not provider_ok:
                raise RuntimeError("no provider")
            return object()

        settings = get_settings().model_copy(
            update={"ai_auto_rotate": True, "auto_remove_background": auto_bg}
        )
        monkeypatch.setattr(tagging, "AIService", _StubAI)
        monkeypatch.setattr(tagging, "get_settings", lambda: settings)
        monkeypatch.setattr(tagging, "get_bg_removal_provider", _provider)
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await tag_item_image({"redis": redis}, str(item.id), __file__)
        assert result["status"] == "success"
        return await _get_item(db_session, item.id)

    @pytest.mark.asyncio
    async def test_upright_photo_gets_its_background_removed(
        self, db_session: AsyncSession, test_user, monkeypatch
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))
        item = await self._tag(
            db_session, test_user, monkeypatch, rotation=0, auto_bg=True, redis=redis
        )

        redis.enqueue_job.assert_awaited_once()
        args, kwargs = redis.enqueue_job.call_args
        assert args == ("remove_item_background_job", str(item.id), PHOTO_BACKGROUND)
        assert kwargs["_queue_name"] == IMAGE_QUEUE
        assert kwargs["_job_id"] == item.ai_job_id
        assert item.processing_kind == ProcessingKind.background_removal

    @pytest.mark.asyncio
    async def test_sideways_photo_is_rotated_first_then_cleaned(
        self, db_session: AsyncSession, test_user, monkeypatch
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))
        item = await self._tag(
            db_session, test_user, monkeypatch, rotation=90, auto_bg=True, redis=redis
        )

        redis.enqueue_job.assert_awaited_once()
        args, kwargs = redis.enqueue_job.call_args
        assert args == ("rotate_item_image_job", str(item.id), "cw")
        assert kwargs["then_remove_background"] is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("auto_bg", "already_removed", "provider_ok"),
        [(False, False, True), (True, True, True), (True, False, False)],
        ids=["setting-off", "already-removed", "no-provider"],
    )
    async def test_nothing_queued_when_not_wanted(
        self,
        db_session: AsyncSession,
        test_user,
        monkeypatch,
        auto_bg,
        already_removed,
        provider_ok,
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))
        item = await self._tag(
            db_session,
            test_user,
            monkeypatch,
            rotation=0,
            auto_bg=auto_bg,
            redis=redis,
            already_removed=already_removed,
            provider_ok=provider_ok,
        )
        redis.enqueue_job.assert_not_awaited()
        assert item.status == ItemStatus.ready

    @pytest.mark.asyncio
    async def test_rotate_job_hands_over_to_background_removal(
        self, db_session: AsyncSession, test_user, monkeypatch
    ):
        from app.workers import rotation

        item = ClothingItem(
            user_id=test_user.id, type="top", image_path="test/p.jpg", status=ItemStatus.ready
        )
        db_session.add(item)
        await db_session.commit()
        queued = AsyncMock()
        monkeypatch.setattr(
            rotation, "run_image_job", AsyncMock(return_value={"status": "success"})
        )
        monkeypatch.setattr("app.workers.tagging.queue_auto_background_removal", queued)
        with (
            patch("app.workers.rotation.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            await rotation.rotate_item_image_job(
                {}, str(item.id), "cw", then_remove_background=True
            )
            await rotation.rotate_item_image_job({}, str(item.id), "cw")
        queued.assert_awaited_once()
        assert queued.await_args.args[2] == item.id

    @pytest.mark.asyncio
    async def test_failed_rotation_does_not_queue_background_removal(self, monkeypatch):
        from app.workers import rotation

        queued = AsyncMock()
        monkeypatch.setattr(rotation, "run_image_job", AsyncMock(return_value={"status": "error"}))
        monkeypatch.setattr("app.workers.tagging.queue_auto_background_removal", queued)
        monkeypatch.setattr(rotation, "get_db_session", lambda ctx: None)
        await rotation.rotate_item_image_job(
            {}, "00000000-0000-0000-0000-000000000000", "cw", then_remove_background=True
        )
        queued.assert_not_awaited()


class TestOrientExtraPhoto:
    async def _extra_photo(self, db_session, test_user, storage, *, item_status=ItemStatus.ready):
        img = Image.new("RGB", (600, 400), (0, 0, 255))
        img.paste((255, 0, 0), (0, 0, 300, 400))  # left half red
        buf = BytesIO()
        img.save(buf, format="JPEG")
        paths = await ImageService(storage_path=str(storage)).process_and_store(
            user_id=test_user.id, image_data=buf.getvalue(), original_filename="extra.jpg"
        )
        item = ClothingItem(
            user_id=test_user.id,
            type="shirt",
            image_path="test/main.jpg",
            status=item_status,
            processing_kind=ProcessingKind.rotate if item_status == ItemStatus.processing else None,
        )
        db_session.add(item)
        await db_session.flush()
        extra = ItemImage(
            item_id=item.id,
            position=0,
            image_path=paths["image_path"],
            thumbnail_path=paths["thumbnail_path"],
            medium_path=paths["medium_path"],
        )
        db_session.add(extra)
        await db_session.commit()
        return extra, paths

    async def _orient(
        self, db_session, monkeypatch, storage, image_id, *, degrees, auto_rotate=True
    ):
        detect = AsyncMock(return_value=degrees)

        class _StubAI:
            def __init__(self, endpoints=None):
                self._endpoints = [None]

            detect_rotation = detect

        settings = get_settings().model_copy(
            update={"ai_auto_rotate": auto_rotate, "ai_internal_enabled": True}
        )
        monkeypatch.setattr(tagging, "AIService", _StubAI)
        monkeypatch.setattr(tagging, "get_settings", lambda: settings)
        monkeypatch.setattr(
            tagging, "ImageService", partial(ImageService, storage_path=str(storage))
        )
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await orient_item_image({}, str(image_id))
        return result, detect

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("degrees", "size", "red_at"),
        [(90, (400, 600), (200, 50)), (180, (600, 400), (550, 200)), (270, (400, 600), (200, 550))],
    )
    async def test_turns_the_photo_and_every_size(
        self, db_session: AsyncSession, test_user, monkeypatch, tmp_path, degrees, size, red_at
    ):
        extra, paths = await self._extra_photo(db_session, test_user, tmp_path)
        thumb_before = Image.open(tmp_path / paths["thumbnail_path"]).size

        result, detect = await self._orient(
            db_session, monkeypatch, tmp_path, extra.id, degrees=degrees
        )

        assert result["status"] == "rotated"
        detect.assert_awaited_once()
        await db_session.refresh(extra)
        # A turned photo gets new file names, and the replaced files are deleted.
        for key in ("image_path", "thumbnail_path", "medium_path"):
            assert getattr(extra, key) != paths[key]
            assert not (tmp_path / paths[key]).exists()
        stored = Image.open(tmp_path / extra.image_path).convert("RGB")
        assert stored.size == size
        red, _, blue = stored.getpixel(red_at)
        assert red > 200 and blue < 50
        thumb = Image.open(tmp_path / extra.thumbnail_path).size
        assert thumb == (thumb_before if degrees == 180 else thumb_before[::-1])

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("degrees", "auto_rotate"), [(0, True), (90, False)])
    async def test_leaves_the_photo_alone_when_upright_or_off(
        self, db_session: AsyncSession, test_user, monkeypatch, tmp_path, degrees, auto_rotate
    ):
        extra, paths = await self._extra_photo(db_session, test_user, tmp_path)
        before = (tmp_path / paths["image_path"]).read_bytes()

        result, detect = await self._orient(
            db_session, monkeypatch, tmp_path, extra.id, degrees=degrees, auto_rotate=auto_rotate
        )

        assert result["status"] in ("upright", "skipped")
        assert detect.await_count == (1 if auto_rotate else 0)
        assert (tmp_path / paths["image_path"]).read_bytes() == before

    @pytest.mark.asyncio
    async def test_skips_an_item_busy_with_an_image_job(
        self, db_session: AsyncSession, test_user, monkeypatch, tmp_path
    ):
        extra, paths = await self._extra_photo(
            db_session, test_user, tmp_path, item_status=ItemStatus.processing
        )
        before = (tmp_path / paths["image_path"]).read_bytes()

        result, _ = await self._orient(db_session, monkeypatch, tmp_path, extra.id, degrees=90)

        assert result["status"] == "skipped"
        assert (tmp_path / paths["image_path"]).read_bytes() == before

    @pytest.mark.asyncio
    async def test_deleted_photo_exits_quietly(
        self, db_session: AsyncSession, monkeypatch, tmp_path
    ):
        result, detect = await self._orient(db_session, monkeypatch, tmp_path, uuid4(), degrees=90)

        assert result["status"] == "gone"
        detect.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_missing_file_never_raises(
        self, db_session: AsyncSession, test_user, monkeypatch, tmp_path
    ):
        extra, paths = await self._extra_photo(db_session, test_user, tmp_path)
        (tmp_path / paths["image_path"]).unlink()

        result, _ = await self._orient(db_session, monkeypatch, tmp_path, extra.id, degrees=90)

        assert result["status"] == "error"
