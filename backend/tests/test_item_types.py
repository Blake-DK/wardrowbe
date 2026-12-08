import pytest
from httpx import AsyncClient

from app.services import item_types
from app.services.item_types import type_value
from app.utils.clothing import deduplicate_by_body_slot
from app.utils.garment_vocabulary import ITEM_ROLE, NOT_IN_OUTFITS

BASE = "/api/v1/item-types"


@pytest.fixture(autouse=True)
def only_built_in_types_afterwards():
    yield
    item_types._apply([])
    item_types._loaded_at = float("-inf")


def test_a_name_becomes_a_lower_case_value_with_hyphens():
    assert type_value("  Sports  Bra ") == "sports-bra"
    assert type_value("Sarong") == "sarong"
    assert type_value("Écharpe d'été") is None
    assert type_value(" - ") is None
    assert type_value("x" * 51) is None


@pytest.mark.asyncio
async def test_an_added_type_is_listed_and_worn_as_its_role(client: AsyncClient, auth_headers):
    added = await client.post(
        BASE, json={"name": "Nursing Bra", "role": "underwear"}, headers=auth_headers
    )
    assert added.status_code == 201
    assert added.json() == {"value": "nursing-bra", "role": "underwear"}
    await client.post(BASE, json={"name": "Kimono", "role": "outer_layer"}, headers=auth_headers)

    listed = (await client.get(BASE, headers=auth_headers)).json()
    assert listed == [
        {"value": "kimono", "role": "outer_layer"},
        {"value": "nursing-bra", "role": "underwear"},
    ]
    assert ITEM_ROLE["kimono"] == "outer_layer"
    assert "nursing-bra" in NOT_IN_OUTFITS and "kimono" not in NOT_IN_OUTFITS
    # A second coat-like layer clashes with a jacket, as a built-in one would.
    assert deduplicate_by_body_slot(["a", "b"], {"a": "jacket", "b": "kimono"}) == ["a"]


@pytest.mark.asyncio
async def test_a_type_already_in_the_list_or_badly_named_is_refused(
    client: AsyncClient, auth_headers
):
    async def add(name, role="base_top"):
        response = await client.post(BASE, json={"name": name, "role": role}, headers=auth_headers)
        return response.status_code, response.json().get("error_code")

    assert await add("T-Shirt") == (409, "ITEM_TYPE_EXISTS")
    assert await add("Kimono") == (201, None)
    assert await add("kimono") == (409, "ITEM_TYPE_EXISTS")
    assert await add("a/b") == (422, "ITEM_TYPE_INVALID")
    assert await add("Sarong", role="somewhere") == (422, "ITEM_TYPE_INVALID")


@pytest.mark.asyncio
async def test_a_removed_type_leaves_the_list_and_loses_its_role(client: AsyncClient, auth_headers):
    await client.post(BASE, json={"name": "Nursing Bra", "role": "underwear"}, headers=auth_headers)

    removed = await client.delete(f"{BASE}/nursing-bra", headers=auth_headers)

    assert removed.status_code == 204
    assert (await client.get(BASE, headers=auth_headers)).json() == []
    assert "nursing-bra" not in ITEM_ROLE and "nursing-bra" not in NOT_IN_OUTFITS


@pytest.mark.asyncio
async def test_listing_needs_a_signed_in_user(client: AsyncClient):
    assert (await client.get(BASE)).status_code in (401, 403)
