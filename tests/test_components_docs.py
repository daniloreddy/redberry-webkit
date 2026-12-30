"""The catalogue document names everything `ui` exports."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

import redberry_webkit
from redberry_webkit.components import ui

DOC = (Path(redberry_webkit.__file__).parent / "COMPONENTS.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ui.__all__)
def test_name_is_documented(name: str) -> None:
    # A function needs its call written out: a bare word such as "text" would match any prose.
    pattern = rf"\bui\.{name}\(" if inspect.isfunction(getattr(ui, name)) else rf"\b{name}\b"
    assert re.search(pattern, DOC), f"{name} is missing from COMPONENTS.md"
