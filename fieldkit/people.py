"""Who gets the app's email: everyone who switched it on, at the address they sign in with.

The gateway puts the signed-in account and its address on each request, from a token it has
checked, after dropping any copy the caller sent. The first visit records the person::

    people.mount(app, tpl, db=db, common=s.common)
    c = people.addressed(db, s.common)  # as each mail is sent; then as before:
    if c.mail_on:
        mail.send(c.smtp_host, c.smtp_port, c.mail_from, c.mail_to, ...)

An app that alerts phones after its mail does so when nobody has the mail on too (``NOBODY``).

``mount`` adds one toggle, "Opt in to newsletter", to the web Settings page and, through ``GET``
and ``PUT /api/v1/email``, to the phone's. Only mount it behind a gateway that sets both headers:
an app that is sent neither works as before, and mails its ``<APP>_MAIL_TO``. Paths that open
without signing in go in ``public``: nothing removes a forged header there.

``<APP>_MAIL_TO`` stays in use for an address nobody has signed in with. The person who does
sign in with it starts switched on and their own switch decides from then on. Anybody else
starts switched off, unless the app passes ``default=True``.

Everybody gets one message and can see the other addresses in it, so this is for people who know
each other.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import replace
from email.policy import default as RULES
from typing import TYPE_CHECKING, Any, Callable, NamedTuple

if TYPE_CHECKING:
    from .config import Common
    from .db import DB

log = logging.getLogger(__name__)

ACCOUNT = "x-signed-in-account"
EMAIL = "x-signed-in-email"
PATH = "/api/v1/email"
LABEL = "Opt in to newsletter"
# What a sweep says in place of "sent" or "off" when mail is set up and nobody has it on. It is
# done with what it found, as after a mail: the phone alerts still go, and nothing waits.
NOBODY = "nobody opted in"
ARRIVED = "fieldkit.people.arrived"  # on a request's scope
# One plain address. A comma, a bracket or a name in it could add somebody else to the mail.
_ADDRESS = re.compile(r"[^\s@,;:<>()\[\]\\\"\x00-\x1f\x7f]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*")

# In this order: a database with fk_people has them both.
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS fk_people_claimed (address TEXT PRIMARY KEY)",
    """
CREATE TABLE IF NOT EXISTS fk_people (
    account TEXT PRIMARY KEY,
    address TEXT NOT NULL,
    mail INTEGER NOT NULL,
    first_seen REAL NOT NULL,
    addressed REAL NOT NULL
)
""",
)


class Person(NamedTuple):
    account: str
    address: str
    mail: bool


def _split(text: str) -> list[str]:
    """The bare addresses in a setting, which may hold ``Name <a@x>``, as a mail reads it."""
    line = " ".join(text.splitlines())  # a line break is not allowed in a header
    return [a.addr_spec for a in RULES.header_factory("To", line).addresses if a.addr_spec]


def _usable(address: Any) -> bool:
    if (
        not isinstance(address, str)
        or not address.isascii()
        or len(address) > 254
        or _ADDRESS.fullmatch(address) is None
    ):
        return False
    try:
        read = RULES.header_factory("To", address)
    except ValueError:  # an encoded line break
        return False
    # =?utf-8?q?sam?=@x is another mailbox to a mail, and a..b@x is a defect in one
    return not read.defects and [a.addr_spec for a in read.addresses] == [address]


def _kept(db: DB) -> bool:
    """Whether anybody was ever recorded. Reading makes no table."""
    return db.one("SELECT 1 FROM sqlite_master WHERE name = 'fk_people'") is not None


def _person(db: DB, account: str) -> Person | None:
    if not _kept(db):
        return None
    row = db.one("SELECT account, address, mail FROM fk_people WHERE account = ?", account)
    return Person(row["account"], row["address"], bool(row["mail"])) if row else None


def ready(common: Common) -> bool:
    """Everything a mail needs except somebody to send it to, who may all have opted in."""
    return replace(common, mail_to="x").mail_on


def remember(
    db: DB, account: str, address: str, *, on: bool, at: float | None = None
) -> Person | None:
    """Keep a verified account's address. ``on`` is where a person not seen before starts; one
    already known keeps their choice, and accounts with one address share it: whoever comes to
    an address already kept takes the choice made there. The address is theirs from now on, so
    ``<APP>_MAIL_TO`` no longer mails it by itself, even after they change it. ``at`` is when the
    address was said, now unless given: an older one never replaces a newer. None, with nothing
    kept, for an address no mail can use."""
    if not account.strip() or not _usable(address):
        return None
    for table in SCHEMA:
        db.run(table)
    now = time.time()
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")  # a switch pressed meanwhile waits, or is seen here
        shared = c.execute(
            "SELECT min(mail) FROM fk_people WHERE lower(address) = lower(?) AND account != ?",
            (address, account),
        ).fetchone()[0]
        c.execute(
            "INSERT INTO fk_people (account, address, mail, first_seen, addressed)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(account) DO UPDATE SET"
            " address = excluded.address, addressed = excluded.addressed,"
            " mail = coalesce(?, mail) WHERE excluded.addressed >= addressed",
            (
                account,
                address,
                int(on) if shared is None else shared,
                now,
                now if at is None else at,
                shared,
            ),
        )
        c.execute("INSERT OR IGNORE INTO fk_people_claimed VALUES (lower(?))", (address,))
    return _person(db, account)


def switch(db: DB, account: str, on: bool) -> bool:
    """Turn a known person's email on or off, for every account with their address. False when
    the account is not known."""
    if not _kept(db):
        return False
    with db.tx() as c:
        changed = c.execute(
            "UPDATE fk_people SET mail = ? WHERE lower(address) ="
            " (SELECT lower(address) FROM fk_people WHERE account = ?)",
            (int(on), account),
        )
        return changed.rowcount > 0


def forget(db: DB, account: str) -> bool:
    """Drop a person when their access ends: nothing else stops their email. An address of
    theirs in ``<APP>_MAIL_TO`` stays stopped."""
    if not _kept(db):
        return False
    with db.tx() as c:
        return c.execute("DELETE FROM fk_people WHERE account = ?", (account,)).rowcount > 0


def recipients(db: DB, mail_to: str, allow: Callable[[str], bool] | None = None) -> list[str]:
    """Everyone switched on, then each address in ``mail_to`` nobody has ever signed in with. Two
    accounts with one address get one copy, and none once either switched it off."""
    rows = []
    if _kept(db):  # both tables in one read, so nobody signing in meanwhile is in neither
        rows = db.all(
            "SELECT account, address, mail, first_seen FROM fk_people UNION ALL"
            " SELECT NULL, address, NULL, NULL FROM fk_people_claimed ORDER BY first_seen, account"
        )
    claimed = {row["address"] for row in rows if row["account"] is None}
    people = [row for row in rows if row["account"] is not None]
    if allow is not None:
        people = [row for row in people if allow(row["account"])]
    off = {row["address"].lower() for row in people if not row["mail"]}
    found = [row["address"] for row in people]
    found += [address for address in _split(mail_to) if address.lower() not in claimed]
    return list({a.lower(): a for a in found if a.lower() not in off}.values())


def addressed(db: DB, common: Common, allow: Callable[[str], bool] | None = None) -> Common:
    """``common`` with ``mail_to`` holding everyone who gets the mail now, so ``mail_on`` is
    False when nobody does. Call it as each mail is sent: people change their minds."""
    return replace(common, mail_to=", ".join(recipients(db, common.mail_to, allow)))


class _People:
    """What ``mount`` was given, kept on the app for ``state``."""

    def __init__(
        self,
        db: Any,
        common: Common,
        default: bool,
        allow: Callable[[str], bool] | None,
        public: tuple[str, ...],
    ) -> None:
        self.db, self.common, self.default = db, common, default
        self.allow = allow if allow is not None else lambda _account: True
        self.confirmed: dict[str, float] = {}  # when each kept address was last said
        self.public = tuple(path.rstrip("/") for path in public)

    def live(self) -> DB:
        return self.db() if callable(self.db) else self.db

    def said(self, scope: Any) -> tuple[str, str] | None:
        """The account and address the gateway put on a request; None without both, or on a path
        that opens without a sign-in, where nothing has checked them."""
        from . import clients, guard  # pylint: disable=import-outside-toplevel

        if any(clients.under(scope, path) for path in (*guard.OPEN_PATHS, *self.public)):
            return None
        headers = dict(scope["headers"])
        account = headers.get(ACCOUNT.encode(), b"").decode("latin-1")
        address = headers.get(EMAIL.encode(), b"").decode("latin-1")
        return (account, address) if account and _usable(address) else None

    def note(self, account: str, address: str, at: float | None) -> None:
        if not self.allow(account):
            return
        db = self.live()
        # Read each time: another process, or ``forget``, may have changed it since.
        known = _person(db, account)
        at = time.time() if at is None else at
        if known is not None and known.address == address:
            self.confirmed[account] = max(at, self.confirmed.get(account, 0))
        elif at >= self.confirmed.get(account, 0):  # else a slow request with an old address
            already = address.lower() in {a.lower() for a in _split(self.common.mail_to)}
            remember(db, account, address, on=self.default or already, at=at)

    def person(self, request: Any) -> Person | None:
        """Who is asking, when the gateway said so and email can be sent to them."""
        said = self.said(request.scope)
        if said is None or not ready(self.common) or not self.allow(said[0]):
            return None
        self.note(*said, request.scope.get(ARRIVED))
        return _person(self.live(), said[0])


def state(request: Any) -> dict[str, Any] | None:
    """The switch as a page and the phone show it, or None when there is none to show."""
    held: _People | None = getattr(request.app, "fk_people", None)
    person = held.person(request) if held else None
    if person is None:
        return None
    note = f"Sent to {person.address}." if person.mail else "You get no emails from this app."
    return {"on": person.mail, "address": person.address, "label": LABEL, "note": note}


class _Watch:  # pylint: disable=too-few-public-methods
    """Record who is asking once the app has accepted them. It never costs the answer."""

    def __init__(self, app: Any, held: _People) -> None:
        self.app, self.held = app, held

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        said = self.held.said(scope) if scope["type"] == "http" else None
        if said is None:
            await self.app(scope, receive, send)
            return
        status = 500
        scope[ARRIVED] = time.time()

        async def answer(message: Any) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, answer)
        # HostGuard may be inside this middleware, so a request it refused is seen here too.
        # A redirect may have come before the app looked at who was asking.
        if status < 300 or status == 304:
            from starlette.concurrency import (  # pylint: disable=import-outside-toplevel
                run_in_threadpool,
            )

            try:
                await run_in_threadpool(self.held.note, *said, scope[ARRIVED])
            except Exception as exc:  # pylint: disable=broad-exception-caught
                log.warning("Sign-in address not kept: %s", type(exc).__name__)


def mount(  # pylint: disable=too-many-arguments,too-many-locals
    app: Any,
    templates: Any = None,
    *,
    db: Any,
    common: Common,
    default: bool = False,
    allow: Callable[[str], bool] | None = None,
    path: str = "/settings",
    public: tuple[str, ...] = ("/img",),
    context: Any = None,
) -> None:
    """Record each person's address and give them the toggle: ``GET`` and ``PUT /api/v1/email``
    (``{"on": true}``) for the phone, and ``POST {path}/newsletter`` for the web, which goes back
    to ``path``. With ``templates`` it also adds ``GET {path}``, the shared Settings page with
    this toggle alone; an app that has that page already (``views.mount`` shows the toggle by
    itself) leaves it out. ``context(request)`` is more for that page. ``db`` is the database or
    a function returning it. ``default`` is where a new person starts. ``allow(account)`` keeps
    out accounts the app itself refuses; give ``addressed`` the same one. ``public`` is every
    path, with what is under it, that the gateway opens without a sign-in. Needs the ``web``
    extra."""
    # pylint: disable=import-outside-toplevel
    from urllib.parse import parse_qsl

    from fastapi import Depends, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool
    from fastapi.responses import HTMLResponse, RedirectResponse

    from . import api, guard, uploads
    from .pages import href

    href(path)  # refuse a bad path now, not on the first press
    held = _People(db, common, default, allow, public)
    app.fk_people = held
    app.add_middleware(_Watch, held=held)
    refusal = "The newsletter is not available to this sign-in."

    def shown(request: Any) -> dict[str, Any]:
        now = state(request)
        none = {"on": False, "address": None, "label": LABEL, "note": None}
        return {"available": now is not None, **(now or none)}

    def change(request: Any, on: bool) -> bool:
        person = held.person(request)
        return person is not None and switch(held.live(), person.account, on)

    def read(request):  # type: ignore[no-untyped-def]
        return shown(request)

    async def write(request):  # type: ignore[no-untyped-def]
        try:
            on = (await uploads.small_body(request)).get("on")
        except api.Problem as e:  # answered here, for an app that has not mounted api
            return api.problem(e.status, e.error)
        if not isinstance(on, bool):
            return api.problem(400, "Say whether the newsletter is on.")
        if not await run_in_threadpool(change, request, on):  # the database, off the loop
            return api.problem(422, refusal)
        return await run_in_threadpool(shown, request)

    def page(request):  # type: ignore[no-untyped-def]
        more = dict(context(request)) if context else {}
        shown_ = {"title": "Settings", "pages": [], "newsletter": state(request), "path": path}
        shown_["saved"] = request.query_params.get("saved") == "1"
        return templates.TemplateResponse(request, "fieldkit_settings.html", {**shown_, **more})

    async def press(request):  # type: ignore[no-untyped-def]
        try:
            body = await uploads.read(request, uploads.SMALL)
        except api.Problem as e:
            raise HTTPException(e.status, e.error) from None
        on = dict(parse_qsl(body.decode("utf-8", "replace"))).get("on") == "1"
        if not await run_in_threadpool(change, request, on):
            raise HTTPException(422, refusal)
        return RedirectResponse(href(path, saved=1), status_code=303)

    for route in (read, write, page, press):
        route.__annotations__ = {"request": Request}  # as in pages.runs_page
    same = [Depends(guard.same_origin)]
    app.add_api_route(PATH, read, methods=["GET"])
    app.add_api_route(PATH, write, methods=["PUT"], dependencies=same)
    app.add_api_route(path + "/newsletter", press, methods=["POST"], dependencies=same)
    if templates is not None:
        app.add_api_route(path, page, methods=["GET"], response_class=HTMLResponse)
