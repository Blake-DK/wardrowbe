from contextlib import asynccontextmanager
from functools import partial
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from sqlalchemy import select

from app.config import get_settings
from app.models.try_on import GarmentTryOn, GarmentTryOnStatus, TryOnPhoto
from app.services import try_on
from app.services.image_service import ImageService
from app.services.try_on import TryOnError, build_workflow, render, try_on_defaults
from app.workers import try_on as try_on_worker
from app.workers.try_on import generate_try_on

COMFY = "http://comfy.test:8188"


def jpeg(colour: str = "red", size: tuple[int, int] = (60, 120)) -> bytes:
    out = BytesIO()
    Image.new("RGB", size, colour).save(out, format="JPEG")
    return out.getvalue()


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(get_settings(), "tryon_comfyui_url", COMFY)
    monkeypatch.setattr(get_settings(), "tryon_timeout", 300)
    monkeypatch.setattr(try_on, "POLL_SECONDS", 0)


@pytest.fixture
def storage(tmp_path, monkeypatch):
    service = partial(ImageService, storage_path=str(tmp_path))
    monkeypatch.setattr("app.api.try_on.ImageService", service)
    monkeypatch.setattr("app.workers.try_on.ImageService", service)
    return tmp_path


def comfy(history_entries, calls=None):
    """A fake ComfyUI. history_entries is what /history returns on each poll, in order."""
    polls = iter(history_entries)
    calls = calls if calls is not None else []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        path = request.url.path
        if path == "/upload/image":
            return httpx.Response(200, json={"name": f"up{len(calls)}.jpg"})
        if path == "/prompt":
            return httpx.Response(200, json={"prompt_id": "p1"})
        if path.startswith("/history/"):
            return httpx.Response(200, json=next(polls, {}))
        if path == "/view":
            return httpx.Response(200, content=jpeg("blue", (768, 1024)))
        return httpx.Response(200, json={})

    return httpx.MockTransport(handler)


def use_transport(monkeypatch, transport):
    real = httpx.AsyncClient
    monkeypatch.setattr(try_on.httpx, "AsyncClient", partial(real, transport=transport))


DONE = {
    "p1": {
        "status": {"status_str": "success"},
        "outputs": {"5": {"images": [{"filename": "r.png", "subfolder": "", "type": "output"}]}},
    }
}
ERROR = {"p1": {"status": {"status_str": "error"}, "outputs": {}}}


class TestTypeMapping:
    @pytest.mark.parametrize(
        "item_type,subtype,expected",
        [
            ("t-shirt", None, ("upper", "repaint")),
            ("shirt", "oxford", ("upper", "repaint")),
            ("sweater", None, ("upper", "repaint")),
            ("jacket", None, ("upper", "repaint")),
            ("coat", None, ("upper", "repaint")),
            ("tank-top", None, ("upper", "keep")),
            ("camisole", None, ("upper", "keep")),
            ("vest", "sweater-vest", ("upper", "keep")),
            ("jeans", None, ("lower", "repaint")),
            ("skirt", "mini", ("lower", "repaint")),
            ("shorts", None, ("lower", "repaint")),
            ("dress", "maxi", ("overall", "keep")),
            ("jumpsuit", None, ("overall", "keep")),
            ("shoes", None, None),
            ("bag", None, None),
            ("socks", None, None),
            ("", None, None),
        ],
    )
    def test_defaults(self, item_type, subtype, expected):
        assert try_on_defaults(item_type, subtype) == expected

    def test_workflow_gets_the_inputs(self):
        wf = build_workflow("me.jpg", "top.jpg", "lower", "keep")
        assert wf["1"]["inputs"]["image"] == "me.jpg"
        assert wf["2"]["inputs"]["image"] == "top.jpg"
        assert wf["3"]["inputs"]["cloth_type"] == "lower"
        assert wf["3"]["inputs"]["arms"] == "keep"
        # The garment cut-out and the colour match read the same category.
        assert wf["7"]["inputs"]["cloth_type"] == wf["8"]["inputs"]["cloth_type"] == "lower"
        # Only the masked area is pasted back onto the photo.
        assert wf["9"]["inputs"]["mask"] == ["3", 0]

    def test_an_outer_layer_pastes_back_only_the_garment(self):
        wf = build_workflow("me.jpg", "coat.jpg", "upper", "repaint", outer=True)
        assert wf["9"]["inputs"]["mask"] == ["8", 1]


@pytest.mark.usefixtures("enabled")
class TestRender:
    async def test_success(self, monkeypatch):
        calls = []
        use_transport(monkeypatch, comfy([{}, {}, DONE], calls))
        image, seconds = await render(jpeg(), jpeg(), "upper", "repaint")
        assert Image.open(BytesIO(image)).size == (768, 1024)
        assert seconds >= 0
        assert calls.count("/upload/image") == 2
        assert "/prompt" in calls and "/view" in calls

    async def test_comfyui_error(self, monkeypatch):
        use_transport(monkeypatch, comfy([ERROR]))
        with pytest.raises(TryOnError) as e:
            await render(jpeg(), jpeg(), "upper", "repaint")
        assert e.value.code == "TRY_ON_FAILED"

    async def test_unreachable(self, monkeypatch):
        def refuse(request):
            raise httpx.ConnectError("refused")

        use_transport(monkeypatch, httpx.MockTransport(refuse))
        with pytest.raises(TryOnError) as e:
            await render(jpeg(), jpeg(), "upper", "repaint")
        assert e.value.code == "TRY_ON_FAILED"

    async def test_timeout_cancels_the_render(self, monkeypatch):
        calls = []
        monkeypatch.setattr(get_settings(), "tryon_timeout", 0)
        use_transport(monkeypatch, comfy([], calls))
        with pytest.raises(TryOnError) as e:
            await render(jpeg(), jpeg(), "upper", "repaint")
        assert e.value.code == "TRY_ON_TIMED_OUT"
        assert "/interrupt" in calls


@asynccontextmanager
async def no_lock(*args, **kwargs):
    yield


@pytest.mark.usefixtures("enabled")
class TestJob:
    @pytest.fixture(autouse=True)
    def _no_lock(self, monkeypatch):
        monkeypatch.setattr(try_on_worker, "distributed_lock", no_lock)

    async def _setup(self, db_session, user, make_item, storage):
        images = ImageService(storage_path=str(storage))
        photo = images.store_try_on_image(user.id, jpeg("green"))
        db_session.add(TryOnPhoto(user_id=user.id, **photo))
        item_paths = images.store_try_on_image(user.id, jpeg("yellow"))
        item = await make_item(user, type="dress", image_path=item_paths["image_path"])
        row = GarmentTryOn(
            user_id=user.id,
            item_id=item.id,
            category="overall",
            arms="keep",
            status=GarmentTryOnStatus.pending,
        )
        db_session.add(row)
        await db_session.commit()
        await db_session.refresh(row)
        return row

    async def _reload(self, db_session, row_id):
        db_session.expire_all()
        return await db_session.get(GarmentTryOn, row_id)

    async def test_success_stores_result_and_duration(
        self, db_session, session_maker, test_user, make_item, storage, monkeypatch
    ):
        user_id = test_user.id
        row = await self._setup(db_session, test_user, make_item, storage)
        row_id = row.id
        use_transport(monkeypatch, comfy([DONE]))
        result = await generate_try_on({"db_session_factory": session_maker}, str(row_id))
        assert result["status"] == "completed"
        row = await self._reload(db_session, row_id)
        assert row.status == GarmentTryOnStatus.completed
        assert row.duration_seconds is not None
        assert row.result_path.startswith(f"{user_id}/try-on/")
        assert (storage / row.result_path).exists()

    async def test_failure_is_recorded(
        self, db_session, session_maker, test_user, make_item, storage, monkeypatch
    ):
        row = await self._setup(db_session, test_user, make_item, storage)
        row_id = row.id
        use_transport(monkeypatch, comfy([ERROR]))
        await generate_try_on({"db_session_factory": session_maker}, str(row_id))
        row = await self._reload(db_session, row_id)
        assert row.status == GarmentTryOnStatus.failed
        assert row.error_code == "TRY_ON_FAILED"
        assert row.result_path is None

    async def test_timeout_is_recorded(
        self, db_session, session_maker, test_user, make_item, storage, monkeypatch
    ):
        row = await self._setup(db_session, test_user, make_item, storage)
        row_id = row.id
        monkeypatch.setattr(get_settings(), "tryon_timeout", 0)
        use_transport(monkeypatch, comfy([]))
        await generate_try_on({"db_session_factory": session_maker}, str(row_id))
        row = await self._reload(db_session, row_id)
        assert row.error_code == "TRY_ON_TIMED_OUT"

    async def test_turned_off_meanwhile(
        self, db_session, session_maker, test_user, make_item, storage, monkeypatch
    ):
        row = await self._setup(db_session, test_user, make_item, storage)
        row_id = row.id
        monkeypatch.setattr(get_settings(), "tryon_comfyui_url", "")
        await generate_try_on({"db_session_factory": session_maker}, str(row_id))
        row = await self._reload(db_session, row_id)
        assert row.error_code == "TRY_ON_DISABLED"


class TestHidden:
    async def test_features_flag_off_without_url(self, client, monkeypatch):
        monkeypatch.setattr(get_settings(), "tryon_comfyui_url", "")
        response = await client.get("/api/v1/health/features")
        assert response.json()["try_on_enabled"] is False

    async def test_features_flag_on_with_url(self, client, enabled):
        response = await client.get("/api/v1/health/features")
        assert response.json()["try_on_enabled"] is True

    @pytest.mark.parametrize(
        "method,path",
        [
            ("get", "/api/v1/users/me/try-on-photo"),
            ("get", "/api/v1/try-on"),
            ("post", "/api/v1/try-on"),
        ],
    )
    async def test_routes_answer_disabled(self, client, auth_headers, monkeypatch, method, path):
        monkeypatch.setattr(get_settings(), "tryon_comfyui_url", "")
        response = await getattr(client, method)(path, headers=auth_headers)
        assert response.status_code == 503
        assert response.json()["error_code"] == "TRY_ON_DISABLED"

    async def test_photo_can_be_removed_while_off(self, client, auth_headers, monkeypatch):
        monkeypatch.setattr(get_settings(), "tryon_comfyui_url", "")
        response = await client.delete("/api/v1/users/me/try-on-photo", headers=auth_headers)
        assert response.status_code == 204


@pytest.mark.usefixtures("enabled", "storage")
class TestApi:
    @pytest.fixture(autouse=True)
    def queue(self, monkeypatch):
        enqueue = AsyncMock()
        monkeypatch.setattr("app.api.try_on._enqueue", enqueue)
        return enqueue

    async def _put_photo(self, client, headers):
        return await client.put(
            "/api/v1/users/me/try-on-photo",
            headers=headers,
            files={"image": ("me.jpg", jpeg("green"), "image/jpeg")},
        )

    async def test_photo_round_trip(self, client, auth_headers, storage, test_user):
        assert (
            await client.get("/api/v1/users/me/try-on-photo", headers=auth_headers)
        ).json() is None
        response = await self._put_photo(client, auth_headers)
        assert response.status_code == 200
        assert f"/{test_user.id}/try-on/" in response.json()["image_url"]
        files = list((storage / str(test_user.id) / "try-on").iterdir())
        assert len(files) == 2
        await self._put_photo(client, auth_headers)
        # Replacing it removes the old files.
        assert len(list((storage / str(test_user.id) / "try-on").iterdir())) == 2
        assert (
            await client.delete("/api/v1/users/me/try-on-photo", headers=auth_headers)
        ).status_code == 204
        assert list((storage / str(test_user.id) / "try-on").iterdir()) == []

    async def test_needs_a_photo_first(self, client, auth_headers, make_item, test_user):
        item = await make_item(test_user, type="jeans")
        response = await client.post(
            "/api/v1/try-on", headers=auth_headers, data={"item_id": str(item.id)}
        )
        assert response.status_code == 409
        assert response.json()["error_code"] == "TRY_ON_NO_PHOTO"

    async def test_item_uses_its_type(self, client, auth_headers, make_item, test_user, queue):
        await self._put_photo(client, auth_headers)
        item = await make_item(test_user, type="tank-top")
        defaults = await client.get(
            f"/api/v1/try-on/items/{item.id}/defaults", headers=auth_headers
        )
        assert defaults.json() == {"category": "upper", "arms": "keep"}
        response = await client.post(
            "/api/v1/try-on", headers=auth_headers, data={"item_id": str(item.id)}
        )
        assert response.status_code == 202
        body = response.json()
        assert (body["category"], body["arms"], body["status"]) == ("upper", "keep", "pending")
        queue.assert_awaited_once()

    async def test_override_and_one_at_a_time(self, client, auth_headers, make_item, test_user):
        await self._put_photo(client, auth_headers)
        item = await make_item(test_user, type="dress")
        first = await client.post(
            "/api/v1/try-on",
            headers=auth_headers,
            data={"item_id": str(item.id), "category": "upper", "arms": "repaint"},
        )
        assert (first.json()["category"], first.json()["arms"]) == ("upper", "repaint")
        second = await client.post(
            "/api/v1/try-on", headers=auth_headers, data={"item_id": str(item.id)}
        )
        assert second.status_code == 409
        assert second.json()["error_code"] == "TRY_ON_IN_PROGRESS"

    async def test_uploaded_garment_needs_a_category(self, client, auth_headers):
        await self._put_photo(client, auth_headers)
        files = {"garment": ("g.jpg", jpeg(), "image/jpeg")}
        response = await client.post("/api/v1/try-on", headers=auth_headers, files=files)
        assert response.json()["error_code"] == "TRY_ON_CATEGORY"
        response = await client.post(
            "/api/v1/try-on", headers=auth_headers, files=files, data={"category": "lower"}
        )
        assert response.status_code == 202
        assert response.json()["garment_url"]

    async def test_shoes_cannot_be_tried_on(self, client, auth_headers, make_item, test_user):
        await self._put_photo(client, auth_headers)
        item = await make_item(test_user, type="shoes")
        response = await client.post(
            "/api/v1/try-on", headers=auth_headers, data={"item_id": str(item.id)}
        )
        assert response.json()["error_code"] == "TRY_ON_NOT_WEARABLE"

    async def test_history_filter_and_delete(self, client, auth_headers, db_session, test_user):
        rows = [
            GarmentTryOn(user_id=test_user.id, category=c, arms="repaint", status=s)
            for c, s in (
                ("upper", GarmentTryOnStatus.completed),
                ("lower", GarmentTryOnStatus.failed),
            )
        ]
        db_session.add_all(rows)
        await db_session.commit()
        listed = (await client.get("/api/v1/try-on?category=lower", headers=auth_headers)).json()
        assert [r["id"] for r in listed] == [str(rows[1].id)]
        response = await client.delete(f"/api/v1/try-on/{rows[1].id}", headers=auth_headers)
        assert response.status_code == 204
        assert (
            await db_session.scalar(select(GarmentTryOn.id).where(GarmentTryOn.id == rows[1].id))
            is None
        )

    async def test_others_cannot_see_or_use(
        self, client, auth_headers, db_session, other_user, make_item
    ):
        theirs = GarmentTryOn(
            user_id=other_user.id,
            category="upper",
            arms="repaint",
            status=GarmentTryOnStatus.completed,
        )
        db_session.add(theirs)
        await db_session.commit()
        listed = (await client.get("/api/v1/try-on", headers=auth_headers)).json()
        assert str(theirs.id) not in [r["id"] for r in listed]
        assert (
            await client.get(f"/api/v1/try-on/{theirs.id}", headers=auth_headers)
        ).status_code == 404
        assert (
            await client.delete(f"/api/v1/try-on/{theirs.id}", headers=auth_headers)
        ).status_code == 404
        item = await make_item(other_user, type="jeans")
        defaults = await client.get(
            f"/api/v1/try-on/items/{item.id}/defaults", headers=auth_headers
        )
        assert defaults.status_code == 404

    async def test_unknown_id(self, client, auth_headers):
        response = await client.get(f"/api/v1/try-on/{uuid4()}", headers=auth_headers)
        assert response.status_code == 404


class TestPrivacy:
    async def test_family_cannot_open_try_on_files(
        self, client, auth_headers, db_session, test_user, other_user, tmp_path, monkeypatch
    ):
        from app.models.family import Family

        monkeypatch.setattr(
            "app.api.images.ImageService", partial(ImageService, storage_path=str(tmp_path))
        )
        family = Family(name="F", created_by=other_user.id, invite_code=uuid4().hex[:12])
        db_session.add(family)
        await db_session.flush()
        test_user.family_id = family.id
        other_user.family_id = family.id
        await db_session.commit()
        folder = tmp_path / str(other_user.id)
        (folder / "try-on").mkdir(parents=True)
        (folder / "item.jpg").write_bytes(jpeg())
        (folder / "try-on" / "me.jpg").write_bytes(jpeg())

        item = await client.get(f"/api/v1/images/{other_user.id}/item.jpg", headers=auth_headers)
        assert item.status_code == 200
        photo = await client.get(
            f"/api/v1/images/{other_user.id}/try-on/me.jpg", headers=auth_headers
        )
        assert photo.status_code == 401

    async def test_owner_opens_own_try_on_file(
        self, client, auth_headers, test_user, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(
            "app.api.images.ImageService", partial(ImageService, storage_path=str(tmp_path))
        )
        (tmp_path / str(test_user.id) / "try-on").mkdir(parents=True)
        (tmp_path / str(test_user.id) / "try-on" / "me.jpg").write_bytes(jpeg())
        response = await client.get(
            f"/api/v1/images/{test_user.id}/try-on/me.jpg", headers=auth_headers
        )
        assert response.status_code == 200

    async def test_other_subfolders_are_refused(self, client, auth_headers, test_user):
        response = await client.get(
            f"/api/v1/images/{test_user.id}/other/me.jpg", headers=auth_headers
        )
        assert response.status_code == 400

    def test_blocked_while_acting_as(self):
        from unittest.mock import MagicMock

        from app.utils.auth import _blocked_while_acting

        for path in ("/api/v1/try-on", "/api/v1/users/me/try-on-photo", "/api/v1/try-on/x"):
            assert _blocked_while_acting(MagicMock(url=MagicMock(path=path), method="GET"))
