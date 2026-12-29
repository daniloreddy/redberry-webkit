"""The form components of the catalogue (COMPONENTS.md §form, §formInto): typed fields, errors, dependent fields."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from markupsafe import Markup

from .base import (
    Component,
    check_local_path,
    check_present,
    check_region_id,
    check_sequence,
    check_text,
    make,
)

_RE_FIELD_NAME: Final = re.compile(r"[A-Za-z0-9_.-]+")
_RE_ACCEPT: Final = re.compile(r"[A-Za-z0-9.,/*+-]+")
_RE_DATE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

_KINDS: Final = frozenset(
    {"text", "number", "search", "date", "textarea", "password", "checkbox", "select", "file", "hidden"}
)


@dataclass(frozen=True, slots=True)
class FormField:
    """One field of a form: a typed input with a label, a current value, an optional help line and a dependent field."""

    name: str
    label: str
    kind: str
    value: str = ""
    help: str = ""
    required: bool = False
    checked: bool = False
    accept: str = ""
    options: tuple[tuple[str, str], ...] = ()
    show_when: tuple[str, str] | None = None

    def __post_init__(self) -> None:
        """Check the name, the kind, label/help, options, accept, show_when and the value rules."""
        check_present("field name", self.name)
        check_present("field value", self.value)
        check_present("field label", self.label)
        check_present("field help", self.help)
        check_present("field accept", self.accept)
        if not _RE_FIELD_NAME.fullmatch(self.name):
            raise ValueError(f"field name must match [A-Za-z0-9_.-]+: {self.name}")
        if self.kind not in _KINDS:
            raise ValueError(f"unknown field kind: {self.kind!r}")
        if not isinstance(self.required, bool):
            raise TypeError(f"field required must be a bool, got {type(self.required).__name__}")
        if not isinstance(self.checked, bool):
            raise TypeError(f"field checked must be a bool, got {type(self.checked).__name__}")
        if self.kind == "hidden":
            if self.label or self.help or self.required:
                raise ValueError("a hidden field has no label, no help, never required")
        else:
            check_text("field label", self.label)
        if self.help:
            check_text("field help", self.help)
            if self.kind == "checkbox":
                raise ValueError("a checkbox field has no help line")
        if self.kind == "select":
            options = _check_options(self.options)
            if not options:
                raise ValueError("a select field needs at least one option")
            object.__setattr__(self, "options", options)
        elif self.options:
            raise ValueError("only a select field takes options")
        if self.accept:
            if self.kind != "file":
                raise ValueError("only a file field takes accept")
            if not _RE_ACCEPT.fullmatch(self.accept):
                raise ValueError(f"accept must match [A-Za-z0-9.,/*+-]+: {self.accept}")
        if self.kind in ("password", "file"):
            object.__setattr__(self, "value", "")
        if self.kind == "date" and self.value:
            _check_date(self.value)
        when = self.show_when
        if when is not None:
            _check_show_when(self, when)

    @staticmethod
    def text(
        name: str,
        label: str,
        *,
        value: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A single-line text field."""
        return FormField(
            name=name, label=label, kind="text", value=value, help=help, required=required, show_when=show_when
        )

    @staticmethod
    def number(
        name: str,
        label: str,
        *,
        value: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A number field (the value stays a string)."""
        return FormField(
            name=name, label=label, kind="number", value=value, help=help, required=required, show_when=show_when
        )

    @staticmethod
    def search(
        name: str,
        label: str,
        *,
        value: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A search text field: like text, `type="search"` and `autocomplete="off"`."""
        return FormField(
            name=name, label=label, kind="search", value=value, help=help, required=required, show_when=show_when
        )

    @staticmethod
    def date(
        name: str,
        label: str,
        *,
        value: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A date field: the value is empty or a valid ISO `yyyy-MM-dd`."""
        return FormField(
            name=name, label=label, kind="date", value=value, help=help, required=required, show_when=show_when
        )

    @staticmethod
    def textarea(
        name: str,
        label: str,
        *,
        value: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A multi-line text field (`rows="4"`)."""
        return FormField(
            name=name, label=label, kind="textarea", value=value, help=help, required=required, show_when=show_when
        )

    @staticmethod
    def password(
        name: str, label: str, *, help: str = "", required: bool = False, show_when: tuple[str, str] | None = None
    ) -> FormField:
        """A password field: it never renders a current value, whatever was passed."""
        return FormField(name=name, label=label, kind="password", help=help, required=required, show_when=show_when)

    @staticmethod
    def checkbox(
        name: str, label: str, *, checked: bool = False, show_when: tuple[str, str] | None = None
    ) -> FormField:
        """A tick box: value `true` when ticked, no help line."""
        return FormField(name=name, label=label, kind="checkbox", checked=checked, show_when=show_when)

    @staticmethod
    def select(
        name: str,
        label: str,
        options: Sequence[tuple[str, str]],
        *,
        value: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A choice among options: the option whose value equals the current one is `selected`."""
        return FormField(
            name=name,
            label=label,
            kind="select",
            value=value,
            help=help,
            required=required,
            options=tuple(options),
            show_when=show_when,
        )

    @staticmethod
    def file(
        name: str,
        label: str,
        *,
        accept: str = "",
        help: str = "",
        required: bool = False,
        show_when: tuple[str, str] | None = None,
    ) -> FormField:
        """A file upload: it never carries a value; the form becomes multipart."""
        return FormField(
            name=name, label=label, kind="file", accept=accept, help=help, required=required, show_when=show_when
        )

    @staticmethod
    def hidden(name: str, value: str) -> FormField:
        """A hidden field: only name and value, no wrapper, no label, never required."""
        return FormField(name=name, label="", kind="hidden", value=value)


@dataclass(frozen=True, slots=True)
class FormErrors:
    """Messages shown by `form`: fixed texts chosen by the application, never the raw text of an exception."""

    fields: Mapping[str, str] = field(default_factory=dict)
    general: str | None = None

    def __post_init__(self) -> None:
        """Check the messages and copy the mapping."""
        if self.general is not None:
            check_text("general error", self.general)
        if not isinstance(self.fields, Mapping):
            raise TypeError(f"field errors must be a Mapping, got {type(self.fields).__name__}")
        copied: dict[str, str] = {}
        for name, message in self.fields.items():
            copied[check_text("error field name", name)] = check_text("error message", message)
        object.__setattr__(self, "fields", copied)


def render_field(field: FormField, error: str | None = None) -> Markup:
    """Render one field with its optional error message: `form` and the search form reuse it."""
    if field.kind == "hidden":
        return Markup('<input type="hidden" name="{}" value="{}">').format(field.name, field.value)
    if field.kind == "checkbox":
        return _render_checkbox(field, error)
    help_html = Markup('<div class="wk-help">{}</div>').format(field.help) if field.help else Markup("")
    error_html = _error_div(error)
    body = Markup('<label for="wk-f-{}">{}</label>{}{}{}').format(
        field.name, field.label, _control_html(field), help_html, error_html
    )
    return Markup('<div class="{}"{}>{}</div>').format(
        _wrapper_classes(field, error, "wk-field"), _show_when_attrs(field), body
    )


def form(action: str, fields: Sequence[FormField], submit_label: str, errors: FormErrors | None = None) -> Component:
    """A POST form with typed fields: an error per field, an optional general banner, multipart with a file field."""
    target = check_local_path("form action", action)
    label = check_text("form submit label", submit_label)
    checked = _check_fields(fields)
    _check_errors(checked, errors)
    enctype = Markup(' enctype="multipart/form-data"') if _has_file(checked) else Markup("")
    banner = Markup("")
    if errors is not None and errors.general is not None:
        banner = Markup('<div class="banner err">{}</div>').format(errors.general)
    body = Markup("".join(render_field(f, None if errors is None else errors.fields.get(f.name)) for f in checked))
    submit = Markup('<button class="wk-btn wk-btn-primary" type="submit">{}</button>').format(label)
    html = Markup('<form class="wk-form-page" method="post" action="{}"{}>{}{}{}</form>').format(
        target, enctype, banner, body, submit
    )
    return make("form", html)


def form_into(
    results_id: str, busy_text: str, action: str, fields: Sequence[FormField], submit_label: str
) -> Component:
    """A POST form whose answer is shown inside the results region `results_id` (htmx, no FormErrors)."""
    region = check_region_id(results_id)
    busy = check_text("form busy text", busy_text)
    target = check_local_path("form action", action)
    label = check_text("form submit label", submit_label)
    checked = _check_fields(fields)
    encoding = Markup(' hx-encoding="multipart/form-data"') if _has_file(checked) else Markup("")
    body = Markup("".join(render_field(f) for f in checked))
    submit = Markup('<button class="wk-btn wk-btn-primary" type="submit">{}</button>').format(label)
    busy_html = Markup('<span id="wk-busy-{}" class="wk-busy">{}</span>').format(region, busy)
    html = Markup(
        '<form class="wk-form-page" method="post" action="{}" hx-post="{}" hx-target="#wk-r-{}"'
        ' hx-swap="innerHTML" hx-select="unset" hx-indicator="#wk-busy-{}"{}>{}{}{}</form>'
    ).format(target, target, region, region, encoding, body, submit, busy_html)
    return make("forminto", html)


def _wrapper_classes(field: FormField, error: str | None, base: str) -> str:
    """The class list of a field wrapper: the base plus `wk-has-error` when it has an error."""
    return base + (" wk-has-error" if error is not None else "")


def _show_when_attrs(field: FormField) -> Markup:
    """The two `data-wk-show-when-*` attributes, absent without a dependent field."""
    if field.show_when is None:
        return Markup("")
    return Markup(' data-wk-show-when-field="{}" data-wk-show-when-value="{}"').format(*field.show_when)


def _error_div(error: str | None) -> Markup:
    """The error message div, following the help line, or empty."""
    if error is None:
        return Markup("")
    return Markup('<div class="wk-field-error">{}</div>').format(error)


def _render_checkbox(field: FormField, error: str | None) -> Markup:
    """A checkbox: the input inside the label, `checked` when ticked, no help line."""
    checked = Markup(" checked") if field.checked else Markup("")
    required = Markup(" required") if field.required else Markup("")
    input_html = Markup('<input class="wk-check" type="checkbox" name="{}" value="true"{}{}>').format(
        field.name, checked, required
    )
    body = Markup("<label>{} {}</label>{}").format(input_html, field.label, _error_div(error))
    return Markup('<div class="{}"{}>{}</div>').format(
        _wrapper_classes(field, error, "wk-field wk-field-check"), _show_when_attrs(field), body
    )


def _control_html(field: FormField) -> Markup:
    """The input/select/textarea of a field, with its attributes in the catalogue order."""
    required = Markup(" required") if field.required else Markup("")
    if field.kind == "select":
        options = Markup(
            "".join(
                Markup('<option value="{}"{}>{}</option>').format(
                    value, Markup(" selected") if value == field.value else Markup(""), label
                )
                for value, label in field.options
            )
        )
        return Markup('<select id="wk-f-{}" name="{}"{}>{}</select>').format(field.name, field.name, required, options)
    if field.kind == "textarea":
        # A newline always follows the opening tag: the HTML parser drops one leading newline there.
        return Markup('<textarea id="wk-f-{}" name="{}" rows="4"{}>\n{}</textarea>').format(
            field.name, field.name, required, field.value
        )
    if field.kind == "password":
        return Markup('<input id="wk-f-{}" type="password" name="{}" autocomplete="new-password"{}>').format(
            field.name, field.name, required
        )
    if field.kind == "file":
        accept = Markup(' accept="{}"').format(field.accept) if field.accept else Markup("")
        return Markup('<input id="wk-f-{}" type="file" name="{}"{}{}>').format(field.name, field.name, accept, required)
    autocomplete = Markup(' autocomplete="off"') if field.kind == "search" else Markup("")
    return Markup('<input id="wk-f-{}" type="{}" name="{}" value="{}"{}{}>').format(
        field.name, field.kind, field.name, field.value, autocomplete, required
    )


def _check_fields(fields: Sequence[FormField]) -> list[FormField]:
    """Check the fields: each is a FormField, the names unique in the form."""
    entries = check_sequence("form fields", fields)
    checked: list[FormField] = []
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, FormField):
            raise TypeError(f"form fields must be FormField, got {type(item).__name__}")
        if item.name in seen:
            raise ValueError(f"duplicate field name: {item.name}")
        seen.add(item.name)
        checked.append(item)
    return checked


def _check_errors(fields: list[FormField], errors: FormErrors | None) -> None:
    """An error for a name that is not a field of the form, or for a hidden field, is refused."""
    if errors is None:
        return
    if not isinstance(errors, FormErrors):
        raise TypeError(f"form errors must be a FormErrors, got {type(errors).__name__}")
    by_name = {f.name: f for f in fields}
    for name in errors.fields:
        target = by_name.get(name)
        if target is None:
            raise ValueError(f"error for an unknown field: {name}")
        if target.kind == "hidden":
            raise ValueError(f"error for a hidden field: {name}")


def _has_file(fields: Sequence[FormField]) -> bool:
    """Whether the form carries at least one file field (then it is multipart)."""
    return any(f.kind == "file" for f in fields)


def _check_options(options: object) -> tuple[tuple[str, str], ...]:
    """Validate the options: a sequence of (value, label) string pairs."""
    entries = check_sequence("field options", options)
    pairs: list[tuple[str, str]] = []
    for item in entries:
        if not isinstance(item, tuple) or len(item) != 2:
            raise TypeError(f"field option must be a (value, label) tuple, got {type(item).__name__}")
        value, label = item
        pairs.append((check_present("option value", value), check_text("option label", label)))
    return tuple(pairs)


def _check_date(value: str) -> None:
    """A date value is exactly `yyyy-MM-dd` (a valid ISO date, no week-date form)."""
    if not _RE_DATE.fullmatch(value):
        raise ValueError(f"date value must be yyyy-MM-dd: {value}")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"date value must be yyyy-MM-dd: {value}") from exc


def _check_show_when(owner: FormField, show_when: tuple[str, str]) -> None:
    """show_when is a (field, value) tuple: a valid name, not this field, never on a hidden field."""
    if not isinstance(show_when, tuple) or len(show_when) != 2:
        raise TypeError("show_when must be a (field, value) tuple")
    target, expected = show_when
    check_text("showWhen field", target)
    if not _RE_FIELD_NAME.fullmatch(target):
        raise ValueError(f"showWhen field must match [A-Za-z0-9_.-]+: {target}")
    check_present("showWhen value", expected)
    if target == owner.name:
        raise ValueError(f"a field cannot depend on itself: {owner.name}")
    if owner.kind == "hidden":
        raise ValueError("a hidden field cannot have showWhen")
