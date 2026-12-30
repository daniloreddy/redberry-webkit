"""The list page: items held in memory with search, sorting, pager, add and delete."""

import re
from dataclasses import dataclass
from urllib.parse import urlencode

from redberry_webkit.framework import (
    AppContext,
    ButtonVariant,
    Cell,
    Column,
    FormErrors,
    FormField,
    Pager,
    PageRequest,
    PageResponse,
    Sort,
    ui,
)

MAX_NAME_LENGTH = 100
MAX_QUANTITY = 999_999

_PATH = "/ui/items"
_PAGE_SIZES = (5, 10, 25)
_NUMBER = re.compile(r"[0-9]{1,6}")
_SEED = (
    ("Albicocche", 12),
    ("Arance", 40),
    ("Banane", 25),
    ("Ciliegie", 8),
    ("Fichi", 3),
    ("Fragole", 18),
    ("Kiwi", 31),
    ("Mele", 57),
    ("Pere", 22),
    ("Pesche", 14),
    ("Prugne", 9),
    ("Uva", 46),
)


@dataclass(frozen=True)
class Item:
    """One item of the list."""

    id: int
    name: str
    quantity: int


class DuplicateItemError(ValueError):
    """An item with the same name already exists."""


class ItemStore:
    """The items, in memory: a restart goes back to the sample ones."""

    def __init__(self) -> None:
        """Start with the sample items."""
        self._items: dict[int, Item] = {}
        self._last_id = 0
        for name, quantity in _SEED:
            self.add(name, quantity)

    def all(self) -> list[Item]:
        """Every item, in insertion order."""
        return list(self._items.values())

    def add(self, name: str, quantity: int) -> Item:
        """Add an item; raises DuplicateItemError when the name is taken, whatever its case."""
        if any(item.name.casefold() == name.casefold() for item in self._items.values()):
            raise DuplicateItemError(name)
        self._last_id += 1
        item = Item(self._last_id, name, quantity)
        self._items[item.id] = item
        return item

    def remove(self, item_id: int) -> None:
        """Remove an item; an unknown id is ignored."""
        self._items.pop(item_id, None)


def register(ctx: AppContext, store: ItemStore) -> None:
    """Declare the list page, the add form's POST and the delete route."""

    async def show(req: PageRequest) -> PageResponse:
        return _render(req, store)

    async def add(req: PageRequest) -> PageResponse:
        form = await req.form()
        name = form.get("name").strip()
        quantity = form.get("quantity").strip()
        errors: dict[str, str] = {}
        if not name or len(name) > MAX_NAME_LENGTH:
            errors["name"] = "Il nome è obbligatorio, al massimo 100 caratteri."
        if not _NUMBER.fullmatch(quantity):
            errors["quantity"] = "La quantità è un numero intero da 0 a 999999."
        if not errors:
            try:
                store.add(name, int(quantity))
            except DuplicateItemError:
                errors["name"] = "Esiste già un articolo con questo nome."
            else:
                return req.redirect(_PATH)
        return _render(req, store, name, quantity, FormErrors(errors))

    async def delete(req: PageRequest) -> PageResponse:
        item_id = req.path_param("id")
        if _NUMBER.fullmatch(item_id):
            store.remove(int(item_id))
        return req.redirect(_PATH)

    ctx.page("/items", "Articoli", "list", show).post(add).post("/{id}/delete", delete)


def _render(
    req: PageRequest,
    store: ItemStore,
    name: str = "",
    quantity: str = "",
    errors: FormErrors | None = None,
) -> PageResponse:
    search = (req.query("q") or "").strip()
    sort_key = "quantity" if req.query("sort") == "quantity" else "name"
    desc = req.query("dir") == "desc"
    found = [item for item in store.all() if search.casefold() in item.name.casefold()]
    found.sort(key=lambda item: item.quantity if sort_key == "quantity" else item.name.casefold(), reverse=desc)

    filters = {"q": search} if search else {}
    table_href = f"{_PATH}?{urlencode(filters)}" if filters else _PATH
    pager_href = f"{_PATH}?{urlencode({**filters, 'sort': sort_key, 'dir': 'desc' if desc else 'asc'})}"
    size = _int_query(req, "per_page", _PAGE_SIZES[0])
    pager = Pager(
        _int_query(req, "page", 1),
        size if size in _PAGE_SIZES else _PAGE_SIZES[0],
        len(found),
        _PAGE_SIZES,
        pager_href,
    )
    rows = [
        [
            Cell.text(item.name),
            Cell.number(str(item.quantity)),
            Cell.actions(
                ui.post_button(
                    "Elimina",
                    f"{_PATH}/{item.id}/delete",
                    ButtonVariant.DANGER,
                    confirm=f"Eliminare {item.name}?",
                    small=True,
                )
            ),
        ]
        for item in found[pager.offset : pager.offset + pager.page_size]
    ]
    columns = [
        Column.left("Nome", "name"),
        Column.right_aligned("Quantità", "quantity"),
        Column.left("Azioni"),
    ]
    return req.render(
        ui.title("Articoli"),
        ui.search_form(_PATH, [FormField.search("q", "Cerca", value=search)], "Cerca", results_id="items"),
        ui.results("items", ui.table(columns, rows, Sort(sort_key, desc), table_href), ui.pager(pager)),
        ui.section(
            "Nuovo articolo",
            ui.form(
                _PATH,
                [
                    FormField.text("name", "Nome", value=name, required=True),
                    FormField.number("quantity", "Quantità", value=quantity, required=True),
                ],
                "Aggiungi",
                errors,
            ),
        ),
    )


def _int_query(req: PageRequest, name: str, default: int) -> int:
    value = req.query(name) or ""
    return int(value) if _NUMBER.fullmatch(value) else default
