"""An HTML email with inline photos over an SMTP relay.

Photos travel inside the message (CID parts), so they show without the reader's mail client
fetching anything. Build a ``Photos``, add each JPEG under the key the template knows it by,
render the template with ``photos.src``, then ``send``. Mark anything as mailed only when
``send`` returned ``"sent"``. ``open_link`` is the address of the button at its top.
"""

from __future__ import annotations

import io
import logging
import re
import smtplib
import ssl
from email.generator import BytesGenerator
from email.message import EmailMessage
from email.policy import SMTPUTF8
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from . import clients
from .images import as_jpeg

log = logging.getLogger(__name__)
# A relay to Microsoft Graph posts the whole mail as base64, a third larger again, in a request
# that may hold 4 MB. It answers the app first, so a mail too big for that is lost as "sent".
MAX_BYTES = 2_900_000
SIDES = (960, 800, 640, 480, 320)  # px, the steps a mail's photos shrink by until it fits
CLIPPED = 102_000  # bytes of HTML; Gmail hides the rest behind "View entire message"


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
    """'sent' or 'failed: <reason>'. A recipient the relay refused is a failure, so the whole
    message is tried again next time. Photos that would take the mail over ``MAX_BYTES`` are
    shrunk, the last added first, so add the ones that matter most first; a mail still over it
    is a failure."""
    if len(html.encode("utf-8", "replace")) > CLIPPED:
        log.warning("email HTML is over %d KB: Gmail will cut it short", CLIPPED // 1000)
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = formataddr((from_name, sender)) if from_name else sender
        msg["To"] = to
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=sender.rpartition("@")[2] or "collector")
        msg.set_content(text)
        msg.add_alternative(html, subtype="html")
        body = msg.get_body(("html",))
        for cid, data in _fitted(photos, MAX_BYTES - _wire(msg) - 1000):
            if isinstance(body, EmailMessage):
                body.add_related(data, "image", "jpeg", cid=f"<{cid}>", disposition="inline")
        size = _wire(msg)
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
            refused = smtp.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        log.warning("email failed: %s", type(e).__name__)
        return f"failed: {type(e).__name__}"
    if refused:
        return f"failed: {len(refused)} recipient(s) refused"
    return "sent"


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
    """Add ``GET /open``, which ``open_link`` addresses: an iPhone or iPad goes to
    ``<app>://open?path=<phone>`` (the app's key in ``identities.json``; the phone app opens it as
    it opens a tapped alert), anything else to ``to``. A mail client drops a link that is not
    http(s), hence the step through the app.

    ``since`` is the first version of the phone app that opens the link ("0.3.0"). Safari shows an
    error for a link no app opens, so a phone goes to the app only when the last phone to call
    this server had that version or a later one (``clients.can_open``), and to ``to`` otherwise.
    The version is kept in ``db`` (or what a function given there returns), so a restart does not
    lose it. It decides for ``verdict.rate_page`` on the same app too.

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
        # shortcut: an iPad that calls itself a Mac gets the page, as on verdict.rate_page.
        if phone and ("iPhone" in agent or "iPad" in agent) and clients.can_open(app):
            scheme = templates.env.globals["fk"]["app"]
            to = f"{scheme}://open?path={quote(phone, safe='')}"
        return RedirectResponse(to, status_code=302)

    clients.opens(app, db, since)
    opened.__annotations__ = {"request": Request}  # as in pages.runs_page
    app.add_api_route("/open", opened, methods=["GET"])
