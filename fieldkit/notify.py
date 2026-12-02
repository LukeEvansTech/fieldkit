"""Alerts through Apprise. An alert can carry one link, which Pushover shows as a button."""

from __future__ import annotations

import logging
import re
import urllib.parse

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


class _Refusals(logging.Handler):
    """Holds what Apprise says when a channel refuses, kept away from every log."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def _scrub(text: str, targets: list[str]) -> str:
    """``text`` with every piece of a channel URL (user, password, host, path segments, query
    names and values, and the whole URL, quoted or not) and any other URL taken out."""
    pieces: set[str] = set()
    for u in targets:
        rest = u.split("://", 1)[-1]
        for form in (u, rest, urllib.parse.unquote(rest)):
            pieces.add(form)
            pieces.update(re.split(r"[@:/?&=#,;]", form))
    for piece in sorted(pieces, key=len, reverse=True):
        if len(piece) >= 3:  # shorter than any real token, and would mangle the message
            text = re.sub(re.escape(piece), "[removed]", text, flags=re.IGNORECASE)
    text = re.sub(r"\b[a-z][a-z0-9+.-]*://\S+", "[url]", text, flags=re.IGNORECASE)
    return " ".join(text.split())[:200]


def send(
    urls: str,
    title: str,
    body: str,
    link: str = "",
    link_title: str = "Open",
    priority: int = NORMAL,
) -> str:
    """'sent', 'off' (no channels configured) or 'failed: <reason>'. When a channel refuses, the
    reason ends with what the provider said (its status and message, as Apprise reports them) in
    brackets, after every part of a channel URL has been taken out of it; a caller that checks
    ``startswith("failed")`` or equals "sent" is unaffected. The channel URLs hold credentials and
    are never logged or returned here. Keep the root logger at INFO or above: at DEBUG the
    HTTP libraries underneath log request URLs, which for some services carry the token."""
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
        refusals, apprise_log = _Refusals(), logging.getLogger("apprise")
        apprise_log.addHandler(refusals)
        apprise_log.setLevel(logging.WARNING)
        apprise_log.propagate = False  # what it says stays here: it names URLs
        try:
            ok = a.notify(title=title[:250], body=text)
        finally:
            apprise_log.removeHandler(refusals)
            apprise_log.setLevel(logging.CRITICAL)
            apprise_log.propagate = True
        if ok:
            return "sent"
        said = _scrub("; ".join(refusals.lines), targets)
        return (
            f"failed: a channel refused the message ({said})"
            if said
            else ("failed: a channel refused the message")
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        return f"failed: {type(e).__name__}"
