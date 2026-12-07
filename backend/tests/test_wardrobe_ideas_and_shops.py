"""Wardrobe gaps, phases 2 and 3: AI ideas and "find me one" shop search. Both only suggest;
nothing reaches the shopping list or a want until the owner chooses it."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.item import ClothingItem
from app.models.wardrobe_want import ShopSearchStatus, WantStatus, WardrobeWant
from app.services import shop_search
from app.services.photo_search import PhotoSearchError
from app.services.shop_search import (
    ShopProduct,
    article_page,
    article_product,
    find_products,
    parse_products,
    qr_article_page,
    tag_page,
    want_context,
)
from app.services.wardrobe_gaps import Gap
from app.services.wardrobe_review import ReviewFailed, parse_ideas, summarise
from app.utils.shop_countries import code_for, url_country
from app.workers import shop_search as shop_search_job
from app.workers.shop_search import find_want_products
from tests.test_photo_search import _active_settings, _client, _reply

BASE = "/api/v1/wardrobe-gaps"


def _want(title="Navy chinos", status=WantStatus.wanted, **fields) -> WardrobeWant:
    return WardrobeWant(
        id=uuid4(), title=title, status=status, created_at=datetime.now(UTC), **fields
    )


def _product(name="Slim chinos", url="https://shop.example.com/chinos", **fields) -> dict:
    return {
        "name": name,
        "shop": "shop.example.com",
        "url": url,
        "price": "£30",
        "reason": "Goes with your shirts",
        "image_path": None,
        "medium_path": None,
        "thumbnail_path": None,
        **fields,
    }


class TestIdeas:
    def test_ideas_are_cleaned_and_skip_what_is_on_the_list(self):
        data = {
            "ideas": [
                {"title": "Navy chinos", "type": "pants", "color": "navy", "reason": "x"},
                {"title": " White  trainers ", "type": "sneakers", "color": "white", "reason": ""},
                {"title": "Wool coat", "type": "spaceship", "color": "plaid-ish", "reason": "Warm"},
                {"title": "", "type": "", "color": "", "reason": ""},
            ]
        }
        ideas = parse_ideas(data, [_want("navy CHINOS")])
        assert [idea.title for idea in ideas] == ["White trainers", "Wool coat"]
        assert ideas[0].type == "sneakers" and ideas[0].reason is None
        assert ideas[1].type is None and ideas[1].color is None

    def test_a_reply_in_the_wrong_shape_fails(self):
        with pytest.raises(ReviewFailed):
            parse_ideas({"suggestions": []}, [])

    def test_the_summary_lists_the_wardrobe_gaps_and_list(self):
        items = [
            ClothingItem(type="t-shirt", primary_color="white", season=["summer"]),
            ClothingItem(type="t-shirt", primary_color="black"),
            ClothingItem(type="jeans", primary_color="blue", formality="casual"),
        ]
        wants = [_want("Navy chinos"), _want("Bow tie", status=WantStatus.dismissed)]
        text = summarise(items, "menswear", [Gap("fewForOccasion", {"count": 1})], wants)
        assert "- t-shirt: 2 (white x1, black x1)" in text
        assert "Season tags: summer x1" in text
        assert "fewForOccasion (count=1)" in text
        assert "Already on the shopping list: Navy chinos" in text
        assert "Ruled out by the owner: Bow tie" in text

    @pytest.mark.asyncio
    async def test_ideas_endpoint_suggests_and_stores_nothing(
        self, client: AsyncClient, auth_headers, db_session, test_user, monkeypatch
    ):
        idea = {"title": "Grey jumper", "type": "sweater", "color": "gray", "reason": "Layers"}
        reply = json.dumps({"ideas": [idea]})
        ai = MagicMock(generate_text=AsyncMock(return_value=reply))
        monkeypatch.setattr("app.api.wardrobe_gaps.require_internal_ai", lambda _: None)
        monkeypatch.setattr("app.api.wardrobe_gaps.get_ai_service", lambda: ai)

        response = await client.post(f"{BASE}/ideas", headers=auth_headers)

        assert response.status_code == 200
        assert response.json()["ideas"] == [idea]
        mine = select(WardrobeWant).where(WardrobeWant.user_id == test_user.id)
        assert (await db_session.scalars(mine)).all() == []

    @pytest.mark.asyncio
    async def test_ideas_need_ai_text(self, client: AsyncClient, auth_headers, monkeypatch):
        from app.services.ai_service import AIDisabledError

        def off(_):
            raise AIDisabledError("off")

        monkeypatch.setattr("app.api.wardrobe_gaps.require_internal_ai", off)
        response = await client.post(f"{BASE}/ideas", headers=auth_headers)
        assert response.status_code == 503
        assert response.json()["error_code"] == "AI_TEXT_DISABLED"


class TestShopSearchService:
    def test_an_inditex_tag_opens_the_brands_own_page(self):
        notes = "Article number: 3501 / 501/422\nSize: M"

        page = article_page("Pull&Bear", notes, "AE")

        assert page == "https://www.pullandbear.com/ae/x-l03501501?cS=422"
        assert article_page("Stradivarius top", "Article number: 6126/308/001", "AE") == (
            "https://www.stradivarius.com/ae/x-l06126308?colorId=001"
        )
        # Another brand, another kind of number, or no country: the search finds it instead.
        assert article_page("Bershka", notes, "AE") is None
        assert article_page("Pull&Bear", "Article number: 213106447", "AE") is None
        assert article_page("Pull&Bear", notes, None) is None

    def test_a_pull_and_bear_qr_address_is_read_as_its_article_number(self):
        qr = "https://www.pullandbear.com/qr/0723274240104"

        assert qr_article_page(qr, "AE") == "https://www.pullandbear.com/ae/x-l07232742?cS=401"
        assert qr_article_page("https://shop.example.com/qr/0723274240104", "AE") is None
        assert qr_article_page("https://www.pullandbear.com/ae/tee-l07232742", "AE") is None

    def test_the_brands_page_is_read_as_the_product(self):
        page = "https://www.pullandbear.com/ae/x-l03501501?cS=422"
        html = (
            '<meta property="og:title" content="Hood sweatshirt | Pull&amp;Bear UAE">'
            '<meta property="og:image" content="https://static.example.com/a.jpg?ts=1&amp;w=2">'
            '<meta property="og:url" content="https://www.pullandbear.com/ae/hood-l03501501">'
            '{"@type": "Offer", "price": "269", "priceCurrency": "AED"}'
        )

        product = article_product(html, page)

        assert product.name == "Hood sweatshirt"
        assert product.url == "https://www.pullandbear.com/ae/hood-l03501501?cS=422"
        assert (product.shop, product.price) == ("pullandbear.com", "269 AED")
        assert product.image_urls == ["https://static.example.com/a.jpg?ts=1&w=2"]
        # The shop's home page, shown when it does not sell the article.
        home = html.replace("hood-l03501501", "")
        assert article_product(home, page) is None

    def test_products_are_validated(self):
        data = {
            "products": [
                {
                    "name": "Slim chinos",
                    "shop": "",
                    "product_page_url": "https://www.shop.example.com/chinos",
                    "price": " £30 ",
                    "image_urls": ["https://cdn.example.com/a.jpg", "javascript:alert(1)"],
                    "reason": "Fits",
                },
                {
                    "name": "Same page again",
                    "shop": "Shop",
                    "product_page_url": "https://www.shop.example.com/chinos",
                    "price": "",
                    "image_urls": [],
                    "reason": "",
                },
                {
                    "name": "No page",
                    "shop": "Shop",
                    "product_page_url": "file:///etc/passwd",
                    "price": "",
                    "image_urls": [],
                    "reason": "",
                },
            ]
        }
        products = parse_products(data)
        assert len(products) == 1
        assert products[0].shop == "shop.example.com"
        assert products[0].price == "£30"
        assert products[0].image_urls == ["https://cdn.example.com/a.jpg"]

    def test_a_reply_in_the_wrong_shape_fails(self):
        with pytest.raises(PhotoSearchError):
            parse_products({"candidates": []})

    def test_the_sites_setting_is_cleaned(self):
        settings = _active_settings(
            shop_search_sites=" https://www.Next.co.uk/ , uniqlo.com,, next.co.uk"
        )
        assert settings.shop_search_domains == ("next.co.uk", "uniqlo.com")

    @pytest.mark.asyncio
    async def test_search_is_limited_to_the_listed_shops(self):
        client, create = _client(_reply({"products": []}))
        settings = _active_settings(shop_search_sites="next.co.uk, uniqlo.com")

        assert await find_products(client, settings, "- wanted: chinos") == []

        tools = create.await_args.kwargs["tools"]
        assert all(tool["allowed_domains"] == ["next.co.uk", "uniqlo.com"] for tool in tools)
        prompt = create.await_args.kwargs["messages"][0]["content"][0]["text"]
        assert "Search only these shops: next.co.uk, uniqlo.com." in prompt

    @pytest.mark.asyncio
    async def test_the_tags_qr_page_comes_first_and_its_site_is_allowed(self):
        page = "https://qr.brand.example/p/123"
        client, create = _client(_reply({"products": []}))
        settings = _active_settings(shop_search_sites="next.co.uk")

        await find_products(client, settings, "-", page)

        tools = create.await_args.kwargs["tools"]
        assert all(tool["allowed_domains"] == ["next.co.uk", "qr.brand.example"] for tool in tools)
        prompt = create.await_args.kwargs["messages"][0]["content"][0]["text"]
        assert f"The tag's QR code opens this product page: {page}" in prompt

    def test_the_tag_page_is_read_from_the_notes(self):
        notes = "Article number: 1\nProduct page from the tag's QR code: https://shop.example/p/1"
        assert tag_page(notes) == "https://shop.example/p/1"
        assert tag_page("Product page from the tag's QR code: javascript:alert(1)") is None
        assert tag_page(None) is None

    @pytest.mark.asyncio
    async def test_the_country_steers_the_search(self):
        client, create = _client(_reply({"products": []}))
        settings = _active_settings(shop_search_country="United Arab Emirates")

        await find_products(client, settings, "-")

        prompt = create.await_args.kwargs["messages"][0]["content"][0]["text"]
        assert "The owner shops in United Arab Emirates." in prompt
        assert "Never a store for another country" in prompt

    @pytest.mark.asyncio
    async def test_the_owners_shop_country_wins_and_other_countries_are_dropped(self):
        def found(url: str, store_country: str) -> dict:
            return {
                "name": "Top",
                "shop": "Shop",
                "product_page_url": url,
                "price": "",
                "image_urls": [],
                "reason": "",
                "store_country": store_country,
            }

        products = [
            found("https://www.marksandspencer.com/top", "GB"),
            found("https://www.next.co.uk/top", ""),
            found("https://www2.hm.com/en_gb/top", ""),
            found("https://www.zara.com/ae/en/top", "AE"),
            found("https://www.asos.com/top", ""),
        ]
        client, create = _client(_reply({"products": products}))
        settings = _active_settings(shop_search_sites="", shop_search_country="United Kingdom")

        result = await find_products(client, settings, "-", country_code="AE")

        assert [p.url for p in result] == [
            "https://www.zara.com/ae/en/top",
            "https://www.asos.com/top",
        ]
        prompt = create.await_args.kwargs["messages"][0]["content"][0]["text"]
        assert "The owner shops in United Arab Emirates." in prompt

    def test_a_shops_address_names_its_country(self):
        assert url_country("https://en-ae.6thstreet.com/p") == "AE"
        assert url_country("https://www.uniqlo.com/uk/en/p") == "GB"
        assert url_country("https://www.marksandspencer.ae/p") == "AE"
        assert url_country("https://www.example.com/en/p") is None
        assert code_for("United Arab Emirates") == code_for("ae") == "AE"

    @pytest.mark.asyncio
    async def test_without_sites_the_whole_web_is_searched(self):
        client, create = _client(_reply({"products": []}))
        await find_products(client, _active_settings(shop_search_sites=""), "-")
        assert all("allowed_domains" not in tool for tool in create.await_args.kwargs["tools"])

    def test_context_names_the_want_and_brands(self):
        want = _want("Navy chinos", type="pants", color="navy", notes="Slim fit")
        items = [ClothingItem(type="shirt", brand="Acme"), ClothingItem(type="jeans", brand="Acme")]
        context = want_context(want, "menswear", items)
        assert "- wanted: Navy chinos" in context
        assert "- owner's notes: Slim fit" in context
        assert "- clothing they wear: menswear" in context
        assert "- brands already in their wardrobe: Acme" in context


@pytest.fixture
def shops_on(monkeypatch):
    monkeypatch.setattr("app.api.wardrobe_gaps.get_settings", lambda: _active_settings())


@pytest.fixture
def queue(monkeypatch):
    redis = MagicMock(enqueue_job=AsyncMock(return_value=object()), aclose=AsyncMock())
    monkeypatch.setattr("app.api.wardrobe_gaps.create_pool", AsyncMock(return_value=redis))
    return redis


async def _stored_want(db_session, user, **fields) -> WardrobeWant:
    want = WardrobeWant(user_id=user.id, title="Navy chinos", status=WantStatus.wanted, **fields)
    db_session.add(want)
    await db_session.commit()
    await db_session.refresh(want)
    return want


class TestArticlePageRead:
    @pytest.mark.asyncio
    async def test_a_bot_check_page_is_read_again_through_the_browser(self, monkeypatch):
        page = "https://www.pullandbear.com/ae/x-l03501501?cS=422"
        product_page = (
            '<meta property="og:title" content="Hood sweatshirt | Pull&amp;Bear UAE">'
            '<meta property="og:url" content="https://www.pullandbear.com/ae/hood-l03501501">'
        )
        settings = _active_settings(browser_fetch_url="http://browser:8080")
        monkeypatch.setattr(shop_search, "get_settings", lambda: settings)
        monkeypatch.setattr(shop_search, "fetch_page", AsyncMock(return_value=("<html>", page)))
        browser = AsyncMock(return_value=product_page)
        monkeypatch.setattr(shop_search, "fetch_page_in_browser", browser)

        product = await shop_search.read_article_page(page)

        assert product.name == "Hood sweatshirt"
        browser.assert_awaited_once_with("http://browser:8080", page)


class TestShopSearchApi:
    @pytest.mark.asyncio
    async def test_find_needs_the_feature(
        self, client: AsyncClient, auth_headers, db_session, test_user, monkeypatch
    ):
        off = _active_settings(photo_search_enabled=False)
        monkeypatch.setattr("app.api.wardrobe_gaps.get_settings", lambda: off)
        want = await _stored_want(db_session, test_user)
        response = await client.post(f"{BASE}/wants/{want.id}/find", headers=auth_headers)
        assert response.status_code == 409
        assert response.json()["error_code"] == "SHOP_SEARCH_DISABLED"

    @pytest.mark.asyncio
    async def test_find_queues_a_search(
        self, client: AsyncClient, auth_headers, db_session, test_user, shops_on, queue
    ):
        want = await _stored_want(db_session, test_user)

        response = await client.post(f"{BASE}/wants/{want.id}/find", headers=auth_headers)

        assert response.status_code == 202
        assert response.json()["search_status"] == "searching"
        args = queue.enqueue_job.await_args
        assert args.args[:2] == ("find_want_products", str(want.id))
        again = await client.post(f"{BASE}/wants/{want.id}/find", headers=auth_headers)
        assert again.json()["error_code"] == "SHOP_SEARCH_RUNNING"

    @pytest.mark.asyncio
    async def test_a_stuck_search_shows_failed_and_can_restart(
        self, client: AsyncClient, auth_headers, db_session, test_user, shops_on, queue
    ):
        long_ago = datetime.now(UTC) - timedelta(hours=1)
        want = await _stored_want(
            db_session, test_user, search_status="searching", search_started_at=long_ago
        )
        body = (await client.get(BASE, headers=auth_headers)).json()
        assert body["wants"][0]["search_status"] == "failed"
        response = await client.post(f"{BASE}/wants/{want.id}/find", headers=auth_headers)
        assert response.status_code == 202

    @pytest.mark.asyncio
    async def test_choosing_keeps_one_product_and_clears_the_rest(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        results = [
            _product("A", "https://a.example.com/p"),
            _product("B", "https://b.example.com/p"),
        ]
        want = await _stored_want(
            db_session, test_user, search_status="found", search_results=results
        )
        listed = (await client.get(BASE, headers=auth_headers)).json()["wants"][0]
        assert [p["name"] for p in listed["search_results"]] == ["A", "B"]

        response = await client.post(
            f"{BASE}/wants/{want.id}/choose", json={"index": 1}, headers=auth_headers
        )

        assert response.status_code == 200
        body = response.json()
        assert body["product"]["name"] == "B"
        assert body["product"]["price"] == "£30"
        assert body["search_results"] == [] and body["search_status"] is None
        gone = await client.post(
            f"{BASE}/wants/{want.id}/choose", json={"index": 0}, headers=auth_headers
        )
        assert gone.status_code == 404

    @pytest.mark.asyncio
    async def test_none_of_these_clears_the_results(
        self, client: AsyncClient, auth_headers, db_session, test_user
    ):
        want = await _stored_want(
            db_session, test_user, search_status="found", search_results=[_product()]
        )
        response = await client.delete(f"{BASE}/wants/{want.id}/results", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["search_results"] == []
        assert response.json()["search_status"] is None


class TestShopSearchJob:
    async def _run(self, db_session, want, monkeypatch, found):
        monkeypatch.setattr(shop_search_job, "get_settings", _active_settings)
        monkeypatch.setattr(shop_search_job, "find_products", AsyncMock(side_effect=[found]))
        monkeypatch.setattr(shop_search_job, "store_photo", AsyncMock())
        with (
            patch("app.workers.shop_search.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            return await find_want_products({}, str(want.id), want.search_started_at.isoformat())

    @pytest.mark.asyncio
    async def test_found_products_wait_for_the_owner(self, db_session, test_user, monkeypatch):
        started = datetime.now(UTC)
        want = await _stored_want(
            db_session, test_user, search_status="searching", search_started_at=started
        )
        product = ShopProduct("Slim chinos", "Shop", "https://shop.example.com/c", "£30", None, [])

        result = await self._run(db_session, want, monkeypatch, [product])

        assert result["status"] == ShopSearchStatus.found
        await db_session.refresh(want)
        assert want.search_results[0]["name"] == "Slim chinos"
        assert "image_urls" not in want.search_results[0]
        assert want.product is None and want.status == WantStatus.wanted

    @pytest.mark.asyncio
    async def test_the_tags_own_page_needs_no_search(self, db_session, test_user, monkeypatch):
        want = await _stored_want(
            db_session, test_user, search_status="searching", search_started_at=datetime.now(UTC)
        )
        page = "https://www.pullandbear.com/ae/x-l03501501?cS=422"
        product = ShopProduct("Hood sweatshirt", "pullandbear.com", page, None, None, [])
        monkeypatch.setattr(shop_search_job, "article_page", lambda *_: page)
        read = AsyncMock(return_value=product)
        monkeypatch.setattr(shop_search_job, "read_article_page", read)

        result = await self._run(db_session, want, monkeypatch, [])

        assert result["status"] == ShopSearchStatus.found
        read.assert_awaited_once_with(page)
        shop_search_job.find_products.assert_not_awaited()
        await db_session.refresh(want)
        assert want.search_results[0]["url"] == page

    @pytest.mark.asyncio
    async def test_a_search_the_owner_cleared_is_dropped(self, db_session, test_user, monkeypatch):
        started = datetime.now(UTC)
        want = await _stored_want(
            db_session, test_user, search_status="searching", search_started_at=started
        )
        want_id = want.id
        # The owner pressed "None of these" while it ran.
        product = ShopProduct("Slim chinos", "Shop", "https://shop.example.com/c", None, None, [])
        monkeypatch.setattr(shop_search_job, "get_settings", _active_settings)

        async def finder(*_):
            want.search_status = None
            await db_session.commit()
            return [product]

        monkeypatch.setattr(shop_search_job, "find_products", finder)
        monkeypatch.setattr(shop_search_job, "store_photo", AsyncMock())
        with (
            patch("app.workers.shop_search.get_db_session", return_value=db_session),
            patch.object(db_session, "close", new_callable=AsyncMock),
        ):
            result = await find_want_products({}, str(want_id), started.isoformat())

        assert result["status"] == "dropped"
        await db_session.refresh(want)
        assert want.search_results is None

    @pytest.mark.asyncio
    async def test_nothing_found_is_failed(self, db_session, test_user, monkeypatch):
        want = await _stored_want(
            db_session, test_user, search_status="searching", search_started_at=datetime.now(UTC)
        )
        result = await self._run(db_session, want, monkeypatch, [])
        assert result["status"] == ShopSearchStatus.failed
