"""HTML byte budget shared with Loops, which vendors this file and the Jinja template."""

from __future__ import annotations

from typing import Any

CLIPPED = 102_000  # bytes of HTML before Gmail may hide the rest


def render(
    template: Any,
    limit: int = CLIPPED,
    /,
    *,
    count: int,
    d: dict[str, Any],
    edition: str = "",
    **context: Any,
) -> str:
    """Render the full or compact template, preserving the source template's context."""

    def draw(**options: Any) -> str:
        palette = {**d, **options}
        return str(template.render(d=palette, count=count, edition=edition, **context))

    html = draw()
    if len(html.encode("utf-8")) <= limit:
        return html
    # Repeated links and descriptions can go. The caller's choice of what to announce cannot.
    compact = {"compact": True, "count": count, "edition": edition}
    html = draw(**compact)
    if len(html.encode("utf-8")) > limit and not edition:
        # A mutable 'latest' page is no substitute for the last items in this message.
        return draw(**compact, clipped=True)
    return html
