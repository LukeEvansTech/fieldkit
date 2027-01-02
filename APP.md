# What an app looks like

The specification of one app in the family: what it must have, and which part of fieldkit gives
it each piece. Follow it top to bottom for a new app; use the checklist at the end to bring an
existing app into line.

Three other files go with it, and none is repeated here:

- `README.md`: how each module works, with code.
- `DESIGN.md`: how every app looks and reads (pages, alerts, email, the phone).
- `template/`: a working app to copy, with its tests, Dockerfile and cluster manifests.

Where the template and this page differ, this page is right.

## The shape

- One Python process: FastAPI and Jinja for the pages, a scheduler thread for the work, SQLite
  on one volume. One container, one replica.
- Sign-in is not the app's job. The gateway in front checks the browser's cookie or the phone's
  token before a request arrives, so the app has no users, passwords or sessions.
- The app tells me three ways, and all three say the same words: an alert (Pushover and the
  phone), an email, and its pages.
- A phone app, in its own repository `<name>-ios`, reads the same server through `/api/v1`. It
  holds no rule of its own: it shows what the server says.

## Before any code

1. **Name.** One capitalised word, used on every surface. The lower-case form is the package,
   the repository, the image and the identity key; the upper-case form is the settings prefix
   (`OKIMONO_`).
2. **Identity.** Add the app's row to `fieldkit/design/identities.json` (name, light and dark
   accent, one Lucide glyph), run `python -m fieldkit.design`, and release fieldkit. The pages,
   the icon, the email header and the phone's theme all come from that row, so it comes first.
3. **Repository.** Created the estate's way, public or private as its data requires.
4. **Pin.** `fieldkit[web,push] @ git+https://github.com/LukeEvansTech/fieldkit@v<tag>` in
   `requirements.in`. A fieldkit change reaches the app only when this pin moves, in the app's
   own pull request.

## Layout

```text
<name>/
├── <name>/
│   ├── __main__.py     # serve, the app's run [--no-notify], push-test, push-phones, push-forget
│   ├── config.py       # Settings: fieldkit's Common plus the app's own
│   ├── db.py           # the app's schema, migrate() and open_db()
│   ├── sources.py      # what it reads, as (name, function) jobs
│   ├── judge.py        # its rules: pure functions, tested
│   ├── sweep.py        # one run, in the order of step 4
│   ├── web.py          # create_app(): pages, the phone's routes, metrics, the schedule
│   └── templates/      # its own pages, each extending fieldkit_base.html
├── tests/
├── deploy/             # the cluster manifests and release.sh
├── Dockerfile
├── AGENTS.md           # what the code does not say, and the review rules
└── requirements.in     # the fieldkit pin
```

## What every app has

Each step names what to reuse and what is left for the app to write. Nothing in the left
column is rewritten in an app; if it falls short, change fieldkit.

| Step | Part               | Reuse from fieldkit                                                            | The app writes                              |
| ---- | ------------------ | ------------------------------------------------------------------------------ | ------------------------------------------- |
| 1    | Settings           | `config.Common.load("<NAME>")`, `config.env_str`, `config.env_bind`            | A `Settings` dataclass for its own values   |
| 2    | Database           | `db.DB`, `runs.SCHEMA`, `seen.SCHEMA`, `db.add_column`                         | Its tables and `migrate()`                  |
| 3    | Reading            | `collect.woo`, `collect.shopify_items`, `collect.run`, `net`, `images`         | `sources.py`: the list of jobs              |
| 4    | The run            | `runs.only`, `runs.start`, `runs.source`, `runs.finish`, `seen`                | The order of work and what counts as new    |
| 5    | Judging            | `llm`, `llm_cache.ask`                                                         | Rules and prompts                           |
| 6    | Telling me         | `notify.compose`, `notify.send`, `notify.keep`, `mail`, `push`                 | What is worth an alert, and the mail's body |
| 7    | Pages              | `design.mount`, `pages.register`, the base page and macros                     | Its own pages and its tabs                  |
| 8    | Shared pages       | `pages.runs_page`, `pages.run_now`, `pages.notifications_page`, `pages.errors` | One line each                               |
| 9    | The phone's routes | `api.mount`                                                                    | Routes for its own resources only           |
| 10   | Guard              | `guard.HostGuard`, `guard.allowed_hosts`, `guard.same_origin`                  | The list of hostnames, from a setting       |
| 11   | Health and metrics | `metrics.mount`                                                                | Its own gauges, and what "delivered" means  |
| 12   | The schedule       | `scheduler.start`, `runs.scheduled`, `scheduler.missed`, `scheduler.next_time` | The cron line, from a setting               |

### 1. Settings

Every value comes from the environment and has a default that works on a laptop.
`Common.load("<NAME>")` reads the ones every app has (data directory, public address, time
zone, mail, alert channels, the model endpoint, the version, the sign-out address and the
phone's push key). The app adds its schedule, its allowed hostnames and whatever is its own.
`config.env_bind("<NAME>_BIND")` is the address `serve` listens on: this machine only, unless
the image's Dockerfile sets `<NAME>_BIND=0.0.0.0`.
A secret is never given a default, never logged and never in a `repr`.

### 2. Database

One SQLite file under the data directory, opened through `DB(path, schema, migrate)`. The
schema is `runs.SCHEMA + seen.SCHEMA` plus the app's tables, all `CREATE TABLE IF NOT EXISTS`.
A column added after the first release is one `add_column` call in `migrate()`; one that is also
filled from old rows needs `atomic_migrate=True` (0.115.0) on `DB`. `open_db()`
takes and releases `runs.only(db)` once, which marks a run that a restart cut off. Tables whose
names start `fk_` (devices, notifications) belong to fieldkit and are made on first use, except
those of `bookmarks`, `retention` and `archive`: an app that uses one adds its `SCHEMA`.
`photos.SCHEMA` is added the same way; its table is `piece_photos`.

### 3. Reading

A source is a name and a function that returns its items or raises. Look for a feed before
rendering a page. A link taken from a feed goes through `net.get_public` or `images`; an
address the app configures itself goes through `net.request`. Set `net.set_agent` to the app's
name, version and repository so a shop can see who is asking. A parser that can hang or use up the
memory on what it is given (a PDF, an archive, a large page) runs through `apart.run`.

### 4. The run

One run does this, in this order, inside `with runs.only(db) as mine:` and only when `mine`:

```text
runs.start
for each source (collect.run):
    failed      -> runs.source(error=...), skip it; nothing is retired
    read        -> runs.source(count=...), store, new = seen.fresh(...)
judge what is new
send the mail and the alert            # step 6
seen.commit, only if the send was "sent" or there was nothing new
    (a source read for the first time is committed at once: its baseline)
runs.finish(alerts=<the send's answer>, common=c)   # says so when the run failed
```

A crash is caught at the top, logged with its traceback and finished as `failed` with the
exception's type as the error.

### 5. Judging

Rules live in their own module as pure functions with tests. A model call goes through
`llm_cache.ask`, so the same question about the same photos is paid for once, and `ok=` keeps
an answer only when it is the one asked for.

### 6. Telling me

- **Alert.** `title, body, button = notify.compose(what, subject, facts, thing)`, then
  `notify.send(c.apprise_urls, title, body, link, button, db=db, common=c, open="deals/42")`.
  With `db=` and `common=` the same alert goes to Pushover and to the phone, and is kept in the
  notification history. (Inside the serving process the history is kept even without `db=`,
  once `api.mount` has run; pass it all the same, so a sweep run by hand is kept too.) `open=` is where the phone app lands: `<kind>/<id>`, no leading slash,
  the ID in letters, digits, `_` or `-`. `collapse=` makes a later alert about the same thing
  replace the earlier one on the phone. An app never calls `push.send` for an alert itself:
  one `notify.send` does both, so the history says what happened to both. The wording and the priorities are in `DESIGN.md`,
  "Pushover".
- **Email.** The app's `mail.html` imports `fieldkit_mail.html` and is sent with `mail.send`,
  photos inline. A mail may hold 2.9 MB, because the relay loses a larger one without telling the
  app: `send` shrinks the photos to fit, the last added first, so add the most important first. A mail that
  still does not fit is a failure. Follow it with `notify.keep(db, subject, "", result, link=c.link("/"), common=c)`,
  so the mail is in the history too.
- **A mail that failed says so.** The run around it still ends well, so nothing else would tell.
  `common=` on that `notify.keep` sends `Problem: the mail failed` with the reason, quietly, once
  until a mail has gone out. A mail skipped on purpose (`"off"`, nothing new) is not a failure. An
  app that gives up before the send calls `notify.failed(db, c, why, "mail")`. An app that ends
  the run itself as failed when its mail did not go does neither, or one unsent mail alerts
  twice: it passes the reason to `runs.finish` as `error=`, and that sends the alert.
- **A mail is dark by default**, and light only where the reader's device is light (from v0.69.0).
  The app's `mail.html` sets no colour of its own. An app test that looks for
  `prefers-color-scheme: dark`, or wants a dark counterpart for each inline colour, must look for
  `light` instead. Check a mail the three ways `DESIGN.md`, "Email", lists.
- **Shared settings come from where the app's own do.** An app that reads a `.env` passes its
  merged view to `Common.load("<NAME>", env=...)`, or the public address and timezone written
  there are not seen.
- **One thing in several places** is one mail item with `places=`, never an item per place.
- **A Reddit address in a mail or on a page goes through `reddit.link(db, c, url)`**, and an app
  that writes any calls `reddit.mount(app, tpl, db=db)` and links its settings to `/open/reddit`.
- **Each person chooses whether they get the email**: the app calls `people.mount`, adds `/settings`
  to its tabs and sends to `people.addressed(db, s.common)`, never to `s.common.mail_to` itself. Its
  gateway policy has to pass the signed-in account and address (`README.md`, "Let each person opt in to
  the email").
- **A page with the Table / Cards switch opens as the Settings page says**: the app lists such
  pages once, calls `views.mount(app, tpl, db=db, pages=PAGES)`, adds `/settings` to its tabs
  and draws each page's switch with `fieldkit_views.html` (`now`, `switch`, `keep`). A page of
  pictures lists `views.BROWSE` as its views (Viewer, Photos, Cards, List), and an app whose
  owner picks the page `/` opens passes `homes=` too.
- **A verdict on an item is Good or Bad** (Maybe where there are three), from `fieldkit.verdict`
  on every surface; an app writes none of those words itself.
- **Text the app did not write is drawn one way**: `markdown.render(text)` on a page and
  `markdown.plain(markdown.blocks(text))` in the phone's JSON. An app never marks such text
  `| safe` and never runs it through a Markdown library. A Reddit address inside such text is
  linked as written, not through the chosen client: its words must be where it goes.
- **A verdict is written one way**: `verdict.put(db, table, id, rating, seen)` from the page's
  form, the rate page and the phone's route. It returns what it replaced and the version it
  left, and raises `verdict.Stale` for a write
  that read an older version (the phone's route answers 409 with the current one). What changes with
  a verdict (reasons beside a Bad, a score summed from the votes) is written by `also=`, inside
  the same transaction; a table that has a row only once an item is rated adds the row
  (`INSERT OR IGNORE`, no verdict) before the call and keeps it when the verdict is cleared.
- **Every mail has one `Open in <App>` button**, at its top, to the page the mail is about:
  `frame(..., open=mail.open_link(c, "/deals", "deals"))`, and one route,
  `mail.open_page(app, tpl, db=db, since="0.3.0")`. The first value is a page of the app; the second is the same place
  as an alert's `open=` says it, page-level values ("deals", "today") included. Every device reaches
  the page. On an iPhone or iPad the page offers an explicit app link to the same place.
  `since` records the first version with app support. A different phone's version must never
  redirect a browser to a scheme that might have no handler. An app with no phone
  app leaves the second out and needs no route. `/open` is behind the gateway's sign-in, as
  every page is.
- **Every other link in a mail to one of the app's own pages uses `mail.open_link` too**: an
  item's name and photo, "Open <App>" at the foot, and `edition=`. An iPhone hands the app only
  the addresses in its association file, so a plain `c.link("/item/3")` opens the site. Add a
  pattern for each new kind of `phone` value to that file (`"homes/?*"` with
  `"percentEncoded": false` covers every home), once the phone app that opens it is out. A link that says "on the web", and the mail's web copy,
  keep the page's own address.
- When a mail can arrive before its record, validate the identifier and limit how long a
  missing item is considered pending. Render the heading and
  `p.waiting(title, text, retry_path, list_path, "Open the list")` from `fieldkit_page.html`.
  Retry the same read-only URL. Once the item arrives that URL displays the item, including
  on repeated opens. Unknown formats and expired misses get the normal missing page.
- **No mail says how its sources did**: no list of sources, no count of sweeps or searches, no
  "source failed" line, in the plain-text part as well. That is on the app's Runs page and the phone.
- **Nothing is pressed in a mail**: no Good, Bad, Maybe, Skip or rating link, because a mail
  cannot record a press in place. Links that only go somewhere (the listing, a shop, a vendor's
  page) stay. Before an action leaves a mail, check that the page its button opens offers it, on
  the web and on the phone. An app writes no GET that changes anything. `pages.mail_action`
  and `verdict.mail` stay only so the links in mails already sent still work; both go after
  2027-01-15, and nothing new uses them.
- **A mail whose items are to be rated opens the rate page**: its button's address is
  `verdict.rate_app_link(db, c, "/rate", keys)`, the keys in the mail's order (`verdict.rate_link`
  with no phone app). It is "" when there is nothing to list, so follow it with
  `or mail.open_link(...)`. One route:
  `verdict.rate_page(app, tpl, db=db, path="/rate", items=..., rate=..., maybe=...)`.
  `items(keys)` returns those still there (`key`, `name`, `url`, `photo`, `facts`, `rating`, `version`,
  and `links` when an item has more places to go, as `[{"label": "UK store", "url": ...}]`);
  `rate(key, rating, seen)` is the app's own `verdict.put` for one item, with the same `maybe=`
  and `also=` as its page. The page records each press in place; a press on the verdict already
  recorded takes it off. It offers an iPhone an explicit `<app>://rate?k=&sig=` link beside the
  working web page. The same `rate_page`
  serves the phone `GET /api/v1/rate` and `POST /api/v1/rate/{item}`. An app whose Bad carries a
  reason passes `reasons=` and returns each item's chosen values as its `reasons`; its `rate` then receives
  `bad:<value>`, and every press reloads the item. An app that refuses a POST without its own
  header (`HX-Request`) exempts both `POST /rate` (the page's own path: its script and form send
  no such header) and `POST /api/v1/rate/{item}` (the phone sends only its token);
  `guard.same_origin` still guards both. A write that must share the app's own
  transaction (checks it makes first) hands `put` that connection in place of `db`.
- **The answer decides.** Every send returns `"sent"`, `"off"` or `"failed: <reason>"` and
  never raises. Mark anything as told only on `"sent"`. With no channel set, the phone's answer
  is the answer.
- **The app's own failure** is an alert as well, titled `Problem: {what broke}`.
  For a run that **crashed** it is one call in the run's `except`:
  `notify.crashed(db, c, error, "sweep")`, before the run is finished as failed, so a write
  that fails (a full disk) cannot silence the alert. A run that keeps crashing is told once, then
  quietly once a day until a good run, whose `runs.finish` must be given the same `noun`.
  A run that **failed without raising** (its source refused every request) says so too: give
  every closing `runs.finish` `common=c`, and `noun=` when the run is not a "sweep". It sends
  `Problem: the sweep failed` with the reason, quietly, once for a run of failures and again only
  after a good run; an alert that did not leave is tried again at the next failure. Leave
  `common=` out after `notify.crashed` and for a run told to be quiet. An app with its own run
  table calls `notify.failed(db, c, why, noun)` itself, with `why` empty after a good run. An
  app with a run per search, all reading one service, gives each its own `noun` and all of them
  `service="Reddit"`: one alert then stands for every search until one of them has worked, and
  says so with that name. A search that failed for its own reason (its subreddit is gone) leaves
  `service=` out, or its alert would hold back the one for an outage that follows. The
  reason is the `error` given to `runs.finish`, or how many sources failed without one, never a
  source's own error. So `error` is plain words or an exception's type, never its message.
  A run that was **cut short** (a source's daily limit stopped it part way) finishes with
  `status="partial"`, `stopped=True` and `error=` a sentence for what it still did ("Stopped
  early: the daily limit. 30 of 40 searches done."). It sends `Problem: the sweep stopped early`
  with that sentence, quietly, once until a run gets to its end; the status line and the phone
  say the sentence after "Partial". A partial run without `stopped=True` sends nothing, so one
  failed source among many does not alert, and it does not end the streak: only a `success` does. An app with its own run table calls
  `notify.failed(db, c, "", noun, stopped=sentence)`, and `stopped=None` for a partial run that
  was not cut short.
  A **source that has failed for three days** is told by the same `common=`:
  `Problem: Sample Shop has failed for 3 days`, quietly, with one alert for every source that
  gets there in the same run. It counts calendar days on which the source was tried and never
  worked, so a source that is switched off or not due adds none. Each source is told once, and again only
  after it has worked; an alert that reached neither a channel nor a phone is tried again the next time the source fails. It names ten at most, then "and N more". The name shown is the one given
  to `runs.source`; `shown=` on `runs.finish` changes it: a function from that name to the one to show, or
  to None for a row that is not a source (a stage of the run, a local reading), which then does
  not count as something read. Rows given one name are one source, down only when all are, so an app that searches a
  site many times returns the site, and two feeds that share a title must keep names that differ. A run that failed with nothing read sends its own alert alone. An app sends no
  other alert about a failing source. One with its own run table calls
  `notify.failing(db, c, run_id, ledger)` after each run that read something, with a `runs.Ledger(prefix=...)` over
  views of its tables.
  Every app with sources makes one `WATCH = health.Watch()` and gives it as `sources=` to `runs.finish`,
  `pages.runs_page`, `api.mount` and `metrics.mount`. The alert above then also covers a source that is read
  and gives nothing useful, and names a service that several need (`needs=`), and `/runs/sources`, the phone's
  Runs screen and `/metrics` say whether each source works. The ledger alone is enough for one that fails. Nothing is made of its
  count or its `partial` unless the app says what they mean: `counts_new=True` when the count is what was new. To find more, call `health.note` after each good read with how long the source's own list is, and
  `health.fault(db, run_id, name, exc)` after a failed one so the alert can say why. `Watch.shown` replaces `shown=`.
  A source that **is not the run's real work** (a local query, files, notes) must not keep a run
  from counting as failed: the ledger calls a run "partial" when any source read, which sends
  nothing and counts as a good run. When every real source failed, finish with `status="failed"`.
  Each alert says why at once; the cluster's alert on the age of the last success is the net under it,
  for a failure the app could not report. An app has both, and the failed run is in the
  shared metrics as well (`fieldkit_run_last_failure_timestamp_seconds`), for the cluster to act on.

### 7. Pages

- `design.mount(app)` serves the one style sheet, the fonts and the icons. An app has no CSS
  file of its own and overrides no shared value.
- `pages.register(tpl.env, "<name>", TABS, tz=c.timezone)` gives the templates the base page,
  the macros and the time filters. Every page of the app extends `fieldkit_base.html`, fills
  `title` and `main`, and is built from the macros in `fieldkit_page.html` (`page_head`,
  `panel_head`, `badge`, `when`, `empty`, `pager`, the form fields). `DESIGN.md`, "Page macros",
  lists them.
- Each page passes `nav=<its tab's key>`, `version=c.version` and
  `sign_out_url=c.sign_out_url` in its context.
- **Tabs**, in this order: the app's own pages first (the first is home, `/`), then Reports if
  it has one (key `reports`), then Runs, then Notifications. "Sign out" is added by the base
  page when the setting is set.
- Every region that loads data draws its empty state and its error, not only its full one.
- A table or list long enough to scroll has a search above it that narrows as you type: `finder` when
  every row is on the page, `data-live` on the filter form when the list is in pages. `DESIGN.md`,
  "Search above a list", says how.
- A write is a `POST` from a form on the app's own page, behind `guard.same_origin`, answered
  with a 303 back to the page.

### 8. Shared pages

```python
pages.errors(app, tpl, version=c.version)                        # the 404 page
pages.runs_page(app, tpl, db=db, schedule=s.schedule, tz=c.timezone)   # GET /runs
pages.run_now(app, start=lambda trigger: runs.begin(db, job, trigger)) # POST /runs/now
pages.notifications_page(app, tpl, db=db)                        # GET /notifications
```

They read through the same code as the phone's routes, so a page and the phone never disagree.
An app does not write its own Runs or Notifications page; its own panels go in the `before`
and `after` blocks of a template that extends the shared one.

Reports is a shared page an app may add, for figures about what it has collected:

```python
reports.mount(app, tpl, build=build, db=db, context=lambda request: {**chrome, "nav": "reports"})
```

The app writes only `build`, its queries returned as sections (`README.md`, "Reports"). The call
adds `GET /reports` and `GET /api/v1/reports`, which the phone's Reports screen reads, so both
show the same figures. Its tab goes before Runs, with the key `reports`.

- With `db=db`, `build(connection)` runs in one read transaction, so no two sections are counted
  at different moments. Run every query on that connection.
- Count the thing the page shows (a cel, a home), not each sighting of it: a home two agents list
  is one home in every figure, unless the section says it counts listings.
- A count of new things per week is `reports.weekly`, given one stamp for each thing.
- A recorded answer for the tests (`tests/fixtures/phone/reports.json`) written with
  `json.dumps(indent=2)` fails the Prettier lint, which keeps a short list on one line. Format the
  file with Prettier before committing it.

### 9. The phone's routes

```python
api.mount(app, name="<name>", version=c.version, db=db,
          next_run=lambda: scheduler.next_time(s.schedule, c.timezone))
```

Mount it after the app's own error handlers. That one call gives:

| Route                             | What it is                                        |
| --------------------------------- | ------------------------------------------------- |
| `GET /api/v1/status`              | The headline, the status lines, the last run      |
| `GET /api/v1/runs?page=`          | The run ledger, newest first                      |
| `GET /api/v1/notifications?page=` | The alerts and mails that were sent, newest first |
| `PUT`, `DELETE /api/v1/devices/…` | A phone registering itself for alerts             |

The app adds routes only for its own resources, under `/api/v1`, in the same shapes: keys in
`snake_case`, times in ISO 8601 UTC, a list through `api.paged`, an error through
`api.Problem`, a write that carries the version it saw (`api.check_seen`). The server sends
the words to show, with a tone; the phone words nothing but a relative time. Each answer the
phone decodes has a fixture under `tests/fixtures/phone/`, asserted against the real route.
`/api/v1` is never on an open route.

### 10. Guard

fieldkit's own writes (a phone registering, Run now) refuse another site's page themselves.
`guard.HostGuard` answers only the app's own hostnames (`<NAME>_ALLOWED_HOSTS` and the public
address), and `guard.warn_if_open` says so at start-up when none are set. Photos a mail client
must load are the one thing on a second, open route (`/img`).

**Pictures are served one way**, so a browser and the phone keep them instead of loading them
again: `images.mount(app, img_dir)` for files named by `images.store`, or
`images.response(request, path_or_bytes, ...)` from the app's own route. An app writes no
`FileResponse` for a picture and sets no `Cache-Control` of its own. `design.mount` does the
same for the style sheets, fonts and icons, and `design.static` for an app's own static folder,
whose addresses carry `?v={{ version }}`.

### 11. Health and metrics

`metrics.mount(app, "<name>", c.version, lambda: runs.last_success(db, delivered), gauges,
db=db, schedule=s.schedule, tz=c.timezone)` adds `/health` and `/metrics`. The cluster alerts on the age of
`<name>_last_success_timestamp_seconds`, never on errors or liveness, so `delivered` must mean
what it says: the run read something and its send did not fail. Pass the same condition to
`api.mount(delivered=...)` so the page, the alert and the phone agree.

With `db=`, `schedule=` and `tz=` the same route carries the metrics every app shares under one
name, `fieldkit_*`: what it runs, its last success, how often it is due, its last run (status,
duration, items, sources failed), its newest alert of each outcome and its phones. One
dashboard and one alert rule read every app from them, so an app passes all three and never
writes its own `/metrics` route; an app that must appends `metrics.shared(...)`. Its own gauges
keep the `<name>_` prefix and are for what only it knows.

### 12. The schedule

`scheduler.start(s.schedule, c.timezone, lambda: runs.scheduled(db, c, s.schedule, job))` when the
app serves, where `job` is the one `runs.begin` takes: it waits for a run started by hand instead of
losing the scheduled one, and says so when it gives up. Also one run at start-up when
`scheduler.missed(...)` says a scheduled time went by, so a restart does not cost a day.
`python -m <name> sweep --no-notify` runs one by hand and cannot overlap the scheduled one, because
both take `runs.only`. The command is named for what the app does (`check`, `scan`, `fetch`, `sync`); `sweep`
is the name when nothing says more.

## An app that does less, or more

The steps above describe an app that runs on a schedule and tells me what it found. An app that
differs keeps every step that still applies and says the difference in the first lines of its
`AGENTS.md`.

- **No scheduled run** (a study app): no ledger, so `api.mount(ledger=False)` and
  `metrics.mount(app, "<name>", c.version, None)`. It has no Runs tab, no last-success gauge
  and no alert on its age. `/api/v1/status`, `/health` and `/metrics` are still fieldkit's.
- **Sends no alert or mail** (it only shows what it read): no Notifications tab, no
  `--no-notify` and none of the `push-` commands. `api.mount` still serves the history and the device
  routes, because the phone app asks for both; the history is empty.
- **A ledger of something other than runs**: `pages.runs_page(noun="read", doing="Reading")`
  words the shared page. Never copy the template to change a word.
- **Two ledgers**: the unprefixed one is the app's main work, read by `api.mount`, the Runs
  page and the metrics. The second is `runs.Ledger("<prefix>_")`, with its own
  `pages.runs_page(path=, ledger=, title=)` and its own route on `api.runs_page`.
- **Its own `/api/v1/runs`** (the app's runs are a resource of its own): register that route
  before `api.mount`, since the first route added answers, and serve the ledger beside it.
- **A second API** for another client (a keyed machine API) is allowed on its own prefix,
  named in `AGENTS.md`, behind the guard. `/api/v1` stays the phone's, in the shared shapes.
- **No phone app**: step 9 and the phone lines of the checklist drop; nothing else does.
- **A repository named otherwise** than the app (the name was taken): the package, the
  settings prefix, the identity and the cluster workload still carry the app's name.

## Rules every app keeps

These are review rules: a change that breaks one is wrong whatever else it does.

1. Mark sent only after the send succeeded.
2. A failed fetch is not an empty one. Nothing is retired on a failed read.
3. A run that read nothing is not a success.
4. The first read of a source is a baseline and announces nothing.
5. A refused source may be worked around, by the lightest means that works. One that stays
   blocked is a recorded failure.
6. Alert on the age of the last success.
7. One run at a time, and a restart does not cost one.
8. A link from a feed is someone else's text.
9. Secrets never reach a log, a page, a return value or the repository.
10. The phone shows what the server says. No rule is written twice.

## Tests every app keeps

`template/tests/test_app.py` holds them, with the sources and the mail stubbed:

- The first run is a baseline; a new item is told once.
- A failed send leaves the item new for the next run, and sends one alert.
- A failed source is not a success and retires nothing.
- Failed runs send one alert until a run works, and a crash sends its own. An app with a side
  source adds the case to its own tests: every real source fails, the side one works, and one
  alert goes out.
- The pages, `/health` and `/metrics` answer.
- The phone reads status, runs and the notification history.
- A second run does not start while one holds the lock.
- Only the app's hostnames are answered and a cross-site write is refused.

`template/tests/conftest.py` clears the app's own settings, `APPRISE_*` and `APNS_*` before every
test. Every app keeps that file, with its own prefix and any other key it reads: a test that fakes
a failed run or mail sends an alert, and unless it replaces the sender, a real channel set in the
shell gets it.

Rules and parsers have their own tests. Before pushing: the tests, then black, isort, flake8,
pylint, ruff and mypy with the configs copied from fieldkit's `.github/linters/`.

## The phone app

The phone app is its own repository, `<name>-ios`, built on the shared Swift package
[fieldkit-ios](https://github.com/LukeEvansTech/fieldkit-ios), whose own
[APP.md](https://github.com/LukeEvansTech/fieldkit-ios/blob/main/APP.md) says what an app's
repository holds and what it reuses. What the
server owes it:

- The four shared routes, so the status, runs and notifications screens need no app code on
  either side.
- An identity row (step "Before any code"), which the package's theme is generated from.
- `open=` on every alert that has a screen, in the `<kind>/<id>` form of step 6, so a tapped
  alert lands on it, and the phone's value on the button of every mail (`mail.open_link`; a mail to
  be rated uses `verdict.rate_app_link`). Any
  other value only opens the app.
- Error sentences fit to show a person: the phone prints the server's `error` as it stands when
  a write is refused.
- Sign-in the phone can use: its own client at the sign-in service, whose bearer token the
  gateway accepts on `/api/v1`. The phone needs the issuer's address and that client's ID; the
  app itself checks nothing.
- Nothing for the `User-Agent`: the phone sends `<App>/<version> (<build>; iOS <os>)` and
  `api.mount` counts it on `/metrics`; `mail.open_page` reads the version from it.
- `api.mount(..., common=c)`, so a crash or hang the phone app reports
  (`POST /api/v1/diagnostics`) is told as well as counted.
- A fixture for every answer, kept equal to the route by a test.
- The four `APNS_*` settings and the `push` extra, and a `push-test` command:
  `print(push.report(push.test(db, common)))`. A `push-phones` command lists the registered
  phones without alerting them: `print(push.listing(db, common.timezone))`.

The phone's notification history is in the package from its tag 0.6.0, under Settings,
Notifications, "Notification history". An app that already uses the package's notifications
setup writes no code for it. The link shows once the server's pin has
`GET /api/v1/notifications`, and the list stays empty until the server keeps what it sends:
`db=` on `notify.send` for an alert, `notify.keep` for a mail (step 6). A tapped row with
`open` goes where a tapped alert goes; `link` is for the web page only.

The lock is the package's too, from its tag 0.8.0: a switch in Settings under "Lock", off by
default, that covers the app at launch and on every return from the background until Face ID,
Touch ID or the passcode passes. It is kept on the phone and the server owes nothing for it;
the phone app owes one line, which that guide's step 6 gives.

## Release and deploy

A merge to `main` deploys nothing. `deploy/release.sh <version> --yes` tags, waits for the
image and opens the cluster pull request that pins it. `template/deploy/README.md` is every
manifest the app needs, including the alert on the age of the last success; its threshold
follows the schedule (a daily run alerts after 36 hours).

## Checklist

An app meets this page when every line is true. Use it to review a new app and to audit an old
one.

- [ ] Its identity row is in `identities.json` and its name is one word everywhere.
- [ ] Its fieldkit pin is the latest tag or one made in the last 30 days.
- [ ] Settings come from `Common.load` and its own `Settings`; no secret has a default.
- [ ] The database is `DB(...)` with `runs.SCHEMA` and `seen.SCHEMA`; new columns go through
      `migrate()`.
- [ ] The run follows step 4, inside `runs.only`, and a crash finishes the run as `failed`.
- [ ] A crash calls `notify.crashed`, and every other `runs.finish` is given `common=`, so a run
      that failed without raising sends its alert, and a source that has failed for three days
      sends its own.
- [ ] Alerts are worded by `notify.compose` and sent by `notify.send` with `db=`, `common=`
      and `open=`; nothing but the `push-` commands calls `push` directly.
- [ ] Its mail uses `fieldkit_mail.html`, has the `Open in <App>` button (`open=`), no link
      that records anything and no source status, sets no colour of its own, and is followed by `notify.keep`; a mail that failed
      sends one alert, through `common=` there or through the run.
- [ ] Every page extends `fieldkit_base.html`; there is no CSS of its own.
- [ ] Its tabs end with Runs and Notifications, served by `pages.runs_page` and
      `pages.notifications_page` (Runs only with a ledger, Notifications only if it sends).
- [ ] `pages.errors` gives it the shared 404 page.
- [ ] `api.mount` serves status, runs, notifications and devices; its own routes use the
      shared shapes and have fixtures.
- [ ] `guard.HostGuard` is on and every write is behind `guard.same_origin`.
- [ ] `metrics.mount` serves the last-success gauge, and `delivered` matches `api.mount`'s;
      it is given `db=`, `schedule=` and `tz=`, so the shared `fieldkit_*` metrics are whole.
- [ ] `logs.setup()` runs first and uvicorn is given `log_config=None`.
- [ ] `serve` listens on `config.env_bind("<NAME>_BIND")`, and the Dockerfile sets it to `0.0.0.0`.
- [ ] The schedule starts with the app and a missed run is made up at start-up.
- [ ] `serve`, its run command with `--no-notify`, `push-test`, `push-phones` and `push-forget`
      all work from the command line (the last four only if it sends).
- [ ] The eight tests above pass, and the linters are clean.
- [ ] `AGENTS.md` states the review rules and what the code does not say.
- [ ] The cluster's shared alerts cover it (late, not scraped, no phones); it has a rule of its
      own only for what they cannot see.
- [ ] Its phone app passes the checklist in fieldkit-ios's `APP.md`.

## Bringing an existing app into line

Do it in this order, one pull request each, so every step can be checked on its own:

1. Move the pin to the latest tag and fix what the release notes say broke.
2. Move every page onto `fieldkit_base.html` and the macros; delete the app's own CSS.
3. Replace its Runs page with `pages.runs_page`, and add `pages.errors`.
4. Pass `db=`, `common=` and `open=` to `notify.send`, add `notify.keep` after its mail, and
   add `pages.notifications_page` with its tab.
5. Replace hand-written status and runs routes with `api.mount`; add fixtures for its own.
6. Tick the checklist, and note in the app's `AGENTS.md` anything it does differently and why.
