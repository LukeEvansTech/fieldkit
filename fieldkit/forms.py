"""One list of form fields for an app's page and its phone app. The app lists the fields once;
its template loops over the list with the page macros, and ``phone`` turns the same list into
the form the phone draws. Needs the ``web`` extra.

    FIELDS = [
        forms.field("name", "Name", required=True),
        forms.field("section", "Section", "choice", choices=SECTIONS),
        forms.field("enabled", "Read this source", "check"),
    ]

    @app.put("/api/v1/sources/{source_id}")
    def change(source_id: int, body: dict):
        name = forms.typed(body, "name")
        if store.change(db, source_id, forms.typed(body, "seen"), name) == "stale":
            row = store.get(db, source_id)
            raise forms.stale(forms.phone(FIELDS, row, row["version"], title=row["name"]))

The rules of a field (a limit, a pattern) stay in the app: the phone checks nothing but
``required``, and the write refuses the rest with a 422 that names the ``field``.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from . import api

# The phone's words for a field (``ServerForm.Field.Kind``); one it does not know it draws as text.
KINDS = ("text", "decimal", "check", "long", "choice")
STALE = "This has changed since it was loaded. Check it and save again."


def field(  # pylint: disable=too-many-arguments
    name: str,
    label: str,
    kind: str = "text",
    *,
    help: str = "",  # pylint: disable=redefined-builtin  # the phone's key and the macros' word
    placeholder: str = "",
    required: bool = False,
    choices: Iterable[tuple[Any, Any] | str] | Mapping[Any, Any] = (),
    **more: Any,
) -> dict[str, Any]:
    """One field, as the template and ``phone`` read it. ``kind`` is one of ``KINDS``;
    ``choices`` are (value, label) pairs, plain values or a dictionary of value to label, and
    are kept as pairs, as the ``select`` macro takes them. ``more`` is for the
    page alone (``type="url"``, ``rows=2``, ``maxlength=120``) and is never sent to the phone."""
    if kind not in KINDS:
        raise ValueError(f"{name}: kind must be one of {', '.join(KINDS)}")
    return {
        **more,
        "name": name,
        "label": label,
        "kind": kind,
        "help": help,
        "placeholder": placeholder,
        "required": required,
        "choices": [_pair(name, c) for c in _items(choices)],
    }


def _items(choices: Any) -> Iterable[Any]:
    return choices.items() if isinstance(choices, Mapping) else choices


def _pair(name: str, choice: Any) -> tuple[str, str]:
    if isinstance(choice, (str, int, float)):  # a plain value is its own label, as for select
        return str(choice), str(choice)
    try:
        value, text = choice
    except (TypeError, ValueError):
        raise ValueError(f"{name}: choices are (value, label) pairs or plain values") from None
    return str(value), str(text)


def _value(kind: str, value: Any) -> str:
    if kind == "check":
        return "on" if value else ""
    return "" if value is None else str(value)


def phone(  # pylint: disable=too-many-arguments
    fields: Iterable[Mapping[str, Any]],
    values: Mapping[str, Any] | None = None,
    seen: Any = None,
    *,
    title: str | None = None,
    submit: str = "Save",
    note: str | None = None,
) -> dict[str, Any]:
    """The form as the phone draws it (fieldkit-ios ``ServerForm``), as one group. ``values``
    is the row the form is filled from (anything read by field name), or nothing for a form
    that starts empty; ``seen`` is the row's version, which the phone sends back with the write.
    A check is ticked when its value is true."""
    return {
        "title": title,
        "groups": [
            {
                "title": None,
                "note": note,
                "fields": [
                    {
                        "name": f["name"],
                        "label": f["label"],
                        "kind": f["kind"],
                        "value": _value(f["kind"], None if values is None else values[f["name"]]),
                        "placeholder": f["placeholder"] or None,
                        "help": f["help"] or None,
                        "required": f["required"],
                        # the phone offers "None" itself for a choice that may be left unpicked
                        "choices": [{"value": v, "label": t} for v, t in f["choices"] if v],
                    }
                    for f in fields
                ],
            }
        ],
        "submit_label": submit,
        "seen": None if seen is None else str(seen),
    }


def typed(body: Mapping[str, Any], name: str) -> str:
    """One field of a sent form, stripped; the phone leaves out a field that is empty, so a
    missing one is ``""``. Anything that is not storable text is a 422 naming the field."""
    value = body.get(name, "")
    try:
        value.encode()  # half of a surrogate pair is no text, and SQLite refuses to store it
    except (AttributeError, UnicodeEncodeError):
        raise api.Problem(422, f'Send "{name}" as text.', field=name) from None
    return str(value).strip()


def stale(form: Mapping[str, Any], error: str = STALE) -> api.Problem:
    """The refusal of a stale write, to raise once the write has found it (as for
    ``api.check_seen``): 409 with ``current`` and the form drawn again from the newest row, which
    the phone shows in place of the one it had, keeping what was typed."""
    return api.Problem(409, error, current=form["seen"], form=form)
