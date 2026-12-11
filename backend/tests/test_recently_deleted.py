"""Deleting an item moves it to Recently deleted: hidden everywhere, restorable whole, and deleted
for good by hand or by the daily purge once it is past the retention time."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.item import ClothingItem, ItemHistory, ItemImage, ItemStatus, WashHistory
from app.models.outfit import Outfit, OutfitItem, OutfitSource, OutfitStatus
from app.models.soft_delete import INCLUDE_DELETED
from app.services.image_service import ImageService
from app.services.item_service import ItemService
from app.services.recommendation_service import RecommendationService
from tests.test_family_wardrobe import _user
from tests.test_switch_person import _as, _family_with_member


def _item(user_id, name: str, type_: str = "shirt", **extra) -> ClothingItem:
    return ClothingItem(
        user_id=user_id,
        type=type_,
        name=name,
        image_path=f"{user_id}/{uuid4().hex}.jpg",
        status=ItemStatus.ready,
        **extra,
    )


async def _stored(db_session, item_id) -> ClothingItem | None:
    return await db_session.scalar(
        select(ClothingItem)
        .where(ClothingItem.id == item_id)
        .execution_options(**{INCLUDE_DELETED: True})
    )


def _write_file(path: str) -> None:
    full = ImageService().get_image_path(path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(b"photo")


@pytest.mark.asyncio
async def test_delete_then_restore_brings_the_item_back_whole(
    client: AsyncClient, test_user, auth_headers, db_session
):
    shirt = _item(test_user.id, "Blue shirt")
    jeans = _item(test_user.id, "Jeans", "jeans")
    db_session.add_all([shirt, jeans])
    await db_session.flush()
    outfit = Outfit(
        user_id=test_user.id,
        occasion="casual",
        scheduled_for=date.today(),
        status=OutfitStatus.pending,
        source=OutfitSource.manual,
    )
    outfit.items.append(OutfitItem(item_id=shirt.id, position=0))
    outfit.items.append(OutfitItem(item_id=jeans.id, position=1))
    db_session.add_all(
        [
            outfit,
            ItemHistory(item_id=shirt.id, worn_at=date.today()),
            WashHistory(item_id=shirt.id, washed_at=date.today()),
            ItemImage(item_id=shirt.id, image_path=f"{test_user.id}/extra.jpg", position=0),
        ]
    )
    await db_session.commit()
    shirt_id, outfit_id = shirt.id, outfit.id
    db_session.expunge_all()

    deleted = await client.delete(f"/api/v1/items/{shirt_id}", headers=auth_headers)
    assert deleted.status_code == 204, deleted.text
    db_session.expunge_all()

    assert (await client.get(f"/api/v1/items/{shirt_id}", headers=auth_headers)).status_code == 404
    hidden = await client.get(f"/api/v1/outfits/{outfit_id}", headers=auth_headers)
    assert hidden.status_code == 200, hidden.text
    assert [i["id"] for i in hidden.json()["items"]] == [str(jeans.id)]
    db_session.expunge_all()

    restored = await client.post(
        "/api/v1/items/deleted/restore", json={"item_ids": [str(shirt_id)]}, headers=auth_headers
    )
    assert restored.status_code == 200, restored.text
    assert restored.json() == {"restored": 1}
    db_session.expunge_all()

    item = await client.get(f"/api/v1/items/{shirt_id}", headers=auth_headers)
    assert item.status_code == 200, item.text
    assert item.json()["status"] == "ready"
    assert [i["image_path"] for i in item.json()["additional_images"]] == [
        f"{test_user.id}/extra.jpg"
    ]
    back = await client.get(f"/api/v1/outfits/{outfit_id}", headers=auth_headers)
    assert sorted(i["id"] for i in back.json()["items"]) == sorted([str(shirt_id), str(jeans.id)])
    wears = await db_session.scalars(select(ItemHistory).where(ItemHistory.item_id == shirt_id))
    washes = await db_session.scalars(select(WashHistory).where(WashHistory.item_id == shirt_id))
    assert len(wears.all()) == 1
    assert len(washes.all()) == 1


@pytest.mark.asyncio
async def test_an_archived_item_comes_back_archived(
    client: AsyncClient, test_user, auth_headers, db_session
):
    coat = _item(
        test_user.id,
        "Old coat",
        "coat",
        is_archived=True,
        archived_at=datetime.now(UTC),
        archive_reason="worn_out",
    )
    coat.status = ItemStatus.archived
    db_session.add(coat)
    await db_session.commit()
    coat_id = coat.id

    await client.delete(f"/api/v1/items/{coat_id}", headers=auth_headers)
    archived = await client.get("/api/v1/items?is_archived=true", headers=auth_headers)
    assert archived.json()["total"] == 0
    await client.post(
        "/api/v1/items/deleted/restore", json={"item_ids": [str(coat_id)]}, headers=auth_headers
    )
    db_session.expunge_all()

    item = (await client.get(f"/api/v1/items/{coat_id}", headers=auth_headers)).json()
    assert item["status"] == "archived"
    assert item["is_archived"] is True
    assert item["archive_reason"] == "worn_out"


@pytest.mark.asyncio
async def test_deleted_by_is_the_person_who_pressed_delete_while_switched(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    theirs = _item(member.id, "Wide leggings", "leggings")
    db_session.add(theirs)
    await db_session.commit()
    item_id = theirs.id

    response = await client.delete(f"/api/v1/items/{item_id}", headers=_as(auth_headers, member.id))
    assert response.status_code == 204, response.text

    stored = await _stored(db_session, item_id)
    assert stored.user_id == member.id
    assert stored.deleted_by_id == test_user.id
    listed = await client.get("/api/v1/items/deleted", headers=_as(auth_headers, member.id))
    assert listed.status_code == 200, listed.text
    [row] = listed.json()["items"]
    assert row["id"] == str(item_id)
    assert row["deleted_by_name"] == test_user.display_name
    assert row["purge_at"] is not None
    assert listed.json()["retention_days"] == 30
    # Recently deleted belongs to the wardrobe that is open: not in the switcher's own list.
    own = await client.get("/api/v1/items/deleted", headers=auth_headers)
    assert own.json()["items"] == []


@pytest.mark.asyncio
async def test_the_list_loads_from_a_fresh_session(
    client: AsyncClient, test_user, auth_headers, db_session
):
    # Live failed with 422 (MissingGreenlet on additional_images) when nothing was cached.
    coat = _item(test_user.id, "Coat", "coat", deleted_at=datetime.now(UTC))
    db_session.add(coat)
    await db_session.commit()
    coat_id = coat.id
    db_session.expunge_all()

    listed = await client.get(
        "/api/v1/items/deleted", params={"page": 1, "page_size": 60}, headers=auth_headers
    )
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()["items"]] == [str(coat_id)]


@pytest.mark.asyncio
async def test_bulk_delete_records_the_real_person_and_returns_the_ids(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family_with_member(db_session, test_user)
    items = [_item(member.id, f"Top {n}", "t-shirt") for n in range(3)]
    db_session.add_all(items)
    await db_session.commit()
    ids = [str(i.id) for i in items]

    response = await client.post(
        "/api/v1/items/bulk/delete",
        json={"item_ids": ids},
        headers=_as(auth_headers, member.id),
    )

    assert response.status_code == 200, response.text
    assert response.json()["deleted"] == 3
    assert sorted(response.json()["deleted_ids"]) == sorted(ids)
    for item in items:
        stored = await _stored(db_session, item.id)
        assert stored.deleted_at is not None
        assert stored.deleted_by_id == test_user.id


@pytest.mark.asyncio
async def test_deleted_items_are_left_out_of_lists_counts_statistics_and_suggestions(
    client: AsyncClient, test_user, auth_headers, db_session
):
    kept = _item(test_user.id, "Kept shirt", purchase_price=10)
    gone = _item(test_user.id, "Gone jeans", "jeans", purchase_price=99)
    db_session.add_all([kept, gone])
    await db_session.commit()
    kept_id, gone_id = kept.id, gone.id

    await client.delete(f"/api/v1/items/{gone_id}", headers=auth_headers)

    listed = await client.get("/api/v1/items", headers=auth_headers)
    assert [i["id"] for i in listed.json()["items"]] == [str(kept_id)]
    assert listed.json()["total"] == 1
    stats = (await client.get("/api/v1/analytics", headers=auth_headers)).json()
    assert stats["wardrobe"]["total_items"] == 1
    assert stats["spending"]["priced_items"] == 1
    candidates = await RecommendationService(db_session).get_candidate_items(
        test_user, None, "casual", None, []
    )
    assert [i.id for i in candidates] == [kept_id]
    assert await ItemService(db_session).get_ready_item_count(test_user.id) == 1


@pytest.mark.asyncio
async def test_someone_outside_the_family_cannot_see_restore_or_delete_forever(
    client: AsyncClient, test_user, auth_headers, db_session
):
    stranger = _user()
    db_session.add(stranger)
    await db_session.flush()
    theirs = _item(stranger.id, "Their coat", "coat")
    db_session.add(theirs)
    await db_session.flush()
    await ItemService(db_session).delete(theirs, stranger.id)
    await db_session.commit()
    body = {"item_ids": [str(theirs.id)]}

    listed = await client.get("/api/v1/items/deleted", headers=auth_headers)
    restore = await client.post("/api/v1/items/deleted/restore", json=body, headers=auth_headers)
    forever = await client.post(
        "/api/v1/items/deleted/delete-forever", json=body, headers=auth_headers
    )
    switched = await client.post(
        "/api/v1/items/deleted/restore", json=body, headers=_as(auth_headers, stranger.id)
    )

    assert listed.json()["items"] == []
    assert restore.status_code == 404
    assert forever.status_code == 404
    assert switched.status_code == 404
    stored = await _stored(db_session, theirs.id)
    assert stored is not None
    assert stored.deleted_at is not None


@pytest.mark.asyncio
async def test_delete_forever_removes_the_row_and_its_files(
    client: AsyncClient, test_user, auth_headers, db_session
):
    item = _item(test_user.id, "Shirt")
    item.thumbnail_path = f"{test_user.id}/{uuid4().hex}_thumb.jpg"
    db_session.add(item)
    await db_session.commit()
    for path in (item.image_path, item.thumbnail_path):
        _write_file(path)
    item_id = item.id

    await client.delete(f"/api/v1/items/{item_id}", headers=auth_headers)
    assert ImageService().get_image_path(item.image_path).exists()

    response = await client.post(
        "/api/v1/items/deleted/delete-forever",
        json={"item_ids": [str(item_id)]},
        headers=auth_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"deleted": 1}
    db_session.expunge_all()
    assert await _stored(db_session, item_id) is None
    assert not ImageService().get_image_path(item.image_path).exists()
    assert not ImageService().get_image_path(item.thumbnail_path).exists()


@pytest.mark.asyncio
async def test_a_live_item_cannot_be_deleted_forever_without_going_through_recently_deleted(
    client: AsyncClient, test_user, auth_headers, db_session
):
    item = _item(test_user.id, "Shirt")
    db_session.add(item)
    await db_session.commit()

    response = await client.post(
        "/api/v1/items/deleted/delete-forever",
        json={"item_ids": [str(item.id)]},
        headers=auth_headers,
    )

    assert response.status_code == 404
    assert await _stored(db_session, item.id) is not None


@pytest.mark.asyncio
async def test_the_purge_deletes_only_items_past_the_retention_time(db_session, test_user):
    old = _item(test_user.id, "Old")
    recent = _item(test_user.id, "Recent")
    live = _item(test_user.id, "Live")
    db_session.add_all([old, recent, live])
    await db_session.flush()
    old.deleted_at = datetime.now(UTC) - timedelta(days=31)
    recent.deleted_at = datetime.now(UTC) - timedelta(days=29)
    await db_session.commit()
    for item in (old, recent):
        _write_file(item.image_path)
    ids = {"old": old.id, "recent": recent.id, "live": live.id}
    paths = {"old": old.image_path, "recent": recent.image_path}

    purged = await ItemService(db_session).purge_expired(30)
    await db_session.commit()
    db_session.expunge_all()

    assert purged >= 1
    assert await _stored(db_session, ids["old"]) is None
    assert await _stored(db_session, ids["recent"]) is not None
    assert await _stored(db_session, ids["live"]) is not None
    assert not ImageService().get_image_path(paths["old"]).exists()
    assert ImageService().get_image_path(paths["recent"]).exists()


@pytest.mark.asyncio
async def test_rows_that_belong_to_a_deleted_item_are_hidden_too(db_session, test_user):
    item = _item(test_user.id, "Shirt")
    db_session.add(item)
    await db_session.flush()
    db_session.add(ItemHistory(item_id=item.id, worn_at=date.today()))
    await db_session.flush()
    await ItemService(db_session).delete(item, test_user.id)
    await db_session.commit()
    db_session.expunge_all()

    history = await db_session.scalars(select(ItemHistory).where(ItemHistory.item_id == item.id))
    assert history.all() == []
    assert await db_session.get(ClothingItem, item.id) is None
    shown = await db_session.scalars(
        select(ItemHistory)
        .where(ItemHistory.item_id == item.id)
        .execution_options(**{INCLUDE_DELETED: True})
    )
    assert len(shown.all()) == 1


@pytest.mark.asyncio
async def test_restore_leaves_out_an_outfit_rebuilt_in_studio_while_it_was_deleted(
    client: AsyncClient, test_user, auth_headers, db_session
):
    shirt = _item(test_user.id, "Plain shirt")
    jeans = _item(test_user.id, "Jeans", "jeans")
    tee = _item(test_user.id, "Plain tee", "t-shirt")
    db_session.add_all([shirt, jeans, tee])
    await db_session.flush()
    edited = Outfit(
        user_id=test_user.id,
        occasion="casual",
        status=OutfitStatus.accepted,
        source=OutfitSource.manual,
    )
    untouched = Outfit(
        user_id=test_user.id,
        occasion="casual",
        status=OutfitStatus.accepted,
        source=OutfitSource.manual,
    )
    for outfit in (edited, untouched):
        outfit.items.append(OutfitItem(item_id=shirt.id, position=0))
        outfit.items.append(OutfitItem(item_id=jeans.id, position=1))
    db_session.add_all([edited, untouched])
    await db_session.commit()
    shirt_id, jeans_id, tee_id = shirt.id, jeans.id, tee.id
    edited_id, untouched_id = edited.id, untouched.id
    db_session.expunge_all()

    assert (
        await client.delete(f"/api/v1/items/{shirt_id}", headers=auth_headers)
    ).status_code == 204
    db_session.expunge_all()
    rebuilt = await client.patch(
        f"/api/v1/outfits/{edited_id}",
        json={"items": [str(tee_id), str(jeans_id)]},
        headers=auth_headers,
    )
    assert rebuilt.status_code == 200, rebuilt.text
    db_session.expunge_all()
    restored = await client.post(
        "/api/v1/items/deleted/restore", json={"item_ids": [str(shirt_id)]}, headers=auth_headers
    )
    assert restored.status_code == 200, restored.text
    db_session.expunge_all()

    after_edit = await client.get(f"/api/v1/outfits/{edited_id}", headers=auth_headers)
    assert sorted(i["id"] for i in after_edit.json()["items"]) == sorted(
        [str(tee_id), str(jeans_id)]
    )
    kept = await client.get(f"/api/v1/outfits/{untouched_id}", headers=auth_headers)
    assert sorted(i["id"] for i in kept.json()["items"]) == sorted([str(shirt_id), str(jeans_id)])
