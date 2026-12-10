from datetime import date, timedelta
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.config import get_settings
from app.mcp.runtime import READ_ONLY, present, tool_context, validated
from app.mcp.tools.items import clamp_page, get_owned_item, item_dump
from app.schemas.item import ArchiveRequest, LogWashRequest, LogWearRequest
from app.services import item_move
from app.services.item_move import MoveError, find_family_member
from app.services.item_service import ItemService
from app.utils.rate_limit import rate_limit_by_user
from app.utils.timezone import (
    WashDateInFutureError,
    WornDateInFutureError,
    resolve_wash_date,
    resolve_worn_date,
)

MAX_MOVE = 200


def register(mcp: MCPServer) -> None:
    @mcp.tool()
    async def archive_item(item_id: UUID, reason: str | None = None) -> dict:
        """Archive an item (hidden from suggestions; reversible with restore_item)."""
        request = validated(ArchiveRequest, {"reason": reason})
        async with tool_context() as ctx:
            item = await get_owned_item(ctx, item_id)
            item = await ItemService(ctx.db).archive(item, request.reason)
            return item_dump(item)

    @mcp.tool()
    async def restore_item(item_id: UUID) -> dict:
        """Restore an archived item."""
        async with tool_context() as ctx:
            item = await get_owned_item(ctx, item_id)
            item = await ItemService(ctx.db).restore(item)
            return item_dump(item)

    @mcp.tool(annotations=READ_ONLY)
    async def list_deleted_items(page: int = 1, page_size: int = 50) -> dict:
        """Items in Recently deleted, most recently deleted first. They are hidden everywhere
        else and are deleted for good once purge_at passes; restore_deleted_item brings one
        back exactly as it was."""
        page, page_size = clamp_page(page, page_size)
        async with tool_context() as ctx:
            items, total = await ItemService(ctx.db).list_deleted(ctx.user.id, page, page_size)
            keep = timedelta(days=get_settings().deleted_item_retention_days)
            return {
                "items": [
                    {
                        "id": str(item.id),
                        "name": item.name,
                        "brand": item.brand,
                        "type": item.type,
                        "deleted_at": item.deleted_at.isoformat(),
                        "deleted_by": item.deleted_by.display_name if item.deleted_by else None,
                        "purge_at": (item.deleted_at + keep).isoformat(),
                    }
                    for item in items
                ],
                "total": total,
                "page": page,
                "page_size": page_size,
                "has_more": page * page_size < total,
            }

    @mcp.tool()
    async def restore_deleted_item(item_id: UUID) -> dict:
        """Bring an item back from Recently deleted, with its photos, history and outfits."""
        async with tool_context() as ctx:
            service = ItemService(ctx.db)
            found = await service.get_deleted([item_id], ctx.user.id)
            if not found:
                raise ToolError("No deleted item with that id")
            await service.restore_deleted(found)
            return item_dump(await get_owned_item(ctx, item_id))

    @mcp.tool()
    async def log_wear(
        item_id: UUID,
        worn_at: date | None = None,
        occasion: str | None = None,
        notes: str | None = None,
    ) -> dict:
        """Log that an item was worn (defaults to the user's current date)."""
        request = validated(
            LogWearRequest, present(worn_at=worn_at, occasion=occasion, notes=notes)
        )
        async with tool_context() as ctx:
            item = await get_owned_item(ctx, item_id)
            try:
                worn_at = resolve_worn_date(ctx.user, request.worn_at)
            except WornDateInFutureError as e:
                raise ToolError(str(e)) from None
            await ItemService(ctx.db).log_wear(
                item=item,
                worn_at=worn_at,
                occasion=request.occasion,
                notes=request.notes,
            )
            await ctx.db.refresh(item)
            return item_dump(item)

    @mcp.tool()
    async def log_wash(
        item_id: UUID,
        washed_at: date | None = None,
        method: str | None = None,
        notes: str | None = None,
    ) -> dict:
        """Log that an item was washed (defaults to the user's current date)."""
        request = validated(
            LogWashRequest, present(washed_at=washed_at, method=method, notes=notes)
        )
        async with tool_context() as ctx:
            item = await get_owned_item(ctx, item_id)
            if item.wears_since_wash == 0:
                raise ToolError("Item is already clean (0 wears since last wash)")
            try:
                washed_at = resolve_wash_date(ctx.user, request.washed_at)
            except WashDateInFutureError as e:
                raise ToolError(str(e)) from None
            await ItemService(ctx.db).log_wash(
                item=item,
                washed_at=washed_at,
                method=request.method,
                notes=request.notes,
            )
            await ctx.db.refresh(item)
            return item_dump(item)

    @mcp.tool()
    async def move_items(item_ids: list[UUID], to_member: str) -> dict:
        """Move items to another family member's wardrobe, e.g. clothes imported into the
        wrong account. to_member is the member's first name, display name, email or id; only
        people in the user's family can receive items. Photos, wear and wash history and
        purchase details go with the items; they are taken out of the user's own outfits.
        All or nothing: if any item can't be moved, none are. Up to 200 items per call."""
        if not 1 <= len(item_ids) <= MAX_MOVE:
            raise ToolError(f"Send 1 to {MAX_MOVE} item ids at a time")
        async with tool_context() as ctx:
            await rate_limit_by_user(
                str(ctx.user.id), "item-move", max_requests=30, window_seconds=60
            )
            try:
                member = await find_family_member(ctx.db, ctx.user, to_member)
                moved = await item_move.move_items(ctx.db, ctx.user, item_ids, member.id)
            except MoveError as e:
                raise ToolError(str(e)) from None
            return {
                "moved": len(moved),
                "to": {"id": str(member.id), "name": member.display_name},
                "items": [{"id": str(i.id), "name": i.name, "brand": i.brand} for i in moved],
            }
