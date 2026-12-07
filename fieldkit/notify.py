"""Alerts through Apprise. An alert can carry one link, which Pushover shows as a button."""

from __future__ import annotations

import logging
import urllib.parse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import Common
    from .db import DB

log = logging.getLogger(__name__)


QUIET, NORMAL, HIGH = -1, 0, 1  # Pushover: no sound; the default; bypasses quiet hours


def compose(what: str, subject: str, facts: list[str], thing: str = "") -> tuple[str, str, str]:
    """The title, body and button label of an alert in the shared shape (DESIGN.md, Pushover):
    '{what}: {subject}', the facts joined by ' · ', and 'Open {thing}'. Pass them to `send`."""
    body = " · ".join(f.strip() for f in facts if f and f.strip())
    return f"{what}: {subject}", body, f"Open {thing}" if thing else "Open"


def _for_pushover(url: str, link: str, link_title: str, priority: int) -> str:
    """Pushover shows a supplementary URL as a button and takes a priority; other channels get
    the link in the body and ignore the priority."""
    if not url.startswith(("pover://", "pushover://")):
        return url
    quote = urllib.parse.quote
    # Apprise decodes the supplementary URL twice and everything else once, so the link is
    # quoted twice or its own escapes (%2F, %26) would not survive.
    extra = [f"url={quote(quote(link, safe=''), safe='')}", f"url_title={quote(link_title)}"]
    extra = extra if link else []
    if priority != NORMAL:
        extra.append(f"priority={priority}")
    if not extra:
        return url
    return url + ("&" if "?" in url else "?") + "&".join(extra)


def send(
    urls: str,
    title: str,
    body: str,
    link: str = "",
    link_title: str = "Open",
    priority: int = NORMAL,
    *,
    db: DB | None = None,
    common: Common | None = None,
    open: str | None = None,  # pylint: disable=redefined-builtin
) -> str:
    """'sent', 'off' (no channels configured) or 'failed: <reason>'. The channel URLs hold credentials and
    are never logged or returned here. Keep the root logger at INFO or above: at DEBUG the
    HTTP libraries underneath log request URLs, which for some services carry the token.

    Given ``db`` and ``common``, the same alert also goes to the phone app (``push.send``, with
    ``open`` as the in-app path) after the channels. The answer is still the channels' alone:
    a push that fails or is off changes nothing here."""
    result = _apprise(urls, title, body, link, link_title, priority)
    if db is not None and common is not None and common.push_on:
        try:
            from . import push  # pylint: disable=import-outside-toplevel  # push imports us

            push.send(db, common, title, body, open=open, priority=priority)
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("Push not sent: %s", type(e).__name__)
    return result


def _apprise(urls: str, title: str, body: str, link: str, link_title: str, priority: int) -> str:
    targets = [u.strip() for u in urls.split(",") if u.strip()]
    if not targets:
        return "off"
    try:
        import apprise

        # Apprise logs a rejected channel's URL, and request payloads, with the credentials in
        # them. The result string below is the record of what happened.
        logging.getLogger("apprise").setLevel(logging.CRITICAL)

        a = apprise.Apprise()
        for u in targets:
            if not a.add(_for_pushover(u, link, link_title, priority)):
                return "failed: a channel URL was rejected"
        room = 1000 - (len(link) + 1 if link else 0)
        text = f"{body[:room]}\n{link}" if link else body[:1000]
        ok = a.notify(title=title[:250], body=text)
        return "sent" if ok else "failed: a channel refused the message"
    except Exception as e:  # pylint: disable=broad-exception-caught
        return f"failed: {type(e).__name__}"
