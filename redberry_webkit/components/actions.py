"""The action components of the catalogue (COMPONENTS.md §Actions): buttons, segments, toolbar."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from markupsafe import Markup

from .base import (
    Component,
    check_href,
    check_local_path,
    check_present,
    check_region_id,
    check_sequence,
    check_text,
    join,
    make,
    rel_attr,
)

_RE_HIDDEN_NAME: Final = re.compile(r"[A-Za-z0-9_.-]+")

_ACTION_KINDS: Final = frozenset({"button", "postbutton", "actionbutton", "link"})


class ButtonVariant(StrEnum):
    """The three looks of a button: primary, secondary, danger."""

    PRIMARY = "primary"
    SECONDARY = "secondary"
    DANGER = "danger"


@dataclass(frozen=True, slots=True)
class Segment:
    """One link of a segments row: a label, an href and the active flag."""

    label: str
    href: str
    active: bool = False

    def __post_init__(self) -> None:
        """Check the label, the href and the active flag."""
        check_text("segment label", self.label)
        check_href(self.href)
        if not isinstance(self.active, bool):
            raise TypeError(f"segment active must be a bool, got {type(self.active).__name__}")


def button(label: str, href: str, variant: ButtonVariant = ButtonVariant.PRIMARY, small: bool = False) -> Component:
    """A link that looks like a button; `href` follows the rule of `link`."""
    text = check_text("button label", label)
    target = check_href(href)
    _check_variant(variant)
    html = Markup('<a class="{}" href="{}"{}>{}</a>').format(
        _button_classes(variant, small), target, rel_attr(target), text
    )
    return make("button", html)


def post_button(
    label: str,
    action: str,
    variant: ButtonVariant = ButtonVariant.PRIMARY,
    confirm: str | None = None,
    hidden: Mapping[str, str] | None = None,
    small: bool = False,
) -> Component:
    """A form with one button that POSTs to the application itself, with optional confirm and hidden fields."""
    text = check_text("button label", label)
    target = check_local_path("button action", action)
    _check_variant(variant)
    confirm_attr = Markup("")
    if confirm is not None:
        confirm_attr = Markup(' data-wk-confirm="{}"').format(check_text("button confirm", confirm))
    hidden_html = Markup(
        "".join(
            Markup('<input type="hidden" name="{}" value="{}">').format(name, value)
            for name, value in _check_hidden(hidden)
        )
    )
    button_html = Markup('<button class="{}" type="submit">{}</button>').format(_button_classes(variant, small), text)
    html = Markup('<form class="wk-inline-form" method="post" action="{}"{}>{}</form>').format(
        target, confirm_attr, hidden_html + button_html
    )
    return make("postbutton", html)


def segments(aria_label: str, items: Sequence[Segment]) -> Component:
    """A row of links where at most one is marked as the current one (a period selector)."""
    label = check_text("segments label", aria_label)
    entries = check_sequence("segments items", items)
    segs: list[Segment] = []
    for item in entries:
        if not isinstance(item, Segment):
            raise TypeError(f"segments items must be Segment, got {type(item).__name__}")
        segs.append(item)
    if not segs:
        raise ValueError("segments needs at least one item")
    if sum(1 for seg in segs if seg.active) > 1:
        raise ValueError("at most one segment can be active")
    links = Markup("".join(_segment_html(seg) for seg in segs))
    return make("segments", Markup('<nav class="wk-segments" aria-label="{}">{}</nav>').format(label, links))


def action_button(
    label: str,
    action: str,
    results_id: str,
    variant: ButtonVariant = ButtonVariant.PRIMARY,
    confirm: str | None = None,
) -> Component:
    """A button that POSTs with htmx and shows the answer inside the results region `results_id`."""
    text = check_text("button label", label)
    target = check_local_path("button action", action)
    region = check_region_id(results_id)
    _check_variant(variant)
    confirm_attr = Markup("")
    if confirm is not None:
        confirm_attr = Markup(' hx-confirm="{}"').format(check_text("button confirm", confirm))
    html = Markup(
        '<button class="wk-btn wk-btn-{}" type="button" hx-post="{}" hx-target="#wk-r-{}"'
        ' hx-swap="innerHTML" hx-select="unset"{}>{}</button>'
    ).format(variant.value, target, region, confirm_attr, text)
    return make("actionbutton", html)


def toolbar(*children: object) -> Component:
    """A row of actions: only button, postbutton, actionbutton and link children."""
    body = join("toolbar children", children, _ACTION_KINDS)
    return make("toolbar", Markup('<div class="wk-toolbar">{}</div>').format(body))


def _button_classes(variant: ButtonVariant, small: bool) -> str:
    """The class list of a button: base, variant and the small marker."""
    return f"wk-btn wk-btn-{variant.value}" + (" wk-btn-sm" if small else "")


def _check_variant(variant: object) -> None:
    """Validate a button variant."""
    if not isinstance(variant, ButtonVariant):
        raise TypeError(f"button variant must be a ButtonVariant, got {type(variant).__name__}")


def _check_hidden(hidden: Mapping[str, str] | None) -> list[tuple[str, str]]:
    """Validate the hidden fields: names match [A-Za-z0-9_.-]+, values are strings (may be empty)."""
    if hidden is None:
        return []
    if not isinstance(hidden, Mapping):
        raise TypeError(f"hidden fields must be a Mapping, got {type(hidden).__name__}")
    fields: list[tuple[str, str]] = []
    for name, value in hidden.items():
        if not isinstance(name, str) or not _RE_HIDDEN_NAME.fullmatch(name):
            raise ValueError(f"hidden field name must match [A-Za-z0-9_.-]+: {name!r}")
        fields.append((name, check_present(f"hidden field value of {name}", value)))
    return fields


def _segment_html(seg: Segment) -> Markup:
    """One segment link: the active one gets the primary look, wk-active and aria-current."""
    if seg.active:
        classes = "wk-btn wk-btn-primary wk-btn-sm wk-active"
        current = Markup(' aria-current="true"')
    else:
        classes = "wk-btn wk-btn-secondary wk-btn-sm"
        current = Markup("")
    return Markup('<a class="{}"{} href="{}"{}>{}</a>').format(
        classes, current, seg.href, rel_attr(seg.href), seg.label
    )
