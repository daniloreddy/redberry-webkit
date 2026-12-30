# Component catalogue (Python)

The `ui` module gives an application the pieces of a page. The application composes pages from these components; the
HTML and CSS of every component live only in this library. The exact HTML of each one is in the golden files
`tests/ui/golden/components/` of this repository. `redberry-webkit-j` is the reference of the catalogue: the HTML and
the goldens are the same in both.

## Rules

1. **Catalogue first.** A page is made only of the components below. No raw HTML, no own CSS rules, no inline script.
2. **Something is missing: stop and ask the owner.** A new component is added to `redberry-webkit-j` first, then its
   goldens are copied here.
3. **A custom component only after a yes** from the owner (see [Custom components](#custom-components)).
4. Texts are always escaped. Numbers and dates arrive already formatted (in the application timezone).
5. Fixed strings of the library are Italian; the application's own texts are whatever it passes.

Common to every function: a wrong value is a `ValueError`, a wrong type is a `TypeError`. A "blank" text is empty or
only white space. Where children are accepted they are components (lists and tuples of components are flattened);
a `str` or `Markup` is refused. An **href** is a path starting with a single `/` or an `http`/`https` address; a
**local path** (form and button actions) starts with a single `/`; neither may carry a backslash or a control
character.

The examples assume the names are imported from `redberry_webkit.framework`:

```
from redberry_webkit.framework import BannerKind, ButtonVariant, Card, Cell, Column, FormErrors, FormField
from redberry_webkit.framework import Pager, Segment, Sort, StatusKind, Tone, ui
```

`Component` is what every function returns: sealed, built only by `ui`. `ALLOWED_CLASSES` is the set of CSS classes a
page may carry (catalogue and chrome); the UI audit uses it.

## Structure

### section

`ui.section(title: str | None = None, *children)`

A titled block; `None` means no heading. Refused: blank title.

```python
ui.section("Orders", ui.text("Three open orders."))
```

### title

`ui.title(text: str)`

The `h1` of a page. Refused: blank text.

```python
ui.title("Orders")
```

### subsection

`ui.subsection(title: str, *children)`

A smaller heading block inside a section. Refused: blank title.

```python
ui.subsection("Today", ui.empty("Nessun dato"))
```

### panel

`ui.panel(title: str | None = None, *children)`

A boxed block with the look of the stat cards. Refused: blank title.

```python
ui.panel("Server", ui.text("Running."))
```

### grid

`ui.grid(*children)`

Responsive columns, one per child. Refused: no child.

```python
ui.grid(ui.panel("A", ui.text("Left")), ui.panel("B", ui.text("Right")))
```

### details

`ui.details(summary: str, *children)`

A collapsible block, closed by default. Refused: blank summary.

```python
ui.details("Raw response", ui.pre('{"ok": true}'))
```

### text

`ui.text(s: str)`

A paragraph. Refused: blank.

```python
ui.text("The import ended.")
```

### muted

`ui.muted(s: str)`

An attenuated paragraph. Refused: blank.

```python
ui.muted("Updated every night.")
```

### bullet_list

`ui.bullet_list(items: Sequence[str])`

A bulleted list of texts. Refused: empty list, blank item, a single string instead of a list.

```python
ui.bullet_list(["First", "Second"])
```

### banner

`ui.banner(kind: BannerKind, message: str)`

A message box: `BannerKind.OK`, `ERR`, `WARN`, `INFO`. Refused: blank message. Never put the text of an exception or of
the request in it.

```python
ui.banner(BannerKind.OK, "Saved.")
```

### empty

`ui.empty(s: str)`

The "no data" state. Refused: blank.

```python
ui.empty("Nessun dato")
```

### pre

`ui.pre(s: str)`

A fixed-width scrollable block; may be empty.

```python
ui.pre("line one\nline two")
```

### link

`ui.link(text: str, href: str)`

A link. Refused: blank text, anything that is not an href (`//host`, `javascript:`, a relative `page`).

```python
ui.link("Documentation", "https://example.com/docs")
```

### chart

`ui.chart(option: object, height_px: int | None = None)`

An ECharts chart from its option as data (no JavaScript functions); height 300 by default. Refused: a value JSON
cannot carry (`NaN` included), height outside 120..1200. A `line` or `bar` series needs `xAxis` and `yAxis`.

```python
ui.chart({"xAxis": {"type": "category", "data": ["Mon"]}, "yAxis": {}, "series": [{"type": "bar", "data": [5]}]}, 260)
```

## Data

### cards

`ui.cards(*items: Card)` with `Card(label: str, value: str, tone: Tone | None = None)`

A row of stat cards. `Tone`: `PRIMARY`, `POSITIVE`, `NEGATIVE`, `INFO`, `WARNING`. Refused: blank label or value,
anything that is not a `Card`.

```python
ui.cards(Card("Orders", "42"), Card("Errors", "3", Tone.NEGATIVE))
```

### table

`ui.table(columns: Sequence[Column], rows: Sequence[Sequence[Cell]], sort: Sort | None = None, base_href: str | None = None)`

A table; with no rows one line says `Nessun dato`.

- Columns: `Column.left(label, sortable=None)`, `Column.right_aligned(label, sortable=None)`; `sortable` is the sort key
  (`[a-z0-9_.-]+`).
- Cells: `Cell.text(s)`, `Cell.number(s)`, `Cell.muted(s)`, `Cell.link(text, href)`,
  `Cell.status(kind, text, detail=None)`, `Cell.progress(percent, text)` (int 0..100),
  `Cell.actions(*children)` (only `button`, `post_button`, `action_button`, `link`; at least one).
- `Sort(key=None, desc=False)` is the current order; the application sorts the data itself.

Refused: no column, a row whose length differs from the columns, a sortable column without `sort` and `base_href`, a
`base_href` that carries `sort` or `dir`, a `sort.key` that no sortable column has.

```python
ui.table(
    [Column.left("Name", "name"), Column.right_aligned("Qty"), Column.left("State")],
    [[Cell.text("Apples"), Cell.number("12"), Cell.status(StatusKind.OK, "Ready")]],
    Sort("name"),
    "/ui/items",
)
```

### status

`ui.status(kind: StatusKind, text: str, detail: str | None = None)`

A status pill: `StatusKind.OK`, `ERR`, `WARN`, `INFO`. `detail` opens on click. Refused: blank text, a detail with a
kind other than `ERR`.

```python
ui.status(StatusKind.ERR, "Failed", "connection refused")
```

### key_values

`ui.key_values(pairs: Sequence[tuple[str, str]])`

A label/value list for detail pages. Refused: blank label, an item that is not a pair of strings.

```python
ui.key_values([("Name", "Apples"), ("Quantity", "12")])
```

## Actions

`ButtonVariant`: `PRIMARY`, `SECONDARY`, `DANGER`. `small=True` gives the compact button of dense rows.

### button

`ui.button(label: str, href: str, variant: ButtonVariant = ButtonVariant.PRIMARY, small: bool = False)`

A link that looks like a button. Refused: blank label, invalid href.

```python
ui.button("New item", "/ui/items/new", ButtonVariant.SECONDARY)
```

### post_button

`ui.post_button(label, action, variant=ButtonVariant.PRIMARY, confirm: str | None = None, hidden: Mapping[str, str] | None = None, small=False)`

A one-button form that POSTs to the application, with an optional confirm question and hidden fields. Refused: an
`action` that is not a local path, blank `confirm`, a hidden name outside `[A-Za-z0-9_.-]+`.

```python
ui.post_button("Delete", "/ui/items/7/delete", ButtonVariant.DANGER, confirm="Delete it?", small=True)
```

### action_button

`ui.action_button(label, action, results_id, variant=ButtonVariant.PRIMARY, confirm: str | None = None)`

POSTs with htmx and shows the answer inside `ui.results(results_id)`; needs JavaScript. The route answers with
`req.fragment(...)`; an error is a 200 with a banner, because htmx does not swap 4xx/5xx. Refused: an `action` that is
not a local path, a `results_id` outside `[a-z][a-z0-9-]*`.

```python
ui.action_button("Test", "/ui/settings-test", "outcome")
```

### segments

`ui.segments(aria_label: str, items: Sequence[Segment])` with `Segment(label: str, href: str, active: bool = False)`

A row of links where at most one is the current one (a period selector). Refused: no item, more than one active.

```python
ui.segments("Period", [Segment("7d", "/ui/stats?days=7", True), Segment("30d", "/ui/stats?days=30")])
```

### toolbar

`ui.toolbar(*children)`

A row of actions. Refused: any child other than `button`, `post_button`, `action_button`, `link`.

```python
ui.toolbar(ui.button("New", "/ui/items/new"), ui.link("Help", "/ui/help"))
```

## Forms

### Fields

`FormField` is built with its factories; `value`, `help`, `required`, `show_when` are keyword arguments.

- `FormField.text`, `number`, `search`, `date`, `textarea` `(name, label, value="", help="", required=False)`;
  a date value is empty or `yyyy-MM-dd`.
- `FormField.password(name, label)`: never shows a current value.
- `FormField.checkbox(name, label, checked=False)`: sends `true` when ticked, nothing otherwise.
- `FormField.select(name, label, options, value="")`: `options` are `(value, label)` pairs, at least one.
- `FormField.file(name, label, accept="")`: the form becomes multipart; read it with `await form.upload(name)`.
- `FormField.hidden(name, value)`.
- `show_when=(field, value)`: shown (and submitted) only while that field has that value; needs JavaScript.

Refused: a name outside `[A-Za-z0-9_.-]+`, a blank label, two fields with the same name in one form, a field that
depends on itself.

`FormErrors(fields: Mapping[str, str] = {}, general: str | None = None)`: fixed messages chosen by the application, never
the text of an exception. An error for an unknown or hidden field is refused.

### form

`ui.form(action: str, fields: Sequence[FormField], submit_label: str, errors: FormErrors | None = None)`

A POST form that reloads the page. Refused: an `action` that is not a local path, blank `submit_label`, invalid fields
or errors.

```python
ui.form(
    "/ui/items",
    [FormField.text("name", "Name", required=True)],
    "Add",
    FormErrors({"name": "The name is required."}),
)
```

### form_into

`ui.form_into(results_id: str, busy_text: str, action: str, fields: Sequence[FormField], submit_label: str)`

A POST form whose answer is shown inside `ui.results(results_id)`; `busy_text` is visible while it runs. It takes no
`FormErrors`: the route answers with a fragment, an error is a 200 with a banner. Refused: blank `busy_text`, plus the
refusals of `form`.

```python
ui.form_into("out", "Working…", "/ui/convert", [FormField.file("doc", "Document", accept=".pdf")], "Convert")
```

## Lists and search

### results

`ui.results(id: str, *children)`

A replaceable region: links and forms inside it refresh only this region and push the URL. Refused: an id outside
`[a-z][a-z0-9-]*`.

```python
ui.results("items", ui.empty("Nessun dato"))
```

### search_form

`ui.search_form(action: str, fields: Sequence[FormField], submit_label: str, results_id: str | None = None)`

A GET form; with `results_id` it also refreshes that region while the user types. Refused: `?` in `action`, a
`password`, `checkbox`, `file` or `textarea` field, duplicate names.

```python
ui.search_form("/ui/items", [FormField.search("q", "Search")], "Search", results_id="items")
```

### pager

`ui.pager(pager: Pager)` with `Pager(page: int, page_size: int, total: int, page_sizes: Sequence[int], base_href: str)`

First/previous/next/last links, the count and the page-size choice; links add `page` and `per_page` to `base_href`.
With more than one page, an unavailable first/previous/next/last item is shown disabled.
`page` is clamped, so pass the user input; `pager.offset`, `pages`, `first`, `last` are properties. Refused:
`page_size < 1`, negative `total`, empty `page_sizes`, a `base_href` that carries `page` or `per_page`.

```python
ui.pager(Pager(2, 25, 120, (25, 50, 100), "/ui/items?kind=a"))
```

## Live and custom

### live

`ui.live(seconds: int, fragment_path: str, zone: tzinfo, *children, now: datetime | None = None)`

An area that reloads itself from `fragment_path`, which answers with the same `live` again; one per page. Inside a page
use `req.live(seconds, sub_path, *children)`, which fills path and zone from a `.get(sub_path, ...)` route of the page.
Refused: `seconds` outside 2..3600, a path not under `/ui/`, a naive `now`.

```python
ui.live(10, "/ui/status", ZoneInfo("Europe/Rome"), ui.text("Running."))
```

### custom

`ui.custom(name: str, data: Mapping[str, str] | None = None)`

The empty mount point `<div class="x-<name>">` of a declared custom component, with `data-x-<key>` attributes. Refused:
a name outside `[a-z][a-z0-9-]{1,30}`, a data key outside `[a-z][a-z0-9-]*`.

```python
ui.custom("rows", {"endpoint": "/ui/rows"})
```

## How a list page is built

One handler on the page path answers with and without the query string; there is no extra route.

1. Read the query with `req.query(name)`: the names of the fields of your `search_form`, plus the fixed `page`,
   `per_page`, `sort`, `dir`. Missing or invalid values fall back to defaults.
2. Query the data with the filters and `sort`/`dir`; take `pager.page_size` rows from `pager.offset`.
3. Build `ui.search_form(path, fields_with_current_values, "Search", results_id="list")` first, then
   `ui.results("list", ui.table(columns, rows, Sort(sort, desc), table_href), ui.pager(pager))`.
   `table_href` is the path plus the current filters (no `sort`, `dir`, `page`, `per_page`); the `base_href` of the
   pager is the same plus the current `sort` and `dir`, so a page change keeps the order. Both must already be
   URL-encoded (`urllib.parse.urlencode`).
4. Return the whole page with `req.render(...)`. htmx picks the region out of it; without JavaScript the same links and
   the GET form reload the page.

Forms and action buttons that act on rows may sit inside the region. A complete example:
`_examples/basic/app/pages/items.py`.

## Custom components

### Catalogue first, then ask

Use the catalogue. If a page needs something it does not offer, **stop and ask the owner**. Declare a custom component
only after a yes, and write in the declaration why the catalogue is not enough. No test can judge "indispensable": the
approval is human. If a second application needs the same component, propose it for the catalogue instead of copying it.

### Declare

`WebkitApp.custom()` returns a list of `CustomComponent(name, reason, script=False, style=False)`, at least one of
`script`/`style` true. `name` matches `[a-z][a-z0-9-]{1,30}` and is unique; `reason` has at least 10 characters. Files:
`static/custom/<name>.js` and/or `static/custom/<name>.css` in the project root. Every page loads, per component in
declaration order, the stylesheet then the script (`defer`), from `/ui/_static/custom/`. At startup each declaration is
logged (a warning above 3 components) and checked before the engine exists, so a refusal opens no port: duplicate name,
neither flag, missing file, any rule below broken. The message names the component, the file and the line.

### Mount point

`ui.custom(name, data)`: the script finds `.x-<name>` and fills it with DOM APIs. Data values are escaped, the order is
kept. Every class of the component carries the prefix `x-<name>` or `x-<name>-`.

### CSS rules (checked at startup)

Plain rules only. Refused: at-rules (`@media`, `@import`, ...), nested rules, `url(`, `!important`, `position: fixed`,
`#id` selectors, `:root`/`html`/`body`, a bare `*` subject, literal colours (`#hex`, `rgb(`, `hsl(`, `color-mix(`, ...).
The first compound of every selector must contain `x-<name>` or `x-<name>-...`; every class used is that family or in
`ui.ALLOWED_CLASSES`. Colours only through `var(--...)`.

Known limits: named colours (`red`) are detected only in `color`, `background(-color)`, `border(-color)`,
`outline(-color)`, `fill`, `stroke`, and never in a value containing `var(`; inside `:not()`/`:is()` only classes are
scanned, not combinators.

### JS rules (checked at startup)

A textual scan, comments and strings included, refuses: `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
`document.write`, `eval(`, `new Function`, `.style`, `setAttribute('style'`, `createElement('script')`, `import(`,
`http://`, `https://`. Use DOM APIs (`createElement`, `textContent`, `classList`) and same-origin relative paths. The
script must run again after an htmx swap (`htmx:afterSwap`).

Known limits: it is not a parser, so computed access (`window['eval']`) is not seen; `.style` also matches `foo.style`
on objects that are not DOM nodes.

### Test

In the application's tests call `ui_violations(html, running.custom_components)` on each page. It accepts the classes
and the script of a declared component only; an undeclared `x-` class or script and any inline `on...=` attribute are
violations.

### Current limit

`ui.form` takes only `FormField`s, so a mount point cannot sit inside a form. Put `ui.custom` and `ui.form` as siblings
and let the script append its hidden input to the following form.
