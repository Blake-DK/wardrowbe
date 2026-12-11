"""Whole-outfit try-on: every clothing garment rendered in turn, base layers first. ComfyUI is
never called: the single-garment render is replaced by a fake."""

import os
import time
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.models.outfit import Outfit, OutfitItem, OutfitSource, OutfitStatus
from app.models.try_on import OutfitTryOn, TryOnPhoto
from app.services import try_on
from app.services.image_service import ImageService
from app.services.try_on import TryOnError, outfit_garments
from app.services.try_on_files import purge_unused_try_on_files
from app.workers import outfit_try_on as outfit_worker
from app.workers.outfit_try_on import generate_outfit_try_on
from tests.test_try_on import enabled, jpeg, no_lock  # noqa: F401


def test_garments_go_on_base_layers_first_and_shoes_and_accessories_are_left_out():
    items = [
        SimpleNamespace(type=t, subtype=None)
        for t in ("coat", "sneakers", "cardigan", "jeans", "bag", "t-shirt", "scarf")
    ]

    garments = outfit_garments(items)

    assert [(g[0].type, g[1]) for g in garments] == [
        ("jeans", "lower"),
        ("t-shirt", "upper"),
        ("cardigan", "upper"),
        ("coat", "upper"),
    ]


def test_a_dress_is_a_base_layer():
    items = [SimpleNamespace(type=t, subtype=None) for t in ("jacket", "dress", "sneakers")]
    assert [(g[0].type, g[1]) for g in outfit_garments(items)] == [
        ("dress", "overall"),
        ("jacket", "upper"),
    ]


@pytest.fixture
def storage(tmp_path, monkeypatch):
    service = partial(ImageService, storage_path=str(tmp_path))
    monkeypatch.setattr("app.workers.outfit_try_on.ImageService", service)
    monkeypatch.setattr("app.api.try_on.ImageService", service)
    return tmp_path


@pytest.fixture(autouse=True)
def _no_lock(monkeypatch):
    monkeypatch.setattr(outfit_worker, "distributed_lock", no_lock)


async def _outfit(db_session, user, make_item, storage, types, deleted=(), photo=True):
    images = ImageService(storage_path=str(storage))
    if photo:
        stored = images.store_try_on_image(user.id, jpeg("green"))
        db_session.add(TryOnPhoto(user_id=user.id, **stored))
    items = []
    for item_type in types:
        path = images.store_try_on_image(user.id, jpeg("yellow"))["image_path"]
        item = await make_item(user, type=item_type, image_path=path)
        if item_type in deleted:
            item.deleted_at = datetime.now(UTC)
        items.append(item)
    outfit = Outfit(
        user_id=user.id,
        occasion="casual",
        status=OutfitStatus.accepted,
        source=OutfitSource.manual,
    )
    db_session.add(outfit)
    await db_session.flush()
    for position, item in enumerate(items):
        db_session.add(OutfitItem(outfit_id=outfit.id, item_id=item.id, position=position))
    await db_session.commit()
    return outfit, {i.type: i.id for i in items}


async def _row(db_session, user, outfit) -> OutfitTryOn:
    row = OutfitTryOn(user_id=user.id, outfit_id=outfit.id, status="pending")
    db_session.add(row)
    await db_session.commit()
    return row


def _fake_render(fail_on_call: int | None = None):
    calls = []

    async def render(person, garment, category, arms, outer=False):
        calls.append((person, category, outer))
        if fail_on_call is not None and len(calls) == fail_on_call:
            raise TryOnError("TRY_ON_FAILED")
        return jpeg(["red", "blue", "white", "black"][len(calls) - 1], (768, 1024)), 2.5

    return AsyncMock(side_effect=render), calls


async def _reload(db_session, row_id):
    db_session.expire_all()
    return await db_session.get(OutfitTryOn, row_id)


@pytest.mark.usefixtures("enabled")
async def test_each_garment_is_rendered_onto_the_last_result_and_deleted_items_are_skipped(
    db_session, session_maker, test_user, make_item, storage, monkeypatch
):
    user_id = test_user.id
    outfit, ids = await _outfit(
        db_session, test_user, make_item, storage, ["coat", "sneakers", "jeans", "t-shirt", "hoodie"],
        deleted={"hoodie"},
    )  # fmt: skip
    row_id = (await _row(db_session, test_user, outfit)).id
    render, calls = _fake_render()
    monkeypatch.setattr(try_on, "render", render)
    notify = AsyncMock()
    monkeypatch.setattr(outfit_worker, "_notify_ready", notify)

    result = await generate_outfit_try_on({"db_session_factory": session_maker}, str(row_id))

    assert result["status"] == "completed", result
    assert [category for _, category, _ in calls] == ["lower", "upper", "upper"]
    # Only the coat goes on as an outer layer, pasted back on its own over the T-shirt.
    assert [outer for _, _, outer in calls] == [False, False, True]
    # The second garment goes onto the first one's result, not onto the bare photo.
    assert calls[1][0] != calls[0][0]
    row = await _reload(db_session, row_id)
    assert (row.status, row.garments, row.done) == ("completed", 3, 3)
    assert row.duration_seconds == 7.5
    assert (storage / row.result_path).exists()
    # Only the finished image is kept: the steps on the way were removed.
    # Each stored image is two files: the photo, the five garment photos and the result.
    assert len(list((storage / str(user_id) / "try-on").iterdir())) == 2 * (1 + 5 + 1)
    notify.assert_awaited_once()


@pytest.mark.usefixtures("enabled")
async def test_a_failure_midway_keeps_the_last_good_image_and_names_the_garment(
    db_session, session_maker, test_user, make_item, storage, monkeypatch
):
    outfit, ids = await _outfit(db_session, test_user, make_item, storage, ["jeans", "t-shirt"])
    row_id = (await _row(db_session, test_user, outfit)).id
    render, _ = _fake_render(fail_on_call=2)
    monkeypatch.setattr(try_on, "render", render)

    result = await generate_outfit_try_on({"db_session_factory": session_maker}, str(row_id))

    assert result["status"] == "failed"
    row = await _reload(db_session, row_id)
    assert (row.status, row.done, row.error_code) == ("failed", 1, "TRY_ON_FAILED")
    assert row.failed_item_id == ids["t-shirt"]
    assert row.result_path is not None and (storage / row.result_path).exists()


@pytest.mark.usefixtures("enabled")
async def test_the_job_refuses_a_child(
    db_session, session_maker, test_user, make_item, storage, monkeypatch
):
    outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["jeans"])
    row_id = (await _row(db_session, test_user, outfit)).id
    test_user.life_stage = "child"
    await db_session.commit()
    render, calls = _fake_render()
    monkeypatch.setattr(try_on, "render", render)

    await generate_outfit_try_on({"db_session_factory": session_maker}, str(row_id))

    row = await _reload(db_session, row_id)
    assert row.error_code == "TRY_ON_NOT_FOR_CHILDREN"
    assert calls == []


@pytest.mark.usefixtures("enabled")
class TestApi:
    @pytest.fixture(autouse=True)
    def queue(self, monkeypatch):
        enqueue = AsyncMock()
        monkeypatch.setattr("app.api.try_on._enqueue", enqueue)
        return enqueue

    async def test_one_outfit_at_a_time_per_person(
        self, client, auth_headers, db_session, test_user, make_item, storage, queue
    ):
        first, _ = await _outfit(db_session, test_user, make_item, storage, ["jeans", "t-shirt"])
        second, _ = await _outfit(db_session, test_user, make_item, storage, ["dress"], photo=False)

        started = await client.post(f"/api/v1/try-on/outfits/{first.id}", headers=auth_headers)
        busy = await client.post(f"/api/v1/try-on/outfits/{second.id}", headers=auth_headers)
        shown = await client.get(f"/api/v1/try-on/outfits/{first.id}", headers=auth_headers)

        assert started.status_code == 202, started.text
        assert started.json()["status"] == "pending"
        queue.assert_awaited_once()
        assert queue.call_args.args[1] == "generate_outfit_try_on"
        assert busy.status_code == 409
        assert busy.json()["error_code"] == "TRY_ON_IN_PROGRESS"
        assert shown.json()["id"] == started.json()["id"]

    async def test_a_child_is_refused(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["jeans"])
        test_user.life_stage = "child"
        await db_session.commit()

        response = await client.post(f"/api/v1/try-on/outfits/{outfit.id}", headers=auth_headers)

        assert response.status_code == 403
        assert response.json()["error_code"] == "TRY_ON_NOT_FOR_CHILDREN"

    async def test_shoes_and_bags_alone_cannot_be_tried_on(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["sneakers", "bag"])

        response = await client.post(f"/api/v1/try-on/outfits/{outfit.id}", headers=auth_headers)

        assert response.status_code == 400
        assert response.json()["error_code"] == "TRY_ON_NO_GARMENTS"

    async def test_another_persons_outfit_is_not_found(
        self, client, auth_headers, db_session, other_user, make_item, storage
    ):
        outfit, _ = await _outfit(db_session, other_user, make_item, storage, ["jeans"])

        response = await client.post(f"/api/v1/try-on/outfits/{outfit.id}", headers=auth_headers)

        assert response.status_code == 404
        assert response.json()["error_code"] == "OUTFIT_NOT_FOUND"


@pytest.mark.usefixtures("enabled")
class TestPickedItems:
    @pytest.fixture(autouse=True)
    def queue(self, monkeypatch):
        enqueue = AsyncMock()
        monkeypatch.setattr("app.api.try_on._enqueue", enqueue)
        return enqueue

    async def test_picked_items_are_queued_listed_and_deleted(
        self, client, auth_headers, db_session, test_user, make_item, storage, queue
    ):
        _, ids = await _outfit(db_session, test_user, make_item, storage, ["coat", "jeans"])
        picked = [str(ids["jeans"]), str(ids["coat"])]

        started = await client.post(
            "/api/v1/try-on-picks", json={"item_ids": picked}, headers=auth_headers
        )
        busy = await client.post(
            "/api/v1/try-on-picks", json={"item_ids": picked}, headers=auth_headers
        )
        listed = await client.get("/api/v1/try-on-picks", headers=auth_headers)

        assert started.status_code == 202, started.text
        body = started.json()
        assert body["outfit_id"] is None
        assert body["status"] == "pending"
        assert len(body["item_names"]) == 2
        assert queue.call_args.args[1] == "generate_outfit_try_on"
        assert busy.status_code == 409
        assert [row["id"] for row in listed.json()] == [body["id"]]

        row = await db_session.get(OutfitTryOn, UUID(body["id"]))
        row.status = "completed"
        await db_session.commit()
        removed = await client.delete(f"/api/v1/try-on-picks/{body['id']}", headers=auth_headers)
        assert removed.status_code == 204
        assert (await client.get("/api/v1/try-on-picks", headers=auth_headers)).json() == []

    async def test_one_item_is_not_enough(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        _, ids = await _outfit(db_session, test_user, make_item, storage, ["jeans"])

        response = await client.post(
            "/api/v1/try-on-picks", json={"item_ids": [str(ids["jeans"])]}, headers=auth_headers
        )

        assert response.status_code == 422

    async def test_another_persons_item_is_not_found(
        self, client, auth_headers, db_session, test_user, other_user, make_item, storage
    ):
        _, mine = await _outfit(db_session, test_user, make_item, storage, ["jeans"])
        _, theirs = await _outfit(db_session, other_user, make_item, storage, ["t-shirt"])

        response = await client.post(
            "/api/v1/try-on-picks",
            json={"item_ids": [str(mine["jeans"]), str(theirs["t-shirt"])]},
            headers=auth_headers,
        )

        assert response.status_code == 404
        assert response.json()["error_code"] == "ITEM_NOT_FOUND"

    async def test_shoes_and_bags_alone_cannot_be_tried_on(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        _, ids = await _outfit(db_session, test_user, make_item, storage, ["sneakers", "bag"])

        response = await client.post(
            "/api/v1/try-on-picks",
            json={"item_ids": [str(i) for i in ids.values()]},
            headers=auth_headers,
        )

        assert response.status_code == 400
        assert response.json()["error_code"] == "TRY_ON_NO_GARMENTS"


@pytest.mark.usefixtures("enabled")
async def test_picked_items_render_like_an_outfit_and_link_to_the_try_on_page(
    db_session, session_maker, test_user, make_item, storage, monkeypatch
):
    _, ids = await _outfit(db_session, test_user, make_item, storage, ["coat", "jeans", "t-shirt"])
    row = OutfitTryOn(
        user_id=test_user.id, item_ids=[ids["coat"], ids["t-shirt"], ids["jeans"]], status="pending"
    )
    db_session.add(row)
    await db_session.commit()
    render, calls = _fake_render()
    monkeypatch.setattr(try_on, "render", render)
    sent = []
    monkeypatch.setattr(
        outfit_worker.NotificationDispatcher,
        "deliver",
        AsyncMock(side_effect=lambda user_id, message: sent.append(message) or []),
    )

    result = await generate_outfit_try_on({"db_session_factory": session_maker}, str(row.id))

    assert result["status"] == "completed", result
    # Tops and bottoms in the order picked, the coat last as the outer layer.
    assert [(category, outer) for _, category, outer in calls] == [
        ("upper", False),
        ("lower", False),
        ("upper", True),
    ]
    assert sent[0].url.endswith("/dashboard/try-on")


@pytest.mark.usefixtures("enabled")
class TestOnePerLayer:
    @pytest.fixture(autouse=True)
    def queue(self, monkeypatch):
        monkeypatch.setattr("app.api.try_on._enqueue", AsyncMock())

    @pytest.mark.parametrize(
        "types",
        [["t-shirt", "shirt"], ["jeans", "skirt"], ["sweater", "hoodie"], ["jacket", "coat"],
         ["dress", "t-shirt"], ["dress", "jeans"], ["suit", "blazer"]],
    )  # fmt: skip
    async def test_two_items_on_one_layer_are_refused(
        self, client, auth_headers, db_session, test_user, make_item, storage, types
    ):
        _, ids = await _outfit(db_session, test_user, make_item, storage, types)

        response = await client.post(
            "/api/v1/try-on-picks",
            json={"item_ids": [str(i) for i in ids.values()]},
            headers=auth_headers,
        )

        assert response.status_code == 400
        assert response.json()["error_code"] == "TRY_ON_SAME_LAYER"

    async def test_a_shirt_trousers_jumper_and_jacket_go_together(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        types = ["shirt", "pants", "sweater", "jacket"]
        _, ids = await _outfit(db_session, test_user, make_item, storage, types)

        response = await client.post(
            "/api/v1/try-on-picks",
            json={"item_ids": [str(i) for i in ids.values()]},
            headers=auth_headers,
        )

        assert response.status_code == 202, response.text


@pytest.mark.usefixtures("enabled")
class TestTryOnFiles:
    async def _row(self, db_session, user, outfit, storage, name, status="completed"):
        folder = storage / str(user.id) / "try-on"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{name}.jpg").write_bytes(b"x")
        row = OutfitTryOn(
            user_id=user.id,
            outfit_id=outfit.id,
            status=status,
            result_path=f"{user.id}/try-on/{name}.jpg",
        )
        db_session.add(row)
        await db_session.commit()
        return folder / f"{name}.jpg"

    async def test_delete_removes_the_looks_try_ons_and_their_files(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["t-shirt"])
        first = await self._row(db_session, test_user, outfit, storage, "first")
        second = await self._row(db_session, test_user, outfit, storage, "second")

        response = await client.delete(f"/api/v1/try-on/outfits/{outfit.id}", headers=auth_headers)

        assert response.status_code == 204
        assert not first.exists() and not second.exists()
        left = await db_session.scalar(
            select(func.count()).select_from(OutfitTryOn).where(OutfitTryOn.outfit_id == outfit.id)
        )
        assert left == 0

    async def test_delete_waits_for_a_running_try_on(
        self, client, auth_headers, db_session, test_user, make_item, storage
    ):
        outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["t-shirt"])
        path = await self._row(db_session, test_user, outfit, storage, "busy", "processing")

        response = await client.delete(f"/api/v1/try-on/outfits/{outfit.id}", headers=auth_headers)

        assert response.status_code == 409
        assert path.exists()

    async def test_the_nightly_sweep_deletes_only_old_files_nothing_uses(
        self, db_session, test_user, make_item, storage
    ):
        outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["t-shirt"])
        kept = await self._row(db_session, test_user, outfit, storage, "kept")
        folder = kept.parent
        stale, fresh = folder / "stale.jpg", folder / "fresh.jpg"
        stale.write_bytes(b"x")
        fresh.write_bytes(b"x")
        day_ago = time.time() - 2 * 24 * 3600
        for path in (kept, stale):
            os.utime(path, (day_ago, day_ago))

        deleted = await purge_unused_try_on_files(db_session, storage)

        assert deleted == 1
        assert kept.exists() and fresh.exists() and not stale.exists()


@pytest.mark.usefixtures("enabled")
async def test_a_finished_try_on_replaces_the_looks_older_ones(
    db_session, session_maker, test_user, make_item, storage, monkeypatch
):
    outfit, _ = await _outfit(db_session, test_user, make_item, storage, ["t-shirt"])
    images = ImageService(storage_path=str(storage))
    old_paths = images.store_try_on_image(test_user.id, jpeg("red"))
    old = OutfitTryOn(
        user_id=test_user.id,
        outfit_id=outfit.id,
        status="completed",
        result_path=old_paths["image_path"],
        result_medium_path=old_paths["medium_path"],
    )
    db_session.add(old)
    await db_session.commit()
    old_id = old.id
    row_id = (await _row(db_session, test_user, outfit)).id
    render, _ = _fake_render()
    monkeypatch.setattr(try_on, "render", render)
    monkeypatch.setattr(outfit_worker, "_notify_ready", AsyncMock())

    result = await generate_outfit_try_on({"db_session_factory": session_maker}, str(row_id))

    assert result["status"] == "completed", result
    assert await _reload(db_session, old_id) is None
    assert not (storage / old_paths["image_path"]).exists()
    assert not (storage / old_paths["medium_path"]).exists()
    assert (await _reload(db_session, row_id)).status == "completed"
