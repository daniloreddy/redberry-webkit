"""The JSON API of the example: list and create items."""

from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StringConstraints

from .pages.items import MAX_NAME_LENGTH, MAX_QUANTITY, DuplicateItemError, Item, ItemStore


class NewItem(BaseModel):
    """The body of `POST /items`."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NAME_LENGTH)]
    quantity: int = Field(ge=0, le=MAX_QUANTITY)


def build_router(store: ItemStore) -> APIRouter:
    """The API routes over `store`."""
    router = APIRouter()

    @router.get("/items")
    async def list_items() -> list[Item]:
        return store.all()

    @router.post("/items", status_code=201)
    async def create_item(body: NewItem) -> Item:
        try:
            return store.add(body.name, body.quantity)
        except DuplicateItemError:
            raise HTTPException(status_code=409, detail="item already exists") from None

    return router
