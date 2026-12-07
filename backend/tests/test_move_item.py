"""Moving an item to another family member's wardrobe."""

from datetime import date
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.models.family import Family
from app.models.item import ClothingItem, ItemHistory, ItemImage, ItemStatus, WashHistory
from app.models.learning import ItemPairScore
from app.models.outfit import Outfit, OutfitItem
from app.models.photo_suggestion import PhotoSearchHint
from app.models.preference import UserPreference
from app.models.user import User
from app.services.image_service import ImageService
from app.services.item_move import MoveError, find_family_member, move_items


def _member(family_id) -> User:
    return User(
        id=uuid4(),
        external_id=f"member-{uuid4()}",
        email=f"member-{uuid4()}@example.com",
        display_name="owly",
        timezone="UTC",
        is_active=True,
        family_id=family_id,
    )


def _item(user_id) -> ClothingItem:
    return ClothingItem(
        user_id=user_id,
        type="shirt",
        image_path=f"{user_id}/{uuid4().hex}.jpg",
        status=ItemStatus.ready,
    )


async def _family(db_session, user) -> User:
    family = Family(name="Home", invite_code=f"FAM{uuid4().hex[:6]}", created_by=user.id)
    db_session.add(family)
    await db_session.flush()
    user.family_id = family.id
    member = _member(family.id)
    db_session.add(member)
    await db_session.commit()
    return member


@pytest.mark.asyncio
async def test_an_item_moves_to_a_family_member_and_leaves_its_pairings_behind(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    shirt, trousers = _item(test_user.id), _item(test_user.id)
    db_session.add_all([shirt, trousers])
    await db_session.flush()
    first, second = sorted([shirt.id, trousers.id])
    db_session.add(ItemPairScore(user_id=test_user.id, item1_id=first, item2_id=second))
    await db_session.commit()

    response = await client.post(
        f"/api/v1/items/{shirt.id}/move", headers=auth_headers, json={"user_id": str(member.id)}
    )

    assert response.status_code == 200, response.text
    await db_session.refresh(shirt)
    assert shirt.user_id == member.id
    left = await db_session.scalars(
        select(ItemPairScore).where(
            ItemPairScore.item1_id == first, ItemPairScore.item2_id == second
        )
    )
    assert left.all() == []
    # It has left the owner's wardrobe.
    response = await client.get(f"/api/v1/items/{shirt.id}", headers=auth_headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_no_one_outside_the_family_can_be_given_an_item(
    client: AsyncClient, test_user, other_user, auth_headers, db_session
):
    await _family(db_session, test_user)
    shirt = _item(test_user.id)
    db_session.add(shirt)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/items/{shirt.id}/move", headers=auth_headers, json={"user_id": str(other_user.id)}
    )

    assert response.status_code == 403
    assert response.json()["error_code"] == "MEMBER_NOT_IN_FAMILY"
    await db_session.refresh(shirt)
    assert shirt.user_id == test_user.id


@pytest.mark.asyncio
async def test_only_your_own_items_can_be_moved(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    theirs = _item(member.id)
    db_session.add(theirs)
    await db_session.commit()

    response = await client.post(
        f"/api/v1/items/{theirs.id}/move", headers=auth_headers, json={"user_id": str(member.id)}
    )

    assert response.status_code == 404


async def _rows(db_session, model, *where):
    return (await db_session.scalars(select(model).where(*where))).all()


@pytest.mark.asyncio
async def test_a_bulk_move_takes_history_and_photos_and_leaves_the_old_owners_outfits(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    shirt, jeans, kept = _item(test_user.id), _item(test_user.id), _item(test_user.id)
    db_session.add_all([shirt, jeans, kept])
    await db_session.flush()
    outfit = Outfit(user_id=test_user.id, occasion="casual", source_item_id=shirt.id)
    db_session.add(outfit)
    await db_session.flush()
    db_session.add_all(
        [
            OutfitItem(outfit_id=outfit.id, item_id=shirt.id, position=0),
            OutfitItem(outfit_id=outfit.id, item_id=kept.id, position=1),
            ItemHistory(item_id=shirt.id, outfit_id=outfit.id, worn_at=date(2026, 12, 1)),
            WashHistory(item_id=shirt.id, washed_at=date(2026, 12, 2)),
            ItemImage(item_id=jeans.id, image_path=f"{test_user.id}/back.jpg"),
            UserPreference(user_id=test_user.id, excluded_item_ids=[jeans.id, kept.id]),
        ]
    )
    await db_session.commit()

    response = await client.post(
        "/api/v1/items/bulk/move",
        headers=auth_headers,
        json={"item_ids": [str(shirt.id), str(jeans.id)], "user_id": str(member.id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["moved"] == 2
    for item in (shirt, jeans, kept):
        await db_session.refresh(item)
    assert (shirt.user_id, jeans.user_id, kept.user_id) == (member.id, member.id, test_user.id)
    # The outfit stays with its owner without the moved shirt; the kept item is still in it.
    assert [
        r.item_id for r in await _rows(db_session, OutfitItem, OutfitItem.outfit_id == outfit.id)
    ] == [kept.id]
    await db_session.refresh(outfit)
    assert outfit.source_item_id is None
    # Wear and wash history and extra photos go with the items; the wear no longer points at
    # an outfit of someone else's.
    (wear,) = await _rows(db_session, ItemHistory, ItemHistory.item_id == shirt.id)
    assert wear.outfit_id is None
    assert len(await _rows(db_session, WashHistory, WashHistory.item_id == shirt.id)) == 1
    assert len(await _rows(db_session, ItemImage, ItemImage.item_id == jeans.id)) == 1
    prefs = await db_session.get(UserPreference, test_user.id)
    await db_session.refresh(prefs)
    assert prefs.excluded_item_ids == [kept.id]


@pytest.mark.asyncio
async def test_a_bulk_move_with_one_item_that_is_not_yours_moves_nothing(
    client: AsyncClient, test_user, auth_headers, db_session
):
    member = await _family(db_session, test_user)
    mine, theirs = _item(test_user.id), _item(member.id)
    db_session.add_all([mine, theirs])
    await db_session.commit()

    response = await client.post(
        "/api/v1/items/bulk/move",
        headers=auth_headers,
        json={"item_ids": [str(mine.id), str(theirs.id)], "user_id": str(member.id)},
    )

    assert response.status_code == 404
    await db_session.refresh(mine)
    assert mine.user_id == test_user.id


@pytest.mark.asyncio
async def test_a_bulk_move_to_someone_outside_the_family_is_refused(
    client: AsyncClient, test_user, other_user, auth_headers, db_session
):
    await _family(db_session, test_user)
    mine = _item(test_user.id)
    db_session.add(mine)
    await db_session.commit()

    response = await client.post(
        "/api/v1/items/bulk/move",
        headers=auth_headers,
        json={"item_ids": [str(mine.id)], "user_id": str(other_user.id)},
    )

    assert response.status_code == 403
    await db_session.refresh(mine)
    assert mine.user_id == test_user.id


@pytest.mark.asyncio
async def test_a_failure_part_way_through_a_move_undoes_all_of_it(
    test_user, db_session, monkeypatch
):
    member = await _family(db_session, test_user)
    shirt, trousers = _item(test_user.id), _item(test_user.id)
    db_session.add_all([shirt, trousers])
    await db_session.flush()
    first, second = sorted([shirt.id, trousers.id])
    db_session.add(ItemPairScore(user_id=test_user.id, item1_id=first, item2_id=second))
    await db_session.commit()
    real_execute = db_session.execute
    calls = 0

    async def failing_execute(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 3:  # once the pairing scores have been deleted
            raise RuntimeError("database went away")
        return await real_execute(*args, **kwargs)

    owner_id, ids, member_id = test_user.id, [shirt.id, trousers.id], member.id
    monkeypatch.setattr(db_session, "execute", failing_execute)
    with pytest.raises(RuntimeError):
        await move_items(db_session, test_user, ids, member_id)
    monkeypatch.undo()

    # The rollback expired every loaded object; reload what is checked.
    await db_session.refresh(shirt)
    assert shirt.user_id == owner_id
    assert len(await _rows(db_session, ItemPairScore, ItemPairScore.item1_id == first)) == 1


def _file(path: str) -> None:
    full = ImageService().get_image_path(path)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(b"x")


def _on_disk(path: str) -> bool:
    return ImageService().get_image_path(path).is_file()


async def _item_with_files(db_session, owner_id) -> tuple[ClothingItem, list[str]]:
    item = _item(owner_id)
    item.thumbnail_path = item.image_path.replace(".jpg", "_thumb.jpg")
    db_session.add(item)
    await db_session.flush()
    back = f"{owner_id}/{uuid4().hex}.jpg"
    label = f"{owner_id}/{uuid4().hex}.jpg"
    db_session.add_all(
        [
            ItemImage(item_id=item.id, image_path=back),
            PhotoSearchHint(item_id=item.id, label_image_path=label),
        ]
    )
    await db_session.commit()
    paths = [item.image_path, item.thumbnail_path, back, label]
    for path in paths:
        _file(path)
    return item, paths


@pytest.mark.asyncio
async def test_a_moved_items_photo_files_go_to_the_new_owners_folder(test_user, db_session):
    member = await _family(db_session, test_user)
    item, paths = await _item_with_files(db_session, test_user.id)
    owner, member_id, item_id = str(test_user.id), member.id, item.id

    (moved,) = await move_items(db_session, test_user, [item_id], member_id)

    new = [f"{member_id}/" + p.removeprefix(f"{owner}/") for p in paths]
    assert (moved.image_path, moved.thumbnail_path) == (new[0], new[1])
    assert [i.image_path for i in moved.additional_images] == [new[2]]
    (hint,) = await _rows(db_session, PhotoSearchHint, PhotoSearchHint.item_id == item_id)
    assert hint.label_image_path == new[3]
    assert all(_on_disk(p) for p in new)
    assert not any(_on_disk(p) for p in paths)


@pytest.mark.asyncio
async def test_a_failed_move_leaves_the_files_where_they_were(test_user, db_session, monkeypatch):
    member = await _family(db_session, test_user)
    item, paths = await _item_with_files(db_session, test_user.id)
    owner, member_id, item_id = str(test_user.id), member.id, item.id
    real_execute = db_session.execute
    calls = 0

    async def failing_execute(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 6:  # the files are copied and the first paths changed
            raise RuntimeError("database went away")
        return await real_execute(*args, **kwargs)

    monkeypatch.setattr(db_session, "execute", failing_execute)
    with pytest.raises(RuntimeError):
        await move_items(db_session, test_user, [item_id], member_id)
    monkeypatch.undo()

    assert all(_on_disk(p) for p in paths)
    assert not any(_on_disk(f"{member_id}/" + p.removeprefix(f"{owner}/")) for p in paths)
    moved = await db_session.get(ClothingItem, item_id)
    await db_session.refresh(moved)
    assert moved.image_path == paths[0]


@pytest.mark.asyncio
async def test_a_family_member_is_found_by_first_name_or_email_and_no_one_else(
    test_user, other_user, db_session
):
    member = await _family(db_session, test_user)

    assert (await find_family_member(db_session, test_user, "OWLY")).id == member.id
    assert (await find_family_member(db_session, test_user, member.email)).id == member.id
    with pytest.raises(MoveError):
        await find_family_member(db_session, test_user, other_user.email)
