"""Adding bought clothes through MCP without adding them twice."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.models.item import ClothingItem
from app.models.photo_suggestion import PhotoSearchHint, PhotoSuggestion
from app.services.item_service import ItemService
from app.services.photo_suggestion_service import LABEL_ONLY, RECEIPT_LINE
from tests.test_move_item import _family
from tests.test_photo_search import _active_settings

TEE = {
    "description": "Relaxed Fit Logo Tee",
    "brand": "Acme",
    "item_type": "t-shirt",
    "primary_color": "navy",
    "colour": "Navy",
    "size": "M",
    "price": "19.99",
    "product_url": "https://www.acme.example/p/logo-tee?utm=mail",
}
JEANS = {"description": "Straight Jeans", "brand": "Acme", "item_type": "jeans", "size": "32"}


@pytest.fixture(autouse=True)
def links_as_given(monkeypatch):
    """No network in these tests: a product link is taken as the shop's own page."""

    async def resolve(url):
        return url

    monkeypatch.setattr("app.mcp.tools.purchases.resolve_link", resolve)


@pytest.fixture
def search_off(monkeypatch):
    settings = MagicMock(photo_search_active=False)
    monkeypatch.setattr("app.mcp.tools.purchases.get_settings", lambda: settings)


@pytest.fixture
def search_on(monkeypatch):
    settings = _active_settings()
    monkeypatch.setattr("app.mcp.tools.purchases.get_settings", lambda: settings)
    redis = MagicMock(enqueue_job=AsyncMock(return_value=object()), aclose=AsyncMock())
    monkeypatch.setattr("app.api.photo_matching.create_pool", AsyncMock(return_value=redis))
    return redis


async def _items(db_session, user):
    user_id = getattr(user, "id", user)
    db_session.expire_all()
    return (
        await db_session.scalars(select(ClothingItem).where(ClothingItem.user_id == user_id))
    ).all()


@pytest.mark.asyncio
async def test_an_order_is_added_once(call_tool, test_user, db_session, search_off):
    args = {
        "lines": [TEE, JEANS],
        "shop": "Acme",
        "order_ref": "acme:1001",
        "purchase_date": "2026-11-30",
    }

    first = await call_tool("import_purchases", args)
    again = await call_tool("import_purchases", args)

    assert [r["status"] for r in first["results"]] == ["added", "added"]
    assert first["results"][0]["photos"] == "added_without_photo_search"
    assert [(r["status"], r["skipped"]) for r in again["results"]] == [
        ("already_imported", True),
        ("already_imported", True),
    ]
    items = await _items(db_session, test_user)
    assert len(items) == 2
    tee = next(i for i in items if i.type == "t-shirt")
    assert (tee.name, tee.brand, tee.primary_color) == ("Relaxed Fit Logo Tee", "Acme", "navy")
    assert str(tee.purchase_price) == "19.99"
    assert str(tee.purchase_date) == "2026-11-30"
    assert tee.tags["size"] == "M"
    assert tee.tags["order_ref"] == "acme:1001"


@pytest.mark.asyncio
async def test_an_item_owned_already_is_skipped_unless_forced(
    call_tool, make_item, test_user, db_session, search_off
):
    owned = await make_item(
        test_user, brand="ACME", name="relaxed fit logo tee", tags={}, type="t-shirt"
    )

    checked = await call_tool("check_purchases", {"lines": [TEE, JEANS]})
    assert [line["status"] for line in checked["lines"]] == ["owned", "new"]
    assert checked["lines"][0]["item"]["id"] == str(owned.id)
    assert checked["lines"][0]["matched_on"] == "brand_and_name"

    result = await call_tool("import_purchases", {"lines": [TEE]})
    assert result["results"][0]["skipped"] is True
    forced = await call_tool("import_purchases", {"lines": [{**TEE, "force_new": True}]})
    assert forced["results"][0]["status"] == "added"
    assert len(await _items(db_session, test_user)) == 2


@pytest.mark.asyncio
async def test_a_deleted_copy_is_reported_for_restore_not_added_again(
    call_tool, make_item, test_user, db_session, search_off
):
    deleted = await make_item(
        test_user, brand="ACME", name="relaxed fit logo tee", tags={}, type="t-shirt"
    )
    await ItemService(db_session).delete(deleted, test_user.id)
    await db_session.commit()

    checked = await call_tool("check_purchases", {"lines": [TEE]})
    assert checked["lines"][0]["status"] == "deleted"
    assert checked["lines"][0]["item"]["id"] == str(deleted.id)
    assert "restore_deleted_item" in checked["lines"][0]["note"]

    result = await call_tool("import_purchases", {"lines": [TEE]})
    assert result["results"][0]["status"] == "deleted"
    assert result["results"][0]["skipped"] is True
    assert await _items(db_session, test_user) == []


@pytest.mark.asyncio
async def test_a_product_link_or_article_number_finds_the_owned_item(
    call_tool, make_item, test_user, search_off
):
    by_link = await make_item(
        test_user, tags={"source_url": "http://acme.example/p/logo-tee/"}, name="My tee"
    )
    by_article = await make_item(test_user, tags={"article_number": "AC-123"}, name="Jeans")

    checked = await call_tool(
        "check_purchases",
        {"lines": [TEE, {**JEANS, "article_number": "ac 123"}]},
    )

    assert [
        (line["status"], line["matched_on"], line["item"]["id"]) for line in checked["lines"]
    ] == [
        ("owned", "product_url", str(by_link.id)),
        ("owned", "article_number", str(by_article.id)),
    ]


@pytest.mark.asyncio
async def test_two_of_the_same_in_one_order_are_both_added_once(
    call_tool, test_user, db_session, search_off
):
    plain = {"description": "Basic Sock", "item_type": "socks"}
    args = {"lines": [plain, plain], "order_ref": "acme:2002"}

    first = await call_tool("import_purchases", args)
    again = await call_tool("import_purchases", args)

    assert [r["status"] for r in first["results"]] == ["added", "added"]
    assert [r["status"] for r in again["results"]] == ["already_imported", "already_imported"]
    assert len(await _items(db_session, test_user)) == 2


@pytest.mark.asyncio
async def test_new_items_are_searched_from_the_product_link(
    call_tool, test_user, db_session, search_on
):
    result = await call_tool("import_purchases", {"lines": [TEE], "shop": "Acme"})

    assert result["results"][0]["photos"] == "searching"
    item_id = result["results"][0]["item"]["id"]
    hint = await db_session.scalar(
        select(PhotoSearchHint).where(PhotoSearchHint.item_id == item_id)
    )
    assert hint.product_url == TEE["product_url"]
    assert (hint.brand, hint.shop) == ("Acme", "Acme")
    args, _ = search_on.enqueue_job.call_args
    assert args[0] == "search_item_photo"


@pytest.mark.asyncio
async def test_a_line_for_an_owned_item_adds_the_order_details(
    call_tool, make_item, test_user, db_session, search_off
):
    owned = await make_item(test_user, tags={})

    result = await call_tool(
        "import_purchases",
        {"lines": [{**TEE, "item_id": str(owned.id)}], "order_ref": "acme:3003"},
    )

    assert result["results"][0]["status"] == "updated"
    await db_session.refresh(owned)
    assert str(owned.purchase_price) == "19.99"
    assert owned.tags["order_ref"] == "acme:3003"
    assert len(await _items(db_session, test_user)) == 1


@pytest.mark.asyncio
async def test_another_users_item_is_not_found(call_tool, make_item, other_user, search_off):
    theirs = await make_item(other_user, tags={})

    result = await call_tool("import_purchases", {"lines": [{**TEE, "item_id": str(theirs.id)}]})

    assert result["results"][0]["status"] == "not_found"


@pytest.mark.asyncio
async def test_a_bad_link_is_refused(call_tool_raw, search_off):
    result = await call_tool_raw(
        "import_purchases", {"lines": [{**TEE, "product_url": "javascript:alert(1)"}]}
    )

    assert result["isError"] is True


@pytest.mark.asyncio
async def test_find_duplicate_items(call_tool, make_item, test_user):
    a = await make_item(test_user, image_hash="ffff0000ffff0000")
    b = await make_item(test_user, image_hash="ffff0000ffff0000")

    result = await call_tool("find_duplicate_items")

    (group,) = result["groups"]
    assert {i["id"] for i in group["items"]} == {str(a.id), str(b.id)}
    assert group["reasons"] == ["photo"]


@pytest.mark.asyncio
async def test_an_order_goes_to_a_family_members_wardrobe_checked_against_theirs(
    call_tool, make_item, test_user, db_session, search_off
):
    member = await _family(db_session, test_user)
    member_id = member.id
    await make_item(member, brand="Acme", name="Straight Jeans", tags={}, type="jeans")

    checked = await call_tool("check_purchases", {"lines": [TEE, JEANS], "for_member": "owly"})
    result = await call_tool("import_purchases", {"lines": [TEE, JEANS], "for_member": "owly"})

    assert [line["status"] for line in checked["lines"]] == ["new", "owned"]
    assert [r["status"] for r in result["results"]] == ["added", "owned"]
    assert await _items(db_session, test_user) == []
    tee = next(i for i in await _items(db_session, member_id) if i.type == "t-shirt")
    assert tee.image_path.startswith(f"{member_id}/")
    assert tee.tags["source_url"] == TEE["product_url"]


@pytest.mark.asyncio
async def test_an_order_cannot_go_to_someone_outside_the_family(
    call_tool_raw, test_user, other_user, db_session, search_off
):
    await _family(db_session, test_user)

    result = await call_tool_raw(
        "import_purchases", {"lines": [TEE], "for_member": other_user.email}
    )

    assert result["isError"] is True
    assert await _items(db_session, other_user) == []


@pytest.mark.asyncio
async def test_a_tracking_link_that_leads_nowhere_is_not_stored(
    call_tool, test_user, db_session, search_off, monkeypatch
):
    async def resolve(url):
        return None

    monkeypatch.setattr("app.mcp.tools.purchases.resolve_link", resolve)

    result = await call_tool(
        "import_purchases",
        {"lines": [{**TEE, "product_url": "https://click.mail.acme.example/ls/click?x=1"}]},
    )

    (item,) = await _items(db_session, test_user)
    assert result["results"][0]["status"] == "added"
    assert "source_url" not in item.tags


@pytest.mark.asyncio
async def test_items_move_to_a_family_member_named_by_first_name(
    call_tool, call_tool_raw, make_item, test_user, other_user, db_session
):
    member = await _family(db_session, test_user)
    a, b = await make_item(test_user), await make_item(test_user)
    a_id, b_id = a.id, b.id

    refused = await call_tool_raw(
        "move_items", {"item_ids": [str(a.id)], "to_member": other_user.email}
    )
    result = await call_tool(
        "move_items", {"item_ids": [str(a.id), str(b.id)], "to_member": "Owly"}
    )

    assert refused["isError"] is True
    assert result["moved"] == 2
    assert {i.id for i in await _items(db_session, member)} == {a_id, b_id}


@pytest.mark.asyncio
async def test_a_search_again_keeps_the_last_details_and_the_stand_in_photo_flags(
    call_tool, make_item, test_user, db_session, search_on
):
    item = await make_item(test_user, brand="Next", name="Blue Jacket", tags={})
    db_session.add_all(
        [
            PhotoSearchHint(
                item_id=item.id,
                brand="Next",
                shop="Next",
                notes="Article number: H00000\nSize: 40R",
                finished_at=datetime.now(UTC),
            ),
            PhotoSuggestion(
                item_id=item.id,
                for_image_path=item.image_path,
                status="failed",
                quality_issues=[LABEL_ONLY, RECEIPT_LINE],
            ),
        ]
    )
    await db_session.commit()

    item_id = item.id
    result = await call_tool(
        "search_item_photos", {"item_id": str(item_id), "article_number": "H29891"}
    )

    assert result["status"] == "searching"
    db_session.expire_all()
    hint = await db_session.scalar(
        select(PhotoSearchHint)
        .where(PhotoSearchHint.item_id == item_id)
        .order_by(PhotoSearchHint.requested_at.desc())
        .limit(1)
    )
    assert (hint.brand, hint.shop) == ("Next", "Next")
    assert hint.notes == "Article number: H29891\nSize: 40R"
    args, _ = search_on.enqueue_job.call_args
    assert args[3] == [LABEL_ONLY, RECEIPT_LINE]
