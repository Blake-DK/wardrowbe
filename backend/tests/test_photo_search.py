"""The online photo search: quality rating, queueing, the Claude calls, downloads and the API.

The Anthropic client is always a fake here; nothing reaches the network.
"""

import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select

from app.api.items import MAX_ADDITIONAL_IMAGES
from app.config import get_settings
from app.models.item import ClothingItem, ItemImage, ItemStatus
from app.models.photo_suggestion import PhotoSuggestion, PhotoSuggestionStatus
from app.services import photo_search
from app.services.ai_service import AIService, ClothingTags
from app.services.image_service import ImageService
from app.services.photo_search import (
    MAX_DOWNLOAD_BYTES,
    DownloadRefused,
    FoundPhoto,
    PhotoSearchError,
    download_image,
    extract_image_urls,
    fetch_page,
    find_candidates,
    find_clearer_photo,
    is_public_address,
    parse_candidates,
)
from app.workers import photo_search as photo_search_job
from app.workers import tagging
from app.workers.photo_search import photo_search_job_id, search_item_photo
from app.workers.queues import TAGGING_QUEUE
from app.workers.tagging import tag_item_image, tags_to_item_fields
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
            {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 4},
        ]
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


class TestFindClearerPhoto:
    async def _run(
        self, monkeypatch, tmp_path, verdicts, downloads=None, candidates=None, pages=None
    ):
        owner = ImageService(storage_path=str(tmp_path))
        owner_paths = await owner.process_and_store(uuid4(), _jpeg(), "owner.jpg")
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
        fetch = AsyncMock(side_effect=downloads or (lambda url: _jpeg_download()))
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
        )
        return found, create, fetch

    @pytest.mark.asyncio
    async def test_keeps_the_most_confident_same_item_match(self, monkeypatch, tmp_path):
        found, create, _ = await self._run(
            monkeypatch,
            tmp_path,
            [
                {"same_item": True, "confidence": 0.85, "reason": "same print"},
                {"same_item": True, "confidence": 0.95, "reason": "same logo and colour"},
            ],
        )

        assert found is not None
        assert found.confidence == 0.95
        assert found.source_url == "https://other.example.com/p"
        verify = create.await_args_list[1].kwargs
        assert [block["type"] for block in verify["messages"][0]["content"]] == [
            "text",
            "image",
            "text",
            "image",
            "text",
        ]
        stored = {p.name for p in tmp_path.rglob("*.jpg")}
        assert found.paths["image_path"].rsplit("/", 1)[1] in stored
        # The owner's three sizes and the winner's three sizes; the loser's were deleted.
        assert len(stored) == 6

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "verdict",
        [
            {"same_item": False, "confidence": 0.99, "reason": "different print"},
            {"same_item": True, "confidence": 0.79, "reason": "probably"},
        ],
    )
    async def test_not_confidently_the_same_item_is_dropped(self, monkeypatch, tmp_path, verdict):
        found, _, _ = await self._run(monkeypatch, tmp_path, [verdict, verdict, verdict])

        assert found is None
        assert len(list(tmp_path.rglob("*.jpg"))) == 3

    @pytest.mark.asyncio
    async def test_a_page_without_image_urls_is_read_for_its_photos(self, monkeypatch, tmp_path):
        page_html = '<meta property="og:image" content="/img/front.jpg">'
        found, create, fetch = await self._run(
            monkeypatch,
            tmp_path,
            [{"same_item": True, "confidence": 0.9, "reason": "same print"}],
            candidates=[{**CANDIDATE, "image_urls": []}],
            pages=[(page_html, "https://shop.example.com/acme-logo-tee")],
        )

        assert found is not None
        assert found.source_url == "https://shop.example.com/acme-logo-tee"
        assert [call.args[0] for call in fetch.await_args_list] == [
            "https://shop.example.com/img/front.jpg"
        ]
        assert photo_search.fetch_page.await_args.args[0] == CANDIDATE["product_page_url"]

    @pytest.mark.asyncio
    async def test_page_photos_come_after_the_models_and_are_not_repeated(
        self, monkeypatch, tmp_path
    ):
        reject = {"same_item": False, "confidence": 0.9, "reason": "different"}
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

        assert found is None
        assert [call.args[0] for call in fetch.await_args_list] == [
            *CANDIDATE["image_urls"],
            "https://cdn.example.com/page-only.jpg",
        ]

    @pytest.mark.asyncio
    async def test_refused_downloads_are_skipped(self, monkeypatch, tmp_path):
        downloads = [DownloadRefused("private"), DownloadRefused("text/html"), _jpeg_download()]
        found, create, fetch = await self._run(
            monkeypatch,
            tmp_path,
            [{"same_item": True, "confidence": 0.9, "reason": "same"}],
            downloads=downloads,
        )

        assert fetch.await_count == 3
        assert create.await_count == 2
        assert found is not None and found.source_url == "https://other.example.com/p"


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

        assert (
            urls
            == [
                "https://shop.example.com/media/tee-front.jpg?w=1200",
                "https://cdn.example.com/tee-front.jpg",
                "https://cdn.example.com/tee-twitter.webp",
                "https://shop.example.com/en/tops/img/tee-side.jpg",
            ][: photo_search.MAX_PAGE_IMAGES]
        )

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
    @pytest.mark.parametrize(
        ("headers", "body"),
        [
            ({"content-type": "text/html"}, b"x" * (photo_search.MAX_PAGE_BYTES + 1)),
            (
                {
                    "content-type": "text/html",
                    "content-length": str(photo_search.MAX_PAGE_BYTES + 1),
                },
                b"x",
            ),
            ({"content-type": "application/json"}, b"{}"),
        ],
    )
    async def test_oversize_or_non_html_pages_are_refused(self, monkeypatch, headers, body):
        _mock_http(monkeypatch, lambda request: httpx.Response(200, headers=headers, content=body))

        with pytest.raises(DownloadRefused):
            await fetch_page("https://shop.example.com/p")


def _jpeg_download():
    return (_jpeg(color=(20, 20, 200)), ".jpg")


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

    async def _search(self, db_session, monkeypatch, item, finder):
        monkeypatch.setattr(photo_search_job, "get_settings", _active_settings)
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
    async def test_a_match_is_stored_as_pending(self, db_session, test_user, monkeypatch):
        item = await self._item(db_session, test_user)
        paths = {
            "image_path": f"{test_user.id}/found.jpg",
            "medium_path": f"{test_user.id}/found_medium.jpg",
            "thumbnail_path": f"{test_user.id}/found_thumb.jpg",
            "image_hash": "abcd",
        }
        finder = AsyncMock(return_value=FoundPhoto(paths, "https://shop.example.com/p", "Tee", 0.9))

        result = await self._search(db_session, monkeypatch, item, finder)

        assert result["status"] == PhotoSuggestionStatus.pending
        (suggestion,) = await self._suggestions(db_session, item)
        assert suggestion.status == PhotoSuggestionStatus.pending
        assert suggestion.for_image_path == item.image_path
        assert suggestion.image_path == paths["image_path"]
        assert suggestion.source_url == "https://shop.example.com/p"
        assert suggestion.quality_issues == ["blurry"]
        assert "Acme" in finder.await_args.args[2]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "finder",
        [
            AsyncMock(return_value=None),
            AsyncMock(side_effect=PhotoSearchError("declined")),
            AsyncMock(side_effect=RuntimeError("api down")),
        ],
    )
    async def test_nothing_found_or_any_failure_is_recorded_as_failed(
        self, db_session, test_user, monkeypatch, finder
    ):
        item = await self._item(db_session, test_user)

        result = await self._search(db_session, monkeypatch, item, finder)

        assert result["status"] == PhotoSuggestionStatus.failed
        (suggestion,) = await self._suggestions(db_session, item)
        assert suggestion.status == PhotoSuggestionStatus.failed
        assert suggestion.image_path is None

        # The same photo is never searched twice.
        again = await self._search(db_session, monkeypatch, item, finder)
        assert again["status"] == "done"
        assert finder.await_count == 1

    @pytest.mark.asyncio
    async def test_a_replaced_photo_is_not_searched(self, db_session, test_user, monkeypatch):
        item = await self._item(db_session, test_user)
        finder = AsyncMock(return_value=None)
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


async def _pending_suggestion(db_session, user, *, extras=0, **item_fields):
    item = ClothingItem(
        user_id=user.id,
        type="t-shirt",
        image_path=f"{user.id}/mine.jpg",
        medium_path=f"{user.id}/mine_medium.jpg",
        thumbnail_path=f"{user.id}/mine_thumb.jpg",
        image_hash="1111222233334444",
        status=ItemStatus.ready,
        **item_fields,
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
        image_path=f"{user.id}/found.jpg",
        medium_path=f"{user.id}/found_medium.jpg",
        thumbnail_path=f"{user.id}/found_thumb.jpg",
        image_hash="aaaabbbbccccdddd",
        source_url="https://shop.example.com/p",
        product_name="Acme Logo Tee",
        quality_issues=["blurry"],
    )
    db_session.add(suggestion)
    await db_session.commit()
    return item, suggestion


class TestPhotoSuggestionApi:
    @pytest.mark.asyncio
    async def test_get_returns_the_pending_suggestion_with_signed_urls(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user)

        response = await client.get(
            f"/api/v1/items/{item.id}/photo-suggestion", headers=auth_headers
        )

        assert response.status_code == 200
        body = response.json()
        assert body["id"] == str(suggestion.id)
        assert body["source_url"] == "https://shop.example.com/p"
        assert body["product_name"] == "Acme Logo Tee"
        assert "sig=" in body["image_url"] and "sig=" in body["medium_url"]

    @pytest.mark.asyncio
    async def test_get_is_null_when_the_feature_is_off_or_nothing_pending(
        self, client: AsyncClient, auth_headers, test_user, db_session, monkeypatch
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user)
        off = _active_settings(photo_search_enabled=False)
        monkeypatch.setattr("app.api.photo_suggestions.get_settings", lambda: off)

        response = await client.get(
            f"/api/v1/items/{item.id}/photo-suggestion", headers=auth_headers
        )
        assert response.status_code == 200 and response.json() is None

        on = _active_settings()
        monkeypatch.setattr("app.api.photo_suggestions.get_settings", lambda: on)
        suggestion.status = PhotoSuggestionStatus.declined
        await db_session.commit()
        response = await client.get(
            f"/api/v1/items/{item.id}/photo-suggestion", headers=auth_headers
        )
        assert response.status_code == 200 and response.json() is None

    @pytest.mark.asyncio
    async def test_accept_swaps_in_the_found_photo_and_keeps_the_owners(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user, extras=1)

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["image_path"] == f"{test_user.id}/found.jpg"
        assert body["medium_path"] == f"{test_user.id}/found_medium.jpg"
        assert body["thumbnail_path"] == f"{test_user.id}/found_thumb.jpg"
        extras = [img["image_path"] for img in body["additional_images"]]
        assert extras == [f"{test_user.id}/extra0.jpg", f"{test_user.id}/mine.jpg"]

        await db_session.refresh(suggestion)
        await db_session.refresh(item)
        assert suggestion.status == PhotoSuggestionStatus.accepted
        assert suggestion.decided_at is not None
        assert item.image_hash == "aaaabbbbccccdddd"
        kept = await db_session.scalar(
            select(ItemImage).where(
                ItemImage.item_id == item.id, ItemImage.image_path == f"{test_user.id}/mine.jpg"
            )
        )
        assert kept.medium_path == f"{test_user.id}/mine_medium.jpg"
        assert kept.thumbnail_path == f"{test_user.id}/mine_thumb.jpg"

        again = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/accept", headers=auth_headers
        )
        assert again.status_code == 404
        assert again.json()["error_code"] == "PHOTO_SUGGESTION_NOT_FOUND"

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
    async def test_decline_keeps_the_photo_and_deletes_the_found_one(
        self, client: AsyncClient, auth_headers, test_user, db_session, photo_search_on
    ):
        item, suggestion = await _pending_suggestion(db_session, test_user)
        storage = ImageService()
        found = storage.get_image_path(suggestion.image_path)
        found.parent.mkdir(parents=True, exist_ok=True)
        found.write_bytes(_jpeg())

        response = await client.post(
            f"/api/v1/items/{item.id}/photo-suggestion/decline", headers=auth_headers
        )

        assert response.status_code == 204
        await db_session.refresh(suggestion)
        await db_session.refresh(item)
        assert suggestion.status == PhotoSuggestionStatus.declined
        assert suggestion.decided_at is not None
        assert item.image_path == f"{test_user.id}/mine.jpg"
        assert not found.exists()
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
        body = (await client.get(url, headers=headers)).json()
        assert body["image_url"] is None and body["medium_url"] is None
        assert (await client.post(f"{url}/accept", headers=headers)).status_code == 401

        with_images = await _create_key(client, auth_headers, ["items:read", "images:read"])
        headers = {"Authorization": f"Bearer {with_images['token']}"}
        assert "sig=" in (await client.get(url, headers=headers)).json()["image_url"]
