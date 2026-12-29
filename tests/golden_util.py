"""Compare rendered HTML with a golden file: parsed event lists, not bytes."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import TypeAlias

Event: TypeAlias = tuple[object, ...]


class _Collector(HTMLParser):
    """Collects start/end/text events, joining adjacent text events."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[Event] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.events.append(("start", tag, tuple(attrs)))

    def handle_endtag(self, tag: str) -> None:
        self.events.append(("end", tag))

    def handle_data(self, data: str) -> None:
        last = self.events[-1] if self.events else None
        if last is not None and last[0] == "text" and isinstance(last[1], str):
            self.events[-1] = ("text", last[1] + data)
        else:
            self.events.append(("text", data))


def _events(html: str) -> list[Event]:
    """Remove the whitespace between tags, then parse the HTML into events."""
    collapsed = re.sub(r">\s+<", "><", html).strip()
    parser = _Collector()
    parser.feed(collapsed)
    parser.close()
    return parser.events


def same_html(actual: str, golden: str) -> None:
    """Assert two HTML strings produce the same event list (attribute order counts)."""
    actual_events = _events(actual)
    golden_events = _events(golden)
    if actual_events == golden_events:
        return
    for index, (a, g) in enumerate(zip(actual_events, golden_events, strict=False)):
        if a != g:
            raise AssertionError(f"first difference at event {index}: actual {a!r} != golden {g!r}")
    raise AssertionError(f"event lists differ in length: actual {len(actual_events)} != golden {len(golden_events)}")
