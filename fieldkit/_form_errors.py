"""Browser form failures and the page paths that may receive HTML errors."""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping

Target = tuple[str, str] | Callable[[Any], tuple[str, str]]

# A page of this app only: a correction button never leaves the site.
LOCAL = re.compile(r"/(?![/\\])[^\s]*")


# Paths whose 404 stays the framework's answer, whoever asks: the JSON API, the probes, the
# shared files.
_NOT_PAGES = ("/api", "/health", "/metrics", "/design", "/static")


def _local_path(request: Any) -> str:
    path: str = request.scope["path"]
    root: str = request.scope.get("root_path", "").rstrip("/")
    if root and (path == root or path.startswith(root + "/")):
        path = path[len(root) :]
    return path


def page_path(request: Any) -> bool:
    path = _local_path(request)
    return not any(path == p or path.startswith(p + "/") for p in _NOT_PAGES)


_FORM_ERRORS = {
    400: ("Could not read the form", "Check the details and choose the file again if needed."),
    409: ("This has changed", "Open the latest version and check your changes before saving."),
    413: ("The upload is too large", "Choose a smaller file and try again."),
    422: ("Check the form", "Fill in the required fields and choose the file again if needed."),
}


def browser_form(request: Any) -> bool:
    """A POST to a page whose client explicitly accepts HTML."""
    if request.scope.get("method") != "POST" or not page_path(request):
        return False
    for offer in ",".join(request.headers.getlist("accept")).lower().split(","):
        media, *params = (item.strip() for item in offer.split(";"))
        if media == "text/html" and not any(re.fullmatch(r"q=0(?:[.]0*)?", p) for p in params):
            return True
    return False


def not_found(detail: str = "", action: str = "", path: str = "") -> Any:
    """A 404 for a route to raise when an item is missing: ``raise pages.not_found("No cel has
    that number.", "Open the Catalogue", "/catalogue")``. On the shared page (``errors``) the
    button reads ``action`` and goes to ``path``, a page of this app; any other path (another
    site, ``//host``) keeps the button home. Other clients get the framework's answer with
    ``detail``. Needs the ``web`` extra."""
    from fastapi import HTTPException  # pylint: disable=import-outside-toplevel

    exc = HTTPException(404, detail or None)
    exc.fk_button = (action, path)  # type: ignore[attr-defined]
    return exc


def _target(request: Any, forms: Mapping[str, Target]) -> tuple[str, str] | None:
    # A route mounted with include_router can have a different public prefix.
    scope = request.scope
    effective = scope.get("fastapi", {}).get("effective_route_context")
    route = getattr(effective or scope.get("route"), "path", None)
    target = forms.get(_local_path(request)) or forms.get(route or "")
    if not callable(target):
        return target
    try:
        label, path = target(request)
        if label and LOCAL.fullmatch(path):
            return label, path
    except (KeyError, TypeError, ValueError):
        # Malformed route parameters must not turn a correction into a 500.
        pass
    return "Back home", "/"


def install(app: Any, templates: Any, version: str, forms: Mapping[str, Target]) -> None:
    """Only the configured forms. Keep the API and any more specific handlers intact."""
    # pylint: disable=import-outside-toplevel
    from fastapi.exception_handlers import (
        http_exception_handler,
        request_validation_exception_handler,
    )
    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException

    from .api import _answer

    for target in forms.values():
        if callable(target):
            continue
        label, back = target
        if not label or not LOCAL.fullmatch(back):
            raise ValueError("A form error needs a label and a local return path")

    def wrap(handler: Any) -> Any:
        async def answer(request: Any, exc: Any) -> Any:
            status = getattr(exc, "status_code", 422)
            if status in _FORM_ERRORS and browser_form(request) and (go := _target(request, forms)):
                heading, text = _FORM_ERRORS[status]
                action, path = go
                context = {
                    "heading": heading,
                    "text": text,
                    "action": action,
                    "path": path,
                    "version": version,
                }
                return templates.TemplateResponse(
                    request,
                    "fieldkit_error.html",
                    context,
                    status_code=status,
                    headers={
                        key: value
                        for key, value in (getattr(exc, "headers", None) or {}).items()
                        if not key.lower().startswith("content-")
                        and key.lower() not in ("transfer-encoding", "etag", "last-modified")
                    },
                )
            return await _answer(handler, request, exc)

        return answer

    for key, default in (
        (HTTPException, http_exception_handler),
        (RequestValidationError, request_validation_exception_handler),
    ):
        handler = base = app.exception_handlers.get(key, default)
        while hasattr(base, "fk_was"):
            base = base.fk_was
        if base is default:
            app.add_exception_handler(key, wrap(handler))
