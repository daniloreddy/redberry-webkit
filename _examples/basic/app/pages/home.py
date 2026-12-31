"""The home page: the API requests received, in an area that reloads itself."""

from datetime import datetime

from redberry_webkit.framework import (
    AppContext,
    Card,
    Cell,
    Column,
    Component,
    PageRequest,
    PageResponse,
    StatusKind,
    Tone,
    ui,
)

_DEFAULT_SECONDS = 5


def register(ctx: AppContext) -> None:
    """Declare the home page and the route of its live area."""
    ctx.page("/", "Home", "home", _show).get("/requests", _refresh)


async def _show(req: PageRequest) -> PageResponse:
    notice = req.config.get("HOME_NOTICE", "").strip()
    if notice:
        return req.render(ui.title("Home"), ui.text(notice), await _requests(req))
    return req.render(ui.title("Home"), await _requests(req))


async def _refresh(req: PageRequest) -> PageResponse:
    return req.fragment(await _requests(req))


async def _requests(req: PageRequest) -> Component:
    stats = await req.metrics.get_stats(24)
    history = await req.metrics.get_history(10)
    rows = [
        [
            Cell.text(datetime.fromtimestamp(record.timestamp, req.timezone).strftime("%d/%m/%Y %H:%M:%S")),
            Cell.text(str((record.extra or {}).get("path", ""))),
            Cell.status(StatusKind.OK, "OK")
            if record.status == "ok"
            else Cell.status(StatusKind.ERR, "Errore", record.error_message or None),
            Cell.number(f"{record.duration_s * 1000:.0f} ms"),
        ]
        for record in history
    ]
    seconds = max(2, min(3600, req.config.get_int("REFRESH_INTERVAL", _DEFAULT_SECONDS)))
    return req.live(
        seconds,
        "/requests",
        ui.cards(
            Card("Richieste (24 ore)", str(stats["total_requests"]), Tone.PRIMARY),
            Card("Riuscite", str(stats["ok_requests"]), Tone.POSITIVE),
            Card("Errori", str(stats["error_requests"]), Tone.NEGATIVE),
        ),
        ui.section(
            "Richieste ricevute",
            ui.table(
                [Column.left("Ora"), Column.left("Percorso"), Column.left("Esito"), Column.right_aligned("Durata")],
                rows,
            ),
        ),
    )
