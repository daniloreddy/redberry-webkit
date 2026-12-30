"""The catalogue page: every component of `ui`, each used the way it is meant to be.

`ui.custom` is left out on purpose: a custom component needs a declaration and the owner's approval.
"""

from urllib.parse import urlencode

from redberry_webkit.framework import (
    AppContext,
    BannerKind,
    ButtonVariant,
    Card,
    Cell,
    Column,
    Component,
    FormErrors,
    FormField,
    Pager,
    PageRequest,
    PageResponse,
    Segment,
    StatusKind,
    Tone,
    ui,
)

_PATH = "/ui/catalog"
_PAGE_SIZES = (2, 5)
_FRUITS = ("Albicocca", "Arancia", "Banana", "Ciliegia", "Mela", "Pera", "Uva")
_PERIODS = (("day", "Giorno"), ("week", "Settimana"), ("month", "Mese"))


def register(ctx: AppContext) -> None:
    """Declare the catalogue page and the routes its actions call."""
    page = ctx.page("/catalog", "Catalogo", "chart", _show).post(_save)
    page.get("/clock", _clock).post("/notify", _notify).post("/check", _check).post("/greet", _greet)


async def _show(req: PageRequest) -> PageResponse:
    return _render(req)


async def _save(req: PageRequest) -> PageResponse:
    form = await req.form()
    if not form.get("name").strip():
        return _render(req, FormErrors({"name": "Il nome è obbligatorio."}, "Controlla i campi."))
    return req.redirect(_PATH)


async def _clock(req: PageRequest) -> PageResponse:
    return req.fragment(_live(req))


async def _notify(req: PageRequest) -> PageResponse:
    return req.redirect(_PATH)


async def _check(req: PageRequest) -> PageResponse:
    return req.fragment(ui.banner(BannerKind.OK, "Controllo completato."))


async def _greet(req: PageRequest) -> PageResponse:
    name = (await req.form()).get("who").strip()
    return req.fragment(ui.text(f"Ciao {name}" if name else "Ciao"))


def _live(req: PageRequest) -> Component:
    return req.live(30, "/clock", ui.muted("Questa area si aggiorna da sola."))


def _render(req: PageRequest, errors: FormErrors | None = None) -> PageResponse:
    return req.render(
        ui.title("Catalogo"),
        _texts(),
        _data(req),
        _actions(req),
        _forms(errors),
        _fruits(req),
        ui.section("Area viva", _live(req)),
        ui.section(
            "Grafico",
            ui.chart(
                {
                    "xAxis": {"type": "category", "data": ["Lun", "Mar", "Mer", "Gio", "Ven"]},
                    "yAxis": {"type": "value"},
                    "series": [{"type": "bar", "data": [5, 9, 4, 7, 11]}],
                },
                height_px=260,
            ),
        ),
    )


def _texts() -> Component:
    return ui.section(
        "Struttura",
        ui.grid(
            ui.panel(
                "Testi",
                ui.text("Un paragrafo."),
                ui.muted("Un paragrafo attenuato."),
                ui.bullet_list(["Primo", "Secondo"]),
                ui.link("Vai agli articoli", "/ui/items"),
            ),
            ui.panel(
                "Blocchi",
                ui.subsection("Sottosezione", ui.empty("Nessun dato")),
                ui.details("Dettagli", ui.pre("riga uno\nriga due")),
            ),
        ),
        ui.banner(BannerKind.INFO, "Un messaggio informativo."),
    )


def _data(req: PageRequest) -> Component:
    return ui.section(
        "Dati",
        ui.cards(Card("Valore", "42"), Card("In attenzione", "3", Tone.WARNING)),
        ui.table(
            [Column.left("Voce"), Column.left("Stato"), Column.left("Avanzamento"), Column.right_aligned("Totale")],
            [
                [
                    Cell.link("Articoli", "/ui/items"),
                    Cell.status(StatusKind.OK, "Attivo"),
                    Cell.progress(70, "70%"),
                    Cell.number("12"),
                ],
                [
                    Cell.muted("Archivio"),
                    Cell.status(StatusKind.WARN, "In pausa"),
                    Cell.progress(20, "20%"),
                    Cell.number("3"),
                ],
            ],
        ),
        ui.status(StatusKind.INFO, "In linea"),
        ui.key_values([("Applicazione", req.app_name), ("Fuso orario", str(req.timezone))]),
    )


def _actions(req: PageRequest) -> Component:
    current = req.query("period", "day")
    return ui.section(
        "Azioni",
        ui.segments(
            "Periodo",
            [Segment(label, f"{_PATH}?period={key}", key == current) for key, label in _PERIODS],
        ),
        ui.toolbar(
            ui.button("Articoli", "/ui/items", ButtonVariant.SECONDARY),
            ui.post_button("Notifica", f"{_PATH}/notify", confirm="Inviare la notifica?"),
            ui.action_button("Controlla", f"{_PATH}/check", "outcome"),
        ),
        ui.results("outcome"),
    )


def _forms(errors: FormErrors | None) -> Component:
    return ui.section(
        "Moduli",
        ui.form(
            _PATH,
            [
                FormField.text("name", "Nome", help="Obbligatorio."),
                FormField.number("age", "Età"),
                FormField.date("day", "Giorno"),
                FormField.textarea("notes", "Note"),
                FormField.password("code", "Codice"),
                FormField.select("kind", "Tipo", [("simple", "Semplice"), ("other", "Altro")], value="simple"),
                FormField.text("other", "Quale", show_when=("kind", "other")),
                FormField.checkbox("urgent", "Urgente"),
                FormField.file("attachment", "Allegato", accept=".txt"),
                FormField.hidden("source", "catalog"),
            ],
            "Salva",
            errors,
        ),
        ui.form_into("greeting", "Invio in corso…", f"{_PATH}/greet", [FormField.text("who", "Chi")], "Saluta"),
        ui.results("greeting"),
    )


def _fruits(req: PageRequest) -> Component:
    search = (req.query("q") or "").strip()
    found = [fruit for fruit in _FRUITS if search.casefold() in fruit.casefold()]
    base_href = f"{_PATH}?{urlencode({'q': search})}" if search else _PATH
    size = req.query("per_page")
    page = req.query("page") or ""
    pager = Pager(
        int(page) if page.isdecimal() and len(page) < 7 else 1,
        next((option for option in _PAGE_SIZES if str(option) == size), _PAGE_SIZES[0]),
        len(found),
        _PAGE_SIZES,
        base_href,
    )
    rows = [[Cell.text(fruit)] for fruit in found[pager.offset : pager.offset + pager.page_size]]
    return ui.section(
        "Ricerca",
        ui.search_form(_PATH, [FormField.search("q", "Frutto", value=search)], "Cerca", results_id="fruits"),
        ui.results("fruits", ui.table([Column.left("Frutto")], rows), ui.pager(pager)),
    )
