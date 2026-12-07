"""Photos found straight from a brand's item number, and product links from order emails."""

from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from app.services import photo_search
from app.services.image_service import ImageService
from app.services.photo_search import (
    DownloadRefused,
    find_clearer_photo,
    item_number_candidate,
    resolve_link,
)
from tests.test_photo_search import (
    _active_settings,
    _client,
    _distinct_downloads,
    _gallery,
    _mock_http,
    _photo,
    _reply,
    _verdict,
)

NEXT_CDN = "https://xcdn.next.co.uk/Common/Items/Default/Default/ItemImages/3_4Ratio/Product/Lge/"


@pytest.mark.parametrize(
    ("brand", "number", "first_image"),
    [
        ("Next", "H29891", f"{NEXT_CDN}H29891s.jpg"),
        ("NEXT", "380-091", f"{NEXT_CDN}380091s.jpg"),
        ("next", "b04956", f"{NEXT_CDN}B04956s.jpg"),
    ],
)
def test_a_next_item_number_gives_its_photos(brand, number, first_image):
    candidate = item_number_candidate(brand, number)

    assert candidate is not None and candidate.exact
    assert candidate.image_urls[0] == first_image
    assert candidate.image_urls[1].endswith("s2.jpg")
    assert candidate.product_page_url.startswith("https://www.next.co.uk/search?w=")


@pytest.mark.parametrize(
    ("brand", "number"),
    [("Next", None), ("Next", "Blue Jacket"), ("Nextlevel", "H29891"), ("Zara", "H29891")],
)
def test_no_item_number_photos_without_a_number_or_for_other_brands(brand, number):
    assert item_number_candidate(brand, number) is None


@pytest.mark.asyncio
async def test_item_number_photos_are_kept_without_a_web_search(monkeypatch, tmp_path):
    owner = ImageService(storage_path=str(tmp_path))
    owner_paths = await owner.process_and_store(uuid4(), _photo(1), "owner.jpg")
    # The check of the first photo cannot match a stand-in photo; it still names the view.
    client, create = _client(
        _reply(_verdict("worn_front", 0.3, same_item=False)), _reply(_gallery("back"))
    )
    downloads = _distinct_downloads()

    def download(url):
        # Next has two photos of this item; s3.jpg and on are missing.
        if url.endswith(("s.jpg", "s2.jpg")):
            return downloads(url)
        raise DownloadRefused("HTTP 404")

    fetch = AsyncMock(side_effect=download)
    monkeypatch.setattr(photo_search, "download_image", fetch)
    page = AsyncMock(side_effect=DownloadRefused("Next refuses robots"))
    monkeypatch.setattr(photo_search, "fetch_page", page)
    monkeypatch.setattr(photo_search, "get_settings", _active_settings)

    found = await find_clearer_photo(
        uuid4(),
        owner.get_image_path(owner_paths["image_path"]),
        "- brand: Next",
        brand="Next",
        article_number="H29891",
        client=client,
        image_service=owner,
    )

    assert sorted(p.view for p in found) == ["back", "worn_front"]
    assert {p.source_url for p in found} == {"https://www.next.co.uk/search?w=H29891"}
    assert max(p.confidence for p in found) == 1.0
    # Two checks, no web search, and the shop page is never read.
    assert create.await_count == 2
    page.assert_not_called()


def _redirects(chain: dict[str, str]):
    def handler(request):
        url = f"https://{request.headers['host']}{request.url.raw_path.decode()}"
        if url in chain:
            return httpx.Response(302, headers={"location": chain[url]})
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<html>")

    return handler


@pytest.mark.asyncio
async def test_a_tracking_link_is_followed_to_the_shop_page(monkeypatch):
    _mock_http(
        monkeypatch,
        _redirects(
            {
                "https://click.mail.shop.example/ls/click?u=1": "https://www.shop.example/r?x=2",
                "https://www.shop.example/r?x=2": (
                    "https://www.shop.example/style/st1/h29891?utm_source=email&colour=navy"
                ),
            }
        ),
    )

    url = await resolve_link("https://click.mail.shop.example/ls/click?u=1")

    assert url == "https://www.shop.example/style/st1/h29891?colour=navy"


@pytest.mark.asyncio
async def test_a_tracking_link_that_cannot_be_followed_is_dropped(monkeypatch):
    async def _resolve(host, port):
        return ["10.0.0.5"]

    _mock_http(monkeypatch, _redirects({}))
    monkeypatch.setattr(photo_search, "_resolve", _resolve)

    assert await resolve_link("https://click.mail.shop.example/ls/click?u=1") is None


@pytest.mark.asyncio
async def test_a_shop_page_that_refuses_robots_is_kept(monkeypatch):
    _mock_http(monkeypatch, lambda request: httpx.Response(403))

    url = await resolve_link("https://www.next.co.uk/style/st123/h29891")

    assert url == "https://www.next.co.uk/style/st123/h29891"
