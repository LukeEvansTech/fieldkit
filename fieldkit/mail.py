"""An HTML email with inline photos over an SMTP relay.

Photos travel inside the message (CID parts), so they show without the reader's mail client
fetching anything. Build a ``Photos``, add each JPEG under the key the template knows it by,
render the template with ``photos.src``, then ``send``. Mark anything as mailed only when
``send`` returned ``"sent"``. ``open_link`` is the address of the button at its top.
"""

from __future__ import annotations

import copy
import io
import logging
import re
import smtplib
import ssl
from email.generator import BytesGenerator
from email.message import EmailMessage
from email.policy import SMTPUTF8
from email.utils import formataddr, formatdate, make_msgid
from enum import Enum
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlencode

from . import clients, editions, mail_render, traces
from .images import as_jpeg

log = logging.getLogger(__name__)
# A relay to Microsoft Graph posts the whole mail as base64, a third larger again, in a request
# that may hold 4 MB. It answers the app first, so a mail too big for that is lost as "sent".
MAX_BYTES = 2_900_000
SIDES = (960, 800, 640, 480, 320)  # px, the steps a mail's photos shrink by until it fits
CLIPPED = mail_render.CLIPPED


def render(
    template: Any, *, count: int, d: dict[str, Any], edition: str = "", **context: Any
) -> str:
    """Render a FieldKit digest, keeping every selected item and link.

    Give the number of items in this email and fresh or reusable lists (the template may
    render again). Only supply an edition URL when it always opens this exact selection.
    The full web copy and plain text are separate, unchanged renders.
    """

    return mail_render.render(template, CLIPPED, count=count, d=d, edition=edition, **context)


class Photos:
    """The inline photos of one email."""

    def __init__(self, domain: str = "collector", limit: int = 40):
        self.domain, self.limit = domain, limit
        self.parts: dict[str, tuple[str, bytes]] = {}

    def add(self, key: str, jpeg: bytes | None) -> bool:
        """False when the photo is missing or the email already carries its limit."""
        if not jpeg or not key or (key not in self.parts and len(self.parts) >= self.limit):
            return False
        if key not in self.parts:
            self.parts[key] = (make_msgid(domain=self.domain)[1:-1], jpeg)
        return True

    def src(self, key: str) -> str:
        """The ``src`` for an ``<img>``, or '' (the template then shows the card without one)."""
        return f"cid:{self.parts[key][0]}" if key in self.parts else ""


def thumb(photo: Path | bytes, side: int = 240, quality: int = 80) -> bytes | None:
    """A small JPEG of a photo, or None when it cannot be read."""
    try:
        raw = photo if isinstance(photo, bytes) else photo.read_bytes()
    except OSError:
        return None
    return as_jpeg(raw, side, quality)


def _wire(msg: EmailMessage) -> int:
    """The bytes ``smtplib`` sends for the mail, written the way ``send_message`` writes it."""
    out = io.BytesIO()
    # utf8: an address outside ASCII can be written only so
    BytesGenerator(out, True, policy=SMTPUTF8).flatten(msg)
    return out.tell()


def _size(jpeg: bytes) -> int:
    """What a photo takes in the mail, rounded up: base64 in lines of 76 with their ends, and
    its headers."""
    return len(jpeg) * 78 // 57 + 500


def _fitted(photos: Photos | None, room: int) -> list[tuple[str, bytes]]:
    """Each photo's (cid, JPEG), shrunk until they take ``room`` bytes of the mail or all are at
    the smallest side: a step at a time, the last photo added first."""
    parts = list(photos.parts.values()) if photos else []
    total = sum(_size(data) for _, data in parts)
    for side in SIDES:
        for n in reversed(range(len(parts))):
            if total <= room:
                return parts
            cid, data = parts[n]
            small = as_jpeg(data, side, 80)
            if small and len(small) < len(data):
                parts[n] = (cid, small)
                total += _size(small) - _size(data)
    return parts


class Outcome(Enum):
    """What a mail result proves about the relay, independent of an app's retry policy."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
    PARTIAL = "partial"
    UNCONFIRMED = "unconfirmed"
    INVALID = "invalid"
    OFF = "off"


def outcome(result: str | None) -> Outcome:
    """Classify a fresh or saved ``send`` result. Only REJECTED permits an automatic retry.

    A refusal raised by smtplib means the message never went through DATA for any
    recipient, or the relay rejected DATA. A returned refusal count means at least
    one other recipient may have received it. Never infer acceptance from silence.
    """
    if not result:
        return Outcome.UNCONFIRMED
    if result == "sent":
        return Outcome.ACCEPTED
    if result == "off":
        return Outcome.OFF
    if result in (
        "failed: SMTPRecipientsRefused",
        "failed: SMTPSenderRefused",
        "failed: SMTPConnectError",
        "failed: SMTPDataError",
        "failed: SMTPHeloError",
        "failed: ConnectionRefusedError",
        "failed: gaierror",
    ):
        return Outcome.REJECTED
    if re.fullmatch(r"failed: [1-9][0-9]* recipient\(s\) refused", result):
        return Outcome.PARTIAL
    if result in ("failed: ValueError", "failed: TypeError") or result.startswith(
        "failed: the mail is too big ("
    ):
        return Outcome.INVALID
    return Outcome.UNCONFIRMED


def _each(msg: EmailMessage, domain: str) -> list[EmailMessage]:
    """The mail once for each address in its To, naming that one alone, so nobody sees who else
    gets it. Not one mail with a Bcc: a relay may write that list back into what it passes on."""
    if len(msg["To"].addresses) < 2:
        return [msg]
    people: dict[str, str] = {}
    for address in msg["To"].addresses:
        people.setdefault(address.addr_spec.lower(), str(address))
    mails = []
    for person in people.values():
        one = copy.copy(msg)  # the photos are shared, the headers are its own
        for name, value in (("To", person), ("Message-ID", make_msgid(domain=domain))):
            del one[name]
            one[name] = value
        mails.append(one)
    return mails


def _deliver(smtp: smtplib.SMTP, mails: list[EmailMessage]) -> str:
    """Send each mail over one connection. A refusal stops that mail only."""
    accepted, refused, why = 0, 0, ""
    for n, msg in enumerate(mails, 1):
        try:
            refused += len(smtp.send_message(msg) or {})
            accepted += 1
        except (
            smtplib.SMTPRecipientsRefused,
            smtplib.SMTPSenderRefused,
            smtplib.SMTPDataError,
            smtplib.SMTPNotSupportedError,  # an address outside ASCII, on a relay without it
        ) as e:
            # A malformed final reply (-1) gives no assurance that the relay rejected DATA.
            if isinstance(e, smtplib.SMTPDataError) and not 400 <= e.smtp_code < 600:
                return "failed: delivery unconfirmed"
            why = why or type(e).__name__
            if getattr(smtp, "sock", smtp) is None:  # the relay hung up: the rest have no chance
                break
            if n < len(mails) and isinstance(e, smtplib.SMTPDataError):
                # smtplib leaves a mail open that was refused before its text was sent
                try:
                    smtp.rset()
                except smtplib.SMTPServerDisconnected:
                    break
    refused += len(mails) - accepted
    if not refused:
        return "sent"
    return f"failed: {refused} recipient(s) refused" if accepted else f"failed: {why}"


@traces.measured("mail.send", traces.delivery)
def send(
    host: str,
    port: int,
    sender: str,
    to: str,
    subject: str,
    html: str,
    text: str,
    photos: Photos | None = None,
    from_name: str = "",
) -> str:
    """'sent' or 'failed: <reason>'. Consult ``outcome`` before retrying a failed message.
    ``to`` may hold several addresses, separated by commas: each gets their own mail, which names
    nobody else. A partial refusal also counts as a failure. Photos that would take the mail over
    ``MAX_BYTES`` are shrunk, the last added first, so add the ones that matter most first; a mail
    still over it is a failure. A character UTF-8 cannot hold is sent as ``?`` in display text. In
    a sender or recipient address it stops the send."""
    # config.Common keeps -1 for a port that is not a number; a port of another type is smtplib's.
    if isinstance(port, int) and not 0 <= port <= 65535:
        log.warning("email not sent: the mail port is not a port number")
        return "failed: ValueError"
    html = mail_render.utf8(html)
    if len(html.encode("utf-8")) > CLIPPED:
        log.warning("email HTML is over %d KB: Gmail will cut it short", CLIPPED // 1000)
    try:
        for address in (sender, to):
            if not isinstance(address, str) or mail_render.utf8(address) != address:
                raise ValueError("invalid mail address")
        subject, text, from_name = (
            mail_render.utf8(part) if isinstance(part, str) else part  # not text: left as it is
            for part in (subject, text, from_name)
        )
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = formataddr((from_name, sender)) if from_name else sender
        msg["To"] = to
        msg["Date"] = formatdate(localtime=True)
        domain = sender.rpartition("@")[2] or "collector"
        msg["Message-ID"] = make_msgid(domain=domain)
        msg.set_content(text)
        msg.add_alternative(html, subtype="html")
        body = msg.get_body(("html",))
        for cid, data in _fitted(photos, MAX_BYTES - _wire(msg) - 1000):
            if isinstance(body, EmailMessage):
                body.add_related(data, "image", "jpeg", cid=f"<{cid}>", disposition="inline")
        size = _wire(msg)
        mails = _each(msg, domain)
    except (ValueError, TypeError) as e:  # e.g. a line break in the subject
        log.warning("email could not be built: %s", type(e).__name__)
        return f"failed: {type(e).__name__}"
    if size > MAX_BYTES:
        log.warning("email not sent: %d bytes, over %d", size, MAX_BYTES)
        return f"failed: the mail is too big ({size / 1e6:.1f} MB)"
    try:
        with smtplib.SMTP(host, port, timeout=60) as smtp:
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            result = _deliver(smtp, mails)
    except (OSError, smtplib.SMTPException) as e:
        log.warning("email failed: %s", type(e).__name__)
        return f"failed: {type(e).__name__}"
    if result != "sent":
        log.warning("email %s", result)
    return result


def resend(
    db: Any,
    common: Any,
    query: str,
    render: Callable[[editions.Edition], tuple[str, str, str, Photos | None]],
    from_name: str = "",
) -> str:
    """The last mail again as it looks now, "(resent)" after its subject: for seeing a changed
    template in a real mail client. ``db`` must be opened ``read_only=True``, so nothing is
    written to it: no run, nothing marked mailed, no new edition, no alert and no history line.

    ``query`` resolves ``editions.last``; ``render(edition)`` is the app's own and returns
    ``(subject, html, text, photos)`` from the rows as they are now. Returns ``send``'s result,
    ``"off"`` when mail is off, ``"failed: nothing to resend"`` when no edition has a row left,
    and ``"failed: <type>"`` when the read or ``render`` raised (a write among them) or
    ``render`` returned something that is not a mail."""
    if not getattr(db, "read_only", False):
        raise ValueError("mail.resend: open the database with read_only=True")
    if not common.mail_on:
        return "off"
    try:
        edition = editions.last(db, query)
        if edition is None or not edition.rows:
            return "failed: nothing to resend"
        subject, html, text, photos = render(edition)
        resent = f"{subject} (resent)"
        c = common
        return send(
            c.smtp_host, c.smtp_port, c.mail_from, c.mail_to, resent, html, text, photos, from_name
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        # The app's own render, or what it returned: send expects text and a Photos.
        log.warning("email not resent: %s", type(e).__name__)
        return f"failed: {type(e).__name__}"


# Where a mail's button may land: a page of this app, with no backslash or control character.
_OPEN_TO = re.compile(r"/(?!/)[^\s\\\x00-\x1f\x7f]*")


def open_link(common: Any, to: str, phone: str = "") -> str:
    """The address of a mail's "Open in <App>" button (``open=`` on ``fieldkit_mail.html``'s
    ``frame``): ``open_link(c, "/deals", "deals")``. ``to`` is the page of this app the mail is
    about; ``phone`` is the same place as an alert's ``open=`` says it. With no ``phone`` (an app
    with no phone app) it is the page's own address, and the app needs no ``open_page``."""
    if not _OPEN_TO.fullmatch(to):
        raise ValueError(f"not a page of this app: {to!r}")
    return (
        common.link("/open") + "?" + urlencode({"to": to, "phone": phone})
        if phone
        else common.link(to)
    )


def open_page(app: Any, templates: Any, *, db: Any, since: str) -> None:
    """Open the web destination on every device. The shared layout offers an explicit
    native action on mobile. The caller supplies the same templates, database and minimum
    version as before. The version history describes API traffic only.

    It needs no signature: it changes nothing, and a ``to`` that is not a page of this app is
    refused, so it never sends anyone to another site.
    Needs the ``web`` extra."""
    # pylint: disable=import-outside-toplevel
    from fastapi import HTTPException, Request
    from fastapi.responses import RedirectResponse

    def opened(request):  # type: ignore[no-untyped-def]
        to, phone = (request.query_params.get(k, "") for k in ("to", "phone"))
        if not _OPEN_TO.fullmatch(to):
            raise HTTPException(400, "This link does not open a page of this app.")
        agent = request.headers.get("user-agent", "")
        # Preserve signed query bytes and fragments. Another phone's version says nothing
        # about the browser opening this particular message.
        if phone and ("iPhone" in agent or "iPad" in agent):
            page, mark, fragment = to.partition("#")
            join = "&" if "?" in page else "?"
            to = f"{page}{join}fk_open={quote(phone, safe='')}{mark}{fragment}"
        return RedirectResponse(to, status_code=302, headers={"Vary": "User-Agent"})

    del templates  # retained for existing callers
    clients.opens(app, db, since)
    opened.__annotations__ = {"request": Request}  # as in pages.runs_page
    app.add_api_route("/open", opened, methods=["GET"])
