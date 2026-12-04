"""The Wardrobe gaps page: staples, gaps read from the wardrobe, and the shopping list."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.item import ClothingItem, ItemStatus
from app.models.user import User
from app.models.wardrobe_want import WantStatus, WardrobeWant
from app.services.wardrobe_gaps import (
    STAPLES,
    WORN_OUT_WEARS,
    find_gaps,
    guess_staples_set,
    item_fits_staple,
    staples_for,
    tick_off_bought,
)

BASE = "/api/v1/wardrobe-gaps"


def _item(item_type: str, **fields) -> ClothingItem:
    return ClothingItem(id=uuid4(), type=item_type, image_path="x.jpg", **fields)


class TestStapleMatching:
    def test_a_white_tee_needs_white(self):
        staple = STAPLES["white-tee"]
        assert item_fits_staple(_item("t-shirt", primary_color="white"), staple)
        assert item_fits_staple(_item("t-shirt", primary_color="gray", colors=["white"]), staple)
        assert not item_fits_staple(_item("t-shirt", primary_color="red"), staple)
        assert not item_fits_staple(_item("shirt", primary_color="white"), staple)

    def test_a_staple_with_several_rules_matches_any_of_them(self):
        staple = STAPLES["warm-coat"]
        assert item_fits_staple(_item("coat", subtype="trench"), staple)
        assert item_fits_staple(_item("jacket", subtype="Puffer"), staple)
        assert not item_fits_staple(_item("jacket", subtype="bomber"), staple)
        assert not item_fits_staple(_item("jacket"), staple)

    def test_every_staple_uses_known_sets_and_types(self):
        from app.utils.garment_vocabulary import COLORS, TYPES

        for staple in STAPLES.values():
            assert set(staple["sets"]) <= {"menswear", "womenswear", "mixed"}
            for rule in staple["match"]:
                assert set(rule["types"]) <= set(TYPES), staple["key"]
                assert set(rule.get("colors", [])) <= set(COLORS), staple["key"]

    def test_each_list_has_its_own_staples(self):
        menswear = {s["key"] for s in staples_for("menswear")}
        womenswear = {s["key"] for s in staples_for("womenswear")}
        assert "polo" in menswear and "polo" not in womenswear
        assert "skirt" in womenswear and "skirt" not in menswear


class TestGuessingTheList:
    def test_guesses(self):
        assert guess_staples_set([]) == "mixed"
        assert guess_staples_set([_item("jeans"), _item("t-shirt")]) == "menswear"
        assert guess_staples_set([_item("dress"), _item("skirt")]) == "womenswear"
        both = [_item("dress"), _item("skirt"), _item("suit"), _item("tie")]
        assert guess_staples_set(both) == "mixed"


class TestGaps:
    def test_a_season_with_no_bottoms(self):
        items = [_item("t-shirt", season=["summer"]) for _ in range(3)]
        items += [_item("jeans", season=["winter"]), _item("sweater", season=["winter"])]
        keys = {(g.key, g.params.get("season"), g.params.get("part")) for g in find_gaps(items, [])}
        assert ("noSeasonPiece", "summer", "bottoms") in keys
        assert ("noSeasonPiece", "winter", "tops") not in keys

    def test_untagged_items_never_make_a_season_gap(self):
        items = [_item("t-shirt") for _ in range(3)] + [_item("jeans") for _ in range(2)]
        assert not [g for g in find_gaps(items, []) if g.key == "noSeasonPiece"]

    def test_an_occasion_with_too_few_pieces(self):
        items = [_item("t-shirt", formality="casual") for _ in range(4)]
        items.append(_item("shirt", formality="formal"))
        gaps = [g for g in find_gaps(items, ["casual", "formal"]) if g.key == "fewForOccasion"]
        assert [g.params for g in gaps] == [{"occasion": "formal", "count": 1}]

    def test_most_worn_pieces_come_first(self):
        tired = _item("jeans", wear_count=WORN_OUT_WEARS + 10)
        worn = _item("t-shirt", wear_count=WORN_OUT_WEARS)
        fresh = _item("t-shirt", wear_count=3)
        belt = _item("belt", wear_count=WORN_OUT_WEARS * 3)
        gap = next(g for g in find_gaps([fresh, worn, belt, tired], []) if g.key == "wearingOut")
        assert gap.item_ids == [tired.id, worn.id]

    def test_reuses_the_tops_and_bottoms_balance(self):
        items = [_item("t-shirt") for _ in range(8)] + [_item("jeans")]
        assert "insightMoreTopsThanBottoms" in {g.key for g in find_gaps(items, [])}


class TestTickingOff:
    def test_a_matching_item_added_later_marks_it_bought(self):
        then = datetime.now(UTC) - timedelta(days=2)
        staple_want = WardrobeWant(
            staple_key="white-tee", title="", status="wanted", created_at=then
        )
        typed_want = WardrobeWant(
            title="Navy jumper", type="sweater", color="navy", status="wanted", created_at=then
        )
        old = _item("t-shirt", primary_color="white", created_at=then - timedelta(days=1))
        new_red = _item("sweater", primary_color="red", created_at=datetime.now(UTC))
        assert not tick_off_bought([staple_want, typed_want], [old, new_red])

        new = _item("t-shirt", primary_color="white", created_at=datetime.now(UTC))
        assert tick_off_bought([staple_want, typed_want], [old, new_red, new])
        assert staple_want.status == WantStatus.bought and staple_want.bought_at
        assert typed_want.status == WantStatus.wanted


async def _add(db: AsyncSession, user: User, item_type: str, **fields) -> ClothingItem:
    item = ClothingItem(
        user_id=user.id,
        type=item_type,
        status=ItemStatus.ready,
        image_path=f"test/{uuid4()}.jpg",
        **fields,
    )
    db.add(item)
    await db.commit()
    return item


class TestApi:
    async def test_page_shows_owned_and_missing_staples(
        self, client: AsyncClient, db_session: AsyncSession, test_user: User, auth_headers
    ):
        tee = await _add(db_session, test_user, "t-shirt", primary_color="white", name="Plain tee")
        await _add(db_session, test_user, "jeans", primary_color="navy", is_archived=True)

        response = await client.get(BASE, headers=auth_headers)
        assert response.status_code == 200
        body = response.json()
        assert body["staples_set"] == "menswear" and body["staples_set_guessed"] is True
        staples = {row["key"]: row for row in body["staples"]}
        assert staples["white-tee"]["item"]["id"] == str(tee.id)
        assert staples["dark-jeans"]["item"] is None

    async def test_choosing_a_list(self, client: AsyncClient, auth_headers):
        response = await client.post(
            f"{BASE}/staples-set", json={"staples_set": "womenswear"}, headers=auth_headers
        )
        assert response.status_code == 204
        body = (await client.get(BASE, headers=auth_headers)).json()
        assert body["staples_set"] == "womenswear" and body["staples_set_guessed"] is False
        assert "skirt" in {row["key"] for row in body["staples"]}

        await client.post(f"{BASE}/staples-set", json={"staples_set": None}, headers=auth_headers)
        assert (await client.get(BASE, headers=auth_headers)).json()["staples_set_guessed"]

        bad = await client.post(
            f"{BASE}/staples-set", json={"staples_set": "kids"}, headers=auth_headers
        )
        assert bad.status_code == 422

    async def test_a_staple_has_one_row_that_changes(self, client: AsyncClient, auth_headers):
        first = await client.post(
            f"{BASE}/wants",
            json={"staple_key": "belt", "status": "dismissed"},
            headers=auth_headers,
        )
        assert first.status_code == 201
        again = await client.post(
            f"{BASE}/wants", json={"staple_key": "belt", "status": "wanted"}, headers=auth_headers
        )
        assert again.json()["id"] == first.json()["id"]

        body = (await client.get(BASE, headers=auth_headers)).json()
        belt = next(row for row in body["staples"] if row["key"] == "belt")
        assert belt["want_status"] == "wanted"
        assert len(body["wants"]) == 1

    async def test_shopping_list_round_trip(self, client: AsyncClient, auth_headers):
        created = await client.post(
            f"{BASE}/wants", json={"title": " Rain boots ", "type": "boots"}, headers=auth_headers
        )
        want = created.json()
        assert want["title"] == "Rain boots" and want["status"] == "wanted"

        bought = await client.patch(
            f"{BASE}/wants/{want['id']}", json={"status": "bought"}, headers=auth_headers
        )
        assert bought.json()["status"] == "bought" and bought.json()["bought_at"]
        back = await client.patch(
            f"{BASE}/wants/{want['id']}", json={"status": "wanted"}, headers=auth_headers
        )
        assert back.json()["bought_at"] is None

        deleted = await client.delete(f"{BASE}/wants/{want['id']}", headers=auth_headers)
        assert deleted.status_code == 204
        assert (await client.get(BASE, headers=auth_headers)).json()["wants"] == []

    async def test_bad_wants_are_refused(self, client: AsyncClient, auth_headers):
        no_title = await client.post(f"{BASE}/wants", json={"title": "  "}, headers=auth_headers)
        assert no_title.status_code == 422
        unknown = await client.post(
            f"{BASE}/wants", json={"staple_key": "cape"}, headers=auth_headers
        )
        assert unknown.status_code == 422
        missing = await client.patch(
            f"{BASE}/wants/{uuid4()}", json={"status": "bought"}, headers=auth_headers
        )
        assert missing.status_code == 404
        assert missing.json()["error_code"] == "WANT_NOT_FOUND"

    async def test_needs_sign_in(self, client: AsyncClient):
        assert (await client.get(BASE)).status_code == 401
