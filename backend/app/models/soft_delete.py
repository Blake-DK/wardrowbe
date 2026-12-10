"""Deleted items stay in the database for a while (Recently deleted) but are hidden everywhere.

Rather than a `deleted_at IS NULL` in every query, which one forgotten query would break, every
ORM SELECT gets the filter added here: items with deleted_at set are left out, and so are the
rows that belong to them (outfit places, photos, history, photo matches, try-ons, pairs). An
outfit that holds a deleted item therefore shows without it, and shows it again after a restore,
because its outfit_items row is never touched.

Code that must see deleted items (Recently deleted, restore, delete forever, the purge job and
the purchase import's duplicate check) asks for them with
`.execution_options(include_deleted=True)`.

Only SELECTs are filtered: an UPDATE or DELETE by id is left as written.
"""

from sqlalchemy import and_, column, event, exists, table
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

from app.models.item import ClothingItem, ItemHistory, ItemImage, ItemNotDuplicate, WashHistory
from app.models.learning import ItemPairScore
from app.models.outfit import OutfitItem
from app.models.photo_suggestion import PhotoSearchHint, PhotoSuggestion
from app.models.try_on import GarmentTryOn

INCLUDE_DELETED = "include_deleted"

# A plain table, not the mapped class, so the filter is not applied to its own subquery.
_items = table("clothing_items", column("id"), column("deleted_at"))


def _item_not_deleted(item_id_column):
    return ~exists().where(_items.c.id == item_id_column, _items.c.deleted_at.is_not(None))


# Each filter is its own lambda: SQLAlchemy caches a lambda's SQL by its code, so one lambda
# shared between columns would reuse the first column's SQL for the others.
_ITEM_ROW_FILTERS = [
    (OutfitItem, lambda cls: _item_not_deleted(cls.item_id)),
    (ItemImage, lambda cls: _item_not_deleted(cls.item_id)),
    (ItemHistory, lambda cls: _item_not_deleted(cls.item_id)),
    (WashHistory, lambda cls: _item_not_deleted(cls.item_id)),
    # One filter per model: a second one for the same model would replace the first.
    (
        ItemNotDuplicate,
        lambda cls: and_(_item_not_deleted(cls.item_a_id), _item_not_deleted(cls.item_b_id)),
    ),
    (
        ItemPairScore,
        lambda cls: and_(_item_not_deleted(cls.item1_id), _item_not_deleted(cls.item2_id)),
    ),
    (PhotoSuggestion, lambda cls: _item_not_deleted(cls.item_id)),
    (PhotoSearchHint, lambda cls: _item_not_deleted(cls.item_id)),
    (GarmentTryOn, lambda cls: _item_not_deleted(cls.item_id)),
]


def _criteria():
    yield with_loader_criteria(
        ClothingItem,
        lambda cls: cls.deleted_at.is_(None),
        include_aliases=True,
        track_closure_variables=False,
    )
    for model, where in _ITEM_ROW_FILTERS:
        yield with_loader_criteria(
            model, where, include_aliases=True, track_closure_variables=False
        )


@event.listens_for(Session, "do_orm_execute")
def _hide_deleted_items(state: ORMExecuteState) -> None:
    if (
        not state.is_select
        # Loads of attributes or relationships of an object already loaded: the statement that
        # loaded it carried the filter (or asked for deleted items) and passes it on.
        or state.is_column_load
        or state.is_relationship_load
        or state.execution_options.get(INCLUDE_DELETED, False)
    ):
        return
    state.statement = state.statement.options(*_criteria())
