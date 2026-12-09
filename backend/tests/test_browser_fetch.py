"""Shop pages that refuse plain requests: the browser-fetch service, the app's fallback to it,
the tag's colour on the product page, and checking found photos against a tag-only photo."""

import base64
import html
import json
import os
import threading
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.services import photo_search
from app.services.image_service import ImageService
from app.services.photo_search import (
    TAG_PHOTO_NOTE,
    DownloadRefused,
    colour_variant_url,
    download_image,
    fetch_page,
    find_clearer_photo,
    inditex_detail_url,
    inditex_gallery,
)
from app.workers.photo_search import photo_is_tag
from browser_fetch import server
from tests.test_photo_search import (
    _active_settings,
    _client,
    _distinct_downloads,
    _photo,
    _reply,
    _verdict,
)

SHOP_PAGE = "https://www.shop.example.com/ae/hoodie-l07558309"
BROWSER = "http://browser-fetch:8200"


class TestService:
    def test_plain_web_urls_only(self):
        assert server.check_url(SHOP_PAGE) == SHOP_PAGE
        for bad in ["", "file:///etc/passwd", "javascript:alert(1)", "http://u:p@x.com/", 42]:
            with pytest.raises(server.FetchError):
                server.check_url(bad)

    def test_chromium_reads_the_page_as_a_desktop_chrome_of_its_own_version(self):
        major = server.chrome_major("Chromium 131.0.6778.85 built on Debian")
        command = server.build_command(SHOP_PAGE, "/tmp/p", server.user_agent(major))

        assert major == "131"
        assert "Chrome/131.0.0.0" in next(c for c in command if c.startswith("--user-agent="))
        assert "--headless=new" in command
        assert "--disable-blink-features=AutomationControlled" in command
        assert "--user-data-dir=/tmp/p" in command
        assert command[-2:] == ["--dump-dom", SHOP_PAGE]

    def test_the_stacks_own_containers_never_resolve(self):
        rules = server.resolver_rules("backend, postgres,wardrobe_*")

        assert rules == "MAP backend ~NOTFOUND, MAP postgres ~NOTFOUND, MAP wardrobe_* ~NOTFOUND"


def _mock(monkeypatch, shop_status, browser=None, addresses=("93.184.216.34",)):
    """The shop answers shop_status; the browser service answers browser (a Response or an
    exception), and every request it gets is recorded."""
    calls = []

    def handler(request):
        if request.url.host == "browser-fetch":
            calls.append(json.loads(request.content))
            if isinstance(browser, Exception):
                raise browser
            return browser
        return httpx.Response(shop_status, headers={"content-type": "text/html"}, text="shop")

    async def _resolve(host, port):
        return list(addresses)

    real = httpx.AsyncClient
    monkeypatch.setattr(photo_search, "_resolve", _resolve)
    monkeypatch.setattr(
        photo_search,
        "_http_client",
        lambda: real(transport=httpx.MockTransport(handler), follow_redirects=False),
    )
    monkeypatch.setattr(
        photo_search.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )
    return calls


def _browser_on(monkeypatch, url=BROWSER):
    monkeypatch.setattr(
        photo_search, "get_settings", lambda: _active_settings(browser_fetch_url=url)
    )


class TestFetchPageFallback:
    @pytest.mark.asyncio
    async def test_a_refused_page_is_read_through_the_browser(self, monkeypatch):
        _browser_on(monkeypatch)
        calls = _mock(monkeypatch, 403, httpx.Response(200, json={"html": "<html>page</html>"}))

        html, final_url = await fetch_page(SHOP_PAGE)

        assert (html, final_url) == ("<html>page</html>", SHOP_PAGE)
        assert calls == [{"url": SHOP_PAGE, "timeout": photo_search.BROWSER_FETCH_SECONDS}]

    @pytest.mark.asyncio
    async def test_any_failed_read_goes_to_the_browser_at_once(self, monkeypatch):
        _browser_on(monkeypatch)
        calls = _mock(monkeypatch, 404, httpx.Response(200, json={"html": "<html>page</html>"}))

        html, _ = await fetch_page(SHOP_PAGE)

        assert html == "<html>page</html>"
        assert calls == [{"url": SHOP_PAGE, "timeout": photo_search.BROWSER_FETCH_SECONDS}]

    @pytest.mark.asyncio
    async def test_without_the_service_a_refusal_stays_a_refusal(self, monkeypatch):
        _browser_on(monkeypatch, url="")
        calls = _mock(monkeypatch, 403, httpx.Response(200, json={"html": "x"}))

        with pytest.raises(DownloadRefused, match="HTTP 403"):
            await fetch_page(SHOP_PAGE)
        assert calls == []

    @pytest.mark.asyncio
    async def test_a_private_address_never_reaches_the_browser(self, monkeypatch):
        _browser_on(monkeypatch)
        calls = _mock(
            monkeypatch, 403, httpx.Response(200, json={"html": "x"}), addresses=("10.0.0.5",)
        )

        with pytest.raises(DownloadRefused, match="not a public address"):
            await fetch_page(SHOP_PAGE)
        assert calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "browser",
        [
            httpx.ConnectError("refused"),
            httpx.Response(504, json={"error": "the page took too long"}),
            httpx.Response(200, json={"html": "  "}),
        ],
    )
    async def test_a_browser_failure_is_a_refusal(self, monkeypatch, browser):
        _browser_on(monkeypatch)
        _mock(monkeypatch, 429, browser)

        with pytest.raises(DownloadRefused, match="browser-fetch"):
            await fetch_page(SHOP_PAGE)


PHOTO = "https://images.shop.example.com/products/hoodie/1-black"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _photo_mock(monkeypatch, photo_status, browser):
    """The image host answers photo_status (a JPEG on 200); the browser answers browser."""
    calls = []

    def handler(request):
        if request.url.host == "browser-fetch":
            calls.append((request.url.path, json.loads(request.content)))
            if isinstance(browser, Exception):
                raise browser
            return browser
        if photo_status == 200:
            return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=b"jpeg")
        return httpx.Response(photo_status, headers={"content-type": "text/html"}, text="no")

    async def _resolve(host, port):
        return ["93.184.216.34"]

    real = httpx.AsyncClient
    monkeypatch.setattr(photo_search, "_resolve", _resolve)
    monkeypatch.setattr(
        photo_search,
        "_http_client",
        lambda: real(transport=httpx.MockTransport(handler), follow_redirects=False),
    )
    monkeypatch.setattr(
        photo_search.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )
    return calls


def _browser_photo(content_type="image/png", data=PNG):
    return httpx.Response(
        200, json={"data": base64.b64encode(data).decode(), "content_type": content_type}
    )


class TestDownloadImageFallback:
    @pytest.mark.asyncio
    async def test_the_plain_download_goes_first_and_alone_when_it_works(self, monkeypatch):
        _browser_on(monkeypatch)
        calls = _photo_mock(monkeypatch, 200, _browser_photo())

        assert await download_image(PHOTO) == (b"jpeg", ".jpg")
        assert calls == []

    @pytest.mark.asyncio
    async def test_a_refused_photo_is_downloaded_through_the_browser(self, monkeypatch):
        _browser_on(monkeypatch)
        calls = _photo_mock(monkeypatch, 403, _browser_photo())

        assert await download_image(PHOTO) == (PNG, ".png")
        assert calls == [("/image", {"url": PHOTO, "timeout": photo_search.BROWSER_IMAGE_SECONDS})]

    @pytest.mark.asyncio
    async def test_without_the_service_a_refused_photo_stays_refused(self, monkeypatch):
        _browser_on(monkeypatch, url="")
        calls = _photo_mock(monkeypatch, 403, _browser_photo())

        with pytest.raises(DownloadRefused):
            await download_image(PHOTO)
        assert calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "browser",
        [
            httpx.ConnectError("refused"),
            httpx.Response(502, json={"error": "the photo answered 403"}),
            _browser_photo(content_type="text/html"),
            _browser_photo(data=b""),
            httpx.Response(200, json={"data": "not base64!", "content_type": "image/png"}),
        ],
    )
    async def test_a_browser_failure_is_a_refusal(self, monkeypatch, browser):
        _browser_on(monkeypatch)
        _photo_mock(monkeypatch, 403, browser)

        with pytest.raises(DownloadRefused, match="browser-fetch"):
            await download_image(PHOTO)


class TestDevToolsPipe:
    def test_answers_are_matched_by_id_and_events_skipped(self):
        to_chrome_r, to_chrome_w = os.pipe()
        from_chrome_r, from_chrome_w = os.pipe()

        def chrome():
            sent = os.read(to_chrome_r, 65536).split(b"\0")[0]
            request = json.loads(sent)
            os.write(from_chrome_w, json.dumps({"method": "Page.loadEventFired"}).encode() + b"\0")
            reply = {"id": request["id"], "result": {"targetId": "t1"}}
            os.write(from_chrome_w, json.dumps(reply).encode() + b"\0")

        thread = threading.Thread(target=chrome)
        thread.start()
        tools = server.DevTools(to_chrome_w, from_chrome_r, deadline=server.time.monotonic() + 5)
        try:
            assert tools.call("Target.createTarget", {"url": "about:blank"}) == {"targetId": "t1"}
        finally:
            thread.join()
            for fd in (to_chrome_r, to_chrome_w, from_chrome_r, from_chrome_w):
                os.close(fd)

    def test_a_silent_browser_times_out(self):
        to_chrome_r, to_chrome_w = os.pipe()
        from_chrome_r, from_chrome_w = os.pipe()
        tools = server.DevTools(to_chrome_w, from_chrome_r, deadline=server.time.monotonic() + 0.2)
        try:
            with pytest.raises(server.FetchError, match="too long"):
                tools.call("Page.navigate", {"url": PHOTO})
        finally:
            for fd in (to_chrome_r, to_chrome_w, from_chrome_r, from_chrome_w):
                os.close(fd)

    def test_the_photo_is_asked_for_only_in_formats_the_app_opens(self):
        assert "Accept: 'image/webp,image/jpeg,image/png'" in server.READ_IMAGE
        assert "jxl" not in server.READ_IMAGE
        assert set(server.IMAGE_TYPES) == {"image/jpeg", "image/png", "image/webp"}

    def test_image_mode_drives_chromium_over_the_pipe_not_dump_dom(self):
        command = server.image_command("/tmp/p", server.user_agent("131"))

        assert "--remote-debugging-pipe" in command
        assert "--dump-dom" not in command
        assert not any("virtual-time" in c for c in command)
        assert "--user-data-dir=/tmp/p" in command


class TestColourVariant:
    @pytest.mark.parametrize(
        ("url", "article", "expected"),
        [
            (
                "https://www.pullandbear.com/ae/hoodie-l07558309",
                "7558/309/898",
                "https://www.pullandbear.com/ae/hoodie-l07558309?cS=898",
            ),
            (
                "https://www.pullandbear.com/ae/hoodie-l07558309?cS=803&x=1",
                " 7558 / 309 / 898 ",
                "https://www.pullandbear.com/ae/hoodie-l07558309?x=1&cS=898",
            ),
            # Not an Inditex article, or a shop whose colour parameter is not known: unchanged.
            ("https://www.pullandbear.com/ae/hoodie-l07558309", "0912345001", None),
            ("https://www.pullandbear.com/ae/hoodie-l07558309", None, None),
            ("https://www.shop.example.com/hoodie", "7558/309/898", None),
            ("https://notpullandbear.com/hoodie", "7558/309/898", None),
            (
                "https://www.stradivarius.com/gb/cardigan-l05025430?pelement=1&colorId=001",
                "5025/430/550",
                "https://www.stradivarius.com/gb/cardigan-l05025430?pelement=1&colorId=550",
            ),
            (
                "https://www.lefties.com/ae/blouse-c1030267513p748900913.html",
                "5902/322/406",
                "https://www.lefties.com/ae/blouse-c1030267513p748900913.html?colorId=406",
            ),
        ],
    )
    def test_the_page_opens_on_the_tags_colour(self, url, article, expected):
        assert colour_variant_url(url, article) == (expected or url)


class TestTagOnlySearch:
    @pytest.mark.asyncio
    async def test_reads_the_tags_colour_and_checks_photos_against_what_the_tag_says(
        self, monkeypatch, tmp_path
    ):
        images = ImageService(storage_path=str(tmp_path))
        tag_paths = await images.process_and_store(uuid4(), _photo(1), "tag.jpg")
        candidate = {
            "product_name": "Hoodie with zipper",
            "product_page_url": "https://www.pullandbear.com/ae/hoodie-l07558309",
            "image_urls": [],
            "confidence": 0.85,
        }
        client, create = _client(
            _reply({"candidates": [candidate]}), _reply(_verdict("front", 0.95))
        )
        page = AsyncMock(
            return_value=(
                '<meta property="og:image" content="https://static.example.net/07558309898.jpg">',
                "https://www.pullandbear.com/ae/hoodie-l07558309?cS=898",
            )
        )
        monkeypatch.setattr(photo_search, "fetch_page", page)
        monkeypatch.setattr(
            photo_search, "download_image", AsyncMock(side_effect=_distinct_downloads())
        )
        monkeypatch.setattr(photo_search, "get_settings", _active_settings)

        found = await find_clearer_photo(
            uuid4(),
            images.get_image_path(tag_paths["image_path"]),
            "- brand: Pull&Bear",
            article_number="7558/309/898",
            owner_photo_is_tag=True,
            client=client,
            image_service=images,
        )

        page.assert_awaited_once_with("https://www.pullandbear.com/ae/hoodie-l07558309?cS=898")
        assert [p.source_url for p in found] == [
            "https://www.pullandbear.com/ae/hoodie-l07558309?cS=898"
        ]
        texts = [
            b["text"] for b in create.await_args.kwargs["messages"][0]["content"] if "text" in b
        ]
        assert texts[0] == TAG_PHOTO_NOTE
        assert "'Hoodie with zipper'" in texts[1] and "cS=898" in texts[1]

    @pytest.mark.asyncio
    async def test_an_ordinary_photo_gets_the_ordinary_check(self, monkeypatch, tmp_path):
        images = ImageService(storage_path=str(tmp_path))
        owner = await images.process_and_store(uuid4(), _photo(1), "owner.jpg")
        candidate = {
            "product_name": "Tee",
            "product_page_url": "https://shop.example.com/tee",
            "image_urls": ["https://cdn.example.com/tee.jpg"],
            "confidence": 0.9,
        }
        client, create = _client(
            _reply({"candidates": [candidate]}), _reply(_verdict("front", 0.95))
        )
        monkeypatch.setattr(
            photo_search, "fetch_page", AsyncMock(side_effect=DownloadRefused("no page"))
        )
        monkeypatch.setattr(
            photo_search, "download_image", AsyncMock(side_effect=_distinct_downloads())
        )
        monkeypatch.setattr(photo_search, "get_settings", _active_settings)

        await find_clearer_photo(
            uuid4(),
            images.get_image_path(owner["image_path"]),
            "- brand: Acme",
            client=client,
            image_service=images,
        )

        texts = [
            b["text"] for b in create.await_args.kwargs["messages"][0]["content"] if "text" in b
        ]
        assert texts[:2] == ["Photo A (the owner's photo):", "Photo B (found online):"]


class TestPhotoIsTag:
    def test_the_item_photo_made_from_the_tag_upload_is_the_tag(self, tmp_path):
        tag = tmp_path / "tag.jpg"
        tag.write_bytes(_photo(7))
        same = tmp_path / "item.jpg"
        same.write_bytes(_photo(7))
        other = tmp_path / "other.jpg"
        other.write_bytes(_photo(8))
        images = ImageService(storage_path=str(tmp_path))

        assert photo_is_tag(images, tag, other, same)
        assert not photo_is_tag(images, tag, other)
        assert not photo_is_tag(images, None, same)
        assert not photo_is_tag(images, tag, tmp_path / "missing.jpg")


CHALLENGE = (
    '<html><head><meta http-equiv="refresh" content="5; URL=\'/p?bm-verify=x\'"></head></html>'
)
PRODUCT = '<meta property="og:image" content="https://static.example.net/hoodie-898.jpg">'


class TestFailedReadThenNoPhotos:
    @pytest.mark.asyncio
    async def test_a_page_already_read_in_the_browser_is_not_read_again(self, monkeypatch):
        _browser_on(monkeypatch)
        calls = _mock(monkeypatch, 404, httpx.Response(200, json={"html": "<html>gone</html>"}))
        candidate = photo_search.Candidate("Hoodie", SHOP_PAGE, [], 0.9)

        urls = [u async for u in photo_search.candidate_image_urls(candidate)]

        assert urls == []
        assert len(calls) == 1


class TestNotFoundPage:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "title", ["404 Not Found", "Page not found – AYBL", "Error 404 | Shop", "Sorry, not found"]
    )
    async def test_a_shops_not_found_page_is_no_page(self, monkeypatch, title):
        _browser_on(monkeypatch)
        page = f"<html><head><title>{title}</title></head><body>banner</body></html>"
        _mock(monkeypatch, 404, httpx.Response(200, json={"html": page}))

        with pytest.raises(DownloadRefused, match="does not exist"):
            await fetch_page(SHOP_PAGE)

    @pytest.mark.asyncio
    async def test_a_product_called_404_is_still_read(self, monkeypatch):
        _browser_on(monkeypatch)
        page = "<html><head><title>Joggers 4040 - Red Wine</title></head></html>"
        _mock(monkeypatch, 403, httpx.Response(200, json={"html": page}))

        html, _ = await fetch_page(SHOP_PAGE)

        assert html == page


class TestPageWithoutPhotos:
    async def _urls(self, monkeypatch, plain_html, browser_url=BROWSER):
        monkeypatch.setattr(
            photo_search, "fetch_page", AsyncMock(return_value=(plain_html, SHOP_PAGE))
        )
        browser = AsyncMock(return_value=PRODUCT)
        monkeypatch.setattr(photo_search, "fetch_page_in_browser", browser)
        _browser_on(monkeypatch, url=browser_url)
        candidate = photo_search.Candidate("Hoodie", SHOP_PAGE, [], 0.9)
        return [u async for u in photo_search.candidate_image_urls(candidate)], browser

    @pytest.mark.asyncio
    async def test_a_bot_check_page_is_read_again_through_the_browser(self, monkeypatch):
        urls, browser = await self._urls(monkeypatch, CHALLENGE)

        assert urls == ["https://static.example.net/hoodie-898.jpg"]
        browser.assert_awaited_once_with(BROWSER, SHOP_PAGE)

    @pytest.mark.asyncio
    async def test_a_page_with_photos_does_not_use_the_browser(self, monkeypatch):
        urls, browser = await self._urls(monkeypatch, PRODUCT)

        assert urls == ["https://static.example.net/hoodie-898.jpg"]
        browser.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_without_the_service_a_page_without_photos_gives_none(self, monkeypatch):
        urls, browser = await self._urls(monkeypatch, CHALLENGE, browser_url="")

        assert urls == []
        browser.assert_not_awaited()


PB_PAGE = "https://www.pullandbear.com/ae/hoodie-l07558309?cS=898"
PB_IDS = "inditex.iStoreId = 25009531;\ninditex.iLangId = -1;\ninditex.iCatalogId = 20309459;\n"
PB_PRODUCT = "inditex.iProductId = 749635042;"
PB_FEED_URL = (
    "https://www.pullandbear.com/itxrest/2/catalog/store/25009531/20309459/category/0/"
    "product/749635042/detail?languageId=-1&appId=1"
)


def _media(media_id, name, clazz=1):
    url = f"https://static.example.net/assets/{media_id}/{name}.jpg"
    return {"idMedia": media_id, "clazz": clazz, "extraInfo": {"url": url}}


def _colour(code, medias, gallery):
    return {
        "colorCode": code,
        "xmediaItems": [{"medias": medias}],
        "xmediaLocations": [{"set": 0, "locations": [{"location": 0, "mediaLocations": gallery}]}],
    }


def _feed(*colours):
    """The product detail feed as Chromium shows it: the JSON in a <pre>, HTML-escaped."""
    text = json.dumps({"id": 1, "detail": {"xmedia": list(colours)}})
    return f"<html><body><pre>{html.escape(text)}</pre></body></html>"


FEED = _feed(
    _colour("803", [_media("a", "803-M")], ["a"]),
    _colour(
        "898",
        [
            _media("s", "COLOR_898", clazz=2),
            _media("k", "898-K1"),
            _media("b", "898-A2M"),
            _media("m", "898-M"),
        ],
        ["m", "b", "s"],
    ),
)


class TestInditexGallery:
    def test_the_feed_is_found_from_the_ids_the_page_names(self):
        assert inditex_detail_url(PB_IDS + PB_PRODUCT, PB_PAGE) == PB_FEED_URL
        assert inditex_detail_url(PB_IDS, PB_PAGE) is None
        assert inditex_detail_url(PB_IDS + PB_PRODUCT, SHOP_PAGE) is None

    def test_the_tags_colour_in_the_gallerys_order_without_the_swatch(self):
        names = [u.rsplit("/", 1)[-1] for u in inditex_gallery(FEED, "898")]

        assert names == ["898-M.jpg", "898-A2M.jpg"]

    def test_an_unknown_colour_gets_the_first_and_a_bad_feed_gets_none(self):
        assert inditex_gallery(FEED, None) == ["https://static.example.net/assets/a/803-M.jpg"]
        assert inditex_gallery("<html>blocked</html>", "898") == []
        assert inditex_gallery(_feed(), "898") == []

    @pytest.mark.asyncio
    async def test_the_gallery_comes_before_the_pages_own_photo(self, monkeypatch):
        page = PRODUCT + f"<script>{PB_IDS}{PB_PRODUCT}</script>"
        monkeypatch.setattr(photo_search, "fetch_page", AsyncMock(return_value=(page, PB_PAGE)))
        browser = AsyncMock(return_value=FEED)
        monkeypatch.setattr(photo_search, "fetch_page_in_browser", browser)
        _browser_on(monkeypatch)
        candidate = photo_search.Candidate("Hoodie", PB_PAGE, [], 0.9)

        urls = [u async for u in photo_search.candidate_image_urls(candidate)]

        browser.assert_awaited_once_with(BROWSER, PB_FEED_URL)
        assert [u.rsplit("/", 1)[-1] for u in urls] == [
            "898-M.jpg",
            "898-A2M.jpg",
            "hoodie-898.jpg",
        ]

    @pytest.mark.asyncio
    async def test_without_the_feed_the_pages_own_photo_is_still_used(self, monkeypatch):
        page = PRODUCT + f"<script>{PB_IDS}{PB_PRODUCT}</script>"
        monkeypatch.setattr(photo_search, "fetch_page", AsyncMock(return_value=(page, PB_PAGE)))
        monkeypatch.setattr(
            photo_search, "fetch_page_in_browser", AsyncMock(side_effect=DownloadRefused("no"))
        )
        _browser_on(monkeypatch)
        candidate = photo_search.Candidate("Hoodie", PB_PAGE, [], 0.9)

        urls = [u async for u in photo_search.candidate_image_urls(candidate)]

        assert urls == ["https://static.example.net/hoodie-898.jpg"]

    def test_photos_kept_on_the_bundle_entries_are_found_too(self):
        # Stradivarius and Lefties: the product's own detail has no photos, its bundle does.
        bundled = json.loads(
            html.unescape(FEED[len("<html><body><pre>") : -len("</pre></body></html>")])
        )
        product = {
            "detail": {"xmedia": []},
            "bundleProductSummaries": [{"detail": bundled["detail"]}],
        }
        page = f"<pre>{html.escape(json.dumps(product))}</pre>"

        names = [u.rsplit("/", 1)[-1] for u in inditex_gallery(page, "898")]

        assert names == ["898-M.jpg", "898-A2M.jpg"]

    def test_the_other_inditex_shops_are_read_the_same_way(self):
        page = PB_IDS + PB_PRODUCT
        for shop in ("www.stradivarius.com", "www.lefties.com"):
            url = inditex_detail_url(page, f"https://{shop}/gb/top-l05025430?colorId=550")
            assert url == PB_FEED_URL.replace("www.pullandbear.com", shop)
