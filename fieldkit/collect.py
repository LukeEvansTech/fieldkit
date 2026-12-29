"""Read listings from shops: product feeds first, a rendered page when there is no feed.

``woo`` reads a WooCommerce Store API feed and needs no browser. ``shopify_items`` parses a
Shopify ``products.json`` the app has fetched itself: Shopify refuses a plain unsigned read, so
there is no fetch for it here. ``page`` renders a listing page with the ``obscura`` command and
takes product cards from its images and links. Each returns the items it read or raises.
``run`` turns a raise, and an empty read, into a recorded failure: a shop that showed nothing
was blocked or changed its layout, and must not look like a shop with nothing new. A bot
challenge is recorded as a failure here; working round one is the app's business.
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404: fixed argument lists, no shell
import time
from dataclasses import dataclass, field
from itertools import islice
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from . import net, read_sizes, traces

log = logging.getLogger(__name__)
MAX_BODY = 20_000_000  # a feed is a few hundred kilobytes; more is a fault
MAX_REDIRECTS = 10  # a feed read follows with curl; without it, urllib stops at 10 too
MAX_MINOR_UNIT = 6  # decimal places in a price; no ISO 4217 currency has more than 4
MAX_NAME = 300  # characters of a listing's name that ``run`` keeps
MAX_PRICE = 60  # and of its price
MAX_LINK = 2_000  # characters in a listing link, a key (often the link) or a photo address
PER_PAGE = 50  # products ``woo`` asks one page for, and the most it keeps from one
# Every image with the link, name and price of the product card around it.
CARDS_JS = """JSON.stringify([...document.querySelectorAll("img")].map(i=>{let a=i.closest("a[href]"),p=i;
for(let n=0;!a&&n<5&&p.parentElement;n++){p=p.parentElement;a=p.querySelector("a[href]")}
const card=(a&&a.closest("li,article,[class*=card],[class*=product]"))||p;
const price=((card.textContent||"").match(/[£$€¥]\\s?[\\d.,]+|[\\d.,]+\\s?€/)||[""])[0];
return [a?a.href:"",(i.alt||i.title||(a&&a.textContent)||"").trim().replace(/\\s+/g," ").slice(0,140),
i.currentSrc||i.src||i.dataset.src||"",price]}).filter(r=>r[0]&&r[1]&&r[2]))"""


class CollectError(RuntimeError):
    """A read that failed for a reason worth showing in coverage. Its text is written by this
    module or the app, so it is safe to store; any other exception is recorded by type alone,
    because its text can carry a URL or a key."""


class RepeatedCursor(ValueError):
    """A page points back to a cursor already followed during this walk."""


class Cursor:
    """One walk through an API with an opaque continuation token.

    Validate the page's shape and items first, then advance *before* accepting any of them.
    Keep this object across an authentication retry. Start a new one for another ordering or
    another run. The caller still owns the request budget, retry policy and stopping rule.
    """

    def __init__(self) -> None:
        self.current: str | None = None
        self._seen: set[str] = set()

    def advance(self, token: object, *, count: int) -> bool:
        """Return whether to fetch another page. Only None ends a walk. Reject empty pages
        with a continuation, invalid tokens and cycles without revealing the token."""
        if token is None:
            self.current = None
            return False
        if count <= 0 or not isinstance(token, str) or not token.strip():
            raise ValueError("invalid page continuation")
        if token in self._seen:
            raise RepeatedCursor("repeated page continuation")
        self._seen.add(token)
        self.current = token
        return True


def coverage_gap(
    since: float | None, limit: int, timestamps: Iterable[float]
) -> tuple[float, float] | None:
    """An uncovered interval in a newest-first catch-up that reached its item limit.
    A first poll has no earlier boundary. The oldest timestamp can be anywhere on the page."""
    if since is None or limit <= 0:
        return None
    oldest = None
    count = 0
    for count, stamp in enumerate(islice(timestamps, limit), start=1):
        oldest = min(oldest, stamp) if oldest is not None else stamp
    if count >= limit and oldest is not None and oldest > since:
        return since, oldest
    return None


@dataclass
class Item:
    """One listing as a shop shows it. ``key`` is unique within its source."""

    key: str
    name: str
    url: str
    price: str = ""
    image: str = ""
    tags: list[str] = field(default_factory=list)
    source: str = ""


@dataclass
class Outcome:
    """What one source gave this run: its items, or ``None`` and the error. ``dropped`` counts
    the listings ``run`` left out because a field was not text, a key could not be encoded as
    UTF-8, the link was not a web address or the key or link was longer than ``MAX_LINK``."""

    name: str
    items: list[Item] | None
    error: str | None = None
    seconds: float = 0.0
    dropped: int = 0


def _body_limit(limit: int | None) -> int:
    if limit is None:
        return MAX_BODY
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("feed limit must be a positive number of bytes")
    return limit


def _curl(
    url: str, timeout: int, *, limit: int | None = None, label: str = read_sizes.LABEL
) -> bytes:
    """The body of ``url`` by curl. A redirect is followed here, not by curl: the host of each
    address is looked up and checked first, and curl is told where to connect, so it looks up no
    name itself. ``timeout`` is the seconds for all of it."""
    limit = _body_limit(limit)
    end = time.monotonic() + timeout
    for _ in range(MAX_REDIRECTS + 1):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise ValueError("not an http(s) URL")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        found = net.public_addresses(parts.hostname, port)
        left = end - time.monotonic()
        if left <= 0:
            raise TimeoutError("deadline")
        # -g: a { or [ in the address is no pattern. A proxy would look the name up again.
        # Keep -q first so the same options apply on every machine.
        cmd = ["curl", "-q", "-sSfg", "--proto", "=http,https", "--noproxy", "*"]
        cmd += ["-A", net.agent()]
        # "*" is any host: curl may spell the name another way (an international one).
        cmd += ["--resolve", f"*:{port}:" + ",".join(f"[{a}]" if ":" in a else a for a in found)]
        # curl takes 0 for no limit
        cmd += ["--connect-timeout", "10", "--max-time", f"{max(left, 0.001):.3f}"]
        # After the body, one line: the whole address a redirect leads to, else nothing.
        cmd += ["-w", "\\n%{redirect_url}", url]
        # Read through a pipe and stop at the cap: curl's own --max-filesize does nothing,
        # before 8.4, for a body whose size the shop does not announce.
        cap = limit + 10_000  # with room for that line
        with subprocess.Popen(  # nosec B603
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        ) as curl:
            assert curl.stdout is not None  # nosec B101: PIPE was asked for
            out = curl.stdout.read(cap)
            body, _, moved = out.rpartition(b"\n")
            if len(out) == cap or len(body) > limit:
                curl.kill()
                read_sizes.record(None, label)
                raise CollectError("feed over the size limit")
            if code := curl.wait():
                raise subprocess.CalledProcessError(code, "curl")
        if not moved:
            read_sizes.record(len(body), label)
            return body
        url = net.ascii_url(moved.decode())
    raise CollectError("feed redirects too many times")


def http_get(
    url: str, timeout: int = 40, *, limit: int | None = None, label: str = read_sizes.LABEL
) -> str:
    """The body of a feed URL. curl when the image has it (some shops refuse Python's TLS
    stack and answer curl), else ``net.open_public``. Either way the feed, and every redirect it
    leads through, must resolve only to public addresses, or this raises ValueError. ``timeout``
    is the seconds the whole read may take, redirects included (a name lookup is the one wait it
    cannot interrupt). ``limit`` is the most bytes per body, by default ``MAX_BODY``.
    ``read_sizes`` counts the size of the body under ``label``. A byte order mark at the start
    is left out: some shops send one, and ``json.loads`` refuses it."""
    if not url.startswith(("https://", "http://")):
        raise ValueError("not an http(s) URL")
    url = net.ascii_url(url)
    if shutil.which("curl"):
        return _curl(url, timeout, limit=limit, label=label).decode("utf-8-sig")
    limit = _body_limit(limit)
    head = {"Accept": "application/json", "Referer": ""}
    with net.open_public(url, timeout=timeout, headers=head, deadline=timeout) as resp:
        body = net.read_public(resp, limit + 1, deadline=timeout)
    if len(body) > limit:
        read_sizes.record(None, label)
        raise CollectError("feed over the size limit")
    read_sizes.record(len(body), label)
    return body.decode("utf-8-sig")


def woo_items(products: list[dict]) -> list[Item]:
    """The products in a WooCommerce Store API feed, in the shop's order. A price is given in the
    currency's minor unit; a number of decimal places outside 0 to ``MAX_MINOR_UNIT`` raises."""
    out = []
    for p in products:
        pr = p.get("prices") or {}
        unit = pr.get("currency_minor_unit") or 0
        if isinstance(unit, float) and not unit.is_integer():
            raise CollectError("currency_minor_unit is not a whole number")
        minor = int(unit)
        if not 0 <= minor <= MAX_MINOR_UNIT:
            raise CollectError(f"currency_minor_unit is not between 0 and {MAX_MINOR_UNIT}")
        price = (
            f"{pr.get('currency_symbol', '')}{int(pr['price']) / 10**minor:,.2f}"
            if pr.get("price")
            else ""
        )
        name: Any = p.get("name")
        labels = (p.get("categories") or []) + (p.get("tags") or [])
        out.append(
            Item(
                key=str(p["id"]),
                name=html.unescape(name) if isinstance(name, str) else name,
                url=p["permalink"],
                price=price,
                image=(p.get("images") or [{}])[0].get("src", ""),
                tags=[html.unescape(c["name"]) for c in labels][:8],
            )
        )
    return out


def woo(
    base_url: str, pages: int = 2, *, limit: int | None = None, label: str | None = None
) -> list[Item]:
    """The newest products of a WooCommerce shop. The feed carries no date, so new products
    are found by id. A page gives ``PER_PAGE`` products; from one that gives more, the first
    ``PER_PAGE`` are kept. ``limit`` sets the byte limit for each page and
    ``label`` the one ``read_sizes`` counts it under."""
    given = {"limit": limit, "label": label}
    more: dict[str, Any] = {k: v for k, v in given.items() if v is not None}
    out: list[Item] = []
    for n in range(1, pages + 1):
        url = (
            f"{base_url.rstrip('/')}/wp-json/wc/store/v1/products"
            f"?per_page={PER_PAGE}&orderby=date&order=desc&page={n}"
        )
        products = json.loads(http_get(url, **more))
        if not isinstance(products, list):
            raise CollectError("the feed is not a list of products")
        out += woo_items(products[:PER_PAGE])
    return out


def shopify_items(data: dict, base_url: str) -> list[Item]:
    """The products in a Shopify ``products.json`` the app fetched, in the shop's order. The
    price is the first variant's, in the shop's own currency and without a symbol."""
    out = []
    for p in data.get("products") or []:
        variants = p.get("variants") or [{}]
        tags = p.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        kind = [p["product_type"]] if p.get("product_type") else []
        out.append(
            Item(
                key=str(p["id"]),
                name=p["title"],
                url=f"{base_url.rstrip('/')}/products/{p['handle']}",
                price=str(variants[0].get("price") or ""),
                image=(p.get("images") or [{}])[0].get("src", ""),
                tags=(kind + list(tags))[:8],
            )
        )
    return out


def page_items(
    rows: Iterable[list[str]],
    href_match: str = "",
    img_match: str = "",
    img_sub: tuple[str, str] | None = None,
    keep_query: bool = False,
) -> list[Item]:
    """Product cards from ``[href, name, image, price]`` rows, one per product link. The key
    is the link without its query string; pass ``keep_query`` for a shop whose products differ
    only there (``/item?itemCode=1``)."""
    out, seen = [], set()
    for href, name, img, price in rows:
        if href_match and not re.search(href_match, href):
            continue
        if img_match and not re.search(img_match, img):
            continue
        if img_sub:  # e.g. a thumbnail path rewritten to the full-size one
            img = re.sub(img_sub[0], img_sub[1], img)
        key = href if keep_query else href.split("?")[0].rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(Item(key=key, name=name, url=href, price=price, image=img))
    return out


def page(
    url: str,
    href_match: str = "",
    img_match: str = "",
    img_sub: tuple[str, str] | None = None,
    js: str = CARDS_JS,
    keep_query: bool = False,
) -> list[Item]:
    """Products on a listing page rendered by obscura (``OBSCURA`` names the binary).

    Give ``href_match`` or ``img_match`` for every source: without one, the logo on a block
    page counts as a product and the read looks like a success."""
    binary = os.environ.get("OBSCURA", "obscura")
    r = subprocess.run(  # nosec B603
        [binary, "scrape", url, "-e", js, "-q", "--timeout", "60"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if r.returncode:
        raise CollectError(f"obscura exit {r.returncode}")
    rows = json.loads(json.loads(r.stdout)["results"][0]["eval"])
    return page_items(rows, href_match, img_match, img_sub, keep_query)


def _utf8(text: str) -> str:
    """``text`` with a ``?`` for each character UTF-8 cannot hold (half a surrogate
    pair). Any other text comes back as it was."""
    return text.encode("utf-8", "replace").decode()


def _has_host(url: str) -> bool:
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:
        return False


def _usable(items: list[Item]) -> list[Item]:
    """Listings whose fields are all text and whose link is http(s) with a host. A shop's feed is
    someone else's text: a ``javascript:`` link would run in the app's own pages when clicked. A
    photo with any other scheme is dropped and the listing kept. A long name or price is cut. A
    link is never cut, because part of an address leads elsewhere: over ``MAX_LINK`` the listing
    is left out. The same limit applies to keys, which may be links. A longer photo address
    costs only the photo."""
    web = ("https://", "http://")
    out = []
    for i in items:
        fields = [i.key, i.name, i.url, i.price, i.image]
        if not isinstance(i.tags, (list, tuple)):
            continue
        if not all(isinstance(text, str) for text in [*fields, *i.tags]):
            continue
        if len(i.key) > MAX_LINK or len(i.url) > MAX_LINK:
            continue
        if _utf8(i.key) != i.key:
            continue
        i.url = _utf8(i.url)
        i.name, i.price = _utf8(i.name[:MAX_NAME]), _utf8(i.price[:MAX_PRICE])
        i.image = _utf8(i.image) if len(i.image) <= MAX_LINK else ""
        i.tags = [_utf8(tag) for tag in i.tags]
        if not i.url.lower().startswith(web) or not _has_host(i.url):
            continue
        if i.image and not i.image.lower().startswith(web):
            i.image = ""
        out.append(i)
    return out


def _reason(e: Exception) -> str:
    if isinstance(e, CollectError):
        return str(e)[:100]
    if isinstance(e, subprocess.CalledProcessError):  # curl: 22 is an HTTP error, 28 a timeout
        return f"{type(e).__name__}: exit {e.returncode}"
    return type(e).__name__


def run(jobs: Iterable[tuple[str, Callable[[], list[Item]]]]) -> list[Outcome]:
    """Run each ``(name, read)`` job. If the reader raises, that shop fails. Of the listings it
    returns, those with malformed fields are left out and counted in ``dropped``. A name is cut
    to ``MAX_NAME`` characters and a price to ``MAX_PRICE``."""
    out = []
    for name, read in jobs:
        t0 = time.monotonic()
        dropped = 0
        try:
            with traces.span("source.read") as read_span:
                found = list(read())
                if read_span and not found:
                    read_span.outcome = "empty"
            with traces.span("source.filter"):
                items = _usable(found)
            dropped = len(found) - len(items)
            if dropped:
                log.warning("source %s: %d of %d listings dropped", name, dropped, len(found))
            if not items:
                why = f"all {dropped} dropped" if dropped else "blocked, or the page layout changed"
                raise CollectError(f"0 items ({why})")
            for i in items:
                i.source = name
            out.append(Outcome(name, items, None, time.monotonic() - t0, dropped))
        except Exception as e:  # pylint: disable=broad-exception-caught
            log.warning("source %s failed: %s", name, type(e).__name__)
            reason = _reason(e)
            out.append(Outcome(name, None, reason, time.monotonic() - t0, dropped))
    return out
