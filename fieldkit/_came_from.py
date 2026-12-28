"""The filters of the page a form was sent from. Public as ``pages.came_from``."""

from __future__ import annotations

from typing import Any, Iterable
from urllib.parse import parse_qsl, urlsplit

MAX_FILTER = 100  # characters of one filter: the most an app's search box allows


def came_from(request: Any, path: str, names: Iterable[str]) -> dict[str, str]:
    """The filters in the address of the page a form was sent from, in the order of ``names``.

    For the words typed into a live search after the page was drawn: the script puts them in the
    address alone, so no form on the page holds them. ``pages.list_filters`` reads this request's
    own address; this reads its ``Referer``, and only when that is ``path`` on this app: http or
    https, and the host and port of the request's own ``Host`` (``guard.same_origin``'s rule:
    ``X-Forwarded-Host`` is not trusted, and the outside scheme cannot be known). Anything else
    is ``{}``, as is a named filter given twice or longer than ``MAX_FILTER``. It never raises.

    The header is never a destination. Build the link from the app's own path, with
    ``pages.href(path, pages.came_from(request, path, names))``: a false header can change only
    the values of the filters named, never where the app redirects."""
    try:
        page = urlsplit(request.headers.get("referer", ""))
        given = parse_qsl(page.query, keep_blank_values=True)
    except ValueError:  # not an address at all
        return {}
    if page.scheme not in ("http", "https") or page.path != path:
        return {}
    if not page.netloc or page.netloc != request.headers.get("host"):
        return {}
    names = list(names)
    pairs = [(k, v) for k, v in given if k in names]
    found = dict(pairs)
    if len(found) < len(pairs) or any(len(v) > MAX_FILTER for v in found.values()):
        return {}
    return {k: found[k] for k in names if k in found}
