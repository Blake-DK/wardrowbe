"""Item types people add to the built-in list."""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from app.database import DbSession
from app.models.item_type import CustomItemType
from app.models.user import User
from app.services.item_types import refresh_custom_types, type_value
from app.utils.auth import get_current_user
from app.utils.errors import CodedHTTPException
from app.utils.garment_vocabulary import ROLES, TYPE_SYNONYMS, TYPES

router = APIRouter(prefix="/item-types", tags=["Item types"])


class ItemTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    value: str
    role: str


class ItemTypeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    role: str


@router.get("", response_model=list[ItemTypeOut])
async def list_item_types(
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[CustomItemType]:
    rows = await db.execute(select(CustomItemType).order_by(CustomItemType.value))
    return list(rows.scalars())


@router.post("", response_model=ItemTypeOut, status_code=status.HTTP_201_CREATED)
async def add_item_type(
    request: ItemTypeCreate,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> CustomItemType:
    value = type_value(request.name)
    if value is None or request.role not in ROLES:
        raise CodedHTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "ITEM_TYPE_INVALID",
            "Use letters, numbers and spaces for the name, and pick how it is worn",
        )
    # A synonym ("trousers") is a built-in type under another name.
    if value in TYPES or value in TYPE_SYNONYMS or await db.get(CustomItemType, value) is not None:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "ITEM_TYPE_EXISTS", "That type is already in the list"
        )
    item_type = CustomItemType(value=value, role=request.role)
    db.add(item_type)
    await db.flush()
    await refresh_custom_types(db, max_age=0)
    return item_type


# Items of a removed type keep it: it only leaves the list people pick from.
@router.delete("/{value}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_item_type(
    value: str,
    db: DbSession,
    current_user: Annotated[User, Depends(get_current_user)],
) -> Response:
    await db.execute(delete(CustomItemType).where(CustomItemType.value == value))
    await refresh_custom_types(db, max_age=0)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
