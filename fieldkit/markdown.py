"""Text the app did not write, as blocks, and those blocks as HTML or as the phone's JSON.
This is a security boundary: the text may come from a model that read outside mail and web
pages, or from another site, so nothing in it is trusted.

Only a small subset of Markdown is read: headings, paragraphs, lists, bold, italics, inline
code, code blocks and tables. Everything else stays as the characters that were written: a
Markdown link or an image is shown as its source text, never as ``<img>`` or a link with words
of its own, and HTML in the text is escaped. ``html`` builds every tag itself from a fixed
list and escapes every piece of the text, so no markup of the text's own can reach the page.

The one link written is for a bare ``https://`` address (``linked``): its words are the address
itself, so what is clicked is what is read. ``marked`` is that for plain text sent to the
phone beside the original: its lines joined by ``<br>``, or nothing when no address is in it.

``blocks(text)`` parses; ``html(blocks)`` (or ``render(text)``) is for a page; ``plain(blocks)``
is the same list for the phone, which draws that shape itself. ``excerpt(text)`` is the
start of a text as one line of plain words, for a list row. A plain notes file (``## ``
headings, ``- `` lines, paragraphs) is the same subset.

``foreign(text)`` is for Markdown typed on another site, before ``blocks`` or ``render``:
``[words](address)`` becomes ``words (address)`` and an escape (``\\-``) loses its backslash.
An app calls it itself: without it, both stay as typed.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # markupsafe comes with the web extra; reading and ``plain`` need none of it
    from markupsafe import Markup

Span = tuple[str, str]  # (style, text): style is "", "bold", "italic" or "code"

_FENCE = re.compile(r"\s{0,3}(```+|~~~+)")
_HEADING = re.compile(r"\s{0,3}(#{1,6})\s+(.*)$")
_ITEM = re.compile(r"\s*(?:([-*+])|(\d{1,9})[.)])\s+(.*)$")
_RULE = re.compile(r"\s*([-*_])(?:\s*\1){2,}\s*$")
# Matched against the line with its spaces taken out: with them in, it backtracks badly.
_DIVIDER = re.compile(r"\|?:?-+:?(?:\|:?-+:?)*\|?$")
# Asterisks only: an underscore is far more often part of a name (max_age_s) than emphasis.
# One to three backticks open inline code: an unbounded run backtracks badly on a long one.
_INLINE = re.compile(r"(`{1,3})([^`\n]+)\1|\*\*([^*\n]+)\*\*|\*([^*\s][^*\n]*)\*")
_TAGS = {"bold": "strong", "italic": "em", "code": "code"}
# https only, a plain ASCII host with no user part, so the address shown is where the link goes.
# The host is matched whole (atomic) and must end where an address can end, so a name this
# does not accept (non-ASCII, a user part) is no link at all, never a link to its first part.
_URL = re.compile(
    r"https://(?>[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?)(?:\.(?=[:/?#]))?(?>(?::[0-9]{1,5})?)"
    # Then a path, or nothing but closing punctuation up to a space or the end of the text.
    r"(?:[/?#](?:(?!\)(?:~~)?!?\[|\]\()[^\s<>\"`])*|(?=(?:[.,;:!?)\]}*'\"`<>\u201d\u2019\u00bb]|\)~~)*(?:\s|$)))"
)
_TRAIL = ".,;:!?)]}*'\u201d\u2019\u00bb"
# Characters that reorder or hide text: with one anywhere in a text, nothing in it is a link.
_HIDDEN = re.compile("[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\u00ad]")
_PAIRS = {")": "(", "]": "["}
# ``foreign`` writes an escaped mark as its private-use twin, which no rule here reads as a
# mark; ``spans`` and a code block put the mark back once the text is split.
_GUARD = 0xE000
_TYPED = {_GUARD + n: n for n in range(0x21, 0x7F)}
_ESCAPED = re.compile(r"(`{1,3})[^`\n]+\1|\\([!-/:-@\[-`{-~])")  # code, or an escaped mark
_FOREIGN = re.compile(
    r"(`{1,3})[^`\n]+\1"  # inline code as ``spans`` reads it: left as typed
    # A link with words (an image is not one, an escaped ``\\!`` is no image mark), its
    # address with one level of brackets, then a title: a quoted one may hold a bracket.
    r"|(?<!(?<!\\)!)\[(?P<words>(?:\\.|[^\[\]\\\n])++)\]"
    r"\((?P<to>[^()\s]++(?:\([^()\s]*+\)[^()\s]*+)*+)"
    r"(?:[ \t]++(?:\"[^\"\n]{0,300}+\"|'[^'\n]{0,300}+'|[^)\n]{0,300}+))?\)"
    r"|\\(?P<mark>[!-/:-@\[-`{-~])"
)
# What ``blocks`` would read as a heading, a list item or a fence at the start of a line.
_BLOCK = re.compile(r"\s*(?:(?:#{1,6}|[-*+]|\d{1,9}[.)])\s|```|~~~)")
_ENDS = re.compile(rf"[{re.escape(_TRAIL)}]*(?:\s|$)")
MAX_BLOCKS = 2000  # far past any real text; this only bounds a hostile one
# A short row is padded to its header's width, so a few bytes could ask for millions of cells.
MAX_COLUMNS, MAX_CELLS = 50, 20000  # a table's width, and the cells of all tables in one text


def spans(text: str) -> list[Span]:
    """One line of text as styled pieces. Styles do not nest: what is inside one is plain."""
    out: list[Span] = []
    at = 0
    for m in _INLINE.finditer(text):
        if m.start() > at:
            out.append(("", text[at : m.start()]))
        _, code, bold, italic = m.groups()
        if code is not None:
            out.append(("code", code))
        elif bold is not None:
            out.append(("bold", bold))
        else:
            out.append(("italic", italic))
        at = m.end()
    if at < len(text):
        out.append(("", text[at:]))
    return [(style, piece.translate(_TYPED)) for style, piece in out]


def _plain_host(host: str) -> bool:
    """False for a host a browser would read as a number and rewrite (192.0.2.010, 0x7f.1):
    the address shown would not be where the link goes. A plain dotted quad is fine."""
    parts = host.rstrip(".").split(".")
    if not parts[-1][:1].isdigit():
        return True
    return len(parts) == 4 and all(
        p.isdigit() and len(p) < 4 and str(int(p)) == p and int(p) < 256 for p in parts
    )


def _opens(line: str) -> re.Match[str] | None:
    """The match for a line that opens a code fence. Backticks again after a backtick fence
    are inline code (```x```), not an opening; a tilde fence may be followed by anything."""
    fence = _FENCE.match(line)
    if fence and fence.group(1)[0] == "`" and "`" in line[fence.end() :]:
        return None
    return fence


def _closes(line: str, mark: str) -> bool:
    s = line.strip()
    return len(s) >= len(mark) and not s.strip(mark[0])


def _title(text: str) -> str:
    """A heading's words without a closing run of hashes; "C#" keeps its own. Done by hand:
    a pattern for it backtracks badly on a long run of spaces."""
    text = text.rstrip()
    bare = text.rstrip("#")
    return bare.rstrip() if bare != text and (not bare or bare[-1].isspace()) else text


def _cells(line: str) -> list[str]:
    line = line.strip()
    line = line[1:] if line.startswith("|") else line
    line = line[:-1] if line.endswith("|") and not line.endswith("\\|") else line
    # A pipe written \\| is the cell's own character, not the end of the cell.
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]


def blocks(text: str) -> list[dict[str, Any]]:
    """The text as a list of blocks, each ``{"type": ...}`` with ``spans`` (heading, paragraph),
    ``items`` (list: one list of spans per item), ``text`` (code) or ``header`` and ``rows``
    (table: lists of cells, each a list of spans). Never raises on any text."""
    # str(): text already marked safe for a page (Markup) is not trusted here either.
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[dict[str, Any]] = []
    para: list[str] = []

    def flush() -> None:
        if para:
            out.append({"type": "paragraph", "spans": spans(" ".join(para))})
            para.clear()

    i, room = 0, MAX_CELLS
    while i < len(lines) and len(out) < MAX_BLOCKS:
        line = lines[i]
        fence = _opens(line)
        if fence:
            flush()
            mark = fence.group(1)
            body = []
            i += 1
            # A fence that is never closed runs to the end: the rest is code, not markup.
            # It closes on a line of the same mark alone, at least as long as the opener.
            while i < len(lines) and not _closes(lines[i], mark):
                body.append(lines[i])
                i += 1
            out.append({"type": "code", "text": "\n".join(body).translate(_TYPED)})
            i += 1
            continue
        if not line.strip() or _RULE.match(line):
            flush()
            i += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            out.append(
                {"type": "heading", "level": level, "spans": spans(_title(heading.group(2)))}
            )
            i += 1
            continue
        if (
            room > 0  # past the cell budget a table is left as its text
            and "|" in line
            and i + 1 < len(lines)
            and _DIVIDER.match("".join(lines[i + 1].split()))
            and len(_cells(lines[i + 1])) == len(_cells(line))  # a rule under text is no table
        ):
            flush()
            columns = _cells(line)
            header = columns[: min(MAX_COLUMNS, room)]
            omitted = len(columns) > len(header)
            room = max(0, room - len(header))
            rows = []
            i += 2
            while (
                i < len(lines)
                and "|" in lines[i]
                and lines[i].strip()
                and not _HEADING.match(lines[i])  # a heading or a fence ends the table
                and not _opens(lines[i])
                and not _ITEM.match(lines[i])
            ):
                # Every row has the header's width, so a cell never lands under no heading.
                if room >= len(header):  # past the budget a row is read and left out
                    room -= len(header)
                    cells = (_cells(lines[i])[: len(header)] + [""] * len(header))[: len(header)]
                    rows.append([spans(c) for c in cells])
                else:
                    omitted = True
                i += 1
            out.append({"type": "table", "header": [spans(c) for c in header], "rows": rows})
            if omitted:
                notice = "This table exceeded the display limit. Some columns or rows are missing."
                if len(out) >= MAX_BLOCKS:
                    # Even at the block limit the notice must remain visible.
                    out = out[: MAX_BLOCKS - 1]
                out.append({"type": "paragraph", "spans": spans(notice)})
            continue
        item = _ITEM.match(line)
        if item:
            flush()
            ordered = item.group(1) is None
            items: list[list[str]] = []  # each item as its lines, joined once
            while i < len(lines) and lines[i].strip() and not _opens(lines[i]):
                more = _ITEM.match(lines[i])
                if more and (more.group(1) is None) != ordered:
                    break  # a numbered list after a bulleted one is a list of its own
                if more:
                    items.append([more.group(3).strip()])
                elif lines[i].startswith((" ", "\t")):  # a wrapped line of the item above
                    items[-1].append(lines[i].strip())
                else:
                    break
                i += 1
            found = {
                "type": "list",
                "ordered": ordered,
                "items": [spans(" ".join(t)) for t in items],
            }
            # A list split by blank lines keeps its numbers: "2." after a gap is item 2, not 1.
            if ordered and int(item.group(2)) != 1:
                found["start"] = int(item.group(2))
            out.append(found)
            continue
        para.append(line.strip())
        i += 1
    flush()
    return out[:MAX_BLOCKS]


def _text(pieces: list[Span]) -> str:
    return "".join(text for _, text in pieces)


def plain(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The blocks as a phone reads them: ``type`` plus ``text``, ``items`` or ``header`` and
    ``rows`` as plain strings, so no client ever parses Markdown. A numbered list that does
    not begin at 1 (one split by blank lines) carries ``start``, its first number."""
    out: list[dict[str, Any]] = []
    for b in found:
        kind = b["type"]
        if kind == "heading":
            out.append({"type": kind, "level": b["level"], "text": _text(b["spans"])})
        elif kind == "paragraph":
            out.append({"type": kind, "text": _text(b["spans"])})
        elif kind == "list":
            items = [_text(i) for i in b["items"]]
            row = {"type": kind, "ordered": b["ordered"], "items": items}
            out.append({**row, "start": int(b["start"])} if "start" in b else row)
        elif kind == "code":
            out.append({"type": kind, "text": b["text"]})
        else:
            out.append(
                {
                    "type": kind,
                    "header": [_text(c) for c in b["header"]],
                    "rows": [[_text(c) for c in row] for row in b["rows"]],
                }
            )
    return out


def _kept(code: str) -> str:
    """Code with every mark in it escaped, so the rules after leave its characters alone."""
    return re.sub(r"([!-/:-@\[-`{-~])", r"\\\1", code)


def _fenced(m: re.Match[str]) -> str:
    # A word joiner opens each line (taken off with the hidden characters at the end): no
    # heading, quote or bullet rule then reads a line of code as one of its own.
    code = re.sub(r"\n[ \t>]*", "\n", m[3]) if ">" in m[1] else m[3]  # a quoted block
    return _kept(code).replace("\n", "\n\u2060")


def _address(m: re.Match[str]) -> str:
    inside = m[0].rstrip("*_~")  # marks at its end close emphasis around it
    return _kept(inside) + m[0][len(inside) :]


# Marks taken off a preview, in this order: code first has its marks escaped, so the rules after
# it leave them, and escapes go last, so a typed star stays one.
_MARKS: list[tuple[re.Pattern[str], Any]] = [
    (re.compile(pattern, re.M), to)
    for pattern, to in (
        (  # a fenced block is its lines, to its closing fence or the end of the text
            r"^([ \t>]*)(`{3,}|~{3,})[^`\n]*$((?:\n(?![ \t>]*\2[`~]*[ \t]*$)[^\n]*)*)"
            r"(?:\n[ \t>]*\2[`~]*[ \t]*$)?",
            _fenced,
        ),
        (r"^[ \t]*(?:>[ \t]*)+", ""),  # quote signs
        # A rule and a table's divider are no words at all.
        (r"^[ \t]*(?:(?:[-*_][ \t]*){3,}|[|:\- \t]+)$", ""),
        (r"^[ \t]*#{1,6}[ \t]+", ""),
        (r"^[ \t]*(?:\\?-|[*+])[ \t]+", "\u2022 "),
        (r"(?<![`\\])(`+)(?!`)([^\n]+?)(?<!`)\1(?!`)", lambda m: _kept(m[2])),
        (  # a link or an image is its words: a preview is never clicked, so no address
            r"(?<!\\)!?\[((?:\\.|[^\[\]\\\n])*)\]"
            r"\([^()\s]+(?:\([^()\s]*\)[^()\s]*)*(?: [^)\n]*)?\)",
            r"\1",
        ),
        (r"(?<![\w\\])https?://[^\s<>]+", _address),  # a bare address is shown as typed
        (r"(?<!\\)(\*\*|~~)(?=[^\s~])([^\n]*?[^\s\\])\1", r"\2"),  # strong before emphasis
        (r"(?<!\\)(\*{1,3}|~~)(?=[^\s*~])([^\n]*?[^\s\\])\1", r"\2"),
        (r"(?<!\\)(\*{1,3})(?=[^\s*])([^*\n]*[^\s*\\])\1", r"\2"),  # one inside another
        (r"(?<![\w\\])(_{1,3})(?=[^\s_])([^\n]*?[^\s\\])\1(?!\w)", r"\2"),
        (r"\\([!-/:-@\[-`{-~])", r"\1"),
    )
]


def excerpt(text: str | None, limit: int = 200) -> str:
    """The start of a Markdown text as one run of plain words, for a list row: marks, escapes,
    link addresses, quote and heading signs are taken off, a bullet is "\u2022" and code (in
    backticks or a fence) keeps its characters. Cut to ``limit`` characters with "\u2026" after
    them, which is there only when words were left out; "" when there are no words. Plain
    text, not HTML: a page still escapes it (a template does)."""
    text = str(text or "")
    # Far more than a preview needs, however much of the text is marks, yet never so much
    # that one long line of them is slow: the emphasis rules are quadratic on a line.
    read = min(limit * 10, limit + 4000)
    out = text[:read]
    for pattern, to in _MARKS:
        out = pattern.sub(to, out)
    out = " ".join(_HIDDEN.sub("", out).split())
    # shortcut: the text past ``read`` counts as words when it is not blank, marks or not
    cut = len(out) > limit or bool(out and text[read:].strip())
    return out[:limit] + "\u2026" if cut else out


def _guarded(m: re.Match[str]) -> str:
    return chr(_GUARD + ord(m[2])) if m[2] else m[0]  # code is left as typed


def _reworded(m: re.Match[str]) -> str:
    if m["mark"]:
        return chr(_GUARD + ord(m["mark"]))
    if m["words"] is None:  # code
        return m[0]
    said, to = (_ESCAPED.sub(_guarded, m[k]) for k in ("words", "to"))
    if not m.string[: m.start()].strip() and _BLOCK.match(said):
        # Words that open a line must not open a heading, list or fence once the "[" is gone.
        at = len(said) - len(said.lstrip())
        said = said[:at] + chr(_GUARD + ord(said[at])) + said[at + 1 :]
    out = to if said.translate(_TYPED) == to.translate(_TYPED) else f"{said} ({to})"
    # ``render`` ends an address at a space or closing punctuation: anything else directly
    # after it ("[1](a)[2](b)") would be read as part of it.
    return out if _ENDS.match(m.string, m.end()) else out + " "


def foreign(text: str | None) -> str:
    """Markdown typed on another site, for ``blocks`` or ``render`` alone (the result is not
    for a page or for ``excerpt``, which reads the original). ``[words](address)`` becomes
    ``words (address)``: the address stays in sight and is still the only thing linked. An
    escaped mark (``\\-``, ``\\*``) loses its backslash and stays a character: it opens no
    list, emphasis or code. Code, inline or fenced, and an image are left as typed. Text typed
    straight after a link is set off by a space, so it is no part of the address."""
    out, mark = [], ""
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if mark:  # inside a fence, found as ``blocks`` finds it
            mark = "" if _closes(line, mark) else mark
        elif fence := _opens(line):
            mark = fence.group(1)
        else:
            line = _FOREIGN.sub(_reworded, line)
        out.append(line)
    return "\n".join(out)


def linked(text: str | None, more: bool = False, after: bool = False) -> Markup:
    """The text escaped, each bare ``https://`` address in it a link whose words are that
    address. The link opens in a new tab and tells the site nothing about this page. With
    ``more`` (styled text follows directly), an address with no space after it is left as
    text: it may continue there, and a link must never stop part way through one."""
    from markupsafe import Markup, escape  # pylint: disable=import-outside-toplevel

    text = str(text or "")  # as in blocks: nothing arrives trusted
    if _HIDDEN.search(text):
        return escape(text)
    out = []  # joined once at the end: adding to a string each time is slow on a long text
    at = 0
    # Where the first and last spaces are (-1: none), found once however many addresses follow.
    gaps = [m.start() for m in re.finditer(r"\s", text)] if more or after else []
    first, last = (gaps[0], gaps[-1]) if gaps else (-1, -1)
    for m in _URL.finditer(text):
        url = m.group()
        # Punctuation after the address is not part of it; a bracket closing one inside it is.
        spare = {c: url.count(c) - url.count(o) for c, o in _PAIRS.items()}
        end = len(url)
        while True:
            if url[end - 1] in _TRAIL and spare.get(url[end - 1], 1) > 0:
                if url[end - 1] in spare:
                    spare[url[end - 1]] -= 1
                end -= 1
            # ~~ after a ) that closes no ( is a strike around a link, ~~[x](https://…)~~: that
            # ) already ends the address, so the tildes cannot be part of it.
            elif url.endswith(")~~", 0, end) and spare[")"] > 0:
                end -= 2
            else:
                break
        url = url[:end]
        port = re.match(r"https://[^/?#:]*:([0-9]+)", url)
        if port and int(port.group(1)) > 65535:  # no browser opens it
            continue
        if not _plain_host(re.match(r"https://([^/?#:]*)", url)[1]):  # type: ignore[index]
            continue
        # Styled text follows this piece: without a space in between, it reads as part of
        # the address, so the address is left as text.
        if more and last < m.start() + end:
            continue
        # The same on the other side: styled text just before it may be the address's start.
        if after and not 0 <= first < m.start():
            continue
        # An address glued to the end of a word (xhttps://, user@https://) is left as text.
        if m.start() and (text[m.start() - 1].isalnum() or text[m.start() - 1] in "@/"):
            continue
        out.append(escape(text[at : m.start()]))
        out.append(
            Markup(
                '<a href="{0}" dir="ltr" target="_blank" rel="noopener noreferrer">{0}</a>'
            ).format(url)
        )
        at = m.start() + len(url)
    return Markup().join([*out, escape(text[at:])])


def marked(text: str | None) -> Markup | None:
    """Plain text for the phone with its addresses marked: ``linked(text)``, its line breaks
    ``<br>``, or None when no address in it was linked. For a ``*_html`` field sent only when
    there is something to press; the original text is always sent beside it."""
    from markupsafe import Markup  # pylint: disable=import-outside-toplevel

    out = linked(text)
    # Every "<" of the text is escaped, so "<a " can only be a link written by ``linked``.
    return Markup("<br>").join(out.splitlines()) if "<a " in out else None


def _inline(pieces: list[Span]) -> Markup:
    from markupsafe import Markup, escape  # pylint: disable=import-outside-toplevel

    # A hidden or reordering character anywhere in the run, styled pieces included: no links.
    hidden = any(_HIDDEN.search(text) for _, text in pieces)
    out = []
    for n, (style, text) in enumerate(pieces):
        text = str(text)  # blocks handed straight to html are no more trusted than text
        tag = _TAGS.get(style)
        more = n + 1 < len(pieces)
        if tag:
            out.append(Markup(f"<{tag}>{{}}</{tag}>").format(text))
        else:
            out.append(escape(text) if hidden else linked(text, more, n > 0))
    return Markup().join(out)


def html(found: list[dict[str, Any]]) -> Markup:
    """The blocks as HTML for a ``.prose`` box. Every tag is written here; every piece of the
    text goes through ``escape``. Headings start at h3: the page owns h1 and h2."""
    from markupsafe import Markup  # pylint: disable=import-outside-toplevel

    out = []  # joined once: adding to a string per block copies it each time
    for b in found:
        kind = b["type"]
        if kind == "heading":
            tag = "h3" if b["level"] <= 2 else "h4"
            out.append(Markup(f"<{tag}>{{}}</{tag}>").format(_inline(b["spans"])))
        elif kind == "paragraph":
            out.append(Markup("<p>{}</p>").format(_inline(b["spans"])))
        elif kind == "list":
            tag = "ol" if b["ordered"] else "ul"
            rows = Markup().join(Markup("<li>{}</li>").format(_inline(i)) for i in b["items"])
            start = Markup(' start="{}"').format(int(b["start"])) if "start" in b else ""
            out.append(Markup(f"<{tag}{{}}>{{}}</{tag}>").format(start, rows))
        elif kind == "code":
            out.append(Markup("<pre><code>{}</code></pre>").format(str(b["text"])))
        else:
            # A label is repeated on every row, so a long heading is cut for it.
            heads = [_text(c)[:80] for c in b["header"]]
            head = Markup().join(Markup("<th>{}</th>").format(_inline(c)) for c in b["header"])
            body = []
            for row in b["rows"]:
                cells = Markup()
                for n, cell in enumerate(row):
                    # data-label names the cell when the table restacks on a phone.
                    label = Markup(' data-label="{}"').format(heads[n]) if n else Markup()
                    cells += Markup("<td{}>{}</td>").format(label, _inline(cell))
                body.append(Markup("<tr>{}</tr>").format(cells))
            out.append(
                Markup(
                    '<div class="scroll" tabindex="0" role="region" aria-label="Table">'
                    "<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>"
                ).format(head, Markup().join(body))
            )
    return Markup().join(out)


def render(text: str) -> Markup:
    return html(blocks(text))
