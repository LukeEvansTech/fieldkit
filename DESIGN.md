# Design language

How every app built on fieldkit looks, reads and notifies. The rule for a change: change this
file and `fieldkit/design/` together, in one pull request. An app never overrides a shared value;
if a value is wrong, it is wrong here.

Open `fieldkit/design/reference.html` in a browser to see every token and component in both
appearances, with a sample Pushover message and a sample email.

## Words

- **App**: a self-written program with at least one surface.
- **Surface**: where an app is seen: its web pages, its iOS app, its Pushover messages, its email.
- **Family**: every app shares everything below except its identity.
- **Identity**: the three things an app owns: its name, one accent colour and its icon.
- **Appearance**: light or dark. Every surface supports both and follows the device. No app has
  its own switch.
- **Status colour**: one of three colours meaning good, warning and bad. Shared by every app,
  always shown with a word, never used as an accent.
- **Token**: a named value (a colour, a type size, a spacing step, a radius) in
  `fieldkit/design/tokens.css`.

There is no parent brand. Nothing on any surface names the design language.

## The material

Graphite greys in three steps and hairline panels. Only overlapping pictures in a loupe cast shadows. A neutral ground
so that each app's accent is the only colour that belongs to it. The base is the Console theme
from [Hallmark](https://github.com/nutlope/hallmark) (MIT), designed dark first; the light
appearance is derived from it and held to the same contrast targets.

| Role            | Token                                       | Use                                                       |
| --------------- | ------------------------------------------- | --------------------------------------------------------- |
| Page            | `--color-paper`                             | The ground of every page                                  |
| Card            | `--color-surface`                           | Panels, the top bar, controls. Lighter than the page      |
| Well            | `--color-well`                              | Photo placeholders, pressed controls, skeletons           |
| Text            | `--color-ink`                               | Headings and body                                         |
| Secondary text  | `--color-muted`                             | Labels, table heads, help text                            |
| Hairline        | `--color-rule`                              | Panel borders and row rules. `--color-rule-2` on controls |
| Good, warn, bad | `--color-ok`, `--color-warn`, `--color-bad` | Status only                                               |
| Accent          | `--accent`                                  | The primary action, the current selection, links in mail  |

The accent marks three things and nothing else: the one primary button on a page, the current
tab or selected row, and the focus ring.

## Type

- **Web** uses the device’s system UI face throughout, including display titles and figures.
  Use tabular figures for prices, counts, times and percentages. Reserve monospace for code.
- **iOS and email**: the system font. Mail clients ignore bundled fonts, and an iOS app should
  read like an iOS app.
- **Scale**: 13, 14, 16, 19, 23 and 28px (`--text-xs` to `--text-2xl`). Body is 16px. Headings
  use weight 600. A page title grows to 36px on wide screens.
- **Wording**: sentence case everywhere. A button is a verb plus the thing: "Open deal",
  "Try that source again". No taglines beside the name.

### Index and Press

Use `.panel.index` for a read-only table. The first cell and `td.key` carry the row title.
Use a named, focusable `.scroll` for wide tables. State words keep their text alongside a
shape for good, warning or bad. Tags and filter buttons keep their existing treatment.

Use `.panel.reading` for an edition section. Its `.item` has a text div with the source,
`.story-title`, body and actions, then an optional `img.story-photo`. Mark the server’s
lead row `.lead-story`. Its image moves above the title on a phone. Reading titles use the system UI
face on web and the native serif on iOS. Missing pictures
leave the full line for text. Unselected thumbs are neutral with a 44px target. A recorded
choice keeps its coloured fill.

## Identity

`fieldkit/design/identities.json` is the one table. `python -m fieldkit.design` writes
`identities.css` and `icons/` from it, and a test fails if they are stale.

| App           | Accent  | Light     | Dark and icon tile | Glyph            |
| ------------- | ------- | --------- | ------------------ | ---------------- |
| Sleeper       | Teal    | `#0a6870` | `#3fb5bf`          | moon             |
| Curator       | Rose    | `#c8143e` | `#fb7185`          | clapperboard     |
| Lurcher       | Violet  | `#7008e7` | `#a684ff`          | dog              |
| Sakuga        | Orange  | `#b4470a` | `#ff9a52`          | brush            |
| Okimono       | Magenta | `#b0147a` | `#f472c8`          | toy-brick        |
| Endgame       | Indigo  | `#4338ca` | `#8f9dff`          | keyboard         |
| Subspy        | Sky     | `#0369a1` | `#5cc8f2`          | radar            |
| Domainpulse   | Lime    | `#4d7c0f` | `#a3d65c`          | activity         |
| Examprep      | Blue    | `#0b5fcb` | `#5aa2ff`          | graduation-cap   |
| Reconcilable  | Bronze  | `#7c5a34` | `#cfa57c`          | scale            |
| Redditvault   | Yellow  | `#766600` | `#e6d24a`          | vault            |
| Shelly        | Slate   | `#475569` | `#a9b6c6`          | plug             |
| Understudy    | Mint    | `#0b7a5c` | `#5fd6b0`          | drama            |
| Contracthound | Stone   | `#6b6257` | `#c8c0b4`          | file-search      |
| Loupe         | Silver  | `#374151` | `#e5e7eb`          | search           |
| PRwatch       | Pink    | `#a82a63` | `#ff9ec4`          | git-pull-request |
| Firmwatch     | Amber   | `#a15c00` | `#f5b544`          | `cpu`            |
| Loops         | Teal    | `#0a756b` | `#6fe3d6`          | `repeat`         |
| Briefing      | Plum    | `#86198f` | `#e879f9`          | `newspaper`      |
| Acreage       | Green   | `#386633` | `#a5d889`          | `house`          |
| Rearview      | Olive   | `#5f6320` | `#c3c96b`          | `car-front`      |
| Bellhop       | Brass   | `#755c10` | `#e0c074`          | `concierge-bell` |
| Klaxon        | Siren   | `#8a1c1c` | `#ff8a7a`          | `siren`          |
| Myapp         | Zinc    | `#52525b` | `#d4d4d8`          | `package`        |

Myapp is the app in `template/`, so a copy of it never wears another app's name or icon.

- **Name**: one capitalised word on every surface (PRwatch keeps its capitals). Page titles are `{page} · {Name}`.
- **Accent**: every app has its own. Hue alone separates about eleven, so four are greys and a
  few neighbours are close; the icon tells those apart.
- **Icon**: a rounded square in the app's dark-appearance accent carrying one black glyph from
  [Lucide](https://lucide.dev) (ISC). The tile colour does not change with appearance, so the
  icon is the same mark as the favicon (`icons/<app>-favicon.svg`, with a larger glyph for 16px), the iOS icon, the Pushover icon and the mail header.
- **A new app** adds one row to `identities.json`. The tests check its accent against white and
  near-black button labels, against the card colour as link text, and its glyph against the tile.

## Pages

A page sets `data-app` on `<html>` and links one style sheet:

```html
<html lang="en" data-app="okimono">
  <link rel="stylesheet" href="/design/app.css" />
</html>
```

`fieldkit.design.mount(app)` serves `/design` from the installed package.

- **Index navigation**. The home link carries the app’s mark and name. From 62rem the
  sidebar keeps the page links in the order the app registers them, with counts at the right.
  Register activity and settings last to group them below the main tasks. Hide sidebar
  gives the width back to the page and leaves Show sidebar as a tab in the same corner of the
  window, in view however far the page is scrolled. Keep page actions in the header, outside the scrolling navigation.
  Narrow screens show up to three tasks at the foot of the window, including the current
  page. A count takes the place of its icon. All opens the complete list.
  Quick find (also / or Command/Control-K) searches destinations and record links on the current
  page. Without scripting, every destination remains a plain link. Sign out appears last
  only when the app provides its URL.
- **Container** (`.container`): one width, 80rem. A page of wide tables adds `.wide` and gets
  `--container-wide`, 120rem.
- **Page ground**: `html` and `body` both carry `--color-paper`, and `body` is at least the window
  tall, so a short page fills the window with the page colour in both appearances.
- **Panel** (`.panel`): the one card. A hairline border, no shadow.
- **Table**: sentence-case heads, horizontal rules only. Under 40rem each row restacks as a
  labelled block, so every `<td>` after the first carries `data-label`: the first cell spans the
  row and the rest sit two to a line in equal halves, breaking a long word rather than running
  off the screen. A cell that cannot wrap, such as one date, takes more than its half. Two full
  times (`when`) in cells side by side are too wide for that: where half the row is narrower than
  the time, each goes under its label and wraps between its words.
- **Scrolling table** (`.scroll`): wrap a table in a `.panel` in `<div class="scroll">` and a table
  wider than the panel scrolls sideways inside it instead of being clipped. Give the wrapper
  `tabindex="0"`, `role="region"` and an `aria-label` so the keyboard can scroll it. Under 40rem
  the table restacks and does not need it. To keep a table from squeezing below 48rem, add
  `class="wide-table"` to it: the minimum applies only above the 40rem stacking breakpoint, so
  never set a minimum width inline or in an app rule that also applies on a phone.
- **Form table** (`.form-table`): a table whose cells hold form controls. Under 40rem every
  cell takes the whole row instead of half of it, so a control is never squeezed.
- **Group row** (`th[scope="rowgroup"]`): a table split into groups gives each group its own
  `<tbody>` whose first row is `<tr><th colspan="…" scope="rowgroup">` holding the group's name
  and its count. Under 40rem it takes the whole row. The `group_row` macro writes it.
- **Breadcrumbs** (`.crumbs`): `<nav class="crumbs" aria-label="Breadcrumb">` holding an `<ol>`
  of links from the top down, small and muted with a slash between them; the last step is the
  page itself, `<span aria-current="page">`. They wrap on a phone.
- **Counts** (`.stats`, `.stat`): a grid of tiles. A tile is `<div class="panel stat">` holding
  `.label` (muted), `.value` (the number, with `.num`) and, if it helps, a second `.label` for a
  share or a word. Use `<a class="panel stat" href>` when the tile links to the rows it counts.
  A second label with `.ok`, `.warn` or `.bad` is in that status colour: what the figure means.
- **Bars** (`.bars`): `<ul class="bars">` for a figure per thing or per band. A row is an `<li>`
  holding `.bars-label`, `.bars-track` (an `<i>` inside it, as wide as the row's share) and
  `.bars-text`, the figure with `.num`. The bar is decoration and carries `aria-hidden`: the
  figure beside it says the same. Every row shares the list's columns, so the bars start and end
  in line. A long label wraps in at most two fifths of the row, and under 40rem it takes a line
  of its own above the bar. The fill is the accent; a row with `class="ok"`, `warn` or `bad`
  takes that status colour. Rows stay in the order given: ranked for a count per thing, in band
  order for a distribution.
- **Pager** (`.pager`, `.pager-row`): `<nav class="pager">` of `.btn` links: Previous, the page
  numbers (a `…` span for a gap), Next. The current page is `<span class="btn" aria-current="page">`
  and is filled. A missing end is `<span class="btn" aria-disabled="true">`, never a dead link.
  `.pager-row` puts a "Showing 26 to 50 of 90" line beside it.
- **List** (`.panel > .item`): rows that are not a table. Each row is `<div class="item">`
  straight inside a `.panel`, holding one `<div>` of stacked lines: a `<b>` title, a `<p>` or
  `<small>`, then any buttons in a `.row`. Rows get the panel's padding and a rule between them.
- **Filter links** (`.filter-links`): a wrapping row of links above a table or list. The one in force
  carries `aria-current="true"`.
- **Picture grid** (`.grid`, `.grid-big`, `.grid-one`, `.cell`): `<ul class="grid">` (or `grid grid-big` for larger
  tiles) of `<li class="cell">`, each holding `<a class="cell-link">` with a `.cell-head` (two
  spans: a code and an age), `<span class="ph"><img alt="" loading="lazy"></span>` (or
  `<span class="no-ph">No photo</span>` inside `.ph` when there is none), then `.t` for the title and
  any further lines. Nothing in the link is wider than the card: a badge or a word longer than the
  card wraps, and the age goes under the code when the two do not fit on one line. `.ph.tall` is a 5:7 portrait for posters and cards and `.ph.wide` a 4:3 landscape; a form after
  the link (a `rating`) keeps the tile's padding; `grid grid-one` is one card after another and `.cell-body` a tile with no link of its own (the rate page), where `.ph.whole` shows the picture uncropped at its own shape; `.cell.is-closed` dims the
  photo. A cell may hold the picture alone: the link's `title` and the image's `alt` carry the name,
  and the `.no-ph` placeholder shows the name when there is no picture. Groups of cells sit each
  under a `page_head` or `panel_head` with their count.
- **Video** (`.video`): `<video class="video" controls playsinline preload="none" poster="…">`, as
  wide as its place, so a clip keeps its shape. Serve the file with
  `FileResponse`, which answers byte ranges: a browser and the phone can then seek in it.
- **Timeline** (`.timeline`): `<ol class="timeline">`, one list for a day under its heading, for things
  that happened at a time in different apps. A row is `<li class="timeline-row">` holding `<time>`,
  `<img class="node">` (the app's icon, 30px), a `.timeline-what` with a `<b>` title and a
  `<p class="timeline-note">`, then its buttons in `.acts.timeline-acts`, which show when the row is
  pointed at or holds the focus, and always on a touchscreen. `.is-read` takes the weight off the title;
  say it in words too, such as a "Mark unread" button.
- **Icon strip** (`.icon-strip`): a `<nav>` of `.icon-strip-link` links above such a list, one app's icon
  each, a `<b class="num">` count on it. The one in force carries `aria-current="true"`.
- **Multi-line text** (`textarea.input`): a `<textarea class="input" rows="4">` keeps its rows.
- **Filter form**: a `.row` of `.field` labels then a `.btn` lines the button up with the inputs.
- **Layout helpers**: `.page-head` (title left, actions right; a `.page-title` inside it holds
  breadcrumbs above the title and a muted `.sub` line under it), `.cols` (cards that wrap; a child
  `.wide` takes the full row), `.stack` (vertical gap), `.side` (a picture
  beside its facts; one column on a phone), `.nowrap`, `.acts` (one line of row
  actions; `.acts.wrap` wraps and starts left), `form.inline`, `.form-row` (a grid of fields), `.check`
  (a checkbox and its words), `fieldset.field`. Long words in headings and `.facts` wrap.
- **Boxed radios** (`.radios.boxed`): a `fieldset.field` of radio choices drawn as bordered rows,
  each the whole width at the 44px hit height; the chosen one takes the accent. The `radios`
  macro writes it with `cls="radios boxed"`.
- **Filter form** (`.filters`): a wrapping form of `.field` labels and a button; `.grow` takes more
  room. In a `.page-head` it sits in the title's row with no padding of its own. Not `.filter-links`, which is a row of links. A GET filter form applies itself when a
  select, tick box or radio changes (`app.js`, the one script the base layout loads); typed fields
  wait for Apply or Enter unless the form has `data-live`, and Apply stays for a browser without script.
- **Search above a list**: every table, list or grid long enough to scroll has one, and it narrows
  the rows as you type. Which kind depends on where the rows are:
  - **All on the page**: the `finder` macro. Give the list an ID and put `{{ p.finder("listings") }}`
    above it; `"open done"` searches two lists. It hides the rows that lack a typed word, ignoring
    case, accents and curly quotes, then any group left empty, and says how many show. Rows are table rows,
    `.item`, `.cell` and `.plain > li`, and a row with a `<td colspan>` goes with the row above it. A row is searched by the words it shows, its image descriptions and its `title` text (but not a time's, which is the date in full). `data-q` on a row replaces the words it is searched by, for a
    row whose buttons or folds would match. `data-find-group` on a section hides it, heading and all,
    with its last row, and a match in a closed fold opens it until the search moves on. On a page that also has selects, put `data-find="listings"` on the
    `.filters` form in place of the macro, with a `text("q", …, type="search")` in it.
  - **In pages** (`pager`), or cut short by the server: `data-live="results"` on the GET filter form,
    where `results` is the ID of an element around everything the search changes: the count, filter
    links, rows, empty state and pager. A pause in typing reads the page that Apply would open and swaps
    that element, and the form's Clear link comes and goes with the answer. Each table in it keeps its own sort; give two tables with the same heads an `id` each. The server matches with `find.matches(q, name, place)`, or `found(?, name, place)`
    in SQL ahead of the LIMIT, over the words a row shows and any note kept on it. Leave out a price
    (a typed 1 is in most of them) and a phrase every row carries. Hiding rows here would search one page and look like the whole list. The ID has
    to be on the page when nothing matches too. Never put it around fields with unsaved edits:
    the swap discards them, where `finder` only hides them.
- **Notice** (`.notice`, with `.ok`, `.warn` or `.bad`; `.error` is `.bad`): a sentence in a box.
- **Record and log** (`.record`, `.log`): a stored value, or output that scrolls, in a well.
- **Fold** (`.fold`): a `<details>` with a muted summary and a `.body`.
- **Confirm a deletion** with a separate page. A link opens a GET showing the record,
  consequences and Cancel. Use `confirm(title, text, action, submit, cancel, fields={}, keep="Cancel")`
  for the heading, plain explanation, final danger POST and link back. Pass the displayed revision
  in `fields` and check it on the server. Neither the GET nor Cancel changes any record.
  A script prompt alone cannot protect an irreversible action.
- **Danger button** (`.btn.danger`): the button for a delete or reset. `p.button(label, kind, form=, formaction=, confirm=)` writes any submit button; `confirm` is a question the browser asks first. `p.copy(text)` is a button that puts text on the clipboard, and `p.share(text)` one that opens the device's share sheet with it.
- **Chips** (`.chips`, `.chip`): a row of pill links; the one in force carries `aria-current`.
- **Plain list** (`.plain`, `.between`, `.title`, `.mono`, `.pre` (text with its own line breaks), `.small`, `.failed`, `.tags`): padded,
  ruled rows without bullets, and the small text styles used inside them. In a `.panel > .plain`
  row a web address in a `<p>` or a `.title` wraps; put free text in one of those. In a card, the second part
  of a `.between` row (a price) goes under the first (a shop) when their longest words do not fit side by side.
- **Sortable table**: a click on a column's name sorts by it, and a second click reverses it;
  the sorted column is in the accent, with an arrow. `app.js` does this to every table with a one-row `<thead>`, so a page writes nothing. Money,
  percentages, dates (`p.when`, `p.day`), lengths of time, sizes and shares (`8/12`) sort by value, anything else
  by its first line; a cell with no value (`never`, `unknown`, `Not set`) goes last. A column of versions says
  `<th data-sort="words">`, or 7.10 would be less than 7.9. A group's rows stay in their group, and a row with a
  `<td colspan>` stays under the row above it. Only the rows on the page are sorted: a
  table with a pager that should sort all of them sorts on the server, with a link in the head
  (`th a`, `aria-sort` on the `th`), and then the script leaves it alone. It also leaves alone a `.form-table`,
  a table in `.prose` or in anything marked `data-sort="off"`, a table with a `rowspan` and a column holding only controls. A phone's restacked rows have no head to press.
- **Toggle** (`button[aria-pressed='true']`, `button.badge`): a pressed button is filled, with
  `--accent-ink` text, so it is never taken for one that is not: in the app's accent, or in the
  colour of what it means. A rating's Good is `--color-ok`, Maybe `--color-warn`, Bad and its
  reasons `--color-bad`; a toggle of `kind` `ok`, `warn` or `bad` takes the same three. A button
  that is not pressed stays plain.
- **Prose** (`.prose`, `blockquote`): long-form text at a readable width, with lists and code.
- **Command** (`.cmd`): `<code class="cmd">` for one command to copy. It scrolls sideways and
  selects whole on a click.
- **Tab count**: a number beside a tab's name is `<b class="num">` inside the tab's link.
- **A verdict is always Good or Bad**, with Maybe between them only where an app has three:
  green, amber, red. The words and tones live in `fieldkit.verdict` and are the same on the
  page (`p.rating`) and on the phone
  (`verdict.choices` in the app's JSON). No app has words of its own for a verdict. An action
  that is not a verdict keeps its own word: Skip, Block, Keep.
- **Saving an item** is always **Save**, with a bookmark; once saved the button is filled and reads
  **Saved**. Taking it off is **Unsave**, and the list of everything saved is **Saved**. The words and the
  symbol are the same on the page (`p.save`) and on the phone. A saved item is kept until it is
  unsaved, whatever the app's retention. An app whose rating or shortlist means something else keeps its own word.
- **Badge** (`.badge`, with `.ok`, `.warn` or `.bad`): a status word in its colour. An app
  chooses its own words (Great, Fair, Remove) and maps each to one of the three.
- **Status line** (`.status`, `.dot`): a dot and a sentence.
- **Controls** (`.btn`, `.btn.primary`, `.input`, `.field`): 36px tall with a 44px hit area.
  One filled primary button a page. Disabled is the native attribute plus reduced opacity.
- **Facts** (`.facts`): label and value pairs as a `<dl>`.
- **States** (`.state`, `.state.error`, `.skeleton`): every region that loads data draws all
  four: loading, empty (what belongs here and the one action that fills it), error (what broke
  and what to do) and full.
- **Motion** is state, never decoration, and stops under `prefers-reduced-motion`.
- **Chart** (`.chart`): a figure of values over time, drawn on the server as an SVG with no
  script. The plot stretches to its box (14rem tall, 12rem on a phone) while lines (2px) and dots
  (8px) keep their size; the axis labels are HTML in the figure face, so they read the same at any
  width. At most five round value ticks with light rules and date ticks on days or month starts.
  Series 0 is the accent, series 1 muted, series 2 the second ink; status colours are never a
  series. A dashed level line (`.chart-ref`) marks a reference such as today's price, named in the
  legend, not on the plot, so it never covers a dot. A dot's words (`.chart-tip`) are HTML, shown
  at once on hover and kept inside the plot at its edges. Two series or more, or a level line, carry a
  legend; one series is named by its heading. On a phone every other date label is left out. The figures sit in a fold below as a table.
- **Map** (`.map`): streets and place names in the page's own appearance, from the shared maps
  service, so no page view reaches a public tile server. It covers Great Britain and Ireland. A line is the
  accent; a place is a pill with words (`.map-pin`, a `<button>`); where something is now is
  `.map-dot`. One finger scrolls the page and two move the map. Everything a map shows is also in
  words on the page, because a map can fail to draw and says little to a screen reader.

- **Sources** (`fieldkit_sources.html`, `fieldkit_source.html`): `pages.runs_page(..., sources=watch)` adds a
  panel on the Runs page with how many sources work, `/runs/sources` and a page for each. The states are
  always Working, Needs a look, Not working and Not read yet (`health.STATES`), the ones that need
  attention come first, and the reason is a plain sentence. The phone shows the same words.

## Page macros

An app draws its pages from two shared templates instead of copying the markup above.
Set up its Jinja environment once:

```python
tpl = Jinja2Templates(directory=HERE / "templates")
tabs = [("shelf", "Shelf", "/"), ("log", "Runs", "/log")]
pages.register(tpl.env, "okimono", tabs, tz=tz)
```

- **Base page** (`fieldkit_base.html`): every page `{% extends %}` it. It writes the
  same head for every app (manifest, favicon, apple-touch-icon, both theme colours,
  the shared sheet), the navigation with the tabs given to `register`, the notices and
  the footer. A page passes `nav` (the key of its tab), `counts` (`{key: number}`
  beside a tab), `version`, `notices`, `sign_out_url`, `wide` and `tabs`
  (`(key, label, path)` for this page only, in place of the registered ones), and fills the blocks
  `title`, `head`, `action` (quiet controls in the top bar; put more than one in a
  `<div class="acts">`), `status`, `main` and
  `foot`. `icons/<app>.webmanifest` is generated with the icons. The head carries
  `<meta name="darkreader-lock">`: the pages have their own dark appearance, so the Dark
  Reader extension leaves their colours alone.
- **Macros** (`{% import "fieldkit_page.html" as p %}`):
  - `badge(text, tone, title, note)` (title is shown on hover, note is a small muted
    word after the text) and `run_badge(status, states, tone)` (words and tones from
    `runs.STATES`; `states` maps an app's own statuses to `(word, tone)`, such as
    `{"skipped": ("Skipped", "warn")}`; `tone` replaces the colour, as in `run_item`)
  - `status_line(items)` of `(tone, text)`
  - `run_status(last, running, done, doing, never, extra)`: `extra` items follow on the
    same line; `pages.run_item(last, running, done, doing, never, states=, tone=)` gives
    the sweep's own item to a page that builds its line with `status_line` (`tone`
    replaces the run's own, for a run that read everything but whose mail failed)
  - `when(value, relative, future)`: the `local` time in a `<time class="when">` with its ISO
    `datetime`; the class keeps it on one line in a narrow table cell (two side by side on a phone may wrap, see Table). With `relative`
    the text is the `ago` wording and the full time is on hover; with `future` as well, the
    `until` wording ("in 3 h"), for a time still to come such as the next run
  - `day(value, as_written)`: a date with no time (`Fri 4 Dec 2026`) the same way, from a date, a
    time or an ISO string; with `as_written`, text that is not a date ("Jan 2026") prints as
    it is instead of "unknown". `pages.day(value, tz, as_written)` is the same words in Python,
    and `fk.day(value, as_written)` in a template where a macro cannot go (the `<title>`)
  - `page_head(title, count, noun, total, level, plural, sep, sub, crumbs)`: a heading with how
    many rows follow it ("57 deals"; with `total`, "3 of 16 deals"; `plural` for an odd plural,
    `sep` for "1,234"). Called with `{% call %}`, its body is the heading's actions (an Add
    button), on the right beside the count. `level=1` makes it the page's `<h1>`; `sub` is a
    muted line under the title (a role's rate and place); `crumbs` are `(label, path)` pairs
    drawn as a breadcrumb line above it, the last with an empty path for the page itself.
    The full signature adds `wrap`, `note` and `sub_lang`:
    `page_head(title, count, noun, total, level, plural, sep, sub, crumbs, wrap, note, sub_lang)`.
    `wrap` lets a long title wrap beside the actions instead of pushing them down, `note` is a
    muted sentence on its own line under the whole row, `sub_lang` sets the `lang` of the sub line
    (a title in Japanese).
    `panel_head(title, count, noun, plural, sep, id, lead, level)` is the same for a panel's `<header>`
    row: `level` is its heading, `<h2>` to `<h4>`; `id` goes on the heading for a section's `aria-labelledby`, `lead` is a muted sentence
    on its own line under the title and count, and a `{% call %}` body is its actions on the
    right. `crumbs(items)` is the breadcrumb line alone, for a page that keeps its own heading.
    `count(n, noun, plural, sep, missing)`: "1 cel", "468 cels", and with `sep` "1,234 cels"; with no
    noun the number alone, "1,234" with `sep` (`pages.count` in Python); `missing` is what to
    print when `n` is none ("not counted"; `missing=""` prints nothing)
  - `group_row(title, count, noun, colspan, id)`: the heading row of a group of table rows, first
    in the group's `<tbody>`; a `{% call %}` body (a Move button) follows the count; `id` goes on
    the row for an in-page link. On a phone a `<td class="wide">` (a sentence, such as a run's
    summary) takes the whole row, and so does a cell holding a row of buttons (`<td>` with a
    `.acts` child) takes the whole row, so four buttons fit on one line
  - `chips(items, more)`: a wrapping row of pills; items are strings, `(text, title)` pairs,
    the title shown on hover, or mappings with `text` and optional `href` (the chip is a link to a
    page of the app) and `count` (a muted number after the text, "1,234"); `more` above 0 adds a
    muted "+4 more"
  - `fold(title, count, open, badge, tone, button, pressed, aria_label)`: a
    `<details class="fold">` whose `{% call %}` body opens under a muted summary, with a badge
    (`badge` and `tone`, as the `badge` macro) and the count beside the title when given; `open`
    starts it open. With `button` it is a `<details class="fold-btn">` whose summary is a `.btn`
    (a "Bad" button that opens its reasons): open or `pressed`, it looks pressed as a chosen
    button does; open in a row of buttons the button keeps its place and its body joins the row; `aria_label` names it
    for a screen reader
  - `rating(action, rated, reasons, chosen, maybe, fields, thumbs, plain)`: Good and Bad as one form of submit
    buttons that post `rating` to `action`: `good`, `maybe` (drawn only with `maybe`) or
    `bad:<reason>`, one button per reason inside a Bad `fold` button (with no reasons, Bad is
    one plain button that posts `bad`). `rated` is the rating on
    record and `chosen` its reasons, drawn pressed, and a bad rating names its reasons on the
    button ("Bad: Too far"); `reasons` are values or (value, text) pairs; `fields` are hidden
    inputs sent with it. Good and Bad are drawn as a thumbs up and a thumbs down unless `thumbs=false`
    (`.ico`, filled when pressed), named Good and Bad for a screen reader. Inside `data-live` a press
    is recorded in place; `plain` lists the choices (`good`, `maybe`, `bad`) that post the form
    itself instead, with no request first: the ones that take the item off a filtered list, so
    the page is drawn again. It only saves a request: the server still declines a live press it
    cannot keep in place.
    The app decides whether a press sets, changes or clears a rating.
  - `coverage(check)` displays the same source check as the phone. Build it with
    `api.coverage(title, tone="warn", text="8 of 10 devices checked.", last_success=stamp, action=("Open devices", "/devices"))`.
    The app chooses the headline and tone. Use `ok` only after a successful check with a known
    time. The optional action pairs a label with a path in this app. A successful page load
    says nothing about the age of the source.
  - `waiting(title, text, retry, back, label)` for a mail whose record has yet to arrive.
    Give the same read-only path to Check again and a separate way back to the list.
  - `empty(title, text, action, path)` (the title may be left out; a `{% call %}` body,
    such as a form's button, goes under the text),
    `failed(what, text, action, path)` (`text` replaces "The database did not answer…"; `action` and `path`
    add one button) and `error(title, text, action, path)`, the same panel for a failure that is not a
    read: a page not found, "This was not saved"
  - `stat(label, value, path, note, tone)`: `tone` is the status colour of the note
  - `picture(src, alt, full, id, cls, noreferrer, gallery, at)`: a picture drawn small (`cls`, `thumb` by default; `medium`
    for one 280px wide beside a page's facts, such as a deal's photo or a card's official art; `""` for
    one inside a grid cell's `.ph`). Set `noreferrer=true` to suppress the referrer for all copies. With `full`, the address of a larger copy, and an `id` (a number
    or a word, unique on the page), the picture is a `.zoom` button that opens the copy in a native
    `popover` (`.zoom-pop`, its ID written `fk-zoom-<id>`): fitted to the screen on a desktop or a
    phone over a dimmed backdrop, shut by a click outside it, Escape or its Close button. A click on the
    enlarged picture (`.zoom-out`) zooms in three times on that spot (`app.js`, which sets `aria-pressed`), where
    it scrolls and a mouse drags it; the next click shows it whole. With no script that click shuts it. While the larger copy loads, the small one (`.zoom-wait`, already in hand) fills the box
    at the same size, so it never opens empty; the larger copy paints over it. Without an `id` it is drawn plain. A button cannot sit inside a link, so a grid cell
    whose card links somewhere draws its picture plain. `gallery`, a word, groups the
    photos of one thing (a listing's photos, apart from the official art beside them): its popover carries
    `data-gallery`, and with one enlarged and not zoomed in, Left and Right step through the group in page
    order, round both ends (`app.js`). Each photo keeps its own popover, so with no script every one still
    opens. `at` is for a picture that repeats one of the group, such as a large lead photo above the row: the
    place of the photo it repeats, counted from 1 (`data-gallery-at`); it is not a stop itself, and the arrows
    carry on from that place
  - `gallery(photos, name, id, more, noreferrer)`: the photos of one thing, given as addresses: the first
    one large (`.lead-photo`, at most 28rem tall, never cropped), a "View all 12 photos" button, and one
    enlarged view for them all, `picture`'s own popover with Previous, "3 of 12" and Next under the photo
    (`.photo-controls`). The buttons, Left and Right, and a swipe step through the photos, round both ends
    (`app.js`); each photo opens whole, and zoomed in the controls are hidden and the arrows and a finger move
    the picture. The count is announced as it changes. `name` says what the photos show and `id` is as for
    `picture`. `more` adds `(button, addresses)` pairs after the photos in the same view, such as
    `("View floor plan", plans)`; each button opens the view at its own first one. One photo in all draws no
    buttons or count; no photos draws `picture_frame`'s "No photo". With no script the first photo still opens.
    Use `picture(gallery=)` where every photo is already drawn on the page
  - `pager(pg, path, query, noun, param)` (`param` names the page parameter, `page` by
    default) and `notices(items)`
  - `filter_links(path, query, key, choices, current, blank, param, label)`: a row of
    links that each set `key` to one of `choices` (`(value, label)` pairs), keep the
    page's other parameters and go back to the first page; the current one is marked,
    `blank` labels the link that clears `key` (none when empty) and `label` names the row
    for a screen reader
  - `view_switch(path, query, choices, blank, key)`: the Table / Cards switch above a list, a
    `filter_links` row for `key` (`view` by default) whose `blank` link (`Table`) is the table and
    whose `choices` (`(value, label)` pairs, `[("cards", "Cards")]` by default) are the other views;
    every other parameter of `query` stays on both links, and an unknown value reads as the table
  - `picture_frame(src, name, id, full, shape, missing)` opens the full copy or the source
    in the photo popover. A missing source gives a placeholder. Use `shape="wide"` for centred
    4:3 crops. The default 5:7 frame fits the entire card or slab.
  - `picture_tile(src, name, href, id, full, shape, missing)` adds a separate detail link.
    A Jinja `call` block supplies its contents. Put other actions after the call.
  - `loupe_assets(version)` in the head of a collection page loads the optional web
    sheet and script, even when a search first opens empty. The app tile tints the page
    colour behind the selection. Use the system face for the title, facts and actions.
  - `loupe(items, label, action, tall, whole)` shows a selection above the existing list. Supply
    the current page in order, with `name`, detail `href`, display `price` and optional
    `pic`, `kicker`, `facts`, `note` and a second link (`more` with `more_href`).
    Use the same images and qualifications as the list. A wide photo fills the background.
    With `tall=true` the whole image sits in front of the next two. With `whole=true`, for
    things judged by their look, the whole photo shows over a blurred copy of itself, and the
    name, the price and the rating share one line over its foot (two on a narrow phone); nothing
    else is written. It is no taller than the window leaves under whatever the page puts above
    it and over a fixed navigation, down to a least height of 20rem, so the strip and the keys
    stay in view in a window tall enough for them. An
    item's `rate` (`action`, `rated` and `fields`, as `rating` takes them) draws Good and Bad
    there. That form also sends `at`, the item's place: answer it with a 303 to the page and
    `#at<place>`, and the preview opens there again (one preview on a page takes ratings).
    G and B press them and Enter opens the record, unless a link or a button has the focus,
    which keeps Enter for itself. The keys are listed under the strip. The title, image and
    primary action open the record. The strip selects items, or links to each record
    without script. Previous, next, the arrow keys and a sideways swipe on the open record wrap
    within this page. The keys work from anywhere on it, except in a field, a sideways-scrolling
    table or an open dialog.
    Show list collapses the spread for this tab. Empty results draw nothing.
    For live search, keep the preview inside a region named in the form’s `data-live`
    attribute. Keep that region even when empty so the next search can fill it.
    The local `finder` only filters list rows and does not update a preview.
  - `picture_grid(groups, noun, plural, tall, level, preview)`: a picture grid in groups, each `(title, items)`
    pair under a heading with its count. An item is a mapping with `href` and `name` (the link's
    title and the picture's alt, shown when there is no picture), and optionally `pic`, `id` (the
    cell's `id`, so Back and a `#fragment` return to it), `closed` (dims the picture) and `caption`
    (a `.t` line under it); `tall` (on by default) makes each picture a 5:7 portrait.
    `badges`, `(text, tone)` pairs, are drawn with `badge` on a wrapping row after the caption
    (a state, then a detail). `action`, a `(words, address)` pair, is a `.btn.cell-action` link after the
    cell's own link and outside it, only on the items that supply it.
    For separate photo and detail actions give each grid a page-unique `preview` prefix.
    The name, optional `figure` and caption link to details. An item can supply a `full`
    image address to open instead of `pic`. With only `full`, the same image serves both sizes.
    `fieldkit.pages.grouped(items, key, last)` makes the groups: in the order each first appears,
    the titles in `last` (an "Other") at the end, items in their given order
  - the filter form pieces:
    - `select(name, label, choices, current, blank, groups, help, error, label_hidden, form, aria_label)`:
      an unknown current value stays selected; `groups` are `(title, choices)` drawn as
      option groups
    - `text(name, label, value, type, grow, placeholder, autocomplete, inputmode, min, max, maxlength, required, error, form, label_hidden, help, list, aria_label, spellcheck)`:
      `list` names the ID of a `<datalist>` of suggestions; `spellcheck` as for `textarea`
    - `check(name, label, on, value, form, aria_label, help)`
    - `textarea(name, label, value, rows, help, note, placeholder, id, maxlength, required, error, label_hidden, cls, readonly, spellcheck, autocomplete)`:
      `cls` adds classes such as `mono`; `spellcheck` left at none writes nothing, false writes
      `spellcheck="false"`
    - `file(name, label, accept, required, note, multiple)` and `radios(name, legend, choices, current, cls)` (a fieldset;
      `cls="radios boxed"` draws each choice as a bordered row)
    - `finder(lists, label, placeholder, name)`: a search box over rows already on the page
      ("Search above a list"); it stands on its own, outside a form
    - `buttons(clear, label)`: Apply (or `label`), and Clear when a filter is in force
    - `button(label, kind, form, formaction, name, value, confirm, disabled, aria_label, title, novalidate, pressed)`: one submit button, plain,
      `primary` or `danger`; `confirm` is a question the browser asks first; with `pressed`, `kind`
      `ok`, `warn` or `bad` is the colour it fills with
    - `copy(text, label, done, kind)`: a button that puts `text` on the clipboard and then says `done`;
      where the browser refuses, the text is left selected in a field beside the button. The shared script owns every
      `button[data-copy]`, `button[data-share]` and `button[data-confirm]`: an app writes none of
      these attributes by hand for another purpose
    - `share(text, label, kind)`: a button that opens the device's share sheet with `text`; hidden
      where the browser has none (or the page is not on `https`), so put it beside a `copy`
    - `save(key, saved, back, path, name)`: the Save button of one item, a form of its own that posts to
      `bookmarks.page`'s `path`; `back` is the page to return to and `name`, on a list, says
      which item to a screen reader
    - `newsletter(state, path)`: the reader's own newsletter toggle on a Settings page; `state` is
      `people.state(request)`, and nothing is drawn for none
    - `text`, `select` and `file` take `id=` for a page that holds the same form more than once
  - A field's `help` is a muted line under it and `error` a line in the bad colour with
    `role="alert"`; with either, the control is described by them, and an error marks it
    `aria-invalid`. `label_hidden` keeps the label for screen readers only. An attribute
    left at its default is not written.
  - A notice's or a status item's text is escaped, unless it is a `markupsafe.Markup`
    value built by the app (a notice holding a link).
- **Pager**: `pages.pager(page, per_page, total)` numbers the pages (Previous, a
  window with `…` gaps, Next, "Showing 26 to 50 of 90"); with no total, give it
  `more=...` and it reads Newer and Older. Its `offset` is the SQL OFFSET. Every
  link keeps the page's other parameters.
- **Times**: the `ago` filter (`just now`, `12 min ago`, `5 h ago` up to a day and a
  half, `3 days ago`, `never`), its future counterpart the `until` filter (`now`, `in 12 min`,
  `in 5 h`, `in 3 days`; a time already past reads `now`; `pages.until` in Python), the `local` filter (`Fri 4 Dec 2026, 14:05` in the
  zone given to `register`) and the `duration` filter for how long something took (`45 s`,
  `16 min`, `2 h 5 min`; `duration(seconds=true)` keeps the seconds past a minute, `16 min 5 s`;
  `duration(clock=true)` writes `3:07` or `1:02:03`; `unknown` for no
  length or a negative one, or `missing` when given, `duration(missing="")`; `pages.duration` in
  Python). The `schedule_words` filter words a five-field cron line (`*/15 * * * *` "every
  15 minutes", `0 * * * *` "every hour", `0 */6 * * *` "every 6 hours", `23 */6 * * *` "every 6 hours at 23
  minutes past", `0 2,8,14,20 * * *`
  "daily at 02:00, 08:00, 14:00 and 20:00"); `schedule_words(tz)` adds the zone after a daily
  time ("daily at 10:00 Europe/London"); a step must divide the hour or the day; any other line (a weekday, a range,
  `0 */5 * * *`) is
  shown as written, with the zone in brackets when given (`0 10 * * 1-5 (Europe/London)`)
  (`pages.schedule_words(cron, tz)` in Python).
- **Invalid forms**. Give `pages.errors` an optional `forms={"/import": ("Back to Runs", "/runs")}`.
  A FastAPI route such as `/item/{item_id}/photo` can instead map to a function of the request
  returning the label and local path. Build the link from the known route and only the
  parameters returned by `pages.list_filters(request, names)`.
  For a browser POST to that route, exceptions reaching the application handler with
  status 400, 409, 413 or 422 keep their status and show a
  correction and local link. An upload refused earlier by middleware or a proxy keeps
  that layer’s response. Nothing echoes an upload or an exception. To keep safe edits on a
  conflict, use `pages.browser_form(request)` in the route and return the form with status 409.
- **Not found**: `pages.errors(app, templates, home_label, version)` gives a browser's 404 (an
  unknown path, or `HTTPException(404)` from a route, whose own sentence is shown) the shared
  page `fieldkit_error.html`: the `error` panel on the base page with a button home ("Back to
  Okimono" unless `home_label` words it), still a 404. Another client, and any path under `/api`,
  `/health`, `/metrics`, `/design` or `/static`, keeps the framework's answer, and the phone's
  routes keep `{"error": ...}`; it works before or after `api.mount`. A 404 or `HTTPException`
  handler the app registered first still answers, and so does one for its own exception.
  The route's sentence is shown with a capital first letter and a full stop ("run not found"
  reads "Run not found."; no capital for a first word such as "eBay" or an identifier such as "role_key", no full stop after `:`,
  `…` or a closing quote or bracket; the same rule is `pages.sentence(text)` in Python). `raise pages.not_found(detail, action, path)` names the button: "Open
  the Catalogue" to `/catalogue`; a path that is not a page of the app (another site, `//host`)
  keeps the button home. An app with its own 404 or `HTTPException` handler calls
  `pages.not_found_page(request, exc, templates, home_label, version, any_client)` in it: the
  same page, or None where the framework's answer stands (not a 404, another client, the paths
  above). `any_client=True` gives every client outside those paths the page, whatever its
  `Accept` header says.
- **Saved page** (`fieldkit_saved.html`): `bookmarks.page(app, templates, db=db, items=...)` adds
  `GET /saved`, everything saved with the last saved first: picture, name, facts, when it was saved and an
  Unsave button. After an Unsave the page offers Undo. An item the app no longer has stays in
  the list, named as gone, until it is unsaved. Add it to the app's tabs. The blocks `before` and
  `after` hold an app's own panels.
- **Notifications page** (`fieldkit_notifications.html`):
  `pages.notifications_page(app, templates, db=db)` adds `GET /notifications`, the one history
  of sent alerts every app shows,
  in the words the phone's `/api/v1/notifications` sends. The page head is the title with the
  alert count; the table is Sent (`when`), Status (a `badge`: "Sent" in the good tone, "Failed" in the bad) and Alert
  (the title, linked to the alert's web link when it has one, with the body muted under it);
  `empty` with none ("No notifications yet"); the pager under it. An app's own panels go in the
  blocks `before` and `after`. Its keyword arguments are `db`, `path`, `title`, `per_page`,
  `template` and `context`.
- **Reports page** (`fieldkit_reports.html`): `reports.mount(app, templates, build=build)` adds
  `GET /reports`, figures about what the app has collected, and `GET /api/v1/reports`, the same
  sections for the phone. `build()` returns them in the order to show them, each made by a
  function of `fieldkit.reports`: `stats` (tiles), `bars` (a bar for each row; `bands` counts a
  distribution into rows), `trend` (a chart for each series: small multiples, never two series in
  one chart), `weekly` (a trend of how many things each whole week had) and `table`. The page
  head is the title, and the sections follow as `report` draws
  them. Every section takes a `note`, one sentence under its title, and its own `empty` words
  ("Nothing to show yet." unless the app says otherwise). An app's own panels go in the blocks
  `before` and `after`. Its keyword arguments are `build`, `db`, `path`, `title`, `template`,
  `context` and `page`; with `db`, `build(connection)` runs in one read transaction, so every
  section is counted from the same moment; `page=False` adds the phone's route alone, for an app
  that draws the sections on a page of its own. Its tab goes before Runs, with the key `reports`.
- **Settings page** (`fieldkit_settings.html`): `views.mount(app, templates, db=db, pages=...)`
  adds `GET` and `POST /settings`: a `select` (Table, Cards) for each page with the Table / Cards
  switch, saying how it opens, and Save, which answers with the "Saved." notice. A page of
  pictures gives its own views as a fourth part of its entry: `views.BROWSE` is Viewer, Photos,
  Cards and List, the phone's four layouts. `homes=[(path, name), ...]` adds "Home page", the
  page `/` opens, first on the form; the app's route for `/` redirects to `views.home(db, homes)`. The switch on
  such a page comes from `fieldkit_views.html` (imported `with context`): `switch(path, page)`
  is `view_switch` whose blank link is the view the page opens in, `keep(page)` is the hidden
  field a filter form needs to hold a view picked with the switch, and `now(page)` is the view
  to draw. An app's own settings go in the blocks `before` and `after`. For an app that sends
  email, `people.mount` puts the reader's own toggle, "Opt in to newsletter", first on the page
  (the macro `newsletter(state, path)`). It saves as it is ticked and says where the email goes.
- **Runs page** (`fieldkit_runs.html`): `pages.runs_page(app, templates, db=db)` adds
  `GET /runs`, the one Runs page every app shows. It reads the ledger through the same code as
  the phone's `/api/v1/runs`, so a state, a summary and "Interrupted" (a row marked running
  whose lock is free) read the same on both. The page head is the title with the run count and
  the Run now button (pressed, disabled and reading "Running" while a run is alive); the status
  line is `run_status` ("Last run", "Running now", "No runs yet") and, with `schedule=`, "Next
  run in 3 h · daily at 02:00 and 14:00"; the notice after a press is "Run started.", "A run is
  already going.", "The run stopped with an error…" or one of the app's `run_codes`; the table
  is Started (`when`), Trigger, Status (`run_badge`), Read (the number alone; the summary carries the noun), the app's
  `columns`, Took (`duration`) and the summary with its sources in a `fold` and the error under
  it; `empty` with no runs ("No runs match" and a Show all link when a filter leaves none of
  the runs there are); the pager under it. A keyboard-scrollable region keeps wide columns reachable.
  Intermediate panels group time, trigger and status above counters and a full-width summary.
  During a run, `runs_refresh(latest)` reads the same filtered page. On a detail
  page, use the same macro while running and give each refreshed section a unique
  `data-runs-panel` name in both states. Put editable forms outside these sections. The script checks every five seconds,
  updates tab counts by destination, keeps app forms in place and pauses changes while reading a disclosure or selecting text. An app's own panels go in the blocks `before` and `after` (a page `{% extends %}` it
  and passes `template=`), its own context through `context=`. There is no run detail page.
  Its keyword arguments are `db`, `path`, `ledger`, `items`, `columns`, `schedule`, `tz`,
  `template`, `alive`, `run_now`, `per_page`, `title`, `context`, `tone`, `states`, `link`,
  `status`, `where`, `keep`, `scope`, `source_seconds` and `rows`;
  `rows(request, limit, offset)` returns `(list of (row, sources), total)` newest first for an
  app with its own run table and replaces the count, newest-run and page queries (the status
  line's last run is its first row; "running" is `alive` when given, else the sweep lock, the
  one use of `db` then); a row carries `id`, `trigger`, `started`, `finished`, `status`,
  `listings`, `alerts`, `error` and what `columns` read, a source `name`, `count`, `error`,
  `seconds` and `partial`, times in `runs.FORMAT`; with `where`, `scope` or `ledger` it is a
  ValueError, and one that raises is not caught; `link(row)` returns a page of the app for that run (its own detail page) or None,
  and the Started time links to it; `where(request)` returns `(condition, args)` or None, a SQL
  condition from the app's code with its values bound from `args`, which narrows the table and
  its count, never the status line; `scope(request)`, the same shape, narrows the status line's
  last run and "running" (the app's `alive` answer; the sweep lock is one for all), so an app
  that hides runs passes the hiding condition to both `where` and `scope`; `keep` names query parameters
  the pager and the refresh carry forward; `status(request)` returns more `(tone, text)` items for the
  status line, after the last and next run; `tone(row)` returns a
  tone (`ok`, `warn`, `bad`, `plain`) for that run's Status badge, or None for its own (a run
  that succeeded but whose mail failed reads bad), and the newest finished run's tone is the
  status line's too; one that raises keeps the default with one warning; `states` maps an
  app's own statuses to `(word, tone)` as for `run_badge`; neither changes the phone's answer;
  `columns` are `(label, column)` with a
  column of the run row or a callable taking it; a callable may return `(text, path)` to link
  the cell to that page of the app, and any other address shows the text alone with one
  warning; `source_seconds` adds each source's time to its line (`, 12 s`
  after the count) when the source was timed; a bad `?page=` is a 400 and a page past the end
  shows the last. `pages.run_now(app, start=..., path="/runs/now", back="/runs")` is the
  button's `POST`: refused cross-site as every write is, `start("manual")` runs off the event
  loop and the answer is a 303 to `back?run=started`, `busy` or the app's own code
  (`[a-z0-9-]{1,40}`). `runs.begin(db, job)` is the usual `start`: it runs `job(trigger)`, which
  takes `runs.only` itself, on a thread, and answers once that job holds the lock.
- **Buttons** keep their words on one line (`white-space: nowrap`); a `.row` or `.acts.wrap`
  of them wraps between buttons. Under 40rem a button never shrinks, and only a label wider than
  the screen wraps inside it, between words. Under 40rem a table row's `.acts` and a page head's
  actions wrap too, and a count beside them stays on one line.
- **Chart**: `chart(c, desc, empty_text, figures, value_head, label_head)` draws `c`, the
  geometry `fieldkit.chart.line(series, money=, refs=, most=5, marks=)` returns. A series is
  `{name, points, draw, table}`: points are `(when, value)`, `(when, value, label)` or
  `(when, value, label, url)` in any order, `when` a date, datetime or ISO string; `draw` is `points`, `line` or `both`; `table`
  false keeps a series (a rolling median) out of the figures. `money` prefixes values; with none
  a value is a count or a measure, written with no pence forced on it ("30.5", where a price is
  "$30.50"). `refs` are `(value, label)` level lines, and `marks` are `(value, label)` for a value
  axis the caller has already placed and worded. Dots are drawn under lines. `desc`, the finding in
  one sentence, names the picture for a screen reader; each dot shows its value, date and label
  on hover and, with a `url`, opens it in a new tab (where two overlap, the one drawn on top). Both are
  for a pointer only, so the same link is in the dot's row of the figures; a `url` that
  `pages.href` refuses, or in a series kept out of the figures, is left out. The figures follow in a `fold` (`figures`, "Show the figures") headed Date, Series
  (two series or more), `value_head` and `label_head` (when a point has a label). With nothing to
  draw it is `empty(text=empty_text)`. `chart.trend(points, days=30, now=, money=, least=2, what=,
noun=)` compares the median of the last `days` days with the `days` before and says so in
  `text`: "Median sold price over the last 30 days is $412, down 12% on the 30 days before (5 and
  7 sales)."; with fewer than `least` points in either window it says that instead of a percent,
  and an earlier median of nothing or less is said beside the new one ("is 7, against 0 over the
  30 days before").
  `chart.rolling_median(points, size=5)` is each point's median with the points before it.
- **Report**: `report(sections)` draws what `fieldkit.reports` builds, on the Reports page or a
  page of the app's own. `stats` are `stat` tiles under a heading; `bars`, `trend` and `table`
  are each a panel under `panel_head`, the section's note as its lead. A trend's charts are the
  `chart` macro, side by side where they fit, each under its series name and its sentence. They
  are plotted as the page is drawn from the panels the phone is sent (`reports.drawn`), so the
  JSON carries no geometry, and each chart's figures follow it in a fold, in the words its dots
  show. The fold is named by the section's `figuresLabel` (`reports.trend(figures=...)`, "Show
  the figures"), which the phone reads too, and a trend without one has no fold on either. A
  count over time (`reports.weekly`) is said in weeks and whole numbers ("35 cels in the last
  whole week, against a median of 31 a week over the 11 weeks before."), its axis marks are whole
  numbers, each point names its week ("Week of 14 Dec 2026 · 35 cels"), and one line joins the
  weeks through their dots, with no legend. A
  table scrolls sideways in its panel and restacks on a phone. A section with nothing in
  it is `empty(text=...)` under its title and its note is not drawn, since a note says what
  the figures cover and there are none; the JSON still sends it. A kind the page does not
  know is left out, and no
  sections at all reads "Nothing to show yet.". Nothing in a section is HTML: every string is
  escaped. The macro reads the `fk_reports` global, which `reports.mount` gives the templates.
- **Map**: `map(id, label, url)` is the box, with `url` from `Common.maps_url` (`MAPS_URL`). A module
  script on the page fills it: `import { bounds, draw, gl, line } from "/design/map.js?v=…"` with
  the app's version. `await draw(box, options)` gives back a MapLibre `Map` that follows the reader's
  appearance, and throws when it could not be drawn, after saying so in the box; `options` are MapLibre's
  own. `line(map, id, geojson, {token, width})` draws a line in a colour token, and called again with the same `id` replaces its points,
  `bounds(points)` is the box round some points, and `gl` is MapLibre itself, for markers and
  popups; a marker that can be pressed is a `button.map-pin`. Points are longitude first. The libraries are in `fieldkit/design/vendor/`.
- **Safety**: the environment must escape HTML (`register` refuses one that does not).
  A macro prints every argument escaped and builds every link through `pages.href`,
  which accepts only a page of the app or an http(s) address.

## Pushover

- **Sender**: each app sends from its own Pushover application, named as the app and carrying its
  icon. Never another product's application.
- **Title**: `{what happened}: {subject}`. The app's name is not repeated; Pushover shows it.
- **Body**: facts joined by `·`, on one or two lines. No emoji, in the title or the body.
- **Button**: one, labelled `Open {thing}`.
- **Priority**: normal for a new find; quiet (-1) for digests and "N more" roll-ups; high (1)
  only for the app's top verdict on something time-limited. One default sound.
- **The app's own failure**: titled `Problem: {what broke}`. A crash is normal priority, then quiet
  once a day while it lasts; a run that failed without crashing is quiet, and is told once for a run of failures. A source that has failed for three days is quiet
  too, and is told once until it has worked: `Problem: Sample Shop has failed for 3 days`. With `health`, one that is
  read and gives nothing useful is `Problem: Sample Shop needs a look`, and a service that several need `Problem: The browser may be down`.
- **In code**: `notify.compose(what, subject, facts, thing)` gives the title, body and button
  label; `notify.send(..., priority=notify.QUIET)` sets the priority.
- **On the phone app**: the same title and body through Apple's push service when
  `notify.send` is given `db=` and `common=`; the button becomes `open=`, the in-app path the
  alert opens. High priority is time-sensitive; quiet is delivered when the phone chooses, with no sound and no lit screen.

```text
New deal: Charizard, Base Set, PSA 9
£140 · 38% under market · ends 21:00
[Open deal]
```

## Email

- **Sender name**: the app's name. **Subject**: `{Name}: {summary}`.
- **Layout**: 600px wide, readable in both appearances. A header with the icon, the name and the
  date; the `Open in <App>` button; one heading that is the summary; one sentence under it; a
  rule in the accent; then one block per item with its photo, name, price, one line of facts and a plain
  `Open {thing}` text link in the accent. A footer with a link to the web copy.
- **Always**: inline photos, a plain-text part, the system font.
- **No status**: a mail carries no list of sources, no count of sweeps or searches and no "source
  failed" line, in its plain-text part as well. Source status is on the app's own pages and in the phone
  app, and a run that failed sends its alert. `end` still accepts `coverage` from older templates
  and does not draw it.
- **In code**: an app's mail template imports `fieldkit_mail.html` and calls its `frame`, `item`,
  `item_links`, `row`, `grid`, `section`, `note` and `end` macros with `fieldkit.design.mail("<app>")`. The inline
  styles carry the dark appearance, because Gmail removes `prefers-color-scheme` rules and shows
  only what is inline; a client that follows a light device (Apple Mail) repaints it light. Gmail
  on the web is therefore dark whatever its theme. The icon travels as an inline part from `design.icon_jpeg`.
  `item_links` is an item with no photo and two links: the name and the first link go to one
  address, and the link after it goes to the other ("Open role" and "Advert"). A test
  checks that every inline colour in every macro has a light rule for the same property.
- **Links are `http://` or `https://`**: the macros draw a link only for such an address, so an app
  checks nothing itself. The name of an item, a shop, a source or a second link is plain text when its
  address is anything else, a path of the app included, and a link that has only its own words (`Open`,
  the button at the top, the full edition, the foot's) is left out. A photo's address is not looked at:
  it is an inline part (`cid:`) in a mail and a path in a web copy.
- **Dark by default**: a mail is dark, and light only where the reader's device is light. An app's
  own mail template sets no colour; every colour comes from the macros. A photo with a white
  background shows as a white tile on the dark card. That is accepted: never invert or recolour
  a photo. How the Gmail phone app shows a mail is not yet known.
- **Checking a mail** means rendering long identifiers and prices at both 320 and 390 px
  on dark and light devices, then with the `<style>` block removed. The first and last
  examples should be dark. Names and identifiers wrap intact even without the style block.
  Give a photo-only link the item name, and check that blocking photos leaves a visible title link.
- **`Open in <App>`**: every mail has one filled button the width of the card, directly under the
  masthead and above the heading: `open=` on `frame`, the address from `mail.open_link`. It opens
  the page the mail is about, in the phone app on an iPhone or iPad, once the last phone to
  call the server had an app new enough to open the link, and in the browser anywhere else (an iPad
  that calls itself a Mac included). It is the only
  button in the mail: every other link, an item's included, is a plain text link. One to the
  app's own pages has an address from `mail.open_link` as well, unless it says "on the web".
- **Nothing is pressed in the mail**: a mail has no Good, Bad, Maybe, Skip or rating link, because
  it cannot record a press in place. Its other links only go somewhere: an item's `Open {thing}`,
  a shop name, a vendor's page. `item` and `item_links` take `other` and `other_label`, a
  second link after the first.
- **An item's parts**: `item` also takes `text` (a sentence), `button=""` (no link under it),
  `photo_width` (a small picture at its own size) and `also` (other places the same thing is,
  one muted line: "Also reported by A, B"). `item_links` takes `text` as well. `item` takes
  `places`, one thing sold in several places as (place, price, address). Link each shop name
  on the left in a row at least 44 px tall. Right-align the bold price with the optional fourth
  element, a muted note such as “fixed price”, underneath. Use an `h2` and a short accent rule
  for each `section`. `grid` draws lesser items two across with a small photo, name and facts.
- **Long digests** use `mail.render(template, count=n, d=design.mail(app), ...)` with reusable
  lists for the email. Measure the rendered HTML in UTF-8 bytes. Above 102,000 bytes render
  compact rows, keeping the full selection, destinations, photos and prices while dropping
  repeated links and plain descriptions. Keep rich text with links and commands.
  Show the count near the top. Pass `edition=` only for a
  permanent URL for this selection. Otherwise, if still over budget, tell readers at the top
  how to reveal the entire message. A newer run can replace a latest page. Keep the full
  web and plain-text versions separate. Each app decides what it announces after delivery.
- **The rate page**: for a mail whose items are to be rated, the button's address is
  `verdict.rate_app_link`, or `verdict.rate_link` with no phone app (for the first items that fit in 8,000 characters of encoded keys:
  roughly 120 web addresses or 64-character hashes as keys). It opens `fieldkit_rate.html`: the mail's items
  in its order as cards one after another, the page's width up to 40rem (the whole picture, never cropped, then the name, facts, any further `links` as text links and the `rating` buttons), each press recorded in
  place without leaving the page, and without script a form that comes back to the same item.
  A press on a page older than the item's last change records nothing and says so under the
  item, which then shows what is recorded.
- **Pictures**: store the longest side at twice the column (1200 px for the 558 px column,
  quality 80) and never enlarge; give `photo_width` for anything under about 390 px wide, so a
  thumbnail is not stretched across the column.

## iOS

The language covers the accent, the three status colours, the icon, the naming and wording rules,
and three component styles: chips, image corner radius and buttons. Navigation, lists and fonts
stay native. The values live in one theme in a shared Swift package, taken from this file.
`python -m fieldkit.design swift` prints that theme as one Swift file: every colour token
written as a light and dark pair, the spacing, radius and hit sizes, and every identity. Colours
derived from another (`--accent-soft`, `--color-focus`) are not printed; the package derives them
from the accent. The package keeps the printed file and never
edits it.

## What is not here yet

- The iOS icon set with its dark and tinted variants, which belongs to the shared Swift package.
