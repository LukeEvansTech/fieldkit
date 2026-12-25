# fieldkit agent guide

Shared library for the collector apps (sleeper, sakuga and the apps built after them).
`README.md` covers the modules and the rules they hold to, `APP.md` what an app built on them must have;
this file holds what the code does not say.

- **Extract, never design ahead.** A module arrives here when two apps already carry the same
  code, or one app has it working and the next needs it. An app's schema, sources, prompts,
  page content and its definition of a successful sweep stay in the app. How every app looks,
  reads and notifies is shared: `DESIGN.md` is the specification and `fieldkit/design/` holds
  the style sheets, fonts, icons and identities. An app never overrides a shared value.
- **Functions, not a framework.** No base classes for apps to inherit and no registries. An app
  must be able to adopt one module and nothing else.
- **Apps pin a tag.** A change here reaches an app only when that app bumps its pin, in its own
  pull request with its own tests. Breaking a signature needs a new minor version and a line in
  the release notes.
- **Dependencies stay light**: `apprise`, `croniter`, `pillow`; FastAPI only behind the `web`
  extra and imported inside `metrics.mount`. No browser, numpy or OpenCV here.
- **`__version__` is the tag.** `fieldkit_build_info` shows it for every app, so the change that
  will be tagged sets it; a test fails once it is behind the newest tag.
- **Telemetry is wanted** (Luke, 2026-12-23): these are his own apps and it stays on his cluster.
  A label still comes from code or the ledger, from a capped set, never from a request's text.
- Before pushing: `python -m pytest -q`, then black, isort, flake8, pylint, ruff and mypy with
  the configs in `.github/linters/`.

## Review rules

- **Mark sent only after the send succeeded.** Send functions return `"sent"`, `"off"` or
  `"failed: <reason>"` and never raise; nothing here writes a ledger before a send.
- **The alert history is written after the attempt, with its outcome**, by `notify.send` alone
  (in the `db` it is given, else the one the phone's routes read), and a history that cannot be written never stops or fails an alert.
- **A failed fetch is not an empty one.** A collector returns its items or raises;
  `collect.run` turns a raise and an empty read into `items=None`. Never return `[]` for a
  failure.
- **A sweep that read nothing is not a success.** `runs.DELIVERED` requires `listings > 0`.
- **The first read is a baseline.** `seen.fresh` is empty until the source's first `commit`.
- **A refused source may be worked around, in the app that reads it** (Luke, 2026-12-13):
  a browser's handshake or User-Agent, a rendered browser, proxy rotation and captcha solving
  are all allowed for a source that refuses a plain fetch. Use the lightest one that works. This
  library still carries no browser (dependencies stay light), and a load that stays blocked is
  a recorded failure.
- **Secrets never reach a log or a return value.** For a failure this library expects (a send,
  a fetch, a model call), log and return the exception type, not its text: URLs and messages
  can carry keys. A scheduled job that crashes is the one exception: `scheduler` logs its
  traceback, because that is the only record of why a sweep died.

## net.request

For URLs the app configures itself. A link from a feed still goes through `net.get_public` (it
pins the connection to a public address); `request` does not, and must never be handed a feed's
text. Never loosen these: a redirect off the host is refused (the token would follow it);
an exception's text is the method, host and reason only; a non-idempotent method is sent once
unless the caller says otherwise; every wait is bounded by `Retry.deadline`; the body is never
truncated; the deadline is enforced by a watchdog that shuts the attempt's sockets (http.client blocks inside
its own reads, so a check between chunks is not enough) and the clock is checked once more before a
response is returned; a body shorter than its Content-Length
is a failed attempt; no exception from a lower layer leaves `request` (`_guarded` keeps only its
type name); every redirect hop closes its own sockets before the next, and each connect gets only the
time left. It is built on `http.client`, one connection per attempt and a manual redirect loop,
not `urllib.request`. A new knob goes on `Retry` or as a keyword, with a test against a real local server.
The public fetches run under the same watchdog (`net._Watchdog`).

## Locks

`runs.only` is an `flock` on a file beside the database: `<db>.lock` for the default `sweep`
(the name every release has used, so an old app and a new one exclude each other during a
rollout), `<db>.<name>.lock` for any other name. Only the default lock marks runs interrupted.
`runs.busy` takes a shared lock for microseconds to ask; it answers "held now", never "will be
free", and `only` tries a second time after 50 ms so a probe cannot turn a starting sweep away.
