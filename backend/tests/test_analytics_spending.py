from datetime import date
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item import ClothingItem, ItemStatus


def _item(user_id, type_: str, price: str | None, bought: date | None, **extra) -> ClothingItem:
    return ClothingItem(
        user_id=user_id,
        type=type_,
        image_path="test/item.jpg",
        status=extra.pop("status", ItemStatus.ready),
        purchase_price=Decimal(price) if price is not None else None,
        purchase_date=bought,
        **extra,
    )


@pytest.mark.asyncio
async def test_spending_totals_by_year_and_type(
    client: AsyncClient, test_user, auth_headers, db_session: AsyncSession
):
    db_session.add_all(
        [
            _item(test_user.id, "jeans", "80.00", date(2023, 5, 1)),
            _item(test_user.id, "jeans", "20.50", date(2024, 1, 10)),
            _item(test_user.id, "shirt", "30.00", date(2024, 6, 1)),
            _item(test_user.id, "coat", "100.00", None),
            # Not counted: no price, or no longer in the wardrobe.
            _item(test_user.id, "shirt", None, date(2024, 6, 1)),
            _item(test_user.id, "coat", "500.00", date(2022, 1, 1), is_archived=True),
            _item(test_user.id, "coat", "400.00", date(2022, 1, 1), status=ItemStatus.archived),
        ]
    )
    await db_session.commit()

    response = await client.get("/api/v1/analytics", headers=auth_headers)

    assert response.status_code == 200, response.text
    spending = response.json()["spending"]
    assert spending["total"] == 230.5
    assert spending["priced_items"] == 4
    assert spending["average"] == 57.63
    assert spending["by_year"] == [
        {"year": 2023, "total": 80.0, "count": 1},
        {"year": 2024, "total": 50.5, "count": 2},
    ]
    assert spending["undated_total"] == 100.0
    assert spending["undated_count"] == 1
    # Biggest spend first.
    assert spending["by_type"] == [
        {"type": "jeans", "total": 100.5, "count": 2},
        {"type": "coat", "total": 100.0, "count": 1},
        {"type": "shirt", "total": 30.0, "count": 1},
    ]


@pytest.mark.asyncio
async def test_spending_is_empty_without_prices(client: AsyncClient, test_user, auth_headers):
    response = await client.get("/api/v1/analytics", headers=auth_headers)

    assert response.status_code == 200, response.text
    assert response.json()["spending"] == {
        "total": 0.0,
        "priced_items": 0,
        "average": None,
        "cost_per_wear": None,
        "best_value": [],
        "least_value": [],
        "by_year": [],
        "undated_total": 0.0,
        "undated_count": 0,
        "by_type": [],
    }


@pytest.mark.asyncio
async def test_spending_leaves_out_types_that_cost_nothing(
    client: AsyncClient, test_user, auth_headers, db_session: AsyncSession
):
    db_session.add_all(
        [
            _item(test_user.id, "jeans", "40.00", date(2024, 1, 10)),
            _item(test_user.id, "scarf", "0.00", date(2024, 1, 10)),
        ]
    )
    await db_session.commit()

    response = await client.get("/api/v1/analytics", headers=auth_headers)

    assert response.status_code == 200, response.text
    spending = response.json()["spending"]
    # The free scarf is still a priced item, but gets no 0.00 row of its own.
    assert spending["priced_items"] == 2
    assert spending["by_type"] == [{"type": "jeans", "total": 40.0, "count": 1}]


@pytest.mark.asyncio
async def test_total_items_counts_what_the_wardrobe_lists(
    client: AsyncClient, test_user, auth_headers, db_session: AsyncSession
):
    db_session.add_all(
        [
            _item(test_user.id, "jeans", None, None),
            _item(test_user.id, "shirt", None, None, status=ItemStatus.processing),
            _item(test_user.id, "coat", None, None, status=ItemStatus.archived, is_archived=True),
        ]
    )
    await db_session.commit()

    response = await client.get("/api/v1/analytics", headers=auth_headers)

    assert response.status_code == 200, response.text
    wardrobe = response.json()["wardrobe"]
    assert wardrobe["total_items"] == 2
    assert wardrobe["items_by_status"]["archived"] == 1


@pytest.mark.asyncio
async def test_cost_per_wear_splits_the_price_over_the_wears(
    client: AsyncClient, test_user, auth_headers, db_session: AsyncSession
):
    db_session.add_all(
        [
            _item(test_user.id, "jeans", "60.00", None, wear_count=30, name="Everyday jeans"),
            _item(test_user.id, "coat", "90.00", None, wear_count=3, name="Wool coat"),
            _item(test_user.id, "shirt", "50.00", None, name="Party shirt"),
            # Not counted: no longer in the wardrobe.
            _item(test_user.id, "coat", "500.00", None, wear_count=1, is_archived=True),
        ]
    )
    await db_session.commit()

    response = await client.get("/api/v1/analytics", headers=auth_headers)

    spending = response.json()["spending"]
    # 200 spent over 33 wears.
    assert spending["cost_per_wear"] == 6.06
    assert [(i["name"], i["cost_per_wear"]) for i in spending["best_value"]] == [
        ("Everyday jeans", 2.0),
        ("Wool coat", 30.0),
    ]
    # Never worn counts as one wear, so the unworn shirt is the costliest per wear.
    assert [(i["name"], i["cost_per_wear"]) for i in spending["least_value"]] == [
        ("Party shirt", 50.0),
        ("Wool coat", 30.0),
        ("Everyday jeans", 2.0),
    ]
