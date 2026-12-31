"""The declaration of the example app: identity, config keys, API and pages."""

from pathlib import Path

from redberry_webkit.framework import ApiInfo, AppContext, AppInfo, ConfigKey, WebkitApp, build

from .api import build_router
from .pages import catalog, home, items


class ExampleApp(WebkitApp):
    """A small complete app: a dashboard, a list, the component catalogue and a JSON API."""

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

    def register(self, ctx: AppContext) -> None:
        """Declare the pages and the API routes; the pages and the API share one item store."""
        store = items.ItemStore()
        home.register(ctx)
        items.register(ctx, store)
        catalog.register(ctx)
        ctx.api(build_router(store))


running = build(ExampleApp())
asgi = running.asgi
