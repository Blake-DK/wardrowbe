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
    async def test_lists_the_wardrobes_categories_and_types_with_defaults(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        await _item(db_session, test_user, "jeans")
        await _item(db_session, test_user, "pants")
        await _item(db_session, test_user, "t-shirt")
        await _item(db_session, test_user, "coat", is_archived=True)

        response = await client.get(WASH, headers=auth_headers)

        assert response.status_code == 200
        assert response.json()["categories"] == [
            {
                "category": "tops",
                "own": None,
                "items": 1,
                "types": [{"type": "t-shirt", "default": 1, "own": None, "items": 1}],
            },
            {
                "category": "bottoms",
                "own": None,
                "items": 2,
                "types": [
                    {"type": "jeans", "default": 6, "own": None, "items": 1},
                    {"type": "pants", "default": 4, "own": None, "items": 1},
                ],
            },
        ]

    @pytest.mark.asyncio
    async def test_a_category_number_applies_and_a_type_number_wins(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        pants = (await _item(db_session, test_user, "pants", wears_since_wash=2)).id
        jeans = (await _item(db_session, test_user, "jeans", wears_since_wash=2)).id
        own_number = (
            await _item(db_session, test_user, "shorts", wears_since_wash=2, wash_interval=10)
        ).id

        response = await client.patch(
            WASH,
            json={"categories": {"bottoms": 2}, "types": {"jeans": 3}},
            headers=auth_headers,
        )

        assert response.status_code == 200
        bottoms = response.json()["categories"][0]
        assert bottoms["category"] == "bottoms"
        assert bottoms["own"] == 2
        assert {t["type"]: t["own"] for t in bottoms["types"]} == {
            "jeans": 3,
            "pants": None,
            "shorts": None,
        }
        got = {}
        for item_id in (pants, jeans, own_number):
            body = (await client.get(f"/api/v1/items/{item_id}", headers=auth_headers)).json()
            got[body["type"]] = (body["effective_wash_interval"], body["needs_wash"])
            assert "owner_wash_settings" not in body
        assert got == {"pants": (2, True), "jeans": (3, False), "shorts": (10, False)}

    @pytest.mark.asyncio
    async def test_raising_the_number_clears_needs_a_wash(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        tee = (
            await _item(db_session, test_user, "t-shirt", wears_since_wash=1, needs_wash=True)
        ).id

        await client.patch(WASH, json={"categories": {"tops": 3}}, headers=auth_headers)

        item = (await client.get(f"/api/v1/items/{tee}", headers=auth_headers)).json()
        assert item["needs_wash"] is False

    @pytest.mark.asyncio
    async def test_a_wear_counts_against_the_category_number(
        self, client: AsyncClient, auth_headers, db_session: AsyncSession, test_user
    ):
        jeans = (await _item(db_session, test_user, "jeans")).id
        await client.patch(WASH, json={"categories": {"bottoms": 1}}, headers=auth_headers)

        worn = await client.post(f"/api/v1/items/{jeans}/wear", json={}, headers=auth_headers)

        assert worn.status_code == 200
        assert worn.json()["needs_wash"] is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "body",
        [
            {"categories": {"bottoms": 0}},
            {"types": {"jeans": 100}},
            {"categories": {"trousers": 2}},
        ],
    )
    async def test_bad_numbers_and_unknown_categories_are_refused(
        self, client: AsyncClient, auth_headers, body
    ):
        response = await client.patch(WASH, json=body, headers=auth_headers)
        assert response.status_code == 422
