"""Free type names that mean a built-in type ("trousers", "jumper") are saved as that type."""

import pytest
from httpx import AsyncClient

from app.schemas.item import ItemCreate
from app.services import item_types
from app.services.ai_service import AIService
from app.services.item_service import ItemService
from app.utils.garment_vocabulary import TYPES, builtin_type


@pytest.fixture(autouse=True)
def only_built_in_types_afterwards():
    yield
    item_types._apply([])
    item_types._loaded_at = float("-inf")


def test_a_synonym_becomes_its_built_in_type_and_anything_else_is_left_alone():
    assert builtin_type("Trousers") == "pants"
    assert builtin_type(" jumper ") == "sweater"
    assert builtin_type("Vest top") == "tank-top"
    assert builtin_type("pants") == "pants"
    assert builtin_type("kimono") == "kimono"
    assert builtin_type(None) is None


def test_every_synonym_names_a_built_in_type():
    from app.utils.garment_vocabulary import TYPE_SYNONYMS

    assert TYPE_SYNONYMS
    assert all(target in TYPES and name not in TYPES for name, target in TYPE_SYNONYMS.items())


def test_the_tagger_saves_a_synonym_as_the_built_in_type():
    tags = AIService()._parse_tags_from_response('{"type": "Trousers", "primary_color": "black"}')
    assert tags.type == "pants"
    assert tags.unrecognized_type is None


@pytest.mark.asyncio
async def test_a_new_item_named_by_a_synonym_is_saved_as_the_built_in_type(db_session, test_user):
    item = await ItemService(db_session).create(
        test_user.id, ItemCreate(type="jumper"), {"image_path": "test/jumper.jpg"}
    )
    assert item.type == "sweater"


@pytest.mark.asyncio
async def test_a_synonym_cannot_be_added_as_a_custom_type(client: AsyncClient, auth_headers):
    response = await client.post(
        "/api/v1/item-types", json={"name": "Trousers", "role": "bottom"}, headers=auth_headers
    )
    assert response.status_code == 409
    assert response.json()["error_code"] == "ITEM_TYPE_EXISTS"
