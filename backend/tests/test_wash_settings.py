import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item import ClothingItem, ItemStatus

WASH = "/api/v1/users/me/preferences/wash"


async def _item(db_session: AsyncSession, user, item_type: str, **fields) -> ClothingItem:
    item = ClothingItem(
        user_id=user.id, type=item_type, image_path="x.jpg", status=ItemStatus.ready, **fields
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    return item


class TestWashSettings:
    @pytest.mark.asyncio
    async def test_lists_the_wardrobes_types_with_their_defaults(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        await _item(db_session, test_user, "jeans")
        await _item(db_session, test_user, "jeans")
        await _item(db_session, test_user, "t-shirt")
        await _item(db_session, test_user, "coat", is_archived=True)

        response = await client.get(WASH, headers=auth_headers)

        assert response.status_code == 200
        assert response.json()["types"] == [
            {"type": "jeans", "default": 6, "own": None, "items": 2},
            {"type": "t-shirt", "default": 1, "own": None, "items": 1},
        ]

    @pytest.mark.asyncio
    async def test_own_number_applies_to_items_without_their_own(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        worn_twice = (await _item(db_session, test_user, "jeans", wears_since_wash=2)).id
        own_number = (
            await _item(db_session, test_user, "jeans", wears_since_wash=2, wash_interval=10)
        ).id

        response = await client.patch(
            WASH, json={"wash_intervals": {"jeans": 2}}, headers=auth_headers
        )

        assert response.status_code == 200
        assert response.json()["types"][0] == {
            "type": "jeans",
            "default": 6,
            "own": 2,
            "items": 2,
        }
        first = (await client.get(f"/api/v1/items/{worn_twice}", headers=auth_headers)).json()
        assert first["effective_wash_interval"] == 2
        assert first["needs_wash"] is True
        assert "owner_wash_interval" not in first
        second = (await client.get(f"/api/v1/items/{own_number}", headers=auth_headers)).json()
        assert second["effective_wash_interval"] == 10
        assert second["needs_wash"] is False

    @pytest.mark.asyncio
    async def test_raising_the_number_clears_needs_a_wash(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        tee = (
            await _item(db_session, test_user, "t-shirt", wears_since_wash=1, needs_wash=True)
        ).id

        await client.patch(WASH, json={"wash_intervals": {"t-shirt": 3}}, headers=auth_headers)

        item = (await client.get(f"/api/v1/items/{tee}", headers=auth_headers)).json()
        assert item["needs_wash"] is False

    @pytest.mark.asyncio
    async def test_a_wear_counts_against_the_own_number(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        jeans = (await _item(db_session, test_user, "jeans")).id
        await client.patch(WASH, json={"wash_intervals": {"jeans": 1}}, headers=auth_headers)

        worn = await client.post(f"/api/v1/items/{jeans}/wear", json={}, headers=auth_headers)

        assert worn.status_code == 200
        assert worn.json()["needs_wash"] is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("wears", [0, 100])
    async def test_out_of_range_numbers_are_refused(self, client: AsyncClient, auth_headers, wears):
        response = await client.patch(
            WASH, json={"wash_intervals": {"jeans": wears}}, headers=auth_headers
        )
        assert response.status_code == 422
