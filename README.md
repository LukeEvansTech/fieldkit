# fieldkit

The parts my collector apps share. A collector app pulls listings on a schedule, stores what it
saw, judges it with rules and a model, and tells me: a Pushover alert, a daily email with photos,
and web pages. Each app is one Python process (FastAPI and Jinja) with SQLite on a volume.

This is a library of functions, not a framework. An app keeps its own sweep, pages, schema and
rules, and calls these modules for the parts that are the same everywhere.

## Modules

| Module        | What it gives an app                                                                                                                                                                                                                                                                              |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scheduler`   | One daemon thread per cron expression, correct across clock changes; `start` returns it, and `.stop()` ends it                                                                                                                                                                                    |
| `db`          | SQLite in WAL mode, one transaction per unit of work, a JSON key-value table                                                                                                                                                                                                                      |
| `find`        | What a search box matches on the server, the rule the pages and the phone follow: `find.matches`, or `found()` in SQL; `find.index` and `find.narrow` put a trigram index under it for a table that keeps growing; each text is read up to `find.MAX_FOLD` (200,000) characters                   |
| `runs`        | The run ledger: one row per sweep and per source, coverage lines, the last success; `scheduled` waits for the lock                                                                                                                                                                                |
| `health`      | Whether each source works, judged against its own past: one alert when it stops, a page for each, the phone's list and metrics                                                                                                                                                                    |
| `seen`        | Which listings of a source are new; a source's first read is a baseline; `backlog` judges what it stored                                                                                                                                                                                          |
| `collect`     | WooCommerce product feeds, a parser for Shopify's, and rendered pages through `obscura`                                                                                                                                                                                                           |
| `read_sizes`  | Feed reads counted by size, under a label from the app's code, for choosing a byte limit; `text` for a log line or a page                                                                                                                                                                         |
| `net`         | `get_public` (or `open_public`, read in pieces; `save_public`, a whole file on disk) for links from a feed; `request` for your own APIs                                                                                                                                                           |
| `apart`       | `run` starts a reader of outside content in a process of its own, within a time and an output limit and without the app's environment; `limit_memory` caps the child's memory                                                                                                                     |
| `llm`         | A client for an OpenAI-compatible endpoint (LiteLLM) with photos; its calls and cost by model are on `/metrics`                                                                                                                                                                                   |
| `llm_cache`   | The same question about the same photos is asked once                                                                                                                                                                                                                                             |
| `mail`        | An HTML email with inline photos over an SMTP relay                                                                                                                                                                                                                                               |
| `people`      | Who gets the email: each person's sign-in address and their own "Opt in to newsletter" toggle, on the web and the phone                                                                                                                                                                           |
| `notify`      | Alerts through Apprise, with a link button on Pushover, and the history of what was sent                                                                                                                                                                                                          |
| `push`        | The same alert on the phone app through Apple's push service, to every registered device                                                                                                                                                                                                          |
| `guard`       | Known hostnames only, and a write only from the app's own pages                                                                                                                                                                                                                                   |
| `api`         | The JSON a phone app reads: status, the run ledger, the alert history, one shape for errors, pages and writes                                                                                                                                                                                     |
| `forms`       | The fields of a form listed once: the page's template loops over them, the phone is sent them as a form to draw, and a stale write is answered with the form drawn again                                                                                                                          |
| `uploads`     | A request body with a size limit, refused before it is all read; `small_body` for a JSON press, `photo` for a picture sent as base64; `form` and `files` for files picked on a page                                                                                                               |
| `clients`     | Which versions of the phone app are calling and how they are answered, on `/metrics`                                                                                                                                                                                                              |
| `traffic`     | Requests by route, kind of client and status class, and unhandled exceptions, on `/metrics`                                                                                                                                                                                                       |
| `diagnostics` | The crashes and hangs the phone app reports: kept, counted and told once                                                                                                                                                                                                                          |
| `logs`        | One JSON log line for every app, with its level; answered probes, query strings and push tokens left out                                                                                                                                                                                          |
| `pages`       | The base page and page macros on an app's Jinja set-up, the `ago` and `local` times, the pager                                                                                                                                                                                                    |
| `reports`     | Figures about what an app has collected, as sections of tiles, bars, charts and tables: the shared Reports page draws them and the phone reads the same                                                                                                                                           |
| `metrics`     | `/health`, and `/metrics` with `<app>_last_success_timestamp_seconds`, labelled series                                                                                                                                                                                                            |
| `config`      | The settings every app has, read from `<APP>_*` environment variables                                                                                                                                                                                                                             |
| `markdown`    | Text the app did not write (a model's notes, another site's, a notes file) as blocks, escaped HTML, the phone's JSON, a row's preview (`excerpt`) or plain text, addresses linked (`marked`); `foreign` first for another site's links and escapes; never a link with its own words or raw HTML   |
| `verdict`     | The one set of words and colours for a verdict on an item (Good, Maybe, Bad), and the one way to store it: versioned, so an old page or an Undo cannot take back a newer one; one page rating the items of a mail (as many as fit in 8,000 characters of encoded keys: roughly 120 web addresses) |
| `bookmarks`   | What the owner has saved: the Save button, the Saved page and the phone's routes. The newest press wins, so one sent late or twice is safe                                                                                                                                                        |
| `retention`   | Deletes content older than the days an app gives, never what is saved; off until an app calls it; has a dry run                                                                                                                                                                                   |
| `archive`     | Sends the address and title of what is saved to raindrop.io, which keeps a copy of the page. From a queue, so a save never waits for it                                                                                                                                                           |
| `reddit`      | Which Reddit client a Reddit link opens in: the setting, the link and the opening page                                                                                                                                                                                                            |
| `views`       | How each page with the Table / Cards switch opens: the Settings page, the kept choices and the switch that follows them                                                                                                                                                                           |
| `images`      | Download a photo once and keep a JPEG copy, or the original byte for byte; trim the white bars a shop pads a photo with; serve a picture, a GIF or a video for a browser and the phone to keep                                                                                                    |
| `photos`      | A photo for each item the owner holds: links to fetch from, a fetch a restart resumes, and a photo he gave that no fetch replaces                                                                                                                                                                 |
| `design`      | The shared style sheet, fonts, icons and each app's identity; see `DESIGN.md`                                                                                                                                                                                                                     |

## Install

Pin a tag in the app's `requirements.in`:

```text
fieldkit[web] @ git+https://github.com/LukeEvansTech/fieldkit@v0.76.0
```

`[web]` adds FastAPI for `metrics.mount`, `guard`, `api` and `uploads`. `[push]` adds HTTP/2 and the
signing library for `push`. Rendered pages need the `obscura` binary on `PATH`, or
its path in `OBSCURA`.

## A whole sweep

```python
from fieldkit import collect, config, mail, metrics, net, runs, seen
from fieldkit.db import DB

s = config.Common.load("OKIMONO")
db = DB(s.db_path, runs.SCHEMA + seen.SCHEMA)
net.set_agent("okimono/1.0 (+https://github.com/me/okimono)")  # shops see who is asking

# The rest runs inside `with runs.only(db) as mine:` and only when `mine`: the lock is a file
# beside the database, so a sweep run by hand cannot overlap the scheduled one.
run_id = runs.start(db)
jobs = [
    ("FavorGK", lambda: collect.woo("https://shop.example")),
]
new, read = [], []
for got in collect.run(jobs):
    if got.items is None:  # a failed read is not an empty one
        runs.source(db, run_id, got.name, error=got.error, seconds=got.seconds)
        continue
    runs.source(db, run_id, got.name, count=len(got.items), seconds=got.seconds)
    keys = set(seen.fresh(db, got.name, [i.key for i in got.items]))
    new += [i for i in got.items if i.key in keys]
    read.append(got)

result = "nothing new"
if new:
    result = "off"  # mail not configured: the listings stay new until it is
    if s.mail_on:
        html, text = render(new)  # the app's own template
        result = mail.send(
            s.smtp_host, s.smtp_port, s.mail_from, s.mail_to, subject(new), html, text
        )
for got in read:
    # Mark seen only after the send succeeded. A source read for the first time is the
    # exception: its baseline is recorded at once, whatever happened to the mail.
    if result in ("sent", "nothing new") or not seen.baselined(db, got.name):
        seen.commit(db, got.name, [i.key for i in got.items])
runs.finish(db, run_id, alerts=result, common=s)  # says so once when the run failed, or a source has for 3 days
```

## Is each source still working?

`runs.finish(common=)` tells of a source that has failed for three days. `health` also finds one that is
read and gives nothing useful. Make one watch and give it to each part of the app:

```python
from fieldkit import health

WATCH = health.Watch(needs=lambda: {"The browser": {"Shop A", "Shop B", "Shop C"}})

runs.finish(db, run_id, common=s, sources=WATCH)  # the alert
pages.runs_page(app, tpl, db=db, sources=WATCH)  # a panel on /runs, /runs/sources and a page for each
api.mount(app, name="okimono", version=s.version, db=db, common=s, sources=WATCH)  # /api/v1/source-health
metrics.mount(app, "okimono", s.version, last, db=db, sources=WATCH)  # fieldkit_source_state
```

From the ledger alone it finds a source that fails. Where its count is what each read found for the first time, say so
with `Watch(counts_new=True)`, and it also finds one that has given nothing for at least 14 days, twice its longest
gap, when 20 or more were due at its own pace. Leave it out where the count is what is there now, or where none
for weeks is ordinary. An app that knows more keeps it:

```python
try:
    page = read(shop)
except Exception as e:
    health.fault(db, run_id, shop.name, e)  # a code such as "refused", never the error's text
    runs.source(db, run_id, shop.name, error=type(e).__name__)
else:
    health.note(
        db, run_id, shop.name,
        listed=len(page.links), links=page.links,  # everything it has, wanted or not
        tried=page.tried, skipped=page.skipped,
        sampled=page.tried, facts={"price": page.priced},  # with Watch(facts={"price": "a price"})
    )
    runs.source(db, run_id, shop.name, count=len(page.new))
```

Then it also finds a list that loses more than half of what it had, one with nothing new, entries that cannot be read, a
read that always stops early (`cut=True`) and a fact that vanishes in a redesign. Each source is compared only with its own past. An alert goes once a problem has lasted three
days, or two when most of the sources that need one service fail together, and not again until it has recovered.

`collect.run` keeps the first `collect.MAX_NAME` (300) characters of a listing's name and the first
`collect.MAX_PRICE` (60) of its price. A listing whose key or link is over `collect.MAX_LINK`
(2,000) characters is left out and counted in `got.dropped`, like one with a field that is not
text. A longer photo address leaves the listing in place without its photo. Neither a key nor
a link is shortened.

A feed read (`collect.woo`, `collect.http_get`) follows up to `collect.MAX_REDIRECTS` (10)
redirects, each only to a public address, like `net.get_public`. It uses no proxy from the
environment, and its `timeout` (40 seconds) covers all of them together. `collect.woo` asks each
page for `collect.PER_PAGE` (50) products and keeps at most that many from it. Each page must
be a list. An empty list adds no products. An empty object or empty string fails the whole
read for that shop, including earlier pages.

Both functions take an optional `limit` in bytes per page. Use `limit=4_000_000` for a shop
whose feeds fit in 4 MB. The default stays at `collect.MAX_BODY` (20 MB).

`read_sizes` counts every feed read by the size of its body, whichever of the two ways
`collect.http_get` read it, and counts apart the reads stopped at their limit. A read that
failed for another reason is not counted. Use the counts to choose a `limit`. A bucket ends at
250 kB, 500 kB, 1 MB, 2 MB, 4 MB, 8 MB or 20 MB, its last byte included, and one more takes
anything larger:

```python
from fieldkit import collect, read_sizes

collect.woo("https://shop.example", label="woo")  # without a label it counts as "feed"
log.info("feed sizes since the start: %s", read_sizes.text())  # at the end of a sweep
# woo: 250 kB to 500 kB: 2, stopped at the limit: 0
```

To show it on the Runs page, pass `"feed_sizes": read_sizes.text().splitlines()` in the
`context=` of `pages.runs_page` and write the lines in the `before` or `after` block of the app's
`runs.html`. `read_sizes.summary()` has the same counts as plain data. An app with a feed reader
of its own calls `read_sizes.record(len(body), "shop feed")` after a whole read and
`read_sizes.record(None, "shop feed")` after one it stopped at the limit.

A label is up to 30 letters, digits, spaces, `_` or `-` and starts with a letter; any other counts
as `other`, and so does a new one after the first 20. Only the counts are kept, never an address
or content. They are in memory: a restart starts them again, and a sweep run from the command line
has its own.

Start the schedule with the app and stop it with the app's lifespan. The result is the daemon
`Thread`, with a `stop()` that ends the loop at once. After `stop()` returns no new job starts;
a job already running (or one the loop had committed to) finishes, and `stop(timeout=5)` waits up
to that long for it:

```python
from fieldkit import config, scheduler

def sweep():
    print("sweeping")

schedule = config.env_str("OKIMONO_SCHEDULE", "0 7 * * *")
handle = scheduler.start(schedule, "Europe/London", sweep, "sweep")  # a threading.Thread
handle.stop(timeout=5)  # on shutdown, or at the end of a test
```

The scheduler ignores what its job returns, so a scheduled run refused because another one holds
the lock is lost until the next time. `runs.scheduled` waits for it instead:

```python
def job(trigger: str) -> bool:  # the one runs.begin takes
    with runs.only(db) as mine:
        if not mine:
            return False  # another run holds the lock
        read_and_tell(trigger)  # the app's work, which must not take the lock again
        return True

# s is the app's config.Common
scheduler.start(schedule, s.timezone, lambda: runs.scheduled(db, s, schedule, job))
```

It tries the job again every 5 seconds until the answer is anything but `False`, for an hour or a
quarter of the time to the next scheduled run, whichever is shorter. When it gives up it logs an
error and sends the `notify.failed` alert (`noun=`, `path=` and `open=` go to it), and adds no row
to the ledger. It waits on the scheduler's own thread, so scheduled runs never queue, and `stop()`
ends the wait at once. A run started by hand through `runs.begin` is still refused at once.

An app that already has its own `runs` table (Curator, Lurcher) keeps the ledger beside it, in
`fk_runs` and `fk_run_sources`, through a `Ledger` that has the same functions:

```python
from fieldkit import runs
from fieldkit.db import DB

OWN_SCHEMA = "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, library TEXT);"
ledger = runs.Ledger(prefix="fk_")
db = DB("curator.db", ledger.schema + OWN_SCHEMA)  # runs.SCHEMA is the ledger with no prefix
run_id = ledger.start(db)
ledger.source(db, run_id, "film", count=40)
ledger.finish(db, run_id)
```

Use `runs.checkpoint(db, name, scope=("search_id", search_id))` for a catch-up.
It returns the last complete, non-empty source read's start time, or `None` for a first read.
Omit `scope` when the source name alone identifies the job. Apply any overlap before calling
`collect.coverage_gap(since, limit, timestamps)`. If it returns an interval, keep usable
items and record `runs.source(..., partial=True)`. The inferred run status is partial and the
source keeps its previous checkpoint. A complete sibling can still advance.

A run that a source's limit cut off part way closes as
`runs.finish(db, run_id, "partial", error="Stopped early: ...", common=s, stopped=True)`. `error`
is the app's own sentence for what the run still did. It is sent once, quietly, as
`Problem: the sweep stopped early`, and again only after a run has ended as `success`; the status
line (`pages.run_item`) and the phone's say it after "Partial". Without `stopped=True` a partial
run sends nothing.

For APIs with opaque continuation tokens, start a `collect.Cursor()` per walk. Read the next
page with `cursor.current`. Validate the response, then call
`cursor.advance(token, count=len(items))` before accepting the items. Only `None` ends a walk
normally. Invalid or repeated tokens and empty pages with a continuation raise `ValueError`.
Keep the same cursor through an authentication retry and keep the app's request limits.

Call an API or a job board the app itself configures with `net.request`. A link taken from a feed
goes through `net.get_public` instead, which refuses anything but a public address and gives the
whole exchange, from connecting to the last byte, `deadline` seconds (120), since its `timeout`
starts again with every byte. `open_public` gives a response read in pieces the same hour as
`save_public` (`net.FILE_DEADLINE`). Pass `deadline=` in seconds to change it, or `deadline=None`
for no overall limit. `net.read_public(r, limit, deadline)` can shorten the time for the body.
`open_public` also takes
`headers=`, for a conditional GET; they are sent to every redirect too, so never a credential.
`open_public`, `get_public` and `save_public` take `user_agent=` for one ask under another agent
(a site that answers 403 to the full one), leaving `net.set_agent`'s alone:

```python
from fieldkit import net

r = net.request("POST", "https://oauth.example/token", basic=(client_id, secret),
                form={"grant_type": "refresh_token", "refresh_token": token})
access = r.json()["access_token"]
page = net.request("GET", "https://api.example/saved", params={"limit": 100}, bearer=access,
                   retry=net.Retry(attempts=4))  # 429 and 5xx wait and retry, then net.GaveUp
```

It retries a connection error, a timeout, a body cut short, 429 and 5xx (3 attempts, doubling waits
with jitter, a `Retry-After` honoured up to 60 s), by default only for GET, HEAD, OPTIONS, PUT,
DELETE and TRACE. `idempotent=True` says any other method (a POST) is safe to repeat;
`idempotent=False` turns automatic retries off for every method. `Retry.deadline` (120 s) bounds the
whole call: a watchdog closes the sockets at the deadline, so even a server that trickles its
headers cannot hold it (a name lookup is the one wait it cannot interrupt). Informational
responses such as 103 are read past, and a 101 protocol switch is refused. A redirect off the host
is refused (`RedirectRefused`) so a token never follows it. `redirects=N` follows same-host ones: a
303 turns any method but HEAD into a GET, a 301 or 302 does so for a POST, the body going with its
headers; any other redirect repeats the method and body, so it is refused unless a retry would be
allowed. The body is capped (`ResponseTooLarge`, never truncated). Header names are
case-insensitive, and a bad header is a `BadRequest` that names the header, not its value.
Exceptions carry the method, the host and a reason, never the URL path or query, a credential or the
proxy, so they can be stored. `proxy="http://user:pass@host:port"` (or a function of the attempt
number, to rotate) goes through an HTTP proxy, and https targets through its CONNECT tunnel;
`context=` takes an `ssl.SSLContext` for a private CA, and certificates are verified by default.
`net.rotating_proxy(provider, username, password)` builds that URL for a rotating residential
account (`iproyal`), or None when the provider is empty or `none`.

Serve the gauge the cluster alerts on:

```python
metrics.mount(app, "okimono", s.version, lambda: runs.last_success(db))
```

Pass `db=db, schedule=schedule, tz=s.timezone` as well and `/metrics` also carries the
metrics every app has under one name, for one dashboard and one alert rule across all of them
(the scrape's own labels tell the apps apart):

| Metric                                                    | Says                                                                                 |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `fieldkit_build_info{app,version,fieldkit}`               | What runs, and on which version of this library. Always there.                       |
| `fieldkit_last_success_timestamp_seconds`                 | The app's own last success, whatever it names                                        |
| `fieldkit_schedule_interval_seconds`                      | The wait between runs, as the schedule has it                                        |
| `fieldkit_run_in_progress`                                | 1 while a run holds the lock                                                         |
| `fieldkit_run_last_started_timestamp_seconds`             | When the last finished run started                                                   |
| `fieldkit_run_last_finished_timestamp_seconds`            | When it finished                                                                     |
| `fieldkit_run_last_duration_seconds`                      | How long it took                                                                     |
| `fieldkit_run_last_status{status}`                        | 1, labelled with its status                                                          |
| `fieldkit_run_last_items`                                 | What it read                                                                         |
| `fieldkit_run_last_sources`, `..._sources_failed`         | Its sources, and how many failed                                                     |
| `fieldkit_run_last_sources_partial`                       | How many were cut short, across the whole run, even beyond the source detail limit   |
| `fieldkit_run_last_failure_timestamp_seconds{status}`     | The newest run that failed, that was interrupted                                     |
| `fieldkit_notification_last_timestamp_seconds{status}`    | The newest alert that was sent, and that failed                                      |
| `fieldkit_apns_attempts_total{outcome}`                   | Real phone requests by outcome, counted per device across restarts                   |
| `fieldkit_phones_registered`                              | Phones that take its alerts                                                          |
| `fieldkit_phone_last_accepted_timestamp_seconds`          | When Apple last accepted a real alert for any registered phone (absent until one is) |
| `fieldkit_source_last_read_timestamp_seconds{source}`     | When each source last gave something, 0 for never (50 at most, tried this week)      |
| `fieldkit_source_last_status{source,status}`              | Latest attempt, labelled `complete`, `empty`, `partial` or `failed`                  |
| `fieldkit_source_last_duration_seconds{source}`           | How long the newest try at it took                                                   |
| `fieldkit_notifications_last_day{status}`                 | Alerts in the last 24 hours, by outcome                                              |
| `fieldkit_model_calls_total{model,outcome}`               | Calls to each model: `ok`, `empty`, `failed`                                         |
| `fieldkit_model_spend_usd_total{model}`                   | What each model has cost, as the proxy priced it                                     |
| `fieldkit_http_requests_total{route,client,status}`       | Requests by route template, `phone`, `browser` or `agent`, and `2xx` to `5xx`        |
| `fieldkit_http_response_start_seconds{client}`            | Histogram of time until the response starts, excluding successful probes             |
| `fieldkit_http_exceptions_total{route,type}`              | Exceptions nothing handled                                                           |
| `fieldkit_phone_requests_total{version,build,os,status}`  | The phone app's requests, by version and how they were answered                      |
| `fieldkit_phone_diagnostics_total{kind,version,build,os}` | Crashes and hangs the phone app reported                                             |
| `fieldkit_phone_diagnostics_last_day{kind}`               | Reports received in the last 24 hours, counted once even after a retry               |
| `fieldkit_phone_longest_hang_last_day_seconds`            | Longest measured hang received in that window, absent without a measurement          |

The response histogram counts time to the first response headers, including a 500 raised
before headers. It excludes the rest of a streaming download. Its buckets, sum and count
restart with the process. A phone may include `hang_ms` on a hang report, a whole number
of milliseconds from 1 to 86,400,000. A missing or invalid duration leaves the report intact.

An app that supplies a ledger view can return `NULL` for an unmeasured source
duration or partial flag. The latest attempt then omits the corresponding duration
or status. A measured zero is still reported. The last run's partial count needs
a known flag for every source in that run.

The ledger metrics come from the app's database; a part whose table does not
exist is left out, and nothing here fails a scrape. Model use is moved to
the database at each scrape; the request counts start again with the process. An app that
writes its own `/metrics` text calls `traffic.watch(app)` and appends `metrics.shared(name, version, last_success, db=, ledger=, schedule=, tz=)`. Late is
the same rule for every app, matched on the scrape's own labels because an app's last success
may carry labels of its own:

```promql
(time() - fieldkit_last_success_timestamp_seconds)
  > on (namespace, job) group_left ()
    (1.5 * max by (namespace, job) (fieldkit_schedule_interval_seconds))
```

A run that broke is a metric too, so the cluster hears of it even when the app's own
`Problem:` alert never left. The first rule reads the newest finished run alone, so it holds until
another run finishes; the second also catches a failure between two successes (an interrupted
run is stamped at its start); the third is an alert the app could not send:

```promql
fieldkit_run_last_status{status=~"failed|interrupted"} == 1
time() - fieldkit_run_last_failure_timestamp_seconds < 3600
time() - fieldkit_notification_last_timestamp_seconds{status="failed"} < 3600
```

A gauge is a number, or a `metrics.Family` for labelled series (label values are escaped for
you). The last-success gauge can be a `Family` too, under another name, when an alert already
reads one (`curator_last_document_timestamp_seconds{library="film"}`). A value that is not finite
renders as `NaN`, `+Inf` or `-Inf`. An app with no scheduled work passes `None` for the
last-success gauge and serves only its own gauges:

```python
from fastapi import FastAPI
from fieldkit import metrics

F = metrics.Family
app = FastAPI()
last_ok = {"board-a": 1764172800, "board-b": 0}
metrics.mount(
    app,
    "lurcher",
    "1.0.0",
    lambda: 1764172800,
    lambda: {
        "source_last_ok_timestamp_seconds": F([({"source": b}, t) for b, t in last_ok.items()]),
        "documents_total": F([({"library": "film"}, 3)], kind="counter"),
    },
    last_success_name="last_success_timestamp_seconds",  # the default; rename it if need be
)
```

An app whose deployment already sets another name for a setting says so:
`config.Common.load("SAKUGA", mail_to="SAKUGA_DIGEST_TO")` reads the recipient from that variable.

A variable that is set but empty is unset and takes its default. An app that means the empty value
reads the variable itself and passes it: `Common.load("APP", data_dir=os.environ.get("APP_DATA", "data"))`
keeps `APP_DATA=""` as the current directory. A mail port the app never uses cannot stop it starting:
an `<APP>_SMTP_PORT` that is not a number is logged, and `mail.send` answers `failed: ValueError`
(`Outcome.INVALID`) for it.

`config.env_bind("OKIMONO_BIND")` is the address the app's `serve` gives uvicorn as `host`. The
default is `127.0.0.1`, and the image sets `OKIMONO_BIND=0.0.0.0` in its Dockerfile, so that the
gateway and the probes reach the container. A value that is not an IP address raises `ValueError`.

A client of its own for a model says each call with `llm.record(model, "ok", cost)`.

### Check that a model's quote is in its source

An app that asks a model for the phrase its verdict rests on checks the phrase with
`llm.quoted(quote, text, least=1)`. It answers yes or no, and what to do with a quote that is not
there stays in the app. Capitals, runs of whitespace (line breaks and non-breaking spaces
included), curly quotes, en and em dashes, and the two encodings of an accented letter do not
count. Every other character does: `cafe` is not a quote from `café`. `least` is the shortest quote
accepted, in characters after that folding. An empty quote, or a value that is not a string, is
never accepted. A quote may still begin or end inside a word.
More than 30 combining marks in a row are compared in groups of 30, which keeps the time in
proportion to the text; such a run matches when both sides encode it the same way.

Check several documents one at a time, never joined: the end of one and the start of the next make
a phrase that neither says.

What each app replaces, and what changes for it. In all four the two encodings of an accent now
match each other, and `cafe` is no longer found in a `café` whose accent is a character of its own:

- **Firmwatch**, in `notes.verified`: `any(llm.quoted(quote, t) for _, t in texts)`. Curly quotes
  and dashes no longer count, `ß` matches `ss`, and a quote that runs from one document into the
  next is refused.
- **Understudy**, in `research.quote_on_page`: `llm.quoted(norm(quote).strip(" .\"'"), page_text, 12)`.
  The trim stays in the app, and `norm` with it (`draft.excerpt` uses it too). `ß` now
  matches `ss`, and the apostrophe `ʼ` (U+02BC) a straight one.
- **Acreage**, in `area_search.keep`: `llm.quoted(quote, text)` for `plain(quote) in page`, beside
  its own limits of 25 and 450 characters, which count the quote as written. A quote of
  spaces alone is now refused. `plain` stays for the place and the date, which may be empty.
- **Subspy**, in `filter_match`: `any(llm.quoted(evidence, t) for t in (post.title, post.body))`.
  It matched exactly before, so all of the folding is new there.

## Fill a new column from the rows already there

`add_column` returns true only when it added the column, so a migration can fill it once. SQLite
in Python commits the new column straight away unless a transaction is already open. If the
migration then fails, the column stays empty and the next start sees it and skips the fill. From
0.115.0, `atomic_migrate=True` runs the whole function in one write transaction, so a failure
takes the column back and the next start does both again:

```python
from fieldkit.db import DB, add_column

def migrate(c):
    if add_column(c, "items", "label", "TEXT NOT NULL DEFAULT ''"):
        c.execute("UPDATE items SET label = upper(name)")

db = DB(path, SCHEMA, migrate, atomic_migrate=True)
```

It is off by default because some apps' migrations begin or commit a transaction themselves.
Before turning it on, remove anything in the function that begins or ends a transaction: a `BEGIN`
raises, and a `commit()`, an `executescript` or a `with c:` block ends the transaction early.
Turning `PRAGMA foreign_keys` on or off in it has no effect. Processes that start together wait
for each other, up to 30 seconds. The schema script runs before the transaction.

## Judge what the first sweep stored

A source's first sweep is silent, so what was already on sale is stored with no verdict.
`seen.backlog` judges those rows later, a capped number a run, from a command the app adds
(`python -m <app> backlog --cap 50`). The query, the judge, the columns and the mail are the app's:

```python
WAITING = "SELECT * FROM listings WHERE judged IS NULL AND dropped = 0 ORDER BY id"


def store(row, got):  # one UPDATE: skipped if a sweep renamed or judged the listing meanwhile
    values = {"liked": got.liked, "reason": got.reason, "judged": runs.now()}
    return seen.store_unchanged(db, "listings", row, values, same=("name", "tags", "url", "image"))


with runs.only(db) as mine:
    if not mine:  # a sweep holds the lock: judging beside it pays for verdicts it then refuses
        print("backlog: failed: a sweep is running")
        return 1
    done = seen.backlog(lambda: db.all(WAITING), judge, store, cap)
print(done.line(f"mail {mail_the_picks()}"))  # backlog: 50 judged, 212 left, mail sent
return 1 if done.failed else 0
```

`judge(row)` returns the verdict, `None` when the model gave no answer (the call still counts
towards the cap), or `seen.NOT_ASKED` for a row it settled without the model, which costs nothing.
`done.failed` is true when rows were waiting and none got a verdict, and the line then ends
`; failed: nothing was judged`. A row whose verdict was skipped stays waiting for the next run.

## Logs

```python
from fieldkit import logs

logs.setup()  # first, then uvicorn.run(app, ..., log_config=None)
```

Each line is a JSON object with `time`, `level`, `logger` and `message`, and a `traceback` when
there is one, so the cluster's log store has the level as a field and one rule finds every
app's errors. `log_config=None` keeps uvicorn from putting its own format back; an app that uvicorn
starts itself (`uvicorn app.main:app`) calls `setup` as its module loads.

## The Runs page and Run now

```python
from fieldkit import pages, runs


def job(trigger: str) -> bool:
    with runs.only(db) as mine:
        if not mine:
            return False  # another run holds the lock
        sweep.run(db, s, trigger)
        return True


pages.runs_page(app, tpl, db=db, schedule=s.schedule, tz=s.timezone,
                columns=[("Alerts", "alerted")])
pages.run_now(app, start=lambda trigger: runs.begin(db, job, trigger))
```

`runs_page` adds `GET /runs`, the shared page on `fieldkit_runs.html`, read through the same
code as `/api/v1/runs`, so the page and the phone agree on every word. `noun="read",
doing="Reading"` words it for a ledger of something other than runs. `run_now` adds
`POST /runs/now`, refused cross-site, and answers with a 303 to `/runs?run=started` or
`?run=busy` (or the app's own code, worded by `run_codes` from `context=`). `runs.begin` starts
the job on a thread and says True once that job holds the lock, the job's own answer if it ends
first, `"failed"` if it raised. `tone=lambda row: "bad" if row["alerts"] == "failed" else None`
gives a run whose mail failed a bad badge on the page and the status line, not on the phone.
`link=lambda row: f"/runs/{row['id']}"` links a run's Started time to the app's own detail page;
`status=lambda request: [("", "3 searches on")]` adds items to the status line after the run's.
`where=lambda request: ("status = ?", (request.query_params["status"],)) if "status" in
request.query_params else None` with `keep=("status",)` filters the table; the condition is the
app's own text and every value is bound, never written into it. The status line never reads
the filters: an app that hides runs (those of a deleted search) passes the same condition as
`scope=` too, so the last run and "running" leave them out. A column callable may return
`(text, "/searches/4")` to link the cell; `source_seconds=True` adds how long each source took
to its line, through `runs.line(source, items, seconds=True)`.
An app that keeps its own run table (Lurcher) passes `rows=lambda request, limit, offset:
(found, total)` instead of a ledger: `found` is a list of `(row, sources)`, newest first. A row
carries `id` (any type), `trigger`, `started`, `finished`, `status`, `listings`, `alerts`,
`error` and whatever `columns` read; a source carries `name`, `count`, `error`, `seconds` and
`partial`; times are in `runs.FORMAT`. The words, tones and summaries come from the same code as
the ledger's, so the page reads the same. `rows` cannot go with `where`, `scope` or `ledger`;
`db` is needed only for the sweep lock, so it may be left out when `alive=` is given.
DESIGN.md, "Runs page", has every argument.

## Is it overdue, and is it still going

Two answers for an app whose own page says how current its lists are. The words and tones stay in
the app.

```python
running, latest = runs.latest(db, sweep.DELIVERED)
last = runs.last_success(db, sweep.DELIVERED)
if last and scheduler.overdue(s.schedule, s.timezone, last, running=running, grace=5):
    ...  # the app's own "A read is overdue"
```

- `scheduler.overdue(expr, tz, last, running=, grace=, now=)` is `scheduler.missed` for a page.
  `last` is the time of the last success. A run in progress accounts for one scheduled time after
  it, not for two. `grace` is how many seconds to wait after a scheduled time, 0 unless given.
  A `last` of 0 (no success yet) reads as overdue once a scheduled time has passed, so an app that
  words "never" differently asks that first.
- `runs.latest(db, delivered=, name=)` is `runs.busy` and the ledger together. It gives
  `(True, the run before it)` while the newest run is going, else `(False, the newest run)`; the
  run is None when there is none. It reads the ledger again after asking the lock, because a run
  can finish, and the next one start, in between. The run is its whole row and `delivered`, the
  app's own condition as for `last_success`. One that still says `running` was cut off, and it
  never counts as delivered. `name` is the lock, for runs that do not take the sweep's.

Call `latest` before reading the lists, so a run that finishes meanwhile cannot vouch for older
ones.

## Back to the list a button was pressed on

```python
FILTERS = ("show", "q", "page")
back = pages.href("/", pages.came_from(request, "/", FILTERS))
return RedirectResponse(back, status_code=303)
```

`pages.list_filters(request, names)` keeps the filters in the request's own address: use it where
the page is drawn, to put them in its links and forms. `pages.came_from(request, path, names)`
reads them from the `Referer` of a form's request: use it after a button on a list with a live
search, because the shared script puts words typed after the page was drawn in the address and
nowhere else. It answers only for `path` on this app's own host and port, and `{}` for anything
else, for a filter given twice and for one over `pages.MAX_FILTER` (100) characters. `{}` also
means a page with no filter on. The header only fills in filters: the path is always the app's own.
An app must not send `Referrer-Policy: no-referrer`, which leaves nothing to read. The base page
and `guard` set no policy, and a browser's default sends the whole address to the same origin;
`same-origin` works too. What each app deletes when it takes this: Sleeper the body of
`listing_filters` (`views.py`), Briefing `still_searched` (`web.py`), Curator `searched`
(`lists.py`), Lurcher the two lines of `_listed` that read the header (`page_writes.py`), and
Sakuga the two in `vote` (`web.py`).

## The notification history

```python
notify.send(c.apprise_urls, title, body, link, button, db=db, common=c, open="deals/42")
pages.notifications_page(app, tpl, db=db)
```

`notify.send` keeps each alert in `fk_notifications` once the attempt is over, in the `db=` it
is given or, without one, in the database the app's phone routes read (`api.mount` and
`api.errors(app, db)` name it with `notify.history_in`), so an app's alerts are kept from the
day it takes this version. A send from another process, a command run by hand, needs `db=`.
It is
"Sent" when `send` answered `"sent"` or any phone took it, "Failed" otherwise (one channel of
several refusing is a failure, as in the answer itself; so is a push that could not be made with
a phone registered). An alert with no channel and no phone to go to
is not kept, and only the newest 1,000 stay. `notify.keep(db, title, body, result)` keeps
something sent another way, an app's mail, by that send's own answer; with `common=` a mail that
failed also sends one `Problem:` alert. `notifications_page` adds
`GET /notifications`, the shared page on `fieldkit_notifications.html`: the time sent, the state
and the alert, its title linked to the alert's web link. The phone reads the same rows from
`GET /api/v1/notifications`, which `api.mount` adds, so an app with no alerts yet already has
both, empty. Add the page to the app's tabs where it registers them.

## Reports: figures about what was collected

```python
from fieldkit import reports


def build(con):  # the app's own queries, run for each request on one connection
    agents = con.execute("SELECT agent, COUNT(*) n FROM homes GROUP BY agent ORDER BY n DESC")
    acres = [r["acres"] for r in con.execute("SELECT acres FROM homes")]
    first = [r["first_seen"] for r in con.execute("SELECT first_seen FROM homes")]
    return [
        reports.stats("Homes", [("Listed now", 128), ("Reduced", "12 of 128", "9%", "warn")]),
        reports.bars("Listings per agent", [(r["agent"], r["n"]) for r in agents]),
        reports.bars("Acres", reports.bands(acres, [1, 5, 25, 100], unit=(" acre", " acres"))),
        reports.weekly("New homes each week", first, noun="home", tz=c.timezone),
        reports.trend("Asking price", {"Houses": houses, "Land": land}, money="£",
                      what="Median asking price", noun="listing"),
        reports.table("Largest cuts", ["Home", "Was", "Now", "Cut"], cuts),
    ]


reports.mount(app, tpl, build=build, db=db, context=lambda request: {**chrome, "nav": "reports"})
```

`mount` adds `GET /reports`, the shared page on `fieldkit_reports.html`, and
`GET /api/v1/reports`, which the phone reads: `{"generated": <now>, "sections": [...]}`, the
sections `build` returned, in its order (`tests/fixtures/phone/reports.json`). An app writes
only `build`. With `db=db` it is called as `build(connection)` inside one read transaction, so
every section is counted from the same moment: a sweep or a vote that lands between two
queries cannot make two figures disagree. Run every query on that connection, because `db.all`
and `db.one` read on another, each at a moment of its own. Without `db=`, `build()` takes no
arguments and closes over its own database. Add the page to the
app's tabs before Runs, with the key `reports`. `page=False` adds the phone's route alone, for
an app that draws the sections on a page of its own with `{{ p.report(sections) }}`.

- `stats(title, items)`: tiles. An item is `(label, value[, note[, tone]])`. The value is sent
  as text: a number is written "1,234", a None "none", and anything else is the app's own words
  ("3 of 21"). The note is a word or a share under it, and `tone` (`ok`, `warn`, `bad`) is the
  note's colour.
- `bars(title, rows, of=, money=, unit=)`: a bar for each row, in the order given. A row is
  `(label, value[, text[, tone]])`; `text` is how the value reads, `chart.amount(value, money)`
  and then `unit` unless given. A bar's length is its value against the largest one, or against
  `of`: `of=100, unit="%"` for a percentage. It is never less than nothing or more than the whole.
  A row whose value is None, a NULL from SQL, is left out.
- `bands(values, edges, money=, unit=)`: a distribution as rows for `bars`. `[10, 25, 100]` counts
  "Under 10", "10 to 25", "25 to 100" and "100 or more"; a value on an edge is in the band that
  starts there, and a None is left out. `unit` is added as written (`" acres"`), or is a singular
  and a plural, `(" acre", " acres")`, for edges that include 1 ("Under 1 acre", "1 to 5 acres").
  With no value to count it returns no rows, so the section shows its `empty` words and not every
  band at 0.
- `weekly(title, stamps, noun=, plural=, weeks=12, tz=, now=)`: how many things each whole week
  had, as a trend section. `stamps` is one date, datetime or ISO string for each thing counted, or
  maps a name to its stamps for one chart for each name. A week is Monday to Sunday in `tz`, and a
  week with nothing is 0. The week in progress and the week counting began are part weeks, and
  are left out. Each chart's sentence is in weeks and whole numbers: "35 homes in the last whole
  week, against a median of 31 a week over the 11 weeks before." A point reads "Week of 14 Dec
  2026 · 35 homes", and a line joins the weeks.
- `trend(title, series, money=, days=30, now=)`: values over time, one chart for each series and
  never two series in one chart. `series` maps a name to its points, `(when, value[, label])`, or
  is one list of points. Each chart's sentence is `chart.trend`'s, worded by `what=`, `noun=` and
  `plural=`: "Median asking price over the last 30 days is £485,000, up 3% on the 30 days before
  (14 and 9 listings)." `figures=` names the fold under each chart that lists its points in
  words ("Show the figures"). It is sent as `figuresLabel`, so the page and the phone call the
  fold the same, and `figures=""` leaves the fold out of both. With no `money` a value is a count
  or a measure and is written as one: "30.5", never "30.50", and whole numbers get whole axis
  marks. For a count of things per week use `weekly`.
- `table(title, head, rows)`: rows of text; the first column names the row.
- Every one takes `note=`, a sentence under the title (a caveat, or what the figures cover), and
  `empty=`, the words shown in place of a section with nothing in it ("Nothing to show yet.").
- `panel(title, points, money=, sentence=, empty=, line=, refs=, join=)` is one chart as the phone's
  `TrendPanel` reads it, for an app that sends a trend outside a report. `line` is a label and
  points for a rolling median beside the dots, and `refs` are `(value, label)` level lines.
  `join=True`, with no `line`, joins the points up as `weekly` does. The join adds no legend entry.
- Nothing in a section is HTML: the page escapes every string and the phone prints it. Two-word
  keys in a section are camelCase (`emptyText`, `valueLabel`, `figuresLabel`).
- A query that raises in `build` fails the whole page, and the phone's answer with it.

## Saving an item, and deleting what is old

```python
from fieldkit import bookmarks, retention

db = DB(path, SCHEMA + bookmarks.SCHEMA + retention.SCHEMA)  # these two are not made on first use


def articles(keys):  # those still there, in any order; url, photo and facts may be left out
    return [{"key": a["id"], "name": a["title"], "url": f"/articles/{a['id']}", "facts": a["source"]}
            for a in find_articles(db, keys)]


bookmarks.page(app, tpl, db=db, items=articles)  # GET and POST /saved, and the phone's routes
scheduler.start("30 4 * * *", tz, lambda: retention.run(db, "article_copies", 14, key="item_id"),
                "retention")
```

`{{ p.save(a.id, saved, back="/articles/" ~ a.id) }}` draws the button, and `bookmarks.saved(db, keys)` says
which of a list are saved. A key is the app's own text for an item.

- A press says saved or not saved, never "the other way", and carries the time it was made. The
  newest press wins: sent twice it changes nothing, and one a phone kept while it had no signal
  cannot undo a later one. The phone writes `PUT /api/v1/saved/{key}` with `saved`, `at` (when it was
  pressed) and `sent` (when this try left), so a phone whose clock is wrong cannot win, and is
  always told what is on record, with 200.
- The app owns the content. Where it can change or vanish, `also=` copies it in the save's own
  transaction. An app that fetches content again checks `bookmarks.saved(connection, [key])`
  in the transaction that writes it, so a saved copy stays as it was.
- `retention.run` deletes rows of the one table it is given, so keep the content in a table of its own, away
  from votes, scores and what was sent. A row exactly 14 days old stays. Each batch of 50 checks the
  bookmarks and deletes in one transaction, so an item saved during a run is kept unless its row had
  already gone. A run goes through the table once, each batch carrying on from the last. A table whose
  rows delete one another (a reply that goes with its parent) is refused. An item unsaved after its
  time goes at the next run, not at once, and so does one unsaved during a run that has passed it.
  Rows added during a run wait for the next.
- **`key=` must give the same text the app saves**, or a saved row is not recognised and is
  deleted. Save one old item in a test of the app, run it, and look for the item. On real data, run
  it once with `dry=True` and read `kept`.
- Each run adds its counts to `fk_retention` (`at`, `content`, `days`, `deleted`, `kept`). SQLite reuses
  the space of deleted rows but does not make the file smaller.

`archive` sends what is saved to raindrop.io as well, which keeps a copy of a page after the page is gone. Add
`archive.SCHEMA`, call `archive.queue(connection, key)` in the transaction that saves and `archive.drop` in the one
that unsaves, and run `archive.run(db, token, tag, page)` on a schedule, where `page(key)` returns the address and
title, or None while there is none. It answers the last failure or refusal, or None. Put `archive.oldest(db)` on
`/metrics` and alert on its age. The token opens the whole account, so it is never logged.

## A picture that opens larger

```jinja
{{ p.picture("/refs/" ~ card.file, card.name, full="/refs/" ~ card.file, id=card.id) }}
```

The thumb is a button; a click opens the larger copy over the page in the browser's own
popover, fitted to the screen, and a click outside it, Escape or Close shuts it. No script.
Leave out `full` (or `id`) and the picture is drawn plain, as it must be inside a link.
`cls=""` draws it for a picture grid cell's `.ph`; `cls="medium"` draws it 280px wide, for a
photo beside a page's facts. Until the larger copy arrives, the popover shows the small one
at full size, so it never opens empty.

Several photos of one thing share a `gallery`:

```jinja
{% for src in photos %}
{{ p.picture(src, "Photo " ~ loop.index ~ " of " ~ photos | length, full=src, id="all-" ~ loop.index, gallery="listing") }}
{% endfor %}
```

With one enlarged, Left and Right step through the rest in page order, round both ends;
pictures in another gallery, or in none, stay apart. A large lead photo that repeats one of
them takes the same `gallery` and `at`, the place of the photo it repeats counted from 1.
Each photo still opens on its own with no script.

Where the page shows only the first photo, `gallery` draws it large, with a "View all 12 photos"
button and one enlarged view for them all:

```jinja
{{ p.gallery(photos, listing.name, "listing", more=[("View floor plan", plans)]) }}
```

Previous and Next, the arrow keys and a swipe step through them, and a count says "3 of 12".
`more` is optional: further pictures in the same view, each lot with its own button. With no
script the first photo still opens. An album of any length draws one popover.

## Pictures a browser and the phone keep

```python
images.mount(app, c.data_dir / "img")                      # GET /img/<name>, names from images.store

@app.get("/items/{item}/photo")                             # or from the app's own route
def photo(item: int, request: Request):
    return images.response(request, store.photo(db, item))  # bytes, or a Path
```

| The picture                                                  | What is sent                                    |
| ------------------------------------------------------------ | ----------------------------------------------- |
| Its address changes when its content does (`immutable=True`) | `private, max-age=31536000, immutable`          |
| Its address is reused, checked every time (the default)      | `private, no-cache` and an `ETag`               |
| Its address is reused, checked after a while (`max_age=600`) | `private, max-age=600, must-revalidate`, `ETag` |

Use `images.cached_url(c.data_dir / "img", name)` in pages and API replies. Pass the
same `path` as `images.mount` for a custom route. It returns a local URL only for a
nonempty regular file in the cache. Keep this folder writable only by the app.
Links and empty files return 404. If the lookup returns `None`, omit the picture and let the collector
fetch it again. Opening a page never needs to contact the source.

A copy that is still right is answered with a 304 and no bytes. `images.mount` is
`immutable=True`, which is right for names from `images.store` (the hash of the bytes); pass
`immutable=False` where a name is reused. Nothing is ever `public`: the pictures are one
person's. `design.mount` serves the design files the same way: an address with `?v=` (the
style sheet and script on the shared base page) is kept for a year, a font or an icon for a
day, anything else is checked. `design.static(app, HERE / "static")` serves an app's own static
folder by the same rule, in place of a plain static mount.

## A photo for each item held

For an app that holds a collection. A file of links says where each item's photo is, the photos
are fetched in the background, and the owner can give his own for any item:

```python
from fieldkit import images, photos

db = DB(path, SCHEMA + photos.SCHEMA)  # the table is piece_photos: id, url, photo, fetched

photos.links(db, {"K1": "https://shop.example/k1.jpg"})  # how many changed; returns at once
threading.Thread(target=photos.fetch, args=(db, img_dir), daemon=True).start()

photos.give(db, "K1", images.store(raw, img_dir, 1600))  # an upload, stored at the app's size
```

- `links` raises `ValueError` unless every key is text and every link starts `https://`. A key is
  the app's own name for an item, which it need not hold yet. It is one transaction: a refused
  file or a failed write records nothing, and the count is of the rows that changed. It writes to
  the database, so an `async` route calls it with `run_in_threadpool`.
- `fetch` fetches what is owed, one photo at a time and one call at a time in a process. An item
  keeps the photo it has until the new link's photo is stored, and a link that fails stays owed.
  Start it after `links` and again at start-up, so a load that a restart cut short is finished.
- A call tries each link once, and a link gets three tries in all (`fetch(db, img_dir, tries=3)`).
  Each try is recorded before its download, as `try <n>: <link>` in `fetched`, so a photo that
  stops the app is not fetched for ever. An ordinary failure counts as a try, and so does one that
  never returned, a restart in mid-download included. Links with no try left stay owed
  (`url != '' AND fetched != url`), and each call logs how many as a warning. Loading the same link
  again grants no new tries: the ways out are an upload or a changed link, which starts from zero.
- A try of a new link replaces the record of where the current photo came from. If that link fails
  and the item goes back to its earlier link, that photo is downloaded again; none is lost.
- `give` drops the item's link. That marks the photo as the owner's: no fetch, one under way or
  from a later file of links, replaces it. Read the upload with `uploads.photo` or `uploads.files`.
- The app joins the table to its own: `LEFT JOIN piece_photos p ON p.id = c.id` and
  `COALESCE(p.photo, '')` is the stored name `images.mount` serves, or `''`.

An app that has its own copy moves no rows and writes no migration:

- **Endgame** deletes `photo_links` and `set_photo` (`collection.py`), `PHOTOS`, `PHOTO_TRIES`,
  `photo_try`, `photo_tries` and `fetch_photos` (`web.py`) and its `piece_photos` table (`db.py`).
  Its recorded tries still count. The warning now comes with the third failed try, not a call later.
- **Okimono** deletes `photo_links` and `set_photo` (`collection.py`), `PHOTOS` and `fetch_photos`
  (`web.py`) and its `piece_photos` table and `attempt` migration (`db.py`); a column already there is
  ignored. A start now tries a failed link again, up to three tries in all, and loading the same
  link again no longer grants a new one. A link still owed starts from zero.

## An original or a video kept on the volume

```python
kind = net.save_public(url, folder / "abc.part", {"image/gif", "video/mp4"},
                       limit=500_000_000, room=1_500_000_000)   # "video/mp4"
name = images.keep_original(photo_url, c.data_dir / "img")       # "<hash>-full.jpg", or ""
```

`net.save_public` fetches a feed's link to disk in pieces, so a video is never held in memory.
The path it is given is the whole file or is not there: an answer of another kind, one longer
than `limit` or a link that is not public raises `ValueError` (asking again will not help); an
answer that ends early, one not whole after `deadline` seconds (an hour), the server's own error or
a disk with less than `room` bytes free raises `OSError` (it may). A part file a killed process left
in the folder is removed by a later fetch,
once it has been untouched for an hour. `images.keep_original` uses it to keep a photo at the size the source sends:
a JPEG byte for byte, any other image as a JPEG of the same size. `images.mount` serves names
ending `.gif` and `.mp4` as what they are, and answers a video player that asks for part of a file.

## Reading a file in a process of its own

A parser given a page, a PDF or a photo from an outside site can hang or use up the memory, and
Python cannot stop a thread. `apart.run` gives it a process, which it can kill:

```python
import sys
from fieldkit import apart

try:
    out = apart.run([sys.executable, "-I", str(READER)], body, seconds=12, limit=3_000_000)
    rows = json.loads(out)
except ValueError as e:                    # apart.Stopped is one, and so is JSON cut short
    log.warning("page not read: %s", type(e).__name__)
```

```python
# in READER, before it reads anything
apart.limit_memory(320_000_000)            # bytes, with the interpreter's own
rows = parse(sys.stdin.buffer.read())
```

- `body` reaches the child on stdin, from an unnamed temporary file, so its size and a child that
  never reads it do not matter. The app needs a writable temporary folder. No `body` is an empty stdin.
- `seconds` is for the whole run, by the clock. The child is then killed, not asked to stop.
- One byte over `limit` is a failure, not a shorter answer. Use `limit=0` for a child that answers
  in files under `cwd`.
- The child starts with an empty environment. Name what it needs in `env`, for example
  `LD_LIBRARY_PATH` where Python needs it to start.
- The child has the app's user, files and network, so this contains a parser that hangs or crashes
  and is not a sandbox against one that has been taken over (on Linux it can read the app's own
  environment under `/proc`).
- `apart.Stopped` is a time limit, an output limit or a bad exit (a signal and too little memory
  are bad exits). `timed_out` is `True` for the first. Its text never has the child's output, the
  command or the environment. What the child writes to stderr is dropped.
- `OSError` means the child could not be started, which says nothing about the file: try it again.
- The kill takes the child's whole process group, because a library can start a program by itself:
  pypdf runs `jbig2dec` when a PDF asks for it. A reader must still not start processes: one that
  moves to a session of its own, or is left behind by a child that ended, is not killed.
- `limit_memory` works on Linux and does nothing elsewhere. It never raises a lower limit.

The app keeps the reader and its format, checks made before a file is opened (a zip's entry list,
a photo's size), the check of what came back, a lock when only one reader may run at a time, any
other limit the child sets on itself, and what to do after a failure.

## Which photos are accepted

`images.download`, `images.store`, `images.keep_original`, `images.as_jpeg` and `uploads.photo`
take the formats in `images.PHOTOS` (JPEG, PNG, WebP, GIF and AVIF) and at most
`images.MAX_PIXELS` (40 million, width times height). The size is read before the picture is
decoded. The name and the `Content-Type` do not count, only the bytes.

A JPEG that is wanted smaller (`max_side`) is decoded at 1/2, 1/4 or 1/8 of its size, never
below the size asked for, so a camera's original does not fill the memory. A progressive JPEG
gains less: the decoder still holds the whole picture, roughly 3 to 4 bytes a pixel. A PNG, WebP or
GIF, and a JPEG kept at its own size, is decoded whole: up to 40 million pixels.

A kept JPEG has no colour profile, so an embedded one is applied first and the picture is stored in
sRGB: a phone's Display P3 photo keeps its colours. RGB, grey and CMYK profiles are used. The numbers
stay as they are without a profile, with one that is broken or for another kind of picture, and in a
Pillow built without LittleCMS. A photo stored before this keeps its duller copy until that file is
made again.

A photo that is not accepted is handled as one that cannot be read. `images.download` and
`images.keep_original` return `""`, so the listing is kept without its photo, and log
`image from <host>: ValueError` or `original from <host>: ValueError`. A photo over the size
limit also logs its width and height. `images.store` raises `ValueError`, and `uploads.photo`
answers 422.

An AVIF is never opened in the app's own process, because its decoder can use far more memory than
the size of the file suggests. It is converted to a JPEG in a process of its own (`apart.run`), with
the same size, quality and turning upright as any other photo:

- The worker has an address space limit of 256 MiB (`images.AVIF_MEMORY`), including the
  interpreter. It decodes with one thread. A photo under `MAX_PIXELS` can still exceed this limit.
- The worker is stopped after 15 seconds (`images.AVIF_SECONDS`). Each app process converts
  one AVIF at a time. Up to three more can wait for up to 15 seconds each.
- `uploads.photo` checks the photo and returns its original bytes. `images.store` converts it again
  at the requested size. Either conversion can fail. With `api.errors`, a busy worker, a timeout
  or a failure to start returns 503 so the phone can retry. An unreadable photo returns 422.
  Outside the API, `images.store` raises `images.PhotoError`, a `ValueError` with a `temporary` flag.
- The file and the JPEG made from it are each at most `images.AVIF_BYTES` (25 million bytes).
- A failed conversion is never retried in the app's process. The worker releases its slot on exit.
- The memory limit holds on Linux only, so elsewhere (a Mac) every AVIF is refused. The process
  runs with `python -I`, so Pillow must be installed in the app's Python, not found through
  `PYTHONPATH`, and the app needs a writable temporary folder.
- An app that wants no AVIF sets `images.PHOTOS = images.DRAWN`.

## White bars a shop baked into a photo

```python
name = images.download(item.image, c.data_dir / "img")
name = images.unbar(name, c.data_dir / "img")     # the same name, or a new copy's
```

Some shops pad a portrait or landscape photo to a square with solid white bars, which glare on
a dark page. `images.unbar` looks for two equal, hard-edged white bars on opposite sides of a
stored photo. Side bars are cut. Top and bottom bars are cut too, unless what is left is wider
than tall: the phone crops to 4:5, so those are painted black and the picture keeps its size.
A product on a white background has no hard straight edge and is left alone, as is a file that
cannot be read or a name `images.store` and `images.keep_original` did not make. The original file is never rewritten: the result is a second file from
`images.store`, so keep the returned name.

A fingerprint taken after the trim no longer matches the padded original. An app that compares
photos by fingerprint (a perceptual hash, a hash of the bytes) must take every fingerprint on
the same side of `unbar`, and redo the ones it took before it started trimming.

## Reddit links open in the chosen client

```python
reddit.mount(app, tpl, db=db)                 # GET and POST /open/reddit
href = reddit.link(db, c, item.url)           # in a mail and on a page
```

`/open/reddit` with no address is the setting (Default, or Narwhal 2), kept in the app's
database. With the default, `reddit.link` returns the address unchanged. With a client chosen
it returns the app's own `/open/reddit?u=...`, because a mail client drops a link that is not
http(s): the page hands an iPhone or iPad to the client (with the client and Reddit as
buttons if it does not open) and sends anything else straight to Reddit. Only an https
address on reddit.com or redd.it is ever opened. The keys and the address rule are the phone
package's, which keeps its own setting.

## A Settings page for how each list opens

```python
PAGES = [("wants", "Wants", "cards"), ("ended", "Ended", "table")]  # key, name, first view
views.mount(app, tpl, db=db, pages=PAGES)     # GET and POST /settings
```

```jinja
{% import "fieldkit_views.html" as views with context %}
{% set cards = views.now("wants") == "cards" %}
<form>... {{ views.keep("wants") }}</form>
{{ views.switch("/wants", "wants") }}
```

`/settings` has one choice for each page with the Table / Cards switch: how that page opens.
The choices are one `kv` row (`views`), and a page with none kept opens in the view its entry
names. `switch` is `view_switch` with the blank link set to the view the page opens in, so the
switch itself changes that visit only. `keep` goes inside the page's filter form and holds a
view picked with the switch when the form is sent. `now` is the view to draw. `views.opens(db,
PAGES)` gives the same answer in Python. Add `/settings` to the app's tabs; the app's own
settings go in the template's `before` and `after` blocks. The phone package keeps its own
choices (`ListViewsSection`).

## Let each person opt in to the email

```python
people.mount(app, tpl, db=db, common=s.common)  # GET /settings, with the toggle

c = people.addressed(db, s.common)              # in the sweep, as each mail is sent
if c.mail_on:
    result = mail.send(c.smtp_host, c.smtp_port, c.mail_from, c.mail_to, ...)
```

The gateway puts the signed-in account and its address on each request, as `X-Signed-In-Account`
and `X-Signed-In-Email`. It takes them from a token it has checked and drops any copy the caller
sent. **Mount this only behind a gateway that does both.** Nothing drops a forged copy on a path that
opens without signing in, so name each one in `public=` (`("/img",)` unless you say). The first
request the app accepts from a person keeps the address in `fk_people`, and a later request keeps it
up to date.

- Settings has one toggle, "Opt in to newsletter", which saves as it is ticked. Add `/settings` to
  the app's tabs. An app that calls `views.mount` leaves `tpl` out: that page shows the toggle too.
  A page of the app's own passes `newsletter=people.state(request)` to its template, which draws
  `p.newsletter(newsletter)`.
- Everybody gets their own message, and nobody sees who else gets it.
- `<APP>_MAIL_TO` stays in use for an address nobody has ever signed in with. The person who signs in
  with it starts on, and from then on their toggle decides. Anybody else starts off, unless the app
  passes `default=True`. Accounts with the same address share one choice, so a new one takes the
  choice already made for its address.
- `addressed` returns the settings with everyone who opted in as `mail_to`. When nobody has,
  `mail_on` is False; `people.ready(s.common)` says whether mail is set up at all. An app that alerts phones after its mail, or marks what it sent, still does
  both then, and says `people.NOBODY` where it says `sent`. `<APP>_MAIL_TO` may be empty.
- `allow=` is a function saying whether the app accepts an account. Give the same one to `mount`
  and `addressed`, so a person whose access ended gets no more email. `people.forget(db, account)`
  removes one, and an address of theirs in `<APP>_MAIL_TO` stays stopped.
- The phone reads `GET /api/v1/email` and sends `PUT` with `{"on": true}`. Both answer `available`,
  `on`, `address`, `label` and `note` (`tests/fixtures/phone/email.json`). `available` is false when
  the app sends no email or the sign-in has no address, and the phone then shows nothing.

## Guard the pages

`guard` stops a hostile name that resolves to the app (DNS rebinding) and a page on another site
that makes the browser send a write. It is not a sign-in: the app must sit behind a gateway that
signs the person in, and every route must be reachable only through it.

```python
from fastapi import APIRouter, Depends
from fieldkit import guard

hosts = guard.allowed_hosts(env_str("MYAPP_ALLOWED_HOSTS"), s.public_url)  # None: any host
guard.warn_if_open(hosts)
app.add_middleware(guard.HostGuard, hosts=hosts)  # 400 for any other Host
writes = APIRouter(dependencies=[Depends(guard.same_origin)])  # 403 for a cross-site write
```

- `HostGuard` always answers `localhost`, `127.0.0.1` and `::1`, and `/health` and `/metrics` under
  any Host (`open_paths=` replaces that list). An international hostname is configured in its `xn--` form;
  one written with other letters is refused at start-up. Tests send their own `Host`: nothing like
  `testserver` is allowed.
- `same_origin` lets reads and requests with neither `Sec-Fetch-Site` nor `Origin` (a command-line client) through,
  and compares `Origin` with the request's own `Host`; `X-Forwarded-Host` is never trusted.
- `opened_by_person(request)` is for a GET that changes state when opened (marking an item
  viewed): it is False for a cross-site image, script, frame, prefetch or a page that sends the
  browser there by itself, True for a click on a link. It relies on the browser's `Sec-Fetch-*`
  headers, which are sent only to HTTPS (and localhost) addresses and must reach the app
  unchanged: a request without `Sec-Fetch-Site` is let through, so serve the app over HTTPS.

## When the same number can describe different work

Use `db.fingerprint(text)` when a form or phone sends a position in a list that can be
regenerated. Include the original link targets or the ordered choices in the text. Keep
`short=True` for an existing 16-digit token. This is a check for stale content, separate
from permission to act.

Start `BEGIN IMMEDIATE` before rereading that position. Resolve it to one entry or refuse
the change. Call `db.matches_fingerprint(c, seen, current)` with the displayed fingerprint
and the one just computed. Write on that connection only if they match.

## JSON for a phone app

`api` gives every app the same two routes and the same shapes, so one phone client reads them
all and an app adds only its own resources under `/api/v1`.

```python
from fieldkit import api, scheduler

api.mount(app, name="okimono", version=s.version, db=db,
          next_run=lambda: scheduler.next_time(SCHEDULE, s.timezone))


@app.put("/api/v1/items/{key}")
def rate(key: str, body: dict):
    # the write itself compares the version; this only shapes the refusal
    api.check_seen(body.get("seen"), store.rate(db, key, body))
```

A write that has already found itself stale has nothing to compare: `raise api.stale(e.current) from e`.

A route that takes `body: dict` has the whole body read before it can refuse it. For a press
from the phone, take the `Request` and read it with a limit:

```python
from fieldkit import uploads


@app.post("/api/v1/act")
async def act(request: Request):
    press = await uploads.small_body(request)  # a JSON object of at most 4 KB
```

Over the limit is a 413, by the declared `Content-Length` before anything is read and by count
while it streams, so a body with no length or a wrong one gets no further. A body that is not
JSON is a 400, and JSON that is not an object a 422, each as `{"error": ...}`.
`uploads.read(request, limit)` is the same limit for any other body, as bytes.

A photo the phone sends is base64 under one key of a JSON body. `uploads.photo` reads it under
its own limit and returns the picture's bytes for `images.store`:

```python
@app.put("/api/v1/collection/{piece_id}/photo")
async def give_photo(piece_id: str, request: Request):
    one_piece(piece_id)  # the 404 is the app's
    raw = await uploads.photo(request, "image", 25_000_000)
    name = await run_in_threadpool(images.store, raw, s.img_dir, 1600)
    collection.set_photo(db, piece_id, name)
    return one_piece(piece_id)
```

A body longer than a photo of that size could make is a 413 by its `Content-Length`, before it
is read (base64 and the phone's escaped `/` are allowed for), and so is a photo over the limit
once decoded. Text that is not base64, and bytes that are not a photo the app accepts (see
"Which photos are accepted") whatever they are called, are a 422.

Files a person picks on a page arrive as a multipart form (the `file` macro, with
`multiple=true` for several, in a form with `enctype="multipart/form-data"`). `uploads.form`
refuses the post before reading it and `uploads.files` reads each file under its own limit:

```python
@app.post("/pictures", dependencies=[Depends(guard.same_origin)])
async def give(request: Request):
    async with uploads.form(request, 64_000_000) as posted:  # the whole post
        album = str(posted.get("album", ""))  # the form's other fields

        def keep(name: str, raw: bytes, kind: str) -> str | None:
            if not NAME.fullmatch(name):  # the name is still the sender's text
                return "That name cannot be kept."
            store.save_picture(db, album, name, kind, raw)
            return None

        taken = await uploads.files(posted, "pictures", 8_000_000, keep, image=True)
    return show(request, saved=taken.saved, refused=taken.refused)  # the same page again
```

A post with no `Content-Length`, or with a `Transfer-Encoding`, is a 411 and one over the limit a 413, each before any of it is
read (the form parser would write a file of any size to disk); a post that is not a multipart
form is a 415. These are `HTTPException`, as a page's refusals are. A file over its own limit is
not read past it. With `image=True` the type handed to `save` is read from the bytes
(`images.mime`: PNG, JPEG, GIF or WebP of at most `images.MAX_PIXELS`, read to the end), and a
file that is none of those is refused whatever its name and the browser say. `save` runs off the event loop, one file at a
time, and returns a sentence to refuse a file itself. `taken.saved` holds the names kept and
`taken.refused` each other name with its sentence. `python-multipart`, which reads the form,
comes with the `web` extra.

There is no sign-in in the app. The gateway checks every request first: the browser's cookie,
or the phone's token, on the same route. `/api/v1` must never be on an open route.

- `GET /api/v1/status`: `name`, `version`, `api` (1), `running`, `last_run` (a run or null),
  `last_success_at`, `next_run_at`, and the words to show: `title` and `tone` (a headline such
  as "Last run failed"; null with no ledger), `note` (a sentence while a run is going, else
  null) and `lines`, rows of `label`, `value`, `at` and `tone` (Last run, Last delivered, Next
  run when the app has a schedule, Version). Show `value`, then `at` as a time relative to now
  when it is not null. That relative time is the only thing a phone words itself, because it
  changes while the screen is open.
- `GET /api/v1/runs?page=`: the ledger, newest first, 50 a page. A run is `id`, `trigger`,
  `started_at`, `finished_at`, `status`, `listings`, `alerts`, `error` and its `sources`
  (`name`, `count`, `error`, `seconds`, `partial`), plus `state_label`, `tone` and `summary`
  ("18 listings read, 1 of 2 sources failed."; null while running). `status` is the ledger's
  word: `running`, `success`, `partial`, `failed` or `interrupted`. Whether a run is alive is
  the lock's answer (`runs.busy`), so a row left `running` by a process that died reads
  `interrupted`.
- `GET /api/v1/notifications?page=`: the alerts `notify.send` kept, newest first, 50 a page. An
  alert is `id`, `sent_at`, `title`, `body` (may be `""`), `open` (the in-app path the push
  carried, or null), `link` (its web link, or null), `priority` (-1 made no sound, 0 is the
  default, 1 got through quiet hours, null is a mail; one kept before v0.91.0 reads 0),
  `state_label` ("Sent" or "Failed") and `tone`. There is no read state and nothing to write.
- A tone is `ok`, `warn`, `bad` or `plain`. The words come from `runs.state`, `runs.count` and
  `runs.summary`, which an app's own Runs page uses too, so page and phone say the same; a
  count groups thousands ("6,907 titles read.").
- `items=("pull request", "pull requests")` is the app's noun for what a run reads (default
  listings); pass the same to `runs.coverage` for the app's own page.
- `alive=lambda row: ...` says whether a row marked running is still going, for an app whose
  runs do not take the sweep lock (one poll per search). `ledger=False` is an app with no runs
  (no scheduler): status has only the Version line and the runs page is empty.
- A second ledger is served from the app's own route with the same shape:
  `api.runs_page(db, runs.Ledger("draft_"), api.page_number(request), alive=...)`.
- An app that serves its own status route, to keep keys an older phone app reads, starts from the
  shared answer: `{**api.status_body(db, name=..., version=..., ledger=...), **own}`. It takes
  `mount`'s arguments, without `app` and `common`.
- Keys are `snake_case`. Times are ISO 8601 in UTC (`2026-01-02T07:00:00Z`) or null.
- An error is `{"error": "<sentence>"}` with its status: `raise api.Problem(422, "...")` or
  `return api.problem(404, "...")`; the message is sent through `pages.sentence` too. After `mount`, the framework's own errors under `/api/v1`
  (an unknown path, a wrong method, a body that does not parse) take the same shape, and the
  detail of every `HTTPException` there is sent through `pages.sentence` ("Not Found."). An app
  building its own refusal text uses `pages.sentence(text)`: surrounding space stripped, the
  first character upper-cased, a full stop added unless it ends in `.`, `!` or `?`; nothing
  else changes (no capital when the first word is an identifier, "role_key missing." or "v2 is gone.",
  or already has a capital inside it, "eBay token expired";
  no full stop after `:`, `…` or a closing quote or bracket; a leading quote or `/` gets no
  capital), blank is `""`.
- A list is `api.paged(items, page, total)`: `items`, `page`, `pages`, `per_page`, `total`.
  `api.page_number(request)` reads `?page=`; a bad value is a 400, never a silent page 1. A page
  past the end has no items.
- A list that copies a filtered web page is `api.from_pager(items, pager, asked)`: `api.paged`
  from the page's `pages.pager` and the page the phone asked for, with no items for a page past
  the end, where the web pager shows its last page. What a filter may be set to is
  `api.choices(pairs)`: the `(value, label)` pairs or plain values a `pages.select` takes, as
  `[{"value": ..., "label": ...}]` for the phone's picker.
- A write names what it acts on in the path and sends the version it saw as `seen`. A stale
  write is 409 with `current`, the version the server holds; one that is not allowed is 422.
  Make the comparison part of the write (one conditional `UPDATE`, or read-check-write inside
  `BEGIN IMMEDIATE`).
- `ledger=` is for an app that keeps the ledger under a prefix; `delivered=` is the condition
  its last-success gauge uses, so the page, the alert and the phone agree.

`tests/fixtures/phone/` holds the exact answers; a phone client's decoding tests read the same
files.

### One form for the page and the phone

An app that lets the phone edit what a page edits lists the form's fields once, with `forms`:

```python
from fieldkit import forms

FIELDS = [
    forms.field("name", "Name", required=True, maxlength=120),
    forms.field("limit", "Limit", "decimal", help="From 1 to 100.", required=True),
    forms.field("section", "Section", "choice", choices=SECTIONS),  # (value, label) pairs
    forms.field("enabled", "Read this source", "check"),
    forms.field("notes", "Notes", "long"),
]


@app.get("/api/v1/sources/{source_id}")
def source(source_id: int):
    row = store.get(db, source_id)
    return {"form": forms.phone(FIELDS, row, row["version"], title=row["name"])}


@app.put("/api/v1/sources/{source_id}")
def change(source_id: int, body: dict):
    wanted = {f["name"]: forms.typed(body, f["name"]) for f in FIELDS}
    if store.change(db, source_id, forms.typed(body, "seen"), wanted) == "stale":
        row = store.get(db, source_id)
        raise forms.stale(forms.phone(FIELDS, row, row["version"], title=row["name"]))
    return {"message": "Saved."}
```

The page draws the same list with the page macros:

```jinja
{% for f in fields %}
{% if f.kind == "choice" %}{{ fkp.select(f.name, f.label, f.choices, row[f.name], help=f.help) }}
{% elif f.kind == "check" %}{{ fkp.check(f.name, f.label, row[f.name], help=f.help) }}
{% elif f.kind == "long" %}{{ fkp.textarea(f.name, f.label, row[f.name], help=f.help) }}
{% else %}{{ fkp.text(f.name, f.label, row[f.name], required=f.required, help=f.help, placeholder=f.placeholder, maxlength=f.get("maxlength"), inputmode="decimal" if f.kind == "decimal" else "") }}
{% endif %}
{% endfor %}
```

- A field is a plain dictionary. `kind` is the phone's word: `text`, `decimal`, `check`, `long`
  or `choice` (`forms.KINDS`); any other is a `ValueError` where the list is written. Extra
  keywords (`maxlength=120`, `type="url"`, `rows=2`) are kept for the template and never sent;
  the template reads one with `f.get(...)`, so a field listed without it writes no attribute.
  `choices` are (value, label) pairs, plain values or a dictionary of value to label; any other
  shape is a `ValueError` naming the field.
- `forms.phone(fields, row, seen, title=, submit="Save", note=)` is the form as fieldkit-ios
  decodes it (`ServerForm`): one group, every value as text, a check ticked (`"on"`) when the
  row's value is true, `seen` as text. With no row every field starts empty and `seen` is null.
  A choice whose value is `""` stays on the page and is left out for the phone, which offers
  "None" itself. `tests/fixtures/phone/form.json` is the exact form.
- `forms.typed(body, name)` reads one sent field, stripped; the phone leaves out an empty one,
  so a missing field is `""`. A value that is not text, or text that cannot be stored (half of a
  surrogate pair, which SQLite refuses), is a 422, `Send "name" as text.`, with `field`.
- `raise forms.stale(form)` is the answer to a stale write: 409 with `current` and `form`, the
  form drawn again from the newest row. The phone shows it in place of the one it had and keeps
  what was typed. `error=` changes the sentence. The write still makes the comparison itself.
- The rules of a field (a range, a pattern) stay in the app; the phone checks only `required`.

### Which phone versions are calling

The phone app sends `User-Agent: <Name>/<version> (<build>; iOS <os>)`, as in
`PRwatch/0.1.3 (4; iOS 27.2)`. `clients` counts each request under `/api/v1` whose agent matches
that shape exactly, by app version, build and iOS version, and keeps the count and the time it
was last seen. Nothing identifies a device or a person, and any other agent (a browser, cURL, a
probe) is not recorded. At most 32 combinations are kept; past that the least recently seen is
dropped. The record is in memory, so it starts again with the process; only the version the last
phone gave is kept in the database, for an app with `mail.open_page`. A mail opens the
web page on any device. The page can offer a separate link into the app on a phone.

`metrics.mount` adds it to `/metrics` once a phone has called (before that, nothing new):

- `<app>_phone_requests_total{version,build,os}`, a counter
- `<app>_phone_last_seen_timestamp_seconds{version,build,os}`, a gauge

`api.mount` and `api.errors` start it. An app that does not use either calls
`clients.watch(app)`; an app that writes its own `/metrics` text adds `clients.gauges()` to the
gauges it passes to `metrics.render`.

### Alerts on the phone

`push` sends an alert to the phone app through Apple's push service (APNs). It is off unless all
four settings are set; they carry no app prefix, like `APPRISE_URLS`:

- `APNS_KEY_ID` and `APNS_TEAM_ID`: the signing key's ID and the developer team's ID
- `APNS_PRIVATE_KEY`: the `.p8` key's PEM text, or `APNS_PRIVATE_KEY_B64`, the same as base64
  on one line (a value that is not base64 stops the app at start-up)
- `APNS_TOPIC`: the phone app's bundle ID

One more is optional: `APNS_KEEP_DAYS` (default 90, `0` for no limit), how many days a phone
stays registered after it was last seen.

The key is never in `repr(Common)` or a log. Install `fieldkit[web,push]`; with the extra missing
while the settings are set, a send logs one warning and sends nothing.

The phone registers itself. `api.mount` adds the routes, and so does `api.errors(app, db=db)` for
an app that writes its own status (`api.devices(app, db)` for an app that uses neither):

- `PUT /api/v1/devices/{token}` with `{"environment": "production"}` or `"sandbox"`: 204, and
  again on every launch (it refreshes the last-seen time and environment).
- `DELETE /api/v1/devices/{token}`: 204, whether or not it was there.
- The token is 64 to 200 hexadecimal characters, kept lower-case; anything else is 400
  (`tests/fixtures/phone/device_refused.json`). The table `fk_devices` holds the token, its
  environment, when it was first and last seen and when Apple last accepted an alert for it,
  nothing else, and is made on first use. At
  most 20 devices; a 21st drops the least recently seen.
- A phone not seen for `APNS_KEEP_DAYS` days is dropped at the next send and gets no alert until
  its app is opened again, which registers it.

Sending: pass `db=` and `common=` to `notify.send` and the same alert also goes to the phones,
after the channels; `open=` is where the alert opens in the phone app, written `<kind>/<id>`
with no leading slash (`deals/42`); the ID is letters, digits, `_` or `-`. Anything else only
opens the app. `collapse=` makes a later alert about the same thing replace the earlier one on
the phone. With a channel set its answer is the channels' alone, so a failed push changes
nothing an app records; with none, the phone is the only way out and the answer is `"sent"`
when a phone took the alert, `"failed: push"` when there was one and none did. An app's alerts go this way, never through a second call, so the history covers the
phone too. `push.send(db, common, title, body, open=, priority=, collapse=, thread=)` sends on
its own (the `push-test` command) and returns one
`push.Result(device, status, reason)` per device (`device` is the token's first 8 characters).

- Each device goes to the host of its own environment, over HTTP/2, with a 5 s connect and 10 s
  read limit. The signed provider token is reused for 50 minutes.
- **Whether the phone copy arrived**: each time Apple accepts a real alert for a device, the time is
  kept with it. `push.phones(db)` lists the devices without their tokens (`device` is the first 8
  characters) with `last_accepted`; the shared Notifications page says how many phones are
  registered and when Apple last accepted an alert; `push-test` does not count. What "sent"
  means for `notify.send` is unchanged.
- `notify.HIGH` is `time-sensitive` (it breaks through a Focus); `notify.QUIET` is sent at
  Apple's priority 5 as `passive`, with no sound: it joins the list and nothing more. The alert groups under `thread` (default the app's name); `collapse`
  replaces an earlier alert with the same value. `tests/fixtures/phone/push_payload.json` is one
  payload.
- A body too long for Apple's 4 KB is shortened with an ellipsis; the title never is.
- A device Apple calls dead (410, or `BadDeviceToken`) is removed; the phone adds itself back
  when it next opens. `DeviceTokenNotForTopic` is logged and kept, because a wrong `APNS_TOPIC`
  would answer it for every device. Nothing logs a whole token, the key or the provider token.
- `fieldkit_apns_attempts_total` counts each real request independently of the other
  notification channels. Apple can accept a request (`accepted`), retire a registration
  (`retired`) or refuse the request (`refused`). A request with no response counts as
  `transport_error`. Acceptance does not confirm delivery to the phone. The database
  keeps four totals, with no device or message data. Tests, configuration failures and
  devices skipped before a request do not count.
- A `push-test` command: `print(push.report(push.test(db, common)))` sends "Test alert" to every
  device and prints one line each.
- A `push-phones` command: `print(push.listing(db, common.timezone))` lists the registered phones,
  newest first, and alerts none of them. A line is the first 8 characters of the token, the
  environment and when the phone was last seen, in the app's time zone:
  `a1b2c3d4  production  last seen 2026-01-02 03:04 GMT`. With none it says
  `No phone is registered.`
- A `push-forget` command: `print(push.forget_device(db, "a1b2c3d4"))` removes the phone whose
  token starts with the characters `push-phones` and `push-test` show. It answers `removed`, or
  `failed: …` with nothing removed when no phone matches, several do, or the text is empty.
- Apps can pass a synchronous `device_account` function to `api.mount`, `api.errors` or
  `api.devices`. Return a stable, verified subject from the request's trusted sign-in state.
  With this option, registration requires a nonblank subject. A new subject replaces the
  previous assignment. Without it, registration leaves any existing assignment alone.
  Older registrations start unassigned. Phone lists omit accounts.
- Call `push.forget_account(db, account)` when access ends. It returns the number of phones
  removed for that exact subject. The app supplies the change in access.

## Rules the modules hold to

1. **Mark sent only after the send succeeded.** `mail.send` and `notify.send` return `"sent"`,
   `"off"` or `"failed: …"`; write the ledger on `"sent"` only.
2. **A failed fetch is not an empty one.** `collect.run` gives `items=None` and an error for a
   source that raised or read nothing. Never retire listings on a failed read.
3. **A sweep that read nothing is not a success.** `runs.last_success` counts a run only when it
   read listings.
4. **The first read is a baseline.** `seen.fresh` returns nothing until a source has been
   committed once.
5. **A refused source may be worked around**, in the app and by the lightest means that works.
   One that stays blocked is recorded as failed and shown in coverage.
6. **Alert on the age of the last success**, not on errors or liveness.
7. **One sweep at a time, and a restart does not cost one.** Sweep inside `runs.only(db)`; at
   start-up run a sweep when `scheduler.missed(...)` says a scheduled time went by, and give the
   scheduler `runs.scheduled(...)`, which waits for the lock. With
   `runs.last_started(db, "trigger != 'one item'")` a part run does not hide a missed one. Other work that must not
   overlap itself takes its own lock, `runs.only(db, "digest")`; a summary that needs a sweep to
   finish first does `runs.only(db, wait=3600)`; a page asks `runs.busy(db)`, or
   `runs.latest(db)` when it also shows how the last run went.
8. **A link from a feed is someone else's text.** `images.fetch` refuses one that does not lead
   to a public address; `llm_cache.ask(ok=...)` keeps an answer only when it is the one asked for.

## Start a new app

`APP.md` is the specification of an app: what it must have, which module gives it each part, and
a checklist. `template/` is a working skeleton with its tests, Dockerfile, agent guide and cluster
manifests; its `README.md` lists the steps.

`deploy/pocket-id/` holds the scripts that register an app's sign-in client (web, phone or
program) with Pocket ID; every app uses them from here.

## Develop

```sh
pip install -e '.[web]' -r requirements-dev.txt
python -m pytest -q
```

Lint configs are in `.github/linters/`; `lefthook install` runs them on commit.

### Catch accidental network access

Register the fixture once in an app’s `tests/conftest.py`.

```python
import pytest
from fieldkit import testing

offline = pytest.fixture(autouse=True)(testing.offline)
```

Keep the app’s own transport fakes and cache behaviour. The fixture fails a test on a
missed Python host lookup or socket connection, even if a worker catches the error.
Loopback servers and Unix sockets still work. It covers `getaddrinfo`, `gethostbyname`,
`gethostbyname_ex`, `connect` and `connect_ex` during the test. It cannot isolate a
browser, subprocess or native networking library.

### Reopening the selection in an email

Include `editions.SCHEMA` in the app database. Call `editions.save(db, selection)`
before handing the message to the relay. Put the returned number in the web and
phone links. Record delivery separately. Only when retrying a known rejection,
pass `retry=previous_id` to keep the same link if the references are unchanged.

Resolve that exact number with `editions.read(db, key, query)`. The app supplies
a fixed SQL query such as `SELECT t.* FROM json_each(?) e JOIN things t ON t.id =
e.value ORDER BY e.key`. Save and compare a generation too if IDs can be reused.
The result has the original references, current rows and a count of missing items.
Return a missing-page response for an unknown number. A known but emptied selection
should explain what happened, even after the next email.

### Checking an email before retrying it

`mail.send` still returns a string. Pass that string directly to `mail.outcome` or
read it back from a saved attempt. `Outcome.ACCEPTED` means the relay accepted the
whole message. Only `Outcome.REJECTED` proves a refusal or a connection failure
that allows an automatic retry. A message with `Outcome.INVALID` needs correction.

Several recipients each get their own message, over one connection. `Outcome.ACCEPTED`
means the relay took them all. With `Outcome.PARTIAL`, some may already have theirs. A timeout,
disconnect, malformed reply, interrupted attempt or unknown result gives
`Outcome.UNCONFIRMED`. Check delivery before resending either. Older saved
`failed: SMTPDataError` results lack a reply code and retain their original
rejection classification.

The helper schedules nothing. Briefing retries rejected saved editions. Endgame
and Okimono keep their own rules for selecting unmailed items on the next sweep.

### Sending the last mail again

To see a changed template in a real mail client, add a `resend` command to the app:

```python
db = DB(path, read_only=True)
result = mail.resend(db, common, query, render, "App")
```

`query` is the one the app gives `editions.read`. `render(edition)` is the app's own
and returns `(subject, html, text, photos)` from `edition.rows` as they are now. The
mail is the newest saved edition, with "(resent)" after its subject. The result is
`mail.send`'s, `"off"` when mail is off, or `"failed: nothing to resend"`.

Nothing is written to the database: no run, nothing marked as mailed, no new edition,
no alert and no history line. `read_only=True` runs neither the schema nor a
migration, and SQLite refuses every write to it, so a `render` that tries one (a
first signing key, say) gives `"failed: OperationalError"` and no mail. Run it where
the app runs: SQLite may still make its `-wal` and `-shm` files beside the database
to read it, so a folder that cannot be written is a failed read. Leave such links out of a resent mail.
`mail.resend` raises `ValueError` for a database opened any other way. An edition
holds no subject, so `render` makes it from the rows.

### Retrying a partially delivered alert

Call `delivery.deliver(db, common, event, title, body, link, open=path)` with an immutable
event key. Use the same key on retry, including across launches. The result has a status
for each distinct configured channel and one for the phone group. A phone acceptance
satisfies the group. Only outstanding deliveries are retried. `result.required` follows
the channel policy of `notify.send`. Check for `unknown` separately, since a lost response
or process exit can leave delivery uncertain. Reconcile that event before deliberately
issuing a replacement. Receipts live in the app database until the app retires or abandons
them.

### Retiring the receipts of finished events

Each event keeps a receipt, so an app with a steady stream of new events should call
`delivery.retire(db, events)` from time to time. Nothing is retired automatically. Name an
event only when both of these hold:

- The app has committed its own record that the event is finished.
- Nothing can deliver that event again: no retry, no later sweep that finds the same item,
  no restored queue.

That guarantee is the app's to give. If a retired event is delivered again, the library no
longer knows it and sends it again on every path. Commit that record first and call `retire`
after that transaction has closed. Inside it, `retire` waits 30 seconds for the app's own
write and raises `OperationalError: database is locked`.

A receipt is removed only when every path in it was sent, or was off (nowhere to send). A
failed, unknown or never tried path keeps it, even when the event is named. A receipt written
by an earlier version does not name paths an interrupted delivery never reached, so finish
such events before naming them.

The result has `removed`, the number of receipts removed, and `kept`, the named events that
were not. `kept` mixes two cases and does not say which:

- Busy: a delivery was running under the event's lock, so the event was not checked. Events
  share 256 locks, so it may be another event's delivery, and the kept event may have no
  receipt at all. Name it again later.
- Unresolved: the receipt stays until every path in it is sent or off, or the app abandons
  the event.
  - A failed or never tried path is cleared only by delivering the event again while that path
    is still configured. An app that counts an event as finished when the channels took it and
    the phone did not keeps that receipt, unless it delivers again.
  - Delivering again never clears an unknown path. Nor does it clear a path no longer configured, such as a channel
    whose URL was replaced after a failure.

So do not name `kept` events again for ever: try a few times, then leave them. Retiring alone
slows the growth of the database but does not bound it, because unresolved receipts stay
until the app abandons them. An event that was checked and has no receipt is in neither, so
repeating a call is safe.

### Abandoning an event

Some receipts never settle: the phone refused an alert the channels took, a channel that
failed was replaced, or an outcome stayed unknown. When the app has given up on such an
event, call `delivery.abandon(db, events)` (0.117.0). It removes the receipt of every named
event, whatever state its paths are in. Nothing is abandoned automatically.

The app promises never to deliver that event again. An abandoned event delivered again is a
new event and is sent again on every path, including ones that had already been sent, so a
duplicate alert is the cost of a wrong call. Commit the app's own record first, as for
`retire`.

The result has the same two fields. Here `kept` holds only busy events: name them again later.

## Request and sweep traces

Set `OTEL_SERVICE_NAME` to the app name and `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` to the
private collector's full HTTP endpoint ending in `/v1/traces`. Without an endpoint tracing
is off. The exporter sends OTLP JSON from a bounded background queue. An outage or a restart
can lose spans. No application operation waits for delivery.

`traffic.watch` continues a sampled W3C trace, records the route template and response status,
and puts trace and span IDs in the JSON logs. Each scheduled job starts a separate trace.
Child spans time source reads, filter work, SQLite transactions, HTTP attempts and backoff,
image work, model calls, mail and push delivery. `runs.begin` carries the trace into
a manual run on its worker thread. Keep names fixed and leave out URLs, SQL and payloads.

For failed transactions and those taking at least 25 ms, expand `sqlite.transaction` to
see connection acquisition, work, commit or rollback, and close when applicable.
`sqlite.work` includes application code inside the transaction and time waiting on SQL.
No statements or arguments are recorded.

Keep the phone API behind the normal authenticated gateway. When enabled, `api.errors`
accepts a bounded report at `POST /api/v1/traces`. Apps with custom error handlers can
register just that endpoint with `api.timings(app)`. For sampled requests, `traffic.watch`
invites a report with `FieldKit-Traces: 1`. The additional `FieldKit-Trace-Phases: 1` header
allows preparation, sign-in, dispatch and cache storage timings on newer phones.
The phone sends only operation names, random trace and span IDs,
times and failure flags. Look up a log's `trace_id` in Grafana Explore to see both sides.

### Deadline reminders

Apps with saved items can mount `api.deadline_reminders(app, db, windows=…, schedule=…)`.
The phone reads `GET /api/v1/reminders` and sets `enabled` with a PUT including the
previous boolean as `seen`. Include a `window` ID for an individual time or omit it for
the master switch, which defaults to on and preserves timing choices across devices.
Supply a mapping of thresholds to `reminders.Window(id, label, default)` and pass
`reminders.selected(db, windows)` to `stage`. The app owns its deadlines,
eligibility and delivery. Check `reminders.enabled` before sending and use
`reminders.stage(remaining, windows)` to pick only the nearest reached threshold.
Zero includes the closing day for date-only sales. Exclude expired timed auctions separately.
