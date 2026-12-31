"""The declaration of the example app: identity, config keys, API, MCP, notifications and pages."""

from pathlib import Path

from redberry_webkit.framework import (
    ApiInfo,
    AppContext,
    AppInfo,
    ConfigKey,
    McpInfo,
    NotifyInfo,
    WebkitApp,
    build,
)

from .api import build_router
from .mcp_tools import build_server
from .pages import catalog, home, items


class ExampleApp(WebkitApp):
    """A small complete app: a dashboard, a list, the component catalogue, a JSON API, MCP and notifications."""

    def __init__(self) -> None:
        """Create the item store that the list page, the API and the MCP tools share."""
        self._store = items.ItemStore()

    def info(self) -> AppInfo:
        """The app's identity."""
        return AppInfo("Esempio", "webkit_example", Path(__file__).resolve().parent.parent, footer_right="Esempio")

    def config(self) -> list[ConfigKey]:
        """The two keys the home page reads."""
        return [
            ConfigKey.text(
                "HOME_NOTICE",
                "Avviso in home",
                help="Testo mostrato nella pagina iniziale. Senza testo non compare",
            ),
            ConfigKey.number(
                "REFRESH_INTERVAL",
                "Intervallo di aggiornamento (s)",
                default=5,
                help="Da 2 a 3600",
            ),
        ]

    def api(self) -> ApiInfo:
        """The JSON API, under `/api/v1`."""
        return ApiInfo("/api/v1")

    def mcp(self) -> McpInfo:
        """The MCP endpoint at `/mcp`, with the read-only tool `example_items_list`."""
        return McpInfo(build_server=lambda: build_server(self._store))

    def notifications(self) -> NotifyInfo:
        """Telegram and email channels, configured from the settings page."""
        return NotifyInfo()

    def register(self, ctx: AppContext) -> None:
        """Declare the pages and the API routes; the pages, the API and the MCP tools share one item store."""
        home.register(ctx)
        items.register(ctx, self._store)
        catalog.register(ctx)
        ctx.api(build_router(self._store))


running = build(ExampleApp())
asgi = running.asgi
