"""Adding bought clothes from order emails (read by the assistant, never by this server) without
adding anything twice, and listing possible duplicates already in the wardrobe."""

import asyncio
import io
from collections import Counter
from datetime import date
from decimal import Decimal
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.photo_matching import (
    ReceiptApply,
    ReceiptApplyLine,
    _check_searchable,
    _clean,
    _keep_receipt_details,
    _queue_search,
    _receipt_hint,
    _store_hint_and_queue,
)
from app.config import get_settings
from app.mcp.runtime import READ_ONLY, ToolContext, tool_context
from app.models.item import ClothingItem
from app.models.photo_suggestion import PhotoSearchHint, PhotoSuggestion
from app.schemas.color import ColorName
from app.schemas.item import ItemCreate
from app.services.duplicates import find_duplicate_groups
from app.services.image_service import ImageService
from app.services.item_move import MoveError, find_family_member
from app.services.item_service import ItemService
from app.services.photo_search import ARTICLE_NUMBER_PREFIX, resolve_link, valid_web_url
from app.services.photo_suggestion_service import LABEL_ONLY, RECEIPT_LINE
from app.utils.errors import CodedHTTPException
from app.utils.rate_limit import rate_limit_by_user
from app.workers.photo_search import latest_hint

MAX_LINES = 50
# Stand-in photo of an imported item until the photo search finds the product's own.
PLACEHOLDER_SIZE = 800


class PurchaseLine(BaseModel):
    description: str = Field(min_length=1, max_length=300, description="Product name as ordered")
    brand: str | None = Field(None, max_length=100)
    item_type: str | None = Field(
        None, max_length=50, description="Garment type, e.g. t-shirt, jeans, sneakers"
    )
    primary_color: ColorName | None = None
    colour: str | None = Field(None, max_length=100, description="Colour name as the shop wrote it")
    size: str | None = Field(None, max_length=50)
    article_number: str | None = Field(None, max_length=100)
    price: Decimal | None = Field(None, ge=0, le=100000, decimal_places=2)
    product_url: str | None = Field(None, max_length=2048, description="The product's page")
    item_id: UUID | None = Field(
        None, description="An item the user already owns that this line is: details are added to it"
    )
    force_new: bool = Field(
        False, description="Add a new item even though one already owned looks the same"
    )


def _key(value: str | None) -> str:
    return "".join(c for c in (value or "").lower() if c.isalnum())


def _url_key(value: str | None) -> str:
    """Scheme, www., query and trailing slash differ between links to one product page."""
    url = (value or "").strip().lower().split("#")[0].split("?")[0].rstrip("/")
    for prefix in ("https://", "http://", "www."):
        url = url.removeprefix(prefix)
    return url


def _line_keys(lines: list[PurchaseLine]) -> list[str]:
    """One key per line of an order; the same product bought twice gets #1 and #2."""
    seen: Counter[str] = Counter()
    keys = []
    for line in lines:
        base = "|".join(_key(v) for v in (line.description, line.colour, line.size))
        seen[base] += 1
        keys.append(f"{base}#{seen[base]}")
    return keys


def _summary(item: ClothingItem) -> dict:
    return {
        "id": str(item.id),
        "name": item.name,
        "brand": item.brand,
        "type": item.type,
        "primary_color": item.primary_color,
        "is_archived": item.is_archived,
    }


class _Wardrobe:
    """The user's items, archived ones too, indexed for the duplicate checks."""

    def __init__(self, items: list[ClothingItem], hint_urls: dict[UUID, set[str]]) -> None:
        self.by_order: dict[tuple[str, str], ClothingItem] = {}
        self.by_article: dict[str, ClothingItem] = {}
        self.by_url: dict[str, ClothingItem] = {}
        self.by_name: dict[tuple[str, str], ClothingItem] = {}
        for item in items:
            self.add(item, hint_urls.get(item.id, set()))

    def add(self, item: ClothingItem, urls: set[str]) -> None:
        tags = item.tags or {}
        if tags.get("order_ref") and tags.get("order_line"):
            self.by_order[(tags["order_ref"], tags["order_line"])] = item
        if _key(tags.get("article_number")):
            self.by_article.setdefault(_key(tags["article_number"]), item)
        for url in {tags.get("source_url"), *urls}:
            if _url_key(url):
                self.by_url.setdefault(_url_key(url), item)
        if _key(item.brand) and _key(item.name):
            self.by_name.setdefault((_key(item.brand), _key(item.name)), item)

    def check(self, order_ref: str | None, line_key: str, line: PurchaseLine) -> dict:
        """already_imported: this order line was added before. owned: an item looks like the
        same product. new: nothing found."""
        if order_ref and (item := self.by_order.get((order_ref, line_key))):
            return {"status": "already_imported", "item": _summary(item), "matched_on": "order"}
        for matched_on, item in (
            ("article_number", self.by_article.get(_key(line.article_number))),
            ("product_url", self.by_url.get(_url_key(line.product_url))),
            ("brand_and_name", self.by_name.get((_key(line.brand), _key(line.description)[:100]))),
        ):
            if item is not None and (matched_on != "brand_and_name" or _key(line.brand)):
                return {"status": "owned", "item": _summary(item), "matched_on": matched_on}
        return {"status": "new"}


async def _owner(ctx: ToolContext, for_member: str | None) -> UUID:
    """Whose wardrobe the order goes to: the user's, or a family member's they name."""
    if not for_member:
        return ctx.user.id
    try:
        return (await find_family_member(ctx.db, ctx.user, for_member)).id
    except MoveError as e:
        raise ToolError(str(e)) from None


async def _wardrobe(ctx: ToolContext, owner_id: UUID) -> _Wardrobe:
    items = list(
        (await ctx.db.scalars(select(ClothingItem).where(ClothingItem.user_id == owner_id))).all()
    )
    hint_urls: dict[UUID, set[str]] = {}
    for item_id, url in (
        await ctx.db.execute(
            select(PhotoSearchHint.item_id, PhotoSearchHint.product_url).where(
                PhotoSearchHint.item_id.in_([i.id for i in items]),
                PhotoSearchHint.product_url.is_not(None),
            )
        )
    ).all():
        hint_urls.setdefault(item_id, set()).add(url)
    return _Wardrobe(items, hint_urls)


async def _with_resolved_links(lines: list[PurchaseLine]) -> list[PurchaseLine]:
    """The lines with each product_url followed past email tracking redirects; a link that
    does not end on a shop's page is dropped."""
    urls = await asyncio.gather(
        *(resolve_link(line.product_url) if line.product_url else _none() for line in lines)
    )
    return [
        line.model_copy(update={"product_url": url}) for line, url in zip(lines, urls, strict=True)
    ]


async def _none() -> None:
    return None


def _keep_source_url(item: ClothingItem, url: str | None) -> None:
    """The order's product link, shown on the item, unless it already has one."""
    if url and not (item.tags or {}).get("source_url"):
        item.tags = {**(item.tags or {}), "source_url": url}


def _placeholder() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (PLACEHOLDER_SIZE, PLACEHOLDER_SIZE), (229, 226, 221)).save(out, "JPEG")
    return out.getvalue()


def _apply_line(line: PurchaseLine) -> ReceiptApplyLine:
    return ReceiptApplyLine(
        item_type=line.item_type,
        primary_color=line.primary_color,
        description=line.description,
        brand=line.brand,
        article_number=line.article_number,
        colour=line.colour,
        size=line.size,
        price=line.price,
    )


async def _search(ctx: ToolContext, item: ClothingItem, hint: PhotoSearchHint) -> str:
    """Search for the item's photos with the order's details; the state to report."""
    if not get_settings().photo_search_active:
        return "added_without_photo_search"
    try:
        await _check_searchable(ctx.db, item)
    except CodedHTTPException:
        return "has_photos_or_searching"
    try:
        await _store_hint_and_queue(ctx.db, item, hint)
    except CodedHTTPException:
        return "search_not_started"
    return "searching"


def register(mcp: MCPServer) -> None:
    @mcp.tool(annotations=READ_ONLY)
    async def check_purchases(
        lines: list[PurchaseLine], order_ref: str | None = None, for_member: str | None = None
    ) -> dict:
        """Before import_purchases: say for each bought item whether it is already in the
        wardrobe. order_ref is the shop's order number (prefix it with the shop, e.g.
        "zara:12345"). for_member checks a family member's wardrobe instead of the user's
        (first name, display name, email or id): pass the same one you will import into.
        Status already_imported means this order line was added before; owned means an item
        with the same article number, product link, or brand and name exists; new means
        nothing found."""
        if not 1 <= len(lines) <= MAX_LINES:
            raise ToolError(f"Send 1 to {MAX_LINES} lines at a time")
        lines = await _with_resolved_links(lines)
        async with tool_context() as ctx:
            wardrobe = await _wardrobe(ctx, await _owner(ctx, for_member))
            ref = _clean(order_ref)
            return {
                "lines": [
                    {"description": line.description, **wardrobe.check(ref, key, line)}
                    for line, key in zip(lines, _line_keys(lines), strict=True)
                ]
            }

    @mcp.tool()
    async def import_purchases(
        lines: list[PurchaseLine],
        shop: str | None = None,
        order_ref: str | None = None,
        purchase_date: date | None = None,
        for_member: str | None = None,
    ) -> dict:
        """Add clothes the user bought, e.g. from order confirmation emails. Never adds a
        line twice: a line already imported or matching an owned item is skipped unless
        force_new is set, and reported with that item. A line with item_id adds the order's
        details to that item instead. New items get a plain stand-in photo and a search for
        the product's own photos when photo search is on. order_ref is the shop's order
        number, prefixed with the shop (e.g. "zara:12345"): pass it so a later import of the
        same email is recognised. Leave out returns and cancelled lines.

        for_member puts the items in a family member's wardrobe instead (first name,
        display name, email or id), e.g. clothes bought for a partner; split an order with
        clothes for two people into two calls.

        Pass each line's article_number (item, style or product code) and product_url
        whenever the email has them: they find the exact product's photos. product_url
        must be the shop's own product page: emails wrap links in tracking redirects
        (click.*, links.*, email.*, Amazon /gp/r.html, ...); open such a link and pass the
        address it lands on. A redirect is followed here when it can be, and a link that
        does not end on a product page is dropped."""
        if not 1 <= len(lines) <= MAX_LINES:
            raise ToolError(f"Send 1 to {MAX_LINES} lines at a time")
        for line in lines:
            if line.product_url and valid_web_url(line.product_url.strip()) is None:
                raise ToolError(f"Not a web address: {line.product_url}")
        lines = await _with_resolved_links(lines)
        async with tool_context() as ctx:
            await rate_limit_by_user(
                str(ctx.user.id), "import_purchases", max_requests=10, window_seconds=60
            )
            owner_id = await _owner(ctx, for_member)
            wardrobe = await _wardrobe(ctx, owner_id)
            ref = _clean(order_ref)
            body = ReceiptApply(
                shop=_clean(shop),
                purchase_date=purchase_date,
                lines=[_apply_line(line) for line in lines],
            )
            service = ItemService(ctx.db)
            results = []
            for line, key, applied in zip(lines, _line_keys(lines), body.lines, strict=True):
                url = line.product_url
                if line.item_id is not None:
                    item = await service.get_by_id_for_update(line.item_id, owner_id)
                    if item is None:
                        results.append({"description": line.description, "status": "not_found"})
                        continue
                    _keep_receipt_details(item, body, applied)
                    if ref:
                        item.tags = {**(item.tags or {}), "order_ref": ref, "order_line": key}
                    _keep_source_url(item, url)
                    await ctx.db.commit()
                    hint = _receipt_hint(item, body.shop, applied)
                    hint.product_url = url
                    state = await _search(ctx, item, hint)
                    results.append(
                        {"description": line.description, "status": "updated", "photos": state}
                        | {"item": _summary(item)}
                    )
                    continue
                found = wardrobe.check(ref, key, line)
                if found["status"] == "already_imported" or (
                    found["status"] == "owned" and not line.force_new
                ):
                    results.append({"description": line.description, **found, "skipped": True})
                    continue
                paths = await ImageService().process_and_store(
                    user_id=owner_id, image_data=_placeholder(), original_filename="order.jpg"
                )
                # Every stand-in is the same picture: no sign of a duplicate.
                paths.pop("image_hash", None)
                item = await service.create(
                    owner_id,
                    ItemCreate(
                        type=line.item_type or "unknown",
                        name=line.description.strip()[:100],
                        brand=_clean(line.brand),
                        primary_color=line.primary_color,
                    ),
                    paths,
                )
                # Not AI-tagged: the stand-in is no photo of the garment. A found photo tags it.
                await service.mark_pending(item, set_ready=True)
                _keep_receipt_details(item, body, applied)
                if ref:
                    item.tags = {**(item.tags or {}), "order_ref": ref, "order_line": key}
                _keep_source_url(item, url)
                hint = _receipt_hint(item, body.shop, applied)
                hint.product_url = url
                ctx.db.add(hint)
                await ctx.db.commit()
                if get_settings().photo_search_active:
                    queued = await _queue_search(ctx.db, item, hint, [LABEL_ONLY, RECEIPT_LINE])
                    state = "searching" if queued else "search_not_started"
                else:
                    state = "added_without_photo_search"
                results.append(
                    {"description": line.description, "status": "added", "photos": state}
                    | {"item": _summary(item)}
                )
                # A second identical line of this call is caught by the order key, or by the
                # article number, link or name the new item now has.
                wardrobe.add(item, {url} if url else set())
            return {"results": results}

    @mcp.tool()
    async def search_item_photos(
        item_id: UUID,
        article_number: str | None = None,
        product_url: str | None = None,
        notes: str | None = None,
    ) -> dict:
        """Search online again for an item's product photos, e.g. after a search found
        nothing. Keeps the details of the last search (brand, shop, article number, link)
        unless you give new ones: article_number (the shop's item, style or product code)
        and product_url (the shop's own product page, not an email tracking link) find the
        exact product first. Refused while a search runs or once photos were found and kept
        (the owner can undo those on the Photo matching page)."""
        if not get_settings().photo_search_active:
            raise ToolError("Photo search is off")
        if product_url and valid_web_url(product_url.strip()) is None:
            raise ToolError(f"Not a web address: {product_url}")
        url = await resolve_link(product_url) if product_url else None
        async with tool_context() as ctx:
            await rate_limit_by_user(
                str(ctx.user.id), "search_item_photos", max_requests=30, window_seconds=60
            )
            item = await ItemService(ctx.db).get_by_id(item_id, ctx.user.id)
            if item is None:
                raise ToolError("Item not found")
            try:
                await _check_searchable(ctx.db, item)
            except CodedHTTPException as e:
                raise ToolError(e.detail if isinstance(e.detail, str) else str(e)) from None
            last = await latest_hint(ctx.db, item.id)
            last_notes = (last.notes if last else None) or ""
            if article_number:
                # The article number is the first notes line, as Scan the label writes it.
                rest = last_notes
                if rest.startswith(ARTICLE_NUMBER_PREFIX):
                    rest = rest.split("\n", 1)[1] if "\n" in rest else ""
                last_notes = f"{ARTICLE_NUMBER_PREFIX} {article_number.strip()}\n{rest}".strip()
            hint = PhotoSearchHint(
                item_id=item.id,
                brand=(last.brand if last else None) or item.brand,
                shop=last.shop if last else None,
                product_name=(last.product_name if last else None) or item.name,
                product_url=url or (last.product_url if last else None),
                notes="\n".join(filter(None, [last_notes, _clean(notes)])) or None,
                label_image_path=last.label_image_path if last else None,
                label_thumbnail_path=last.label_thumbnail_path if last else None,
                label_medium_path=last.label_medium_path if last else None,
            )
            issues = await ctx.db.scalar(
                select(PhotoSuggestion.quality_issues)
                .where(
                    PhotoSuggestion.item_id == item.id,
                    PhotoSuggestion.for_image_path == item.image_path,
                )
                .order_by(PhotoSuggestion.created_at.desc())
                .limit(1)
            )
            try:
                await _store_hint_and_queue(ctx.db, item, hint, list(issues or []))
            except CodedHTTPException:
                raise ToolError("The search could not be started; try again shortly") from None
            return {"status": "searching", "item": _summary(item)}

    @mcp.tool(annotations=READ_ONLY)
    async def find_duplicate_items() -> dict:
        """Groups of the user's items that look like the same piece of clothing: a close
        photo, the same product link, or the same brand, name, type and colour. The user
        sorts them on the Duplicates page, or you can archive extras with archive_item
        (reason "duplicate")."""
        async with tool_context() as ctx:
            groups = await find_duplicate_groups(ctx.db, ctx.user.id)
            return {
                "groups": [
                    {"reasons": sorted(g.reasons), "items": [_summary(i) for i in g.items]}
                    for g in groups
                ]
            }
