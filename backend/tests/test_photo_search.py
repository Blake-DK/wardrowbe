"""The online photo search: quality rating, queueing, the Claude calls, downloads and the API.

The Anthropic client is always a fake here; nothing reaches the network.
"""

import asyncio
import json
import logging
import random
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import anthropic
import httpx
import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.api.items import MAX_ADDITIONAL_IMAGES
from app.config import get_settings
from app.models.item import ClothingItem, ItemImage, ItemStatus
from app.models.photo_suggestion import (
    PhotoSuggestion,
    PhotoSuggestionImage,
    PhotoSuggestionStatus,
)
from app.services import photo_search, photo_suggestion_service
from app.services.ai_service import AIService, ClothingTags
from app.services.image_service import ImageService
from app.services.photo_search import (
    MAX_DOWNLOAD_BYTES,
    DownloadRefused,
    FoundPhoto,
    PhotoSearchError,
    arrange,
    download_image,
    extract_image_urls,
    fetch_page,
    find_candidates,
    find_clearer_photo,
    is_public_address,
    parse_candidates,
    parse_view,
)
from app.services.photo_suggestion_service import apply_pending_suggestions
from app.workers import photo_search as photo_search_job
from app.workers import tagging
from app.workers.photo_search import photo_search_job_id, search_item_photo
from app.workers.queues import TAGGING_QUEUE
from app.workers.tagging import tag_item_image, tags_to_item_fields
from tests.migration_helpers import migration_downgrade
from tests.test_api_keys import _create_key


def _active_settings(**overrides):
    return get_settings().model_copy(
        update={"photo_search_enabled": True, "anthropic_api_key": "test-key", **overrides}
    )


def _jpeg(color=(200, 30, 30), size=(300, 400)) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format="JPEG")
    return buffer.getvalue()


def _reply(payload, stop_reason="end_turn", extra_blocks=()):
    content = [*extra_blocks]
    if payload is not None:
        content.append(SimpleNamespace(type="text", text=json.dumps(payload)))
    return SimpleNamespace(stop_reason=stop_reason, content=content, stop_details=None)


def _client(*replies):
    create = AsyncMock(side_effect=list(replies))
    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))), create


API_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

CANDIDATE = {
    "product_name": "Acme Logo Tee",
    "product_page_url": "https://shop.example.com/acme-logo-tee",
    "image_urls": ["https://cdn.example.com/tee-front.jpg", "https://cdn.example.com/tee-back.jpg"],
    "confidence": 0.9,
}


class TestPhotoQualityParsing:
    def test_poor_photo_keeps_short_issues(self):
        tags = AIService()._parse_tags_from_response(
            json.dumps(
                {
                    "type": "t-shirt",
                    "photo_quality": "Poor",
                    "photo_issues": ["Blurry", " dark ", 3, "", "crumpled", "cropped"],
                }
            )
        )
        assert tags.photo_quality == "poor"
        assert tags.photo_issues == ["blurry", "dark", "crumpled"]

    @pytest.mark.parametrize("raw", ['"good"', '"meh"', "null", "1", '["poor"]'])
    def test_anything_but_poor_is_good_without_issues(self, raw):
        tags = AIService()._parse_tags_from_response(
            f'{{"type": "pants", "photo_quality": {raw}, "photo_issues": ["blurry"]}}'
        )
        assert tags.photo_quality == "good"
        assert tags.photo_issues == []

    def test_quality_is_never_stored_as_a_tag(self):
        tags = AIService()._parse_tags_from_response(
            '{"type": "pants", "photo_quality": "poor", "photo_issues": ["dark"]}'
        )
        fields = tags_to_item_fields(tags)
        assert not {"photo_quality", "photo_issues"} & set(fields)
        assert not {"photo_quality", "photo_issues"} & set(fields["tags"])


class TestQueueingFromTagging:
    async def _tag(self, db_session, test_user, monkeypatch, *, quality, settings, redis):
        item = ClothingItem(
            user_id=test_user.id,
            type="unknown",
            image_path=f"{test_user.id}/poor.jpg",
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()

        class _StubAI:
            def __init__(self, endpoints=None):
                pass

            async def analyze_image(self, path, locale="en", notes=None):
                return ClothingTags(type="t-shirt", photo_quality=quality, photo_issues=["blurry"])

        monkeypatch.setattr(tagging, "AIService", _StubAI)
        monkeypatch.setattr(tagging, "get_settings", lambda: settings)
        monkeypatch.setattr(photo_search_job, "get_settings", lambda: settings)
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await tag_item_image({"redis": redis}, str(item.id), __file__)
        assert result["status"] == "success"
        assert not {"photo_quality", "photo_issues"} & set(result["tags"])
        return item

    @pytest.mark.asyncio
    async def test_tagging_after_a_match_uses_the_listing_and_queues_nothing(
        self, db_session, test_user, monkeypatch
    ):
        seen = {}

        class _StubAI:
            def __init__(self, endpoints=None):
                pass

            async def analyze_image(self, path, locale="en", notes=None):
                seen["notes"] = notes
                return ClothingTags(type="top", photo_quality="poor", photo_issues=["blurry"])

        item = ClothingItem(
            user_id=test_user.id,
            type="bag",
            image_path=f"{test_user.id}/found.jpg",
            notes="Gift from Sam",
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))
        monkeypatch.setattr(tagging, "AIService", _StubAI)
        monkeypatch.setattr(tagging, "get_settings", lambda: _active_settings())
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await tag_item_image(
                {"redis": redis},
                str(item.id),
                __file__,
                replace=True,
                listing="Acme Seamless Sports Top",
                follow_ups=False,
            )

        assert result["status"] == "success"
        assert seen["notes"].splitlines() == [
            "Gift from Sam",
            "This exact item is sold online as: Acme Seamless Sports Top",
        ]
        await db_session.refresh(item)
        assert (item.type, item.status) == ("top", ItemStatus.ready)
        redis.enqueue_job.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_tagging_after_a_match_can_queue_background_removal(
        self, db_session, test_user, monkeypatch
    ):
        class _StubAI:
            def __init__(self, endpoints=None):
                pass

            async def analyze_image(self, path, locale="en", notes=None):
                return ClothingTags(type="top")

        item = ClothingItem(
            user_id=test_user.id,
            type="bag",
            image_path=f"{test_user.id}/found.jpg",
            status=ItemStatus.processing,
        )
        db_session.add(item)
        await db_session.commit()
        queued = AsyncMock()
        monkeypatch.setattr(tagging, "AIService", _StubAI)
        monkeypatch.setattr(tagging, "get_settings", lambda: _active_settings())
        monkeypatch.setattr(tagging, "_auto_background_removal_wanted", lambda _: True)
        monkeypatch.setattr(tagging, "queue_auto_background_removal", queued)
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await tag_item_image(
                {"redis": MagicMock()},
                str(item.id),
                __file__,
                replace=True,
                listing="Acme Seamless Sports Top",
                follow_ups=False,
                then_remove_background=True,
            )

        assert result["status"] == "success"
        queued.assert_awaited_once()
        assert queued.call_args.args[2:] == (item.id, test_user.id)

    @pytest.mark.asyncio
    async def test_poor_photo_queues_one_search(self, db_session, test_user, monkeypatch):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))

        item = await self._tag(
            db_session,
            test_user,
            monkeypatch,
            quality="poor",
            settings=_active_settings(),
            redis=redis,
        )

        redis.enqueue_job.assert_awaited_once()
        args, kwargs = redis.enqueue_job.call_args
        assert args == ("search_item_photo", str(item.id), item.image_path, ["blurry"])
        assert kwargs["_queue_name"] == TAGGING_QUEUE
        assert kwargs["_job_id"] == photo_search_job_id(item.id, item.image_path)
        assert kwargs["_defer_by"] is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("quality", "overrides"),
        [
            ("good", {}),
            ("poor", {"photo_search_enabled": False}),
            ("poor", {"anthropic_api_key": None}),
        ],
    )
    async def test_nothing_queued_unless_enabled_keyed_and_poor(
        self, db_session, test_user, monkeypatch, quality, overrides
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))

        await self._tag(
            db_session,
            test_user,
            monkeypatch,
            quality=quality,
            settings=_active_settings(**overrides),
            redis=redis,
        )

        redis.enqueue_job.assert_not_awaited()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "status",
        [
            PhotoSuggestionStatus.pending,
            PhotoSuggestionStatus.declined,
            PhotoSuggestionStatus.failed,
        ],
    )
    async def test_a_photo_already_searched_is_not_searched_again(
        self, db_session, test_user, monkeypatch, status
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))
        enqueue = redis.enqueue_job

        # Tag once to create the item, record a suggestion for its photo, then tag again.
        item = await self._tag(
            db_session,
            test_user,
            monkeypatch,
            quality="good",
            settings=_active_settings(),
            redis=redis,
        )
        db_session.add(
            PhotoSuggestion(item_id=item.id, for_image_path=item.image_path, status=status)
        )
        item.status = ItemStatus.processing
        await db_session.commit()
        with (
            patch("app.workers.tagging.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            stub = tagging.AIService
            stub.analyze_image = AsyncMock(
                return_value=ClothingTags(type="t-shirt", photo_quality="poor")
            )
            await tag_item_image({"redis": redis}, str(item.id), __file__)

        enqueue.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_with_only_poor_off_every_photo_is_searched(
        self, db_session, test_user, monkeypatch
    ):
        redis = MagicMock(enqueue_job=AsyncMock(return_value=object()))

        item = await self._tag(
            db_session,
            test_user,
            monkeypatch,
            quality="good",
            settings=_active_settings(photo_search_only_poor=False),
            redis=redis,
        )

        redis.enqueue_job.assert_awaited_once()
        assert redis.enqueue_job.call_args.args[:3] == (
            "search_item_photo",
            str(item.id),
            item.image_path,
        )

    def test_only_poor_is_the_default(self):
        from app.config import Settings

        assert Settings.model_fields["photo_search_only_poor"].default is True

    @pytest.mark.asyncio
    async def test_queue_failure_never_fails_tagging(self, db_session, test_user, monkeypatch):
        redis = MagicMock(enqueue_job=AsyncMock(side_effect=ConnectionError("redis down")))

        item = await self._tag(
            db_session,
            test_user,
            monkeypatch,
            quality="poor",
            settings=_active_settings(),
            redis=redis,
        )

        assert (await db_session.get(ClothingItem, item.id)).type == "t-shirt"


class TestFindCandidates:
    @pytest.mark.asyncio
    async def test_pause_turn_is_continued_with_the_turn_so_far(self):
        searching = SimpleNamespace(type="server_tool_use", id="srv_1", name="web_search")
        client, create = _client(
            _reply(None, stop_reason="pause_turn", extra_blocks=[searching]),
            _reply({"candidates": [CANDIDATE]}),
        )

        candidates = await find_candidates(client, _active_settings(), "- brand: Acme", "QUJD")

        assert [c.product_name for c in candidates] == ["Acme Logo Tee"]
        assert create.await_count == 2
        first, second = (call.kwargs for call in create.await_args_list)
        assert len(first["messages"]) == 1
        assert second["messages"][0] == first["messages"][0]
        assert second["messages"][1] == {"role": "assistant", "content": [searching]}

    @pytest.mark.asyncio
    async def test_request_uses_server_tools_schema_and_fallbacks(self):
        client, create = _client(_reply({"candidates": []}))
        settings = _active_settings(
            photo_search_model="claude-sonnet-5-5",
            photo_search_max_searches=2,
            photo_search_max_fetches=4,
        )

        assert await find_candidates(client, settings, "-", "QUJD") == []

        kwargs = create.await_args.kwargs
        assert kwargs["model"] == "claude-sonnet-5-5"
        assert kwargs["tools"] == [
            {"type": "web_search_20260209", "name": "web_search", "max_uses": 2},
            {
                "type": "web_fetch_20260209",
                "name": "web_fetch",
                "max_uses": 4,
                "max_content_tokens": 10000,
            },
        ]
        assert kwargs["cache_control"] == {"type": "ephemeral"}
        assert kwargs["betas"] == ["server-side-fallback-2026-07-01"]
        assert kwargs["fallbacks"] == "default"
        assert kwargs["output_config"]["format"]["type"] == "json_schema"
        assert "tool_choice" not in kwargs and "thinking" not in kwargs
        assert "untrusted" in kwargs["system"]

    @pytest.mark.asyncio
    async def test_refusal_raises_a_search_error(self):
        client, _ = _client(_reply(None, stop_reason="refusal"))

        with pytest.raises(PhotoSearchError):
            await find_candidates(client, _active_settings(), "-", "QUJD")

    @pytest.mark.asyncio
    async def test_endless_pausing_gives_up(self):
        client, create = _client(*[_reply(None, stop_reason="pause_turn")] * 10)

        with pytest.raises(PhotoSearchError):
            await find_candidates(client, _active_settings(), "-", "QUJD")
        assert create.await_count == photo_search.MAX_CONTINUATIONS + 1

    def test_unsafe_or_malformed_urls_are_dropped(self):
        candidates = parse_candidates(
            {
                "candidates": [
                    {
                        **CANDIDATE,
                        "confidence": 0.4,
                        "image_urls": [
                            "javascript:alert(1)",
                            "file:///etc/passwd",
                            "ftp://x.example/a.jpg",
                            "https://user:pw@cdn.example.com/a.jpg",
                            "https://cdn.example.com/ok.jpg",
                            "https://cdn.example.com/ok.jpg",
                        ],
                    },
                    {**CANDIDATE, "product_page_url": "not a url"},
                    {**CANDIDATE, "confidence": 7, "image_urls": ["https://cdn.example.com/b.png"]},
                ]
            }
        )
        assert [c.image_urls for c in candidates] == [
            ["https://cdn.example.com/b.png"],
            ["https://cdn.example.com/ok.jpg"],
        ]
        assert candidates[0].confidence == 1.0

    def test_a_product_page_without_image_urls_is_kept(self):
        page_only = {k: v for k, v in CANDIDATE.items() if k != "image_urls"}
        candidates = parse_candidates({"candidates": [{**CANDIDATE, "image_urls": []}, page_only]})
        assert [(c.product_page_url, c.image_urls) for c in candidates] == [
            (CANDIDATE["product_page_url"], []),
            (CANDIDATE["product_page_url"], []),
        ]

    def test_answer_outside_the_schema_is_an_error(self):
        with pytest.raises(PhotoSearchError):
            parse_candidates({"candidates": [{"product_name": "x"}]})


def _mock_http(monkeypatch, handler, addresses=("93.184.216.34",)):
    async def _resolve(host, port):
        return list(addresses)

    monkeypatch.setattr(photo_search, "_resolve", _resolve)
    monkeypatch.setattr(
        photo_search,
        "_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False),
    )


class TestDownloadImage:
    @pytest.mark.asyncio
    async def test_downloads_from_the_checked_address(self, monkeypatch):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"jpeg!")

        _mock_http(monkeypatch, handler)

        data, extension = await download_image("https://cdn.example.com/tee.jpg")

        assert (data, extension) == (b"jpeg!", ".jpg")
        assert seen[0].url.host == "93.184.216.34"
        assert seen[0].headers["host"] == "cdn.example.com"
        assert seen[0].extensions["sni_hostname"] == "cdn.example.com"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "addresses",
        [
            ("10.0.0.5",),
            ("127.0.0.1",),
            ("169.254.169.254",),
            ("93.184.216.34", "192.168.1.2"),
            ("::1",),
            ("::ffff:10.0.0.1",),
        ],
    )
    async def test_private_hosts_are_refused_before_connecting(self, monkeypatch, addresses):
        handler = MagicMock()
        _mock_http(monkeypatch, handler, addresses)

        with pytest.raises(DownloadRefused):
            await download_image("https://cdn.example.com/tee.jpg")
        handler.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1/a.jpg",
            "http://[::1]/a.jpg",
            "file:///etc/passwd",
            "https://cdn.example.com:8443/a.jpg",
            "gopher://cdn.example.com/a",
        ],
    )
    async def test_unfetchable_urls_are_refused(self, monkeypatch, url):
        handler = MagicMock()
        _mock_http(monkeypatch, handler)

        with pytest.raises(DownloadRefused):
            await download_image(url)
        handler.assert_not_called()

    @pytest.mark.asyncio
    async def test_redirect_into_the_network_is_refused(self, monkeypatch):
        def handler(request):
            return httpx.Response(302, headers={"location": "http://internal.example/secret.jpg"})

        async def _resolve(host, port):
            return ["10.1.2.3"] if host == "internal.example" else ["93.184.216.34"]

        _mock_http(monkeypatch, handler)
        monkeypatch.setattr(photo_search, "_resolve", _resolve)

        with pytest.raises(DownloadRefused):
            await download_image("https://cdn.example.com/tee.jpg")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("headers", "body"),
        [
            ({"content-type": "text/html"}, b"<html>"),
            ({"content-type": "image/svg+xml"}, b"<svg/>"),
            ({"content-type": "image/jpeg", "content-length": str(MAX_DOWNLOAD_BYTES + 1)}, b"x"),
            ({"content-type": "image/png"}, b"x" * (MAX_DOWNLOAD_BYTES + 1)),
        ],
    )
    async def test_non_images_and_oversize_bodies_are_refused(self, monkeypatch, headers, body):
        _mock_http(monkeypatch, lambda request: httpx.Response(200, headers=headers, content=body))

        with pytest.raises(DownloadRefused):
            await download_image("https://cdn.example.com/tee.jpg")

    def test_public_address_check(self):
        assert is_public_address("93.184.216.34")
        assert not is_public_address("100.64.0.1")
        assert not is_public_address("fe80::1%eth0")
        assert not is_public_address("not-an-ip")


def _photo(seed: int) -> bytes:
    """A JPEG of random blocks: each seed gives a picture with its own perceptual hash."""
    rng = random.Random(seed)
    small = Image.new("RGB", (8, 8))
    small.putdata([(rng.randrange(256),) * 3 for _ in range(64)])
    buffer = BytesIO()
    small.resize((300, 400), Image.Resampling.NEAREST).save(buffer, format="JPEG")
    return buffer.getvalue()


def _distinct_downloads():
    seeds = iter(range(100, 200))
    return lambda url: (_photo(next(seeds)), ".jpg")


def _verdict(view, confidence=0.9, same_item=True):
    return {
        "same_item": same_item,
        "same_colour": True,
        "confidence": confidence,
        "reason": "r",
        "view": view,
    }


def _gallery(view, confidence=0.9, same_product=True):
    return {"same_product": same_product, "confidence": confidence, "reason": "r", "view": view}


class TestViews:
    @pytest.mark.parametrize(
        ("raw", "view"),
        [
            ("front", "front"),
            (" Back ", "back"),
            ("WORN", "worn_front"),
            (" Worn_Back", "worn_back"),
            ("worn_front", "worn_front"),
            ("top", "detail"),
            (None, "detail"),
            (3, "detail"),
        ],
    )
    def test_parse_view(self, raw, view):
        assert parse_view(raw) == view

    def test_front_leads_then_backs_then_the_rest_by_confidence(self):
        photos = [
            SimpleNamespace(view=v, confidence=c)
            for v, c in [
                ("detail", 0.99),
                ("back", 0.9),
                ("front", 0.8),
                ("side", 0.95),
                ("front", 0.85),
                ("worn_back", 0.7),
                ("worn_front", 0.81),
                ("back", 0.95),
            ]
        ]
        assert [(p.view, p.confidence) for p in arrange(photos)] == [
            ("front", 0.85),
            ("back", 0.95),
            ("back", 0.9),
            ("worn_back", 0.7),
            ("detail", 0.99),
            ("side", 0.95),
            ("worn_front", 0.81),
            ("front", 0.8),
        ]

    def test_without_a_front_the_best_worn_front_leads(self):
        photos = [
            SimpleNamespace(view=v, confidence=c)
            for v, c in [
                ("back", 0.99),
                ("worn_front", 0.8),
                ("worn", 0.9),
                ("detail", 0.95),
                ("worn_back", 0.97),
            ]
        ]
        assert [(p.view, p.confidence) for p in arrange(photos)] == [
            ("worn", 0.9),
            ("back", 0.99),
            ("worn_back", 0.97),
            ("detail", 0.95),
            ("worn_front", 0.8),
        ]

    def test_without_a_front_the_best_photo_leads(self):
        photos = [
            SimpleNamespace(view=v, confidence=c)
            for v, c in [("back", 0.9), ("detail", 0.97), ("back", 0.8)]
        ]
        assert [(p.view, p.confidence) for p in arrange(photos)] == [
            ("detail", 0.97),
            ("back", 0.9),
            ("back", 0.8),
        ]

    def test_repeat_detection(self):
        kept = [FoundPhoto({"image_hash": "0000000000000000"}, "u", "n", 0.9, "front")]
        # Distance 1: the same picture, whatever the view (checked before verifying).
        assert photo_search._is_repeat(kept, "0000000000000001", None) == 0
        # Distance 4: a repeat only within the same view.
        assert photo_search._is_repeat(kept, "000000000000000f", "front") == 0
        assert photo_search._is_repeat(kept, "000000000000000f", "back") is None
        assert photo_search._is_repeat(kept, "000000000000000f", None) is None
        assert photo_search._is_repeat(kept, "00000000000000ff", "front") is None
        assert photo_search._is_repeat(kept, None, "front") is None

    @pytest.mark.asyncio
    async def test_the_same_product_in_another_colour_is_no_match(self):
        answer = {**_verdict("front", 0.95), "same_colour": False}
        client, create = _client(_reply(answer))

        verdict = await photo_search.verify_same_item(client, _active_settings(), "QQ", "QQ")

        assert verdict.same_item is False
        schema = create.await_args.kwargs["output_config"]["format"]["schema"]
        assert "same_colour" in schema["required"]

    @pytest.mark.asyncio
    async def test_verdict_reads_the_view(self):
        client, create = _client(_reply(_verdict("back", 0.93)))

        verdict = await photo_search.verify_same_item(client, _active_settings(), "QQ", "QQ")

        assert (verdict.same_item, verdict.confidence, verdict.view) == (True, 0.93, "back")
        schema = create.await_args.kwargs["output_config"]["format"]["schema"]
        assert schema["properties"]["view"]["enum"] == [
            "front",
            "back",
            "side",
            "detail",
            "worn_front",
            "worn_back",
        ]
        system = create.await_args.kwargs["system"]
        assert "seen from the front" in system and "seen from behind" in system
        assert "view" in schema["required"]


class TestFindClearerPhoto:
    async def _run(
        self,
        monkeypatch,
        tmp_path,
        verdicts,
        downloads=None,
        candidates=None,
        pages=None,
        options=None,
    ):
        owner = ImageService(storage_path=str(tmp_path))
        owner_paths = await owner.process_and_store(uuid4(), _photo(1), "owner.jpg")
        if candidates is None:
            candidates = [
                CANDIDATE,
                {
                    **CANDIDATE,
                    "product_page_url": "https://other.example.com/p",
                    "image_urls": ["https://cdn.example.com/other.jpg"],
                    "confidence": 0.8,
                },
            ]
        replies = [_reply({"candidates": candidates}), *[_reply(v) for v in verdicts]]
        client, create = _client(*replies)
        fetch = AsyncMock(side_effect=downloads or _distinct_downloads())
        monkeypatch.setattr(photo_search, "download_image", fetch)
        page = AsyncMock(side_effect=pages or DownloadRefused("no page in this test"))
        monkeypatch.setattr(photo_search, "fetch_page", page)
        monkeypatch.setattr(photo_search, "get_settings", _active_settings)
        found = await find_clearer_photo(
            uuid4(),
            owner.get_image_path(owner_paths["image_path"]),
            "- brand: Acme",
            client=client,
            image_service=owner,
            options=options,
        )
        return found, create, fetch

    @pytest.mark.asyncio
    async def test_without_a_match_each_possible_product_is_offered_once(
        self, monkeypatch, tmp_path
    ):
        options = []
        found, _, _ = await self._run(
            monkeypatch,
            tmp_path,
            [
                _verdict("front", 0.6, same_item=False),
                _verdict("back", 0.5, same_item=False),
                _verdict("front", 0.7),
            ],
            options=options,
        )

        assert found == []
        assert [(o.source_url, o.confidence) for o in options] == [
            (CANDIDATE["product_page_url"], CANDIDATE["confidence"]),
            ("https://other.example.com/p", 0.8),
        ]
        assert [o.product_name for o in options] == ["Acme Logo Tee", "Acme Logo Tee"]
        # The owner's photo and one photo per offered product, three sizes each.
        assert len(list(tmp_path.rglob("*.jpg"))) == 9

    @pytest.mark.asyncio
    async def test_a_photo_surely_of_another_item_is_not_offered(self, monkeypatch, tmp_path):
        options = []
        surely_not = _verdict("front", 0.95, same_item=False)
        found, _, _ = await self._run(monkeypatch, tmp_path, [surely_not] * 3, options=options)

        assert found == [] and options == []
        assert len(list(tmp_path.rglob("*.jpg"))) == 3

    @pytest.mark.asyncio
    async def test_a_match_leaves_no_options(self, monkeypatch, tmp_path):
        options = []
        found, _, _ = await self._run(
            monkeypatch,
            tmp_path,
            [
                _verdict("front", 0.5, same_item=False),
                _verdict("front", 0.9),
                _verdict("front", 0.5, same_item=False),
            ],
            options=options,
        )

        assert [p.view for p in found] == ["front"]
        assert options == []
        assert len(list(tmp_path.rglob("*.jpg"))) == 6

    @pytest.mark.asyncio
    async def test_options_are_capped(self, monkeypatch, tmp_path):
        monkeypatch.setattr(photo_search, "MAX_OPTIONS", 1)
        options = []
        maybe = _verdict("front", 0.5, same_item=False)
        await self._run(monkeypatch, tmp_path, [maybe] * 3, options=options)

        assert [o.source_url for o in options] == [CANDIDATE["product_page_url"]]
        assert len(list(tmp_path.rglob("*.jpg"))) == 6

    @pytest.mark.asyncio
    async def test_collects_every_confirmed_view_front_first(self, monkeypatch, tmp_path):
        found, create, _ = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("back", 0.9), _gallery("front", 0.85), _verdict("worn", 0.95)],
        )

        assert [(p.view, p.confidence) for p in found] == [
            ("front", 0.85),
            ("back", 0.9),
            ("worn_front", 0.95),
        ]
        assert [p.source_url for p in found] == [
            CANDIDATE["product_page_url"],
            CANDIDATE["product_page_url"],
            "https://other.example.com/p",
        ]
        verify = create.await_args_list[1].kwargs
        assert [block["type"] for block in verify["messages"][0]["content"]] == [
            "text",
            "image",
            "text",
            "image",
            "text",
        ]
        # The owner's three sizes and three sizes for each of the three found photos.
        assert len(list(tmp_path.rglob("*.jpg"))) == 12

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "verdict",
        [_verdict("front", 0.99, same_item=False), _verdict("front", 0.79)],
    )
    async def test_not_confidently_the_same_item_is_dropped(self, monkeypatch, tmp_path, verdict):
        found, _, _ = await self._run(monkeypatch, tmp_path, [verdict, verdict, verdict])

        assert found == []
        assert len(list(tmp_path.rglob("*.jpg"))) == 3

    @pytest.mark.asyncio
    async def test_the_same_picture_twice_is_verified_once(self, monkeypatch, tmp_path):
        found, create, fetch = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("front")],
            downloads=lambda url: (_photo(7), ".jpg"),
        )

        assert fetch.await_count == 3
        assert create.await_count == 2
        assert len(found) == 1
        assert len(list(tmp_path.rglob("*.jpg"))) == 6

    @pytest.mark.asyncio
    async def test_a_repeat_in_the_same_view_keeps_the_more_confident(self, monkeypatch, tmp_path):
        monkeypatch.setattr(photo_search, "SAME_PICTURE_DISTANCE", -1)
        found, create, _ = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("front", 0.85), _gallery("front", 0.95), _verdict("back", 0.9)],
            downloads=[(_photo(7), ".jpg"), (_photo(7), ".jpg"), (_photo(8), ".jpg")],
        )

        assert create.await_count == 4
        assert [(p.view, p.confidence) for p in found] == [("front", 0.95), ("back", 0.9)]
        assert len(list(tmp_path.rglob("*.jpg"))) == 9

    @pytest.mark.asyncio
    async def test_verifications_and_kept_photos_are_capped(self, monkeypatch, tmp_path):
        monkeypatch.setattr(photo_search, "MAX_VERIFICATIONS", 2)
        monkeypatch.setattr(photo_search, "MAX_FOUND_PHOTOS", 1)
        found, create, fetch = await self._run(
            monkeypatch, tmp_path, [_verdict("back", 0.9), _gallery("front", 0.85)]
        )

        assert create.await_count == 3
        assert fetch.await_count == 2
        assert [p.view for p in found] == ["front"]
        assert len(list(tmp_path.rglob("*.jpg"))) == 6

    @pytest.mark.asyncio
    async def test_a_page_without_image_urls_is_read_for_its_photos(self, monkeypatch, tmp_path):
        page_html = (
            '<meta property="og:image" content="/img/front.jpg">'
            '<script type="application/ld+json">{"@type": "Product", '
            '"image": ["/img/front.jpg", "/img/back.jpg"]}</script>'
        )
        found, _, fetch = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("front"), _gallery("back")],
            candidates=[{**CANDIDATE, "image_urls": []}],
            pages=[(page_html, "https://shop.example.com/acme-logo-tee")],
        )

        assert [p.view for p in found] == ["front", "back"]
        assert {p.source_url for p in found} == {"https://shop.example.com/acme-logo-tee"}
        assert [call.args[0] for call in fetch.await_args_list] == [
            "https://shop.example.com/img/front.jpg",
            "https://shop.example.com/img/back.jpg",
        ]
        assert photo_search.fetch_page.await_args.args[0] == CANDIDATE["product_page_url"]

    @pytest.mark.asyncio
    async def test_each_candidate_and_a_refused_page_are_logged_with_their_address(
        self, monkeypatch, tmp_path, caplog
    ):
        caplog.set_level(logging.INFO, logger="app.services.photo_search")
        await self._run(
            monkeypatch,
            tmp_path,
            [],
            candidates=[{**CANDIDATE, "image_urls": []}],
            pages=DownloadRefused("HTTP 429"),
        )

        page = CANDIDATE["product_page_url"]
        assert f"{CANDIDATE['product_name']!r} at {page} with 0 image link(s)" in caplog.text
        assert f"Could not read the product page {page}: HTTP 429" in caplog.text

    @pytest.mark.asyncio
    async def test_page_photos_come_after_the_models_and_are_not_repeated(
        self, monkeypatch, tmp_path
    ):
        reject = _verdict("front", 0.9, same_item=False)
        page_html = (
            '<meta property="og:image" content="https://cdn.example.com/tee-front.jpg">'
            '<meta name="twitter:image" content="https://cdn.example.com/page-only.jpg">'
        )
        found, _, fetch = await self._run(
            monkeypatch,
            tmp_path,
            [reject, reject, reject],
            candidates=[CANDIDATE],
            pages=[(page_html, CANDIDATE["product_page_url"])],
        )

        assert found == []
        assert [call.args[0] for call in fetch.await_args_list] == [
            *CANDIDATE["image_urls"],
            "https://cdn.example.com/page-only.jpg",
        ]

    @pytest.mark.asyncio
    async def test_a_back_is_accepted_once_the_front_of_its_product_is_confirmed(
        self, monkeypatch, tmp_path
    ):
        found, create, _ = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("front", 0.9), _gallery("back", 0.8)],
            candidates=[CANDIDATE],
        )

        assert [(p.view, p.confidence) for p in found] == [("front", 0.9), ("back", 0.8)]
        strict, gallery = (call.kwargs for call in create.await_args_list[1:])
        assert "very same item" in strict["system"]
        assert "crumpled" in strict["system"] and "crumpled" in gallery["system"]
        assert "print on the back can legitimately differ" in gallery["system"]
        schema = gallery["output_config"]["format"]["schema"]
        assert schema["required"] == ["same_product", "confidence", "reason", "view"]
        content = gallery["messages"][0]["content"]
        assert [block["type"] for block in content].count("image") == 3
        # Photo B is the confirmed front, not the owner's photo again.
        assert content[1]["source"]["data"] != content[3]["source"]["data"]
        assert content[3]["source"]["data"] == strict["messages"][0]["content"][3]["source"]["data"]

    @pytest.mark.asyncio
    async def test_an_unsure_other_side_is_checked_again_after_the_front_is_confirmed(
        self, monkeypatch, tmp_path
    ):
        back_first = {**CANDIDATE, "image_urls": CANDIDATE["image_urls"][::-1]}
        found, create, _ = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("back", 0.6), _verdict("front", 0.9), _gallery("back", 0.85)],
            candidates=[back_first],
        )

        assert [(p.view, p.confidence) for p in found] == [("front", 0.9), ("back", 0.85)]
        assert create.await_count == 4
        assert len(list(tmp_path.rglob("*.jpg"))) == 9

    @pytest.mark.asyncio
    async def test_another_side_needs_a_confirmed_photo_of_its_own_product(
        self, monkeypatch, tmp_path
    ):
        back_only = {**CANDIDATE, "image_urls": ["https://cdn.example.com/back.jpg"]}
        other_front = {
            **CANDIDATE,
            "product_page_url": "https://other.example.com/p",
            "image_urls": ["https://cdn.example.com/other-front.jpg"],
            "confidence": 0.8,
        }
        found, create, _ = await self._run(
            monkeypatch,
            tmp_path,
            [_verdict("back", 0.6), _verdict("front", 0.9)],
            candidates=[back_only, other_front],
        )

        assert create.await_count == 3
        assert [(p.view, p.source_url) for p in found] == [("front", "https://other.example.com/p")]
        assert len(list(tmp_path.rglob("*.jpg"))) == 6

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "gallery",
        [_gallery("back", 0.95, same_product=False), _gallery("back", 0.7)],
    )
    async def test_a_gallery_photo_in_another_colourway_or_too_unsure_is_rejected(
        self, monkeypatch, tmp_path, gallery
    ):
        found, _, _ = await self._run(
            monkeypatch, tmp_path, [_verdict("front", 0.9), gallery], candidates=[CANDIDATE]
        )

        assert [p.view for p in found] == ["front"]
        assert len(list(tmp_path.rglob("*.jpg"))) == 6

    @pytest.mark.asyncio
    async def test_refused_downloads_are_skipped(self, monkeypatch, tmp_path):
        downloads = [DownloadRefused("private"), DownloadRefused("text/html"), _jpeg_download()]
        found, create, fetch = await self._run(
            monkeypatch, tmp_path, [_verdict("front")], downloads=downloads
        )

        assert fetch.await_count == 3
        assert create.await_count == 2
        assert [p.source_url for p in found] == ["https://other.example.com/p"]


class TestProductPageImages:
    PAGE = """<html><head>
      <meta property="og:image" content="/media/tee-front.jpg?w=1200">
      <meta property="og:image:secure_url" content="https://cdn.example.com/tee-front.jpg">
      <meta name="twitter:image" content="//cdn.example.com/tee-twitter.webp">
      <meta property="og:title" content="https://cdn.example.com/not-an-image-tag.jpg">
      <script type="application/ld+json">
        {"@context": "https://schema.org", "@graph": [
          {"@type": "Organization", "image": "https://cdn.example.com/logo.png"},
          {"@type": ["Product"], "image": [
            "img/tee-side.jpg",
            {"@type": "ImageObject", "url": "https://cdn.example.com/tee-back.jpg"},
            "/media/tee-front.jpg?w=1200"
          ]}
        ]}
      </script>
      <script type="application/ld+json">{ not json </script>
      <script type="application/ld+json">
        {"@type": "Product", "image": {"@type": "ImageObject", "url": "javascript:alert(1)"}}
      </script>
    </head><body><img src="https://cdn.example.com/body.jpg"></body></html>"""

    def test_reads_og_twitter_and_json_ld_product_images(self):
        urls = extract_image_urls(self.PAGE, "https://shop.example.com/en/tops/tee.html")

        assert urls == [
            "https://shop.example.com/media/tee-front.jpg?w=1200",
            "https://cdn.example.com/tee-front.jpg",
            "https://cdn.example.com/tee-twitter.webp",
            "https://shop.example.com/en/tops/img/tee-side.jpg",
            "https://cdn.example.com/tee-back.jpg",
        ]

    def test_amazon_gallery_for_the_colour_on_the_page(self):
        page = (
            "<script>var data = { 'colorImages': { 'initial': A.$.parseJSON("
            '\'[{"hiRes":"https://m.media-amazon.com/images/I/front.jpg","large":"x"},'
            '{"hiRes":null},{"hiRes":"https://m.media-amazon.com/images/I/back.jpg"}]\')},'
            " 'other': '{\"hiRes\":\"https://m.media-amazon.com/images/I/other-colour.jpg\"}' };"
            "</script>"
        )

        assert extract_image_urls(page, "https://www.amazon.co.uk/dp/B0TEST") == [
            "https://m.media-amazon.com/images/I/front.jpg",
            "https://m.media-amazon.com/images/I/back.jpg",
        ]

    def test_asos_gallery_in_large_before_the_og_image(self):
        photo = "https://images.asos-media.com/products/jacket/209482247"
        page = (
            f'<meta property="og:image" content="{photo}-1-black?$XXL$">'
            '<script>window.asos = {"product": {"images":[{"isPrimary":true,"imageType":"Standard1",'
            f'"url":"{photo}-1-black","productId":209482247}},'
            f'{{"isPrimary":false,"url":"{photo}-2","productId":209482247}}]}},'
            ' "related": {"images":[{"isPrimary":true,'
            '"url":"https://images.asos-media.com/products/other/1-1-red"}]}};</script>'
        )

        assert extract_image_urls(page, "https://www.asos.com/prd/209482247") == [
            f"{photo}-1-black?$n_1920w$&wid=1926&fit=constrain",
            f"{photo}-2?$n_1920w$&wid=1926&fit=constrain",
            f"{photo}-1-black?$XXL$",
        ]

    CIDER_IMG = "https://img1.shopcider.com/product"
    CIDER_PAGE = (
        '<meta property="og:image" content="https://img.shopcider.com/banner.png">'
        "<script>window.__DATA__={"
        f'"productMedia":[{{"type":"IMAGE","imgUrl":"{CIDER_IMG}/brown-1.jpg"}},'
        f'{{"type":"VIDEO","imgUrl":"{CIDER_IMG}/brown-video.jpg"}},'
        f'{{"type":"IMAGE","imgUrl":"{CIDER_IMG}/brown-2.jpg"}}],'
        '"discount":73,"productColorId":12,"productColorName":"Brown",'
        f'"x":{{"productMedia":[{{"type":"IMAGE","imgUrl":"{CIDER_IMG}/black-1.jpg"}},'
        f'{{"type":"IMAGE","imgUrl":"{CIDER_IMG}/black-2.jpg"}}],'
        '"productColorId":24,"productColorName":"Black"},'
        f'"y":{{"productMedia":[{{"type":"IMAGE","imgUrl":"{CIDER_IMG}/green-1.jpg"}}],'
        '"productColorName":"Pale Green"}};</script>'
    )
    CIDER_URL = "https://www.shopcider.com/goods/solid-polo-long-sleeve-crop-tee?style_id=124448"

    def test_cider_gallery_of_the_named_colour(self):
        urls = extract_image_urls(self.CIDER_PAGE, self.CIDER_URL, "Cider\nSHEIN 1 · Black, M")

        assert urls == [
            "https://img1.shopcider.com/product/black-1.jpg",
            "https://img1.shopcider.com/product/black-2.jpg",
        ]

    def test_cider_two_word_colour_beats_its_last_word(self):
        urls = extract_image_urls(self.CIDER_PAGE, self.CIDER_URL, "colour: pale green")

        assert urls == ["https://img1.shopcider.com/product/green-1.jpg"]

    def test_cider_without_a_colour_gives_each_colours_first_photo(self):
        urls = extract_image_urls(self.CIDER_PAGE, self.CIDER_URL)

        assert urls == [
            "https://img1.shopcider.com/product/brown-1.jpg",
            "https://img1.shopcider.com/product/black-1.jpg",
            "https://img1.shopcider.com/product/green-1.jpg",
        ]

    def test_cider_layout_on_another_shop_is_ignored(self):
        urls = extract_image_urls(self.CIDER_PAGE, "https://shop.example.com/p", "black")

        assert urls == ["https://img.shopcider.com/banner.png"]

    def test_keeps_up_to_eight_gallery_images(self):
        gallery = json.dumps({"@type": "Product", "image": [f"/g/{n}.jpg" for n in range(12)]})
        page = f'<script type="application/ld+json">{gallery}</script>'

        urls = extract_image_urls(page, "https://shop.example.com/p")

        assert urls == [f"https://shop.example.com/g/{n}.jpg" for n in range(8)]

    def test_json_ld_list_and_image_object(self):
        page = """<script type="application/ld+json">[
          {"@type": "Product", "image": {"@type": "ImageObject", "contentUrl": "a.jpg"}},
          {"@type": "Product", "image": ["b.png", {"url": "https://x.example.com/c.webp"}]}
        ]</script>"""

        assert extract_image_urls(page, "https://shop.example.com/p/") == [
            "https://shop.example.com/p/a.jpg",
            "https://shop.example.com/p/b.png",
            "https://x.example.com/c.webp",
        ]

    def test_page_without_product_images(self):
        assert extract_image_urls("<html><p>Hello</p></html>", "https://shop.example.com/") == []

    @pytest.mark.asyncio
    async def test_fetches_a_page_and_reports_the_final_url(self, monkeypatch):
        def handler(request):
            if request.url.path == "/old":
                return httpx.Response(301, headers={"location": "/new"})
            return httpx.Response(
                200, headers={"content-type": "text/html; charset=utf-8"}, content=b"<html>"
            )

        _mock_http(monkeypatch, handler)

        html, final_url = await fetch_page("https://shop.example.com/old")

        assert (html, final_url) == ("<html>", "https://shop.example.com/new")

    @pytest.mark.asyncio
    async def test_private_product_page_is_refused(self, monkeypatch):
        handler = MagicMock()
        _mock_http(monkeypatch, handler, ("192.168.1.10",))

        with pytest.raises(DownloadRefused):
            await fetch_page("https://shop.example.com/p")
        handler.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("declared", [False, True])
    async def test_long_pages_are_cut_short(self, monkeypatch, declared):
        body = b"<head>" + b"x" * photo_search.MAX_PAGE_BYTES
        headers = {"content-type": "text/html"}
        if declared:
            headers["content-length"] = str(len(body))
        _mock_http(monkeypatch, lambda request: httpx.Response(200, headers=headers, content=body))

        html, _ = await fetch_page("https://shop.example.com/p")

        assert len(html) == photo_search.MAX_PAGE_BYTES
        assert html.startswith("<head>")

    @pytest.mark.asyncio
    async def test_non_html_pages_are_refused(self, monkeypatch):
        headers = {"content-type": "application/json"}
        _mock_http(monkeypatch, lambda request: httpx.Response(200, headers=headers, content=b"{}"))

        with pytest.raises(DownloadRefused):
            await fetch_page("https://shop.example.com/p")


def _jpeg_download():
    return (_photo(42), ".jpg")


def _found(user, name, view, confidence):
    paths = {
        "image_path": f"{user.id}/{name}.jpg",
        "medium_path": f"{user.id}/{name}_medium.jpg",
        "thumbnail_path": f"{user.id}/{name}_thumb.jpg",
        "image_hash": "abcd",
    }
    return FoundPhoto(paths, f"https://shop.example.com/{name}", "Tee", confidence, view)


class TestSearchJob:
    async def _item(self, db_session, test_user):
        item = ClothingItem(
            user_id=test_user.id,
            type="t-shirt",
            image_path=f"{test_user.id}/poor.jpg",
            status=ItemStatus.ready,
            brand="Acme",
        )
        db_session.add(item)
        await db_session.commit()
        return item

    async def _search(self, db_session, monkeypatch, item, finder, **settings):
        monkeypatch.setattr(photo_search_job, "get_settings", lambda: _active_settings(**settings))
        monkeypatch.setattr(photo_search_job, "find_clearer_photo", finder)
        with (
            patch("app.workers.photo_search.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            return await search_item_photo({}, str(item.id), item.image_path, ["blurry"])

    async def _suggestions(self, db_session, item):
        result = await db_session.execute(
            select(PhotoSuggestion).where(PhotoSuggestion.item_id == item.id)
        )
        return result.scalars().all()

    @pytest.mark.asyncio
    async def test_every_found_photo_is_stored_in_one_pending_suggestion(
        self, db_session, test_user, monkeypatch
    ):
        item = await self._item(db_session, test_user)
        found = [
            _found(test_user, "front", "front", 0.9),
            _found(test_user, "back", "back", 0.95),
        ]
        finder = AsyncMock(return_value=found)

        result = await self._search(db_session, monkeypatch, item, finder)

        assert result["status"] == PhotoSuggestionStatus.pending
        (suggestion,) = await self._suggestions(db_session, item)
        assert suggestion.status == PhotoSuggestionStatus.pending
        assert suggestion.for_image_path == item.image_path
        assert suggestion.source_url == "https://shop.example.com/front"
        assert suggestion.quality_issues == ["blurry"]
        assert [(i.view, i.confidence, i.position, i.image_path) for i in suggestion.images] == [
            ("front", 0.9, 0, f"{test_user.id}/front.jpg"),
            ("back", 0.95, 1, f"{test_user.id}/back.jpg"),
        ]
        assert suggestion.images[1].source_url == "https://shop.example.com/back"
        assert "Acme" in finder.await_args.args[2]

    @pytest.mark.asyncio
    async def test_possible_products_are_stored_as_options(
        self, db_session, test_user, monkeypatch
    ):
        item = await self._item(db_session, test_user)

        async def finder(*args, options, **kwargs):
            options.extend(
                [
                    _found(test_user, "maybe-a", "front", 0.6),
                    _found(test_user, "maybe-b", "back", 0.4),
                ]
            )
            return []

        result = await self._search(
            db_session, monkeypatch, item, finder, photo_search_auto_apply=True
        )

        assert result["status"] == PhotoSuggestionStatus.options
        (suggestion,) = await self._suggestions(db_session, item)
        assert [(i.source_url, i.product_name, i.position) for i in suggestion.images] == [
            ("https://shop.example.com/maybe-a", "Tee", 0),
            ("https://shop.example.com/maybe-b", "Tee", 1),
        ]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "finder",
        [
            AsyncMock(return_value=[]),
            AsyncMock(side_effect=PhotoSearchError("declined")),
        ],
    )
    async def test_nothing_found_or_a_refusal_is_recorded_as_failed(
        self, db_session, test_user, monkeypatch, finder, caplog
    ):
        caplog.set_level(logging.INFO, logger="app.workers.photo_search")
        item = await self._item(db_session, test_user)

        result = await self._search(db_session, monkeypatch, item, finder)

        assert result["status"] == PhotoSuggestionStatus.failed
        (suggestion,) = await self._suggestions(db_session, item)
        assert suggestion.status == PhotoSuggestionStatus.failed
        assert suggestion.images == []
        # What the search logged is kept for the owner to read.
        assert f"Photo search for item {item.id} cost" in suggestion.search_log
        assert "No confidently matching photo found online" in suggestion.search_log

        # The same photo is never searched twice.
        again = await self._search(db_session, monkeypatch, item, finder)
        assert again["status"] == "done"
        assert finder.await_count == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("error", "logged"),
        [
            (
                anthropic.BadRequestError(
                    "usage limit",
                    response=httpx.Response(400, request=API_REQUEST),
                    body={
                        "type": "error",
                        "error": {
                            "type": "invalid_request_error",
                            "message": "You have reached your specified API usage limits.",
                        },
                    },
                ),
                "HTTP 400 invalid_request_error: You have reached your specified API usage limits.",
            ),
            (
                anthropic.AuthenticationError(
                    "bad key",
                    response=httpx.Response(401, request=API_REQUEST),
                    body={
                        "error": {"type": "authentication_error", "message": "invalid x-api-key"}
                    },
                ),
                "HTTP 401 authentication_error: invalid x-api-key",
            ),
            (
                anthropic.RateLimitError(
                    "slow down", response=httpx.Response(429, request=API_REQUEST), body=None
                ),
                "HTTP 429 RateLimitError: slow down",
            ),
            (
                anthropic.InternalServerError(
                    "overloaded", response=httpx.Response(529, request=API_REQUEST), body=None
                ),
                "HTTP 529",
            ),
            (anthropic.APIConnectionError(request=API_REQUEST), "could not reach the API"),
            (anthropic.APITimeoutError(request=API_REQUEST), "timed out"),
            (TimeoutError(), "took longer than"),
            (RuntimeError("disk full"), "RuntimeError: disk full"),
        ],
    )
    async def test_an_interrupted_search_records_nothing_and_can_run_again(
        self, db_session, test_user, monkeypatch, caplog, error, logged
    ):
        item = await self._item(db_session, test_user)
        finder = AsyncMock(side_effect=error)

        with caplog.at_level(logging.WARNING, logger="app.workers.photo_search"):
            result = await self._search(db_session, monkeypatch, item, finder)

        assert result["status"] == "not_finished"
        assert await self._suggestions(db_session, item) == []
        assert logged in caplog.text
        assert "test-key" not in caplog.text

        finder.side_effect = None
        finder.return_value = [_found(test_user, "front", "front", 0.9)]
        again = await self._search(db_session, monkeypatch, item, finder)
        assert again["status"] == PhotoSuggestionStatus.pending
        assert finder.await_count == 2

    @pytest.mark.asyncio
    async def test_running_out_of_time_records_nothing(self, db_session, test_user, monkeypatch):
        item = await self._item(db_session, test_user)

        async def slow(*args, **kwargs):
            await asyncio.sleep(5)
            return []

        monkeypatch.setattr(photo_search_job, "PHOTO_SEARCH_BUDGET_SECONDS", 0.05)
        result = await self._search(db_session, monkeypatch, item, slow)

        assert result["status"] == "not_finished"
        assert await self._suggestions(db_session, item) == []

    def test_a_finished_job_keeps_no_result_so_the_photo_can_be_queued_again(self):
        from app.workers.worker import WorkerSettings

        (job,) = [
            f for f in WorkerSettings.functions if getattr(f, "name", None) == "search_item_photo"
        ]
        assert job.keep_result_s == 0
        assert job.keep_result_forever is False

    @pytest.mark.asyncio
    async def test_a_replaced_photo_is_not_searched(self, db_session, test_user, monkeypatch):
        item = await self._item(db_session, test_user)
        finder = AsyncMock(return_value=[])
        monkeypatch.setattr(photo_search_job, "get_settings", _active_settings)
        monkeypatch.setattr(photo_search_job, "find_clearer_photo", finder)
        with (
            patch("app.workers.photo_search.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await search_item_photo({}, str(item.id), "elsewhere/old.jpg")

        assert result["status"] == "stale"
        finder.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_never_raises(self, monkeypatch):
        monkeypatch.setattr(photo_search_job, "get_settings", _active_settings)

        result = await search_item_photo({}, "not-a-uuid", "x.jpg")

        assert result["status"] == "error"


@pytest.fixture
def photo_search_on(monkeypatch):
    settings = _active_settings()
    monkeypatch.setattr("app.api.photo_suggestions.get_settings", lambda: settings)
    return settings


async def _pending_suggestion(
    db_session, user, *, extras=0, views=(("front", 0.9),), files=False, **item_fields
):
    item = ClothingItem(
        user_id=user.id,
        type="t-shirt",
        image_path=f"{user.id}/mine.jpg",
        medium_path=f"{user.id}/mine_medium.jpg",
        thumbnail_path=f"{user.id}/mine_thumb.jpg",
        image_hash="1111222233334444",
        **{"status": ItemStatus.ready, **item_fields},
    )
    db_session.add(item)
    await db_session.flush()
    for position in range(extras):
        db_session.add(
            ItemImage(
                item_id=item.id, image_path=f"{user.id}/extra{position}.jpg", position=position
            )
        )
    suggestion = PhotoSuggestion(
        item_id=item.id,
        for_image_path=item.image_path,
        status=PhotoSuggestionStatus.pending,
        source_url="https://shop.example.com/p",
        product_name="Acme Logo Tee",
        quality_issues=["blurry"],
        images=[
            PhotoSuggestionImage(
                image_path=f"{user.id}/found-{view}-{index}.jpg",
                medium_path=f"{user.id}/found-{view}-{index}_medium.jpg",
                thumbnail_path=f"{user.id}/found-{view}-{index}_thumb.jpg",
                image_hash=f"{index:016x}",
                view=view,
                confidence=confidence,
                position=index,
            )
            for index, (view, confidence) in enumerate(views)
        ],
    )
    db_session.add(suggestion)
    await db_session.commit()
    if files:
        storage = ImageService()
        for image in suggestion.images:
            for path in (image.image_path, image.medium_path, image.thumbnail_path):
                full = storage.get_image_path(path)
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_bytes(b"x")
    return item, suggestion


def _exists(path):
    return ImageService().get_image_path(path).exists()


class TestPhotoSuggestionApi:
    @pytest.mark.asyncio
    async def test_get_returns_every_photo_front_first_with_views_and_signed_urls(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(
            db_session, test_user, views=[("back", 0.9), ("detail", 0.95), ("front", 0.85)]
        )

        response = await client.get(
            f"/api/v1/items/{item.id}/photo-suggestion", headers=auth_headers
        )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(suggestion.id)
        assert body["source_url"] == "https://shop.example.com/p"
        assert body["product_name"] == "Acme Logo Tee"
        assert [(i["view"], i["confidence"]) for i in body["images"]] == [
            ("front", 0.85),
            ("back", 0.9),
            ("detail", 0.95),
        ]
        assert all("sig=" in i["image_url"] and "sig=" in i["medium_url"] for i in body["images"])

    @pytest.mark.asyncio
    async def test_get_is_null_when_the_feature_is_off_or_nothing_pending(
        self, client: AsyncClient, auth_headers, test_user, db_session, monkeypatch
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user)
        off = _active_settings(photo_search_enabled=False)
        monkeypatch.setattr("app.api.photo_suggestions.get_settings", lambda: off)

        url = f"/api/v1/items/{item.id}/photo-suggestion"
        response = await client.get(url, headers=auth_headers)
        assert response.status_code == 200 and response.json() is None

        on = _active_settings()
        monkeypatch.setattr("app.api.photo_suggestions.get_settings", lambda: on)
        suggestion.status = PhotoSuggestionStatus.declined
        await db_session.commit()
        response = await client.get(url, headers=auth_headers)
        assert response.status_code == 200 and response.json() is None

    @pytest.mark.asyncio
    async def test_accept_uses_the_front_then_the_owners_photo_then_back_and_others(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(
            db_session,
            test_user,
            views=[("back", 0.9), ("front", 0.85), ("detail", 0.95), ("worn_front", 0.8)],
        )

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert response.status_code == 200, response.text
        body = response.json()
        uid = test_user.id
        assert body["image_path"] == f"{uid}/found-front-1.jpg"
        assert body["medium_path"] == f"{uid}/found-front-1_medium.jpg"
        assert body["thumbnail_path"] == f"{uid}/found-front-1_thumb.jpg"
        assert [img["image_path"] for img in body["additional_images"]] == [
            f"{uid}/mine.jpg",
            f"{uid}/found-back-0.jpg",
            f"{uid}/found-detail-2.jpg",
            f"{uid}/found-worn_front-3.jpg",
        ]

        await db_session.refresh(suggestion)
        await db_session.refresh(item)
        assert suggestion.status == PhotoSuggestionStatus.accepted
        assert suggestion.decided_at is not None
        assert item.image_hash == f"{1:016x}"
        kept = await db_session.scalar(
            select(ItemImage).where(
                ItemImage.item_id == item.id, ItemImage.image_path == f"{uid}/mine.jpg"
            )
        )
        assert kept.medium_path == f"{uid}/mine_medium.jpg"
        assert kept.thumbnail_path == f"{uid}/mine_thumb.jpg"

        again = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )
        assert again.status_code == 404
        assert again.json()["error_code"] == "PHOTO_SUGGESTION_NOT_FOUND"

    @pytest.mark.asyncio
    async def test_photos_that_do_not_fit_are_left_out_and_deleted(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(
            db_session,
            test_user,
            extras=MAX_ADDITIONAL_IMAGES - 2,
            views=[("detail", 0.95), ("back", 0.9), ("front", 0.85), ("worn_front", 0.8)],
            files=True,
        )

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert response.status_code == 200, response.text
        uid = test_user.id
        body = response.json()
        assert body["image_path"] == f"{uid}/found-front-2.jpg"
        assert [img["image_path"] for img in body["additional_images"]][-2:] == [
            f"{uid}/mine.jpg",
            f"{uid}/found-back-1.jpg",
        ]
        assert len(body["additional_images"]) == MAX_ADDITIONAL_IMAGES
        for used in ("found-front-2", "found-back-1"):
            assert _exists(f"{uid}/{used}.jpg")
        for unused in ("found-worn_front-3", "found-detail-0"):
            assert not _exists(f"{uid}/{unused}.jpg")
            assert not _exists(f"{uid}/{unused}_thumb.jpg")
        await db_session.refresh(suggestion, attribute_names=["images"])
        assert sorted(i.view for i in suggestion.images) == ["back", "front"]

    @pytest.mark.asyncio
    async def test_without_a_front_a_worn_front_leads_and_a_worn_back_follows_the_owners(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, _ = await _pending_suggestion(
            db_session,
            test_user,
            views=[("detail", 0.99), ("worn_back", 0.9), ("worn_front", 0.85)],
        )

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert response.status_code == 200, response.text
        uid = test_user.id
        body = response.json()
        assert body["image_path"] == f"{uid}/found-worn_front-2.jpg"
        assert [img["image_path"] for img in body["additional_images"]] == [
            f"{uid}/mine.jpg",
            f"{uid}/found-worn_back-1.jpg",
            f"{uid}/found-detail-0.jpg",
        ]

    @pytest.mark.asyncio
    async def test_a_stored_worn_view_reads_as_worn_front(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, _ = await _pending_suggestion(db_session, test_user, views=[("worn", 0.9)])

        response = await client.get(
            f"/api/v1/items/{item.id}/photo-suggestion", headers=auth_headers
        )

        assert [image["view"] for image in response.json()["images"]] == ["worn_front"]

    @pytest.mark.asyncio
    async def test_with_only_room_for_the_owners_photo_just_the_front_is_used(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, _ = await _pending_suggestion(
            db_session,
            test_user,
            extras=MAX_ADDITIONAL_IMAGES - 1,
            views=[("back", 0.9), ("front", 0.85)],
        )

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["image_path"] == f"{test_user.id}/found-front-1.jpg"
        assert body["additional_images"][-1]["image_path"] == f"{test_user.id}/mine.jpg"
        assert len(body["additional_images"]) == MAX_ADDITIONAL_IMAGES

    @pytest.mark.asyncio
    async def test_accept_with_every_extra_slot_taken_is_a_coded_409(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(
            db_session, test_user, extras=MAX_ADDITIONAL_IMAGES
        )

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert response.status_code == 409
        body = response.json()
        assert body["error_code"] == "PHOTO_SUGGESTION_EXTRAS_FULL"
        assert body["params"] == {"limit": MAX_ADDITIONAL_IMAGES}
        await db_session.refresh(item)
        await db_session.refresh(suggestion)
        assert item.image_path == f"{test_user.id}/mine.jpg"
        assert suggestion.status == PhotoSuggestionStatus.pending

    @pytest.mark.asyncio
    async def test_decline_keeps_the_photo_and_deletes_every_found_one(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(
            db_session, test_user, views=[("front", 0.9), ("back", 0.9)], files=True
        )
        paths = [i.image_path for i in suggestion.images]

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/decline", headers=auth_headers
        )

        assert response.status_code == 204
        await db_session.refresh(suggestion)
        await db_session.refresh(item)
        assert suggestion.status == PhotoSuggestionStatus.declined
        assert suggestion.decided_at is not None
        assert item.image_path == f"{test_user.id}/mine.jpg"
        assert not any(_exists(path) for path in paths)
        listed = await client.get(f"/api/v1/items/{item.id}/photo-suggestion", headers=auth_headers)
        assert listed.json() is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("method", "suffix"), [("get", ""), ("post", "/accept"), ("post", "/decline")]
    )
    async def test_other_users_get_404(
        self,
        client: AsyncClient,
        auth_headers,
        other_user,
        db_session,
        photo_search_on,
        method,
        suffix,
    ):
        item, suggestion = await _pending_suggestion(db_session, other_user)

        response = await getattr(client, method)(
            f"/api/v1/items/{item.id}/photo-suggestion{suffix}", headers=auth_headers
        )

        assert response.status_code == 404
        assert response.json()["error_code"] == "ITEM_NOT_FOUND"
        await db_session.refresh(suggestion)
        assert suggestion.status == PhotoSuggestionStatus.pending

    @pytest.mark.asyncio
    async def test_api_keys_follow_the_image_gate_and_cannot_decide(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, _ = await _pending_suggestion(db_session, test_user)
        url = f"/api/v1/items/{item.id}/photo-suggestion"

        items_only = await _create_key(client, auth_headers, ["items:read"])
        headers = {"Authorization": f"Bearer {items_only['token']}"}
        (image,) = (await client.get(url, headers=headers)).json()["images"]
        assert image["image_url"] is None and image["medium_url"] is None
        assert image["view"] == "front"
        assert (await client.post(f"{url}/accept", headers=headers)).status_code == 401

        with_images = await _create_key(client, auth_headers, ["items:read", "images:read"])
        headers = {"Authorization": f"Bearer {with_images['token']}"}
        (image,) = (await client.get(url, headers=headers)).json()["images"]
        assert "sig=" in image["image_url"]


class TestAutoApply:
    async def _item(self, db_session, user, *, extras=0, **fields):
        item = ClothingItem(
            user_id=user.id,
            type="t-shirt",
            image_path=f"{user.id}/mine.jpg",
            medium_path=f"{user.id}/mine_medium.jpg",
            thumbnail_path=f"{user.id}/mine_thumb.jpg",
            **{"status": ItemStatus.ready, **fields},
        )
        db_session.add(item)
        await db_session.flush()
        for position in range(extras):
            db_session.add(
                ItemImage(
                    item_id=item.id, image_path=f"{user.id}/extra{position}.jpg", position=position
                )
            )
        await db_session.commit()
        return item

    async def _search(self, db_session, monkeypatch, item, user, *, auto_apply=True):
        found = [_found(user, "back", "back", 0.95), _found(user, "front", "front", 0.9)]
        return await TestSearchJob()._search(
            db_session,
            monkeypatch,
            item,
            AsyncMock(return_value=arrange(found)),
            photo_search_auto_apply=auto_apply,
        )

    async def _state(self, db_session, item_id):
        db_session.expire_all()
        item = await db_session.scalar(
            select(ClothingItem)
            .where(ClothingItem.id == item_id)
            .options(selectinload(ClothingItem.additional_images))
        )
        suggestion = await db_session.scalar(
            select(PhotoSuggestion).where(PhotoSuggestion.item_id == item_id)
        )
        return item, suggestion

    @pytest.mark.asyncio
    async def test_found_photos_are_applied_straight_away(self, db_session, test_user, monkeypatch):
        item = await self._item(db_session, test_user)
        item_id, uid = item.id, test_user.id

        result = await self._search(db_session, monkeypatch, item, test_user)

        assert result["status"] == PhotoSuggestionStatus.accepted
        item, suggestion = await self._state(db_session, item_id)
        assert suggestion.status == PhotoSuggestionStatus.accepted
        assert suggestion.decided_at is not None
        assert item.image_path == f"{uid}/front.jpg"
        assert [img.image_path for img in item.additional_images] == [
            f"{uid}/mine.jpg",
            f"{uid}/back.jpg",
        ]

    @pytest.mark.asyncio
    async def test_an_unsure_match_waits_for_the_owner(self, db_session, test_user, monkeypatch):
        item = await self._item(db_session, test_user)
        item_id, uid = item.id, test_user.id
        found = [_found(test_user, "front", "front", 0.85), _found(test_user, "back", "back", 0.8)]

        result = await TestSearchJob()._search(
            db_session,
            monkeypatch,
            item,
            AsyncMock(return_value=arrange(found)),
            photo_search_auto_apply=True,
            photo_search_auto_apply_min_confidence=0.9,
        )

        assert result["status"] == PhotoSuggestionStatus.pending
        item, suggestion = await self._state(db_session, item_id)
        assert suggestion.status == PhotoSuggestionStatus.pending
        assert item.image_path == f"{uid}/mine.jpg"

    @pytest.mark.asyncio
    async def test_off_by_default_the_owner_decides(self, db_session, test_user, monkeypatch):
        from app.config import Settings

        assert Settings.model_fields["photo_search_auto_apply"].default is False
        item = await self._item(db_session, test_user)
        item_id, uid = item.id, test_user.id

        result = await self._search(db_session, monkeypatch, item, test_user, auto_apply=False)

        assert result["status"] == PhotoSuggestionStatus.pending
        item, suggestion = await self._state(db_session, item_id)
        assert suggestion.status == PhotoSuggestionStatus.pending
        assert item.image_path == f"{uid}/mine.jpg"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("extras", "fields"),
        [
            (MAX_ADDITIONAL_IMAGES, {}),
            (0, {"status": ItemStatus.processing, "processing_kind": "rotate"}),
        ],
    )
    async def test_kept_pending_when_the_owners_photo_has_no_room_or_the_item_is_busy(
        self, db_session, test_user, monkeypatch, extras, fields
    ):
        item = await self._item(db_session, test_user, extras=extras, **fields)
        item_id, uid = item.id, test_user.id

        result = await self._search(db_session, monkeypatch, item, test_user)

        assert result["status"] == PhotoSuggestionStatus.pending
        item, suggestion = await self._state(db_session, item_id)
        assert suggestion.status == PhotoSuggestionStatus.pending
        assert len(suggestion.images) == 2
        assert item.image_path == f"{uid}/mine.jpg"
        assert len(item.additional_images) == extras

    @pytest.mark.asyncio
    async def test_an_error_while_applying_keeps_it_pending_and_never_raises(
        self, db_session, test_user, monkeypatch
    ):
        item = await self._item(db_session, test_user)
        item_id, uid = item.id, test_user.id
        monkeypatch.setattr(
            photo_suggestion_service,
            "apply_suggestion",
            AsyncMock(side_effect=RuntimeError("disk full")),
        )

        result = await self._search(db_session, monkeypatch, item, test_user)

        assert result["status"] == PhotoSuggestionStatus.pending
        item, suggestion = await self._state(db_session, item_id)
        assert suggestion.status == PhotoSuggestionStatus.pending
        assert item.image_path == f"{uid}/mine.jpg"

    @pytest.mark.asyncio
    async def test_apply_pending_suggestions_reports_what_happened(
        self, db_session, session_maker, test_user, other_user
    ):
        applied, _ = await _pending_suggestion(db_session, test_user)
        full, _ = await _pending_suggestion(db_session, test_user, extras=MAX_ADDITIONAL_IMAGES)
        busy, _ = await _pending_suggestion(
            db_session, test_user, status=ItemStatus.processing, processing_kind="rotate"
        )
        replaced, _ = await _pending_suggestion(db_session, test_user)
        replaced.image_path = f"{test_user.id}/replaced.jpg"
        others, _ = await _pending_suggestion(db_session, other_user)
        await db_session.commit()

        counts = await apply_pending_suggestions(session_maker, user_id=test_user.id)

        assert counts == {
            "applied": 1,
            "not_found": 0,
            "busy": 1,
            "extras_full": 1,
            "error": 0,
        }
        statuses = dict(
            (
                await db_session.execute(
                    select(PhotoSuggestion.item_id, PhotoSuggestion.status).execution_options(
                        populate_existing=True
                    )
                )
            ).all()
        )
        assert statuses[applied.id] == PhotoSuggestionStatus.accepted
        for kept in (full, busy, replaced, others):
            assert statuses[kept.id] == PhotoSuggestionStatus.pending


class TestMigration:
    @pytest.mark.asyncio
    async def test_a_worn_view_becomes_worn_front(self, db_session, test_user):
        item, suggestion = await _pending_suggestion(db_session, test_user, views=[("front", 0.9)])
        async with migration_downgrade(db_session, "f8a9b0c1d2e3"):
            await db_session.execute(
                text("UPDATE photo_suggestion_images SET view = 'worn' WHERE suggestion_id = :s"),
                {"s": suggestion.id},
            )
            await db_session.commit()
        view = await db_session.scalar(
            text("SELECT view FROM photo_suggestion_images WHERE suggestion_id = :s"),
            {"s": suggestion.id},
        )
        assert view == "worn_front"

    @pytest.mark.asyncio
    async def test_a_pending_single_photo_suggestion_becomes_its_front_photo(
        self, db_session, test_user
    ):
        item = ClothingItem(
            user_id=test_user.id,
            type="t-shirt",
            image_path=f"{test_user.id}/m.jpg",
            status=ItemStatus.ready,
        )
        db_session.add(item)
        await db_session.commit()
        async with migration_downgrade(db_session, "e7f8a9b0c1d2"):
            await db_session.execute(
                text(
                    "INSERT INTO photo_suggestions (id, item_id, for_image_path, status, "
                    "image_path, medium_path, thumbnail_path, image_hash, source_url) VALUES "
                    "(:pending, :item, 'a.jpg', 'pending', 'u/found.jpg', 'u/found_medium.jpg', "
                    "'u/found_thumb.jpg', 'abcd', 'https://shop.example.com/p'), "
                    "(:failed, :item, 'b.jpg', 'failed', NULL, NULL, NULL, NULL, NULL)"
                ),
                {"pending": (pending := uuid4()), "failed": uuid4(), "item": item.id},
            )
            await db_session.commit()
        rows = (
            await db_session.execute(
                text(
                    "SELECT suggestion_id, image_path, medium_path, thumbnail_path, image_hash, "
                    "view, source_url, position FROM photo_suggestion_images "
                    "WHERE suggestion_id IN (SELECT id FROM photo_suggestions WHERE item_id = :i)"
                ),
                {"i": item.id},
            )
        ).all()
        assert [tuple(row) for row in rows] == [
            (
                pending,
                "u/found.jpg",
                "u/found_medium.jpg",
                "u/found_thumb.jpg",
                "abcd",
                "front",
                "https://shop.example.com/p",
                0,
            )
        ]


def _usage(model, tokens_in, tokens_out, searches=0, cache_read=0):
    return SimpleNamespace(
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=0,
        server_tool_use=SimpleNamespace(web_search_requests=searches, web_fetch_requests=0),
    )


def _billed(payload, model, tokens_in, tokens_out, **kwargs):
    reply = _reply(payload)
    reply.usage = _usage(model, tokens_in, tokens_out, **kwargs)
    reply.model = model
    return reply


class TestCheaperChecks:
    @pytest.mark.asyncio
    async def test_a_screen_no_rejects_without_asking_the_verify_model(self):
        client, create = _client(_reply(_verdict("front", 0.95, same_item=False)))
        settings = _active_settings(photo_search_screen_model="claude-haiku-5-5")

        verdict = await photo_search.verify_same_item(client, settings, "QQ", "QQ")

        assert verdict.same_item is False
        assert verdict.reason.startswith("screen:")
        assert create.await_count == 1
        kwargs = create.await_args.kwargs
        assert kwargs["model"] == "claude-haiku-5-5"
        assert kwargs["output_config"]["effort"] == "low"
        assert "fallbacks" not in kwargs

    @pytest.mark.asyncio
    async def test_a_screen_yes_is_confirmed_by_the_verify_model(self):
        client, create = _client(_reply(_verdict("front", 0.7)), _reply(_verdict("back", 0.93)))
        settings = _active_settings(
            photo_search_screen_model="claude-haiku-5-5",
            photo_search_verify_model="claude-sonnet-5-5",
            photo_search_verify_effort="low",
        )

        verdict = await photo_search.verify_same_item(client, settings, "QQ", "QQ")

        assert (verdict.same_item, verdict.confidence, verdict.view) == (True, 0.93, "back")
        models = [call.kwargs["model"] for call in create.await_args_list]
        assert models == ["claude-haiku-5-5", "claude-sonnet-5-5"]
        assert create.await_args.kwargs["output_config"]["effort"] == "low"

    @pytest.mark.asyncio
    async def test_an_unusable_screen_answer_leaves_it_to_the_verify_model(self):
        client, create = _client(_reply(None), _reply(_gallery("back", 0.9)))
        settings = _active_settings(photo_search_screen_model="claude-haiku-5-5")

        verdict = await photo_search.verify_gallery_photo(client, settings, "QQ", "QQ", "QQ")

        assert verdict.same_item is True
        assert create.await_count == 2

    @pytest.mark.asyncio
    async def test_without_settings_one_call_on_the_search_model_and_owner_photo_cached(self):
        client, create = _client(_reply(_verdict("front")))

        await photo_search.verify_same_item(client, _active_settings(), "QQ", "QQ")

        kwargs = create.await_args.kwargs
        assert create.await_count == 1
        assert kwargs["model"] == _active_settings().photo_search_model
        assert "effort" not in kwargs["output_config"]
        images = [b for b in kwargs["messages"][0]["content"] if b["type"] == "image"]
        assert images[0]["cache_control"] == {"type": "ephemeral"}
        assert "cache_control" not in images[1]

    @pytest.mark.asyncio
    async def test_spend_adds_up_tokens_searches_and_steps(self):
        client, _ = _client(
            _billed(_verdict("front", same_item=False), "claude-haiku-5-5", 2_000_000, 0),
            _billed(_verdict("front"), "claude-opus-5-5", 1_000_000, 100_000, searches=3),
        )
        settings = _active_settings(photo_search_screen_model="claude-haiku-5-5")

        with photo_search.track_spend() as spend:
            await photo_search.verify_same_item(client, settings, "QQ", "QQ")
            await photo_search.verify_same_item(client, _active_settings(), "QQ", "QQ")

        assert spend.calls == 2
        assert spend.web_searches == 3
        # Haiku: 2M in x $0.10; Opus: 1M in x $4 + 0.1M out x $20 + 3 searches x $0.01.
        assert spend.by_step["verify-screen"] == pytest.approx(0.20)
        assert spend.by_step["verify"] == pytest.approx(6.03)
        assert spend.usd == pytest.approx(6.23)
        assert "2 call(s)" in spend.summary()

    def test_spend_is_ignored_outside_a_tracker(self):
        photo_search._record_usage("verify", "claude-opus-5-5", _billed({}, "x", 1, 1))
