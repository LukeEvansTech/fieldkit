"""Alerts on the phone app through Apple's push service (APNs). Needs the ``push`` extra.

    push.send(db, common, title, body, open="deals/42", priority=notify.HIGH)

The phone registers itself with ``PUT /api/v1/devices/<token>`` (``api.mount`` and
``api.errors(app, db=...)`` add the routes), and every device in ``fk_devices`` gets the alert,
each through the host of its own environment. Off unless ``APNS_KEY_ID``, ``APNS_TEAM_ID``,
``APNS_PRIVATE_KEY`` (or ``APNS_PRIVATE_KEY_B64``) and ``APNS_TOPIC`` are all set.

Nothing here raises into the caller and nothing logs a device token (only its first 8
characters), the signing key or the provider token.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import logging
import threading
import time
from collections import Counter
from typing import TYPE_CHECKING, Any, Iterator, NamedTuple
from zoneinfo import ZoneInfo

from . import traces
from .db import add_column, columns

if TYPE_CHECKING:
    from .config import Common
    from .db import DB

log = logging.getLogger(__name__)


class _NoDeviceUrls(logging.Filter):
    """httpx logs every request's URL at INFO, and Apple's URL ends in the whole device token."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/3/device/" not in record.getMessage()


logging.getLogger("httpx").addFilter(_NoDeviceUrls())

QUIET, NORMAL, HIGH = -1, 0, 1  # notify's priorities; notify imports this module, so not from there

HOSTS = {
    "production": "https://api.push.apple.com",
    "sandbox": "https://api.sandbox.push.apple.com",
}
LIMIT = 4096  # bytes of payload, Apple's limit for an alert
CAP = 20  # devices kept per app
SHOWN = 8  # how much of a token may be shown or logged; ``forget_device`` takes what is shown
RENEW = 50 * 60  # Apple: a provider token lives at most an hour, renewed at most every 20 minutes
YOUNGEST = 20 * 60
CONNECT, READ = 5.0, 10.0
BUDGET = 30.0  # seconds for all devices; past it the rest are skipped, so a hung host costs one request more
# A dead token never works again; the phone registers afresh when it next opens. Not
# DeviceTokenNotForTopic: a wrong APNS_TOPIC would answer that for every device and wipe them all.
DEAD = {"BadDeviceToken", "Unregistered", "ExpiredToken"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS fk_devices (
    token TEXT PRIMARY KEY,
    environment TEXT NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    last_accepted REAL,
    account TEXT
);
"""


class Result(NamedTuple):
    device: str  # the token's first 8 characters
    status: int  # Apple's HTTP status; 0 when no answer came
    reason: str  # Apple's reason, or what went wrong before an answer; "" when sent


def _table(db: DB) -> None:
    with db.tx() as c:
        c.executescript(SCHEMA)
        if not {"last_accepted", "account"} <= columns(c, "fk_devices"):
            # Another registration may have added either column while we waited.
            c.execute("BEGIN IMMEDIATE")
            add_column(c, "fk_devices", "last_accepted", "REAL")
            add_column(c, "fk_devices", "account", "TEXT")


def phones(db: DB) -> list[dict[str, Any]]:
    """The registered phones without their tokens: ``device`` (the token's first 8
    characters), ``environment``, ``first_seen``, ``last_seen`` and ``last_accepted``, the
    time Apple last accepted a real alert for it (None until one is; ``push-test`` does not
    count), newest registration first. Times are seconds since 1970."""
    if not getattr(db, "read_only", False):
        _table(db)
    rows = db.all(
        "SELECT substr(token, 1, ?) AS device, environment, first_seen, last_seen, last_accepted"
        " FROM fk_devices ORDER BY last_seen DESC",
        SHOWN,
    )
    return [dict(r) for r in rows]


def listing(db: DB, timezone: str) -> str:
    """One line per registered phone, newest first, for an app's ``push-phones`` command: the
    characters ``forget_device`` takes, the environment and when it was last seen, in the app's
    time zone. Sends nothing."""
    zone = ZoneInfo(timezone)
    lines = []
    for p in phones(db):
        seen = "never seen"
        if p["last_seen"]:
            try:
                at = dt.datetime.fromtimestamp(p["last_seen"], zone)
                seen = f"last seen {at:%Y-%m-%d %H:%M %Z}"
            except (TypeError, ValueError, OverflowError, OSError):  # not a time
                seen = "last seen at an unknown time"
        lines.append(f"{p['device']}  {p['environment'] or 'unknown environment'}  {seen}")
    return "\n".join(lines) or "No phone is registered."


def register(
    db: DB,
    token: str,
    environment: str,
    now: float | None = None,
    *,
    account: str | None = None,
) -> None:
    """Add or refresh a device, dropping the oldest others past CAP. Only a verified account
    supplied by the app replaces an existing assignment."""
    if account is not None and (not isinstance(account, str) or not account.strip()):
        raise ValueError("expected a nonempty account")
    at = time.time() if now is None else now
    _table(db)
    with db.tx() as c:
        c.execute(
            "INSERT INTO fk_devices (token, environment, first_seen, last_seen, account)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(token) DO UPDATE SET environment = excluded.environment,"
            " last_seen = excluded.last_seen,"
            " account = coalesce(excluded.account, fk_devices.account)",
            (token, environment, at, at, account),
        )
        c.execute(
            "DELETE FROM fk_devices WHERE token IN (SELECT token FROM fk_devices WHERE token != ?"
            " ORDER BY last_seen, rowid LIMIT max(0, (SELECT COUNT(*) FROM fk_devices) - ?))",
            (token, CAP),
        )


def forget(db: DB, token: str) -> None:
    _table(db)
    db.run("DELETE FROM fk_devices WHERE token = ?", token)


def forget_account(db: DB, account: str) -> int:
    """Remove all phones assigned to this exact account and return how many were removed."""
    if not isinstance(account, str) or not account.strip():
        raise ValueError("expected a nonempty account")
    _table(db)
    with db.tx() as c:
        return c.execute("DELETE FROM fk_devices WHERE account = ?", (account,)).rowcount


def forget_device(db: DB, device: str) -> str:
    """Remove the one phone whose token starts with ``device``, the characters ``listing``,
    ``phones`` and ``report`` show, for an app's ``push-forget`` command. ``"removed"``, or ``"failed: <reason>"``
    with nothing removed: no characters given, no such phone, or more than one."""
    start = device.strip().lower()
    if not start:
        return "failed: no device given"
    _table(db)
    with db.tx() as c:
        c.execute("BEGIN IMMEDIATE")
        found = c.execute(
            "SELECT token FROM fk_devices WHERE substr(token, 1, ?) = ?", (len(start), start)
        ).fetchall()
        if not found:
            return "failed: no phone starts with that"
        if len(found) > 1:
            return f"failed: {len(found)} phones start with that, give more of the token"
        deleted = c.execute("DELETE FROM fk_devices WHERE token = ?", (found[0]["token"],))
        if deleted.rowcount != 1:
            return "failed: phone was not removed"
    return "removed"


def _current(db: DB, days: int) -> list[Any]:
    """The devices to send to, newest registration first. Those not seen for ``days`` days are
    left out and deleted; 0 or less keeps them all. A ``last_seen`` that is not a number says
    nothing about its age, so that device stays."""
    rows = db.all("SELECT token, environment, last_seen FROM fk_devices ORDER BY last_seen DESC")
    if days <= 0:
        return rows
    before = time.time() - days * 86400
    old = [r for r in rows if isinstance(r["last_seen"], (int, float)) and r["last_seen"] < before]
    if not old:  # the usual case, which writes nothing
        return rows
    try:
        removed = []
        with db.tx() as c:
            for r in old:  # the time once more: it may have registered again since the read
                deleted = c.execute(
                    "DELETE FROM fk_devices WHERE token = ? AND last_seen < ?", (r["token"], before)
                )
                if deleted.rowcount:
                    removed.append(r["token"][:SHOWN])
        for device in removed:
            log.info("Phone %s not seen for %d days, device removed", device, days)
    except Exception as e:  # pylint: disable=broad-exception-caught  # the others still get it
        log.warning("Phones not seen for %d days not removed: %s", days, type(e).__name__)
    return [r for r in rows if r not in old]


def payload(
    title: str,
    body: str,
    *,
    thread: str,
    open: str | None = None,  # pylint: disable=redefined-builtin
    priority: int = NORMAL,
) -> bytes:
    """The alert as Apple takes it, the body shortened with an ellipsis to fit ``LIMIT``."""

    def dump(text: str) -> bytes:
        aps: dict[str, Any] = {"alert": {"title": title, "body": text}, "thread-id": thread}
        if priority == QUIET:  # in the list, with no sound and no lit screen
            aps["interruption-level"] = "passive"
        else:
            aps["sound"] = "default"
        if priority == HIGH:
            aps["interruption-level"] = "time-sensitive"
        whole: dict[str, Any] = {"aps": aps}
        if open is not None:
            whole["open"] = open
        return json.dumps(whole, ensure_ascii=False, separators=(",", ":")).encode()

    data, cut = dump(body), body
    while len(data) > LIMIT and cut:
        # every character is at least one byte, so this cut is never too small
        cut = cut[: max(0, len(cut) - (len(data) - LIMIT) - 1)]
        data = dump(cut + "…")
    return data


_tokens: dict[tuple[str, str], tuple[str, float]] = {}
_lock = threading.Lock()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def provider_token(common: Common, now: float | None = None) -> str:
    """The signed ES256 token Apple asks for, reused until it is ``RENEW`` seconds old."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    at = time.time() if now is None else now
    key = (common.apns_team_id, common.apns_key_id)
    with _lock:
        held = _tokens.get(key)
        if held and at - held[1] < RENEW:
            return held[0]
        head = _b64(json.dumps({"alg": "ES256", "kid": common.apns_key_id}).encode())
        claims = _b64(json.dumps({"iss": common.apns_team_id, "iat": int(at)}).encode())
        signer = serialization.load_pem_private_key(common.apns_key.encode(), password=None)
        if not isinstance(signer, ec.EllipticCurvePrivateKey):
            raise ValueError("not an elliptic-curve key")
        der = signer.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        jwt = f"{head}.{claims}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
        _tokens[key] = (jwt, at)
        return jwt


def reset() -> None:
    with _lock:
        _tokens.clear()
        client = _open.pop("client", None)
    if client:
        client.close()


_open: dict[str, Any] = {}  # "client": the one kept between sends
_using = threading.Lock()


@contextlib.contextmanager
def _client(transport: Any) -> Iterator[Any]:
    """The client kept between sends, so a run's alerts leave over one connection. A send that
    overlaps another gets its own: httpcore loses requests when two threads share an HTTP/2
    connection. httpx drops one idle for 5 seconds; keep that short, since Apple may have
    closed an older one and the alert sent into it would be lost."""
    import httpx  # pylint: disable=import-outside-toplevel

    timeout = httpx.Timeout(READ, connect=CONNECT)
    if transport is None and _using.acquire(blocking=False):  # pylint: disable=consider-using-with
        try:
            if "client" not in _open:
                _open["client"] = httpx.Client(http2=True, timeout=timeout)
            yield _open["client"]
        finally:
            _using.release()
        return
    with httpx.Client(http2=transport is None, transport=transport, timeout=timeout) as client:
        yield client


def _expired(now: float | None = None) -> None:
    """Apple called the token expired: drop it, unless it is under 20 minutes old (a clock
    out of step; renewing that often is refused with TooManyProviderTokenUpdates)."""
    at = time.time() if now is None else now
    with _lock:
        for k, (_, made) in list(_tokens.items()):
            if at - made >= YOUNGEST:
                del _tokens[k]


def _record_attempts(db: DB, attempts: Counter[str]) -> None:
    """One atomic increment per outcome, after the send. A CLI send and a scrape can be
    in different processes, so keep the totals in the app's database."""
    try:
        with db.tx() as c:
            # This connection belongs only to the counters. Never wait a second
            # full database timeout to return a delivery result.
            c.execute("PRAGMA busy_timeout = 100")
            c.execute(
                "CREATE TABLE IF NOT EXISTS fk_apns_attempts"
                " (outcome TEXT PRIMARY KEY, total INTEGER NOT NULL)"
            )
            c.executemany(
                "INSERT INTO fk_apns_attempts (outcome, total) VALUES (?, ?)"
                " ON CONFLICT(outcome) DO UPDATE SET total = total + excluded.total",
                attempts.items(),
            )
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Push attempts not recorded: %s", type(e).__name__)


@traces.measured(
    "apns.send",
    lambda rows: "off" if not rows else "error" if any(r.status != 200 for r in rows) else "sent",
)
def send(  # pylint: disable=too-many-arguments,too-many-locals
    db: DB,
    common: Common,
    title: str,
    body: str,
    *,
    open: str | None = None,  # pylint: disable=redefined-builtin
    priority: int = NORMAL,
    collapse: str | None = None,
    thread: str | None = None,
    transport: Any = None,
    real: bool = True,
) -> list[Result]:
    """Send one alert to every registered device; one ``Result`` per device. A device not seen
    for ``common.apns_keep_days`` days is deleted and gets none. A device Apple
    accepts it for has the time kept (``phones``), unless ``real`` is false. ``[]`` with
    APNs off, no devices, or the ``push`` extra missing. ``open`` is the in-app path the
    phone opens; ``collapse`` merges alerts with the same value. ``transport`` is for tests."""
    if not common.push_on:
        return []
    try:
        _table(db)
        devices = _current(db, common.apns_keep_days)
        if not devices:
            return []
        import h2  # noqa: F401  # pylint: disable=import-outside-toplevel,unused-import
        import httpx  # noqa: F401  # pylint: disable=import-outside-toplevel,unused-import

        data = payload(title, body, thread=thread or common.name, open=open, priority=priority)
        if len(data) > LIMIT:
            return [Result(d["token"][:SHOWN], 0, "PayloadTooLarge") for d in devices]
        # httpx rejects a non-ASCII string header before making a request.
        if not common.apns_topic.isascii():
            return [Result(d["token"][:SHOWN], 0, "UnicodeEncodeError") for d in devices]
        jwt = provider_token(common)
    except ImportError:
        log.warning(
            "Push is configured but the push extra is not installed: pip install 'fieldkit[push]'"
        )
        return []
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Push not sent: %s", type(e).__name__)
        return []
    headers: dict[str, str | bytes] = {
        "authorization": f"bearer {jwt}",
        "apns-topic": common.apns_topic,
        "apns-push-type": "alert",
        "apns-priority": "5" if priority == QUIET else "10",
    }
    if collapse:
        # bytes: httpx refuses a str header that is not ASCII
        headers["apns-collapse-id"] = collapse.encode()[:64].decode(errors="ignore").encode()
    out = []
    attempts: Counter[str] = Counter()
    took: list[tuple[float, str]] = []  # when Apple accepted a real alert, and for which
    try:
        deadline = time.monotonic() + BUDGET
        with _client(transport) as client:
            for d in devices:
                if time.monotonic() > deadline:
                    out.append(Result(d["token"][:SHOWN], 0, "OutOfTime"))
                    continue
                out.append(_one(db, client, d["token"], d["environment"], data, headers, attempts))
                if real and out[-1].status == 200:
                    took.append((time.time(), d["token"]))
    except Exception as e:  # pylint: disable=broad-exception-caught  # opening or closing it
        log.warning("Push connection failed: %s", type(e).__name__)
    try:  # after every phone has been tried, so a busy database delays no alert
        for at, token in took:
            db.run(
                "UPDATE fk_devices SET last_accepted = max(coalesce(last_accepted, 0), ?)"
                " WHERE token = ?",
                at,
                token,
            )
    except Exception as e:  # pylint: disable=broad-exception-caught
        log.warning("Accepted pushes not recorded: %s", type(e).__name__)
    if real and attempts:
        _record_attempts(db, attempts)
    return out


def _one(
    db: DB,
    client: Any,
    token: str,
    environment: str,
    data: bytes,
    headers: dict,
    attempts: Counter[str],
) -> Result:
    short = token[:SHOWN]
    try:
        url = f"{HOSTS.get(environment, HOSTS['production'])}/3/device/{token}"
        answer = client.post(url, content=data, headers=headers)
        reason = ""
        if answer.status_code != 200:
            try:
                detail = answer.json()
                if isinstance(detail, dict):
                    reason = str(detail.get("reason", ""))[:64]
            except ValueError:
                reason = ""
    except Exception as e:  # pylint: disable=broad-exception-caught
        attempts["transport_error"] += 1
        log.warning("Push to %s failed: %s", short, type(e).__name__)
        return Result(short, 0, type(e).__name__)
    if answer.status_code == 200:
        attempts["accepted"] += 1
        log.info("Push to %s accepted", short)
        return Result(short, 200, "")
    if answer.status_code == 410 or reason in DEAD:
        attempts["retired"] += 1
        forget(db, token)
        log.info("Push to %s: %s %s, device removed", short, answer.status_code, reason)
    else:
        attempts["refused"] += 1
        if reason == "ExpiredProviderToken":
            _expired()
        log.warning("Push to %s refused: %s %s", short, answer.status_code, reason)
    return Result(short, answer.status_code, reason)


def test(db: DB, common: Common, **kwargs: Any) -> list[Result]:
    """One fixed alert to every device, for an app's ``push-test`` command."""
    return send(
        db,
        common,
        "Test alert",
        f"{common.name.capitalize()} can reach this phone.",
        real=False,
        **kwargs,
    )


def report(results: list[Result]) -> str:
    """One line per device: its first 8 characters, the status and Apple's reason."""
    if not results:
        return "No alert sent: push is off, the push extra is missing, or no phone is registered."
    return "\n".join(f"{r.device} {r.status or 'no answer'} {r.reason}".rstrip() for r in results)
