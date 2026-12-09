"""Possible duplicates: grouping look-alike items and ruling pairs out."""

from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.models.item import ClothingItem, ItemStatus
from app.services.duplicates import group_duplicates

BASE = "/api/v1/duplicates"


def _item(**fields) -> ClothingItem:
    return ClothingItem(
        id=uuid4(),
        user_id=uuid4(),
        type=fields.pop("type", "t-shirt"),
        image_path="x.jpg",
        tags=fields.pop("tags", {}),
        **fields,
    )


class TestGrouping:
    def test_close_photos_same_link_and_same_details_are_grouped(self):
        a = _item(image_hash="ffff0000ffff0000")
        b = _item(image_hash="ffff0000ffff0003")  # 2 bits apart
        c = _item(tags={"source_url": "https://shop/p/1"})
        d = _item(tags={"source_url": "https://shop/p/1"})
        e = _item(brand="Acme", name="Logo  Tee", primary_color="navy")
        f = _item(brand="acme", name="logo tee", primary_color="navy")
        groups = group_duplicates([a, b, c, d, e, f], set())
        assert [({i.id for i in g.items}, g.reasons) for g in groups] == [
            ({a.id, b.id}, {"photo"}),
            ({c.id, d.id}, {"link"}),
            ({e.id, f.id}, {"details"}),
        ]

    def test_different_items_are_not_grouped(self):
        items = [
            _item(image_hash="ffff0000ffff0000"),
            _item(image_hash="0000ffff0000ffff"),
            _item(brand="Acme", name="Logo tee", primary_color="navy"),
            _item(brand="Acme", name="Logo tee", primary_color="black"),
            _item(brand=None, name="Tee"),
            _item(brand=None, name="Tee"),  # a name alone is too little
        ]
        assert group_duplicates(items, set()) == []

    def test_tagged_items_that_differ_are_kept_apart_whatever_the_photo(self):
        photo = "ffff0000ffff0000"
        differ = [
            ({"type": "shirt"}, {"type": "t-shirt"}),
            ({"primary_color": "white"}, {"primary_color": "cream"}),
            ({"pattern": "striped"}, {"pattern": "solid"}),
            ({"brand": "Acme"}, {"brand": "Other"}),
            ({"tags": {"size": "M"}}, {"tags": {"size": "L"}}),
            ({"tags": {"article_number": "1"}}, {"tags": {"article_number": "2"}}),
        ]
        for left, right in differ:
            base = {"primary_color": "white", "image_hash": photo}
            a = _item(**{**base, **left, "tags": {"source_url": "u", **left.get("tags", {})}})
            b = _item(**{**base, **right, "tags": {"source_url": "u", **right.get("tags", {})}})
            assert group_duplicates([a, b], set()) == [], (left, right)

    def test_tagged_items_that_agree_are_grouped_by_details_link_or_photo(self):
        article = {"article_number": "5902/322"}
        a = _item(primary_color="black", tags=dict(article))
        b = _item(primary_color="black", tags=dict(article), image_hash="ff00ff00ff00ff00")
        c = _item(primary_color="navy", image_hash="ffff0000ffff0000")
        d = _item(primary_color="navy", image_hash="ffff0000ffff0001")
        e = _item(primary_color="navy", brand="Acme", name="Tee")
        f = _item(primary_color="navy", brand=None, name="Tee")  # name without brands: too little
        groups = group_duplicates([a, b, c, d, e, f], set())
        assert [({i.id for i in g.items}, g.reasons) for g in groups] == [
            ({a.id, b.id}, {"details"}),
            ({c.id, d.id}, {"photo"}),
        ]

    def test_an_untagged_item_is_matched_on_its_photo(self):
        a = _item(image_hash="ffff0000ffff0000")  # not analysed yet
        b = _item(primary_color="red", type="dress", image_hash="ffff0000ffff0000")
        (group,) = group_duplicates([a, b], set())
        assert group.reasons == {"photo"}

    def test_a_ruled_out_pair_is_not_grouped_and_chains_join(self):
        a = _item(image_hash="ffff0000ffff0000")
        b = _item(image_hash="ffff0000ffff0000", tags={"source_url": "u"})
        c = _item(tags={"source_url": "u"})
        (group,) = group_duplicates([a, b, c], set())
        assert len(group.items) == 3
        assert group.reasons == {"photo", "link"}
        pair = tuple(sorted((a.id, b.id)))
        (group,) = group_duplicates([a, b, c], {pair})
        assert {i.id for i in group.items} == {b.id, c.id}


async def _add(db_session, user, **fields):
    item = ClothingItem(
        user_id=user.id,
        type="t-shirt",
        image_path=f"{user.id}/{uuid4().hex}.jpg",
        status=ItemStatus.ready,
        **fields,
    )
    db_session.add(item)
    await db_session.commit()
    return item


class TestRoutes:
    @pytest.mark.asyncio
    async def test_lists_groups_and_forgets_pairs_ruled_out(
        self, client: AsyncClient, auth_headers, test_user, other_user, db_session
    ):
        a = await _add(db_session, test_user, image_hash="ffff0000ffff0000")
        b = await _add(db_session, test_user, image_hash="ffff0000ffff0001")
        await _add(db_session, test_user, image_hash="ffff0000ffff0000", is_archived=True)
        await _add(db_session, other_user, image_hash="ffff0000ffff0000")

        body = (await client.get(BASE, headers=auth_headers)).json()
        (group,) = body["groups"]
        assert group["reasons"] == ["photo"]
        assert {i["id"] for i in group["items"]} == {str(a.id), str(b.id)}

        response = await client.post(
            f"{BASE}/not-duplicates",
            headers=auth_headers,
            json={"item_ids": [str(a.id), str(b.id)]},
        )
        assert response.status_code == 204
        again = await client.post(
            f"{BASE}/not-duplicates",
            headers=auth_headers,
            json={"item_ids": [str(b.id), str(a.id)]},
        )
        assert again.status_code == 204
        assert (await client.get(BASE, headers=auth_headers)).json() == {"groups": []}

    @pytest.mark.asyncio
    async def test_other_users_items_cannot_be_ruled_out(
        self, client: AsyncClient, auth_headers, test_user, other_user, db_session
    ):
        mine = await _add(db_session, test_user)
        theirs = await _add(db_session, other_user)

        response = await client.post(
            f"{BASE}/not-duplicates",
            headers=auth_headers,
            json={"item_ids": [str(mine.id), str(theirs.id)]},
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_one_item_twice_is_refused(
        self, client: AsyncClient, auth_headers, test_user, db_session
    ):
        mine = await _add(db_session, test_user)

        response = await client.post(
            f"{BASE}/not-duplicates", headers=auth_headers, json={"item_ids": [str(mine.id)] * 2}
        )

        assert response.status_code == 404
