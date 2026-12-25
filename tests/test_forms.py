"""One list of fields, drawn by the page macros and sent to the phone.

``tests/fixtures/phone/form.json`` is the exact form; the Swift package decodes the same file."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fieldkit import api, forms, pages

jinja2 = pytest.importorskip("jinja2")

FIXTURE = Path(__file__).parent / "fixtures" / "phone" / "form.json"
# What fieldkit-ios reads (Sources/FieldKit/ServerForm.swift): `Field.Kind`, and each `Keys`
# enum as the server spells it.
KINDS = {"text", "decimal", "check", "long", "choice"}
FORM_KEYS = {"title", "groups", "submit_label", "seen"}
GROUP_KEYS = {"title", "note", "fields"}
FIELD_KEYS = {"name", "label", "kind", "value", "placeholder", "help", "required", "choices"}

FIELDS = [
    forms.field("name", "Name", required=True, placeholder="A shop", maxlength=120),
    forms.field("limit", "Limit", "decimal", help="From 1 to 100.", required=True),
    forms.field("enabled", "Read this source", "check"),
    forms.field("notes", "Notes", "long"),
    forms.field(
        "section", "Section", "choice", choices=[("", "None"), ("kits", "Kits"), ("tools", "Tools")]
    ),
]
ROW = {
    "name": "Model Yard",
    "limit": 5,
    "enabled": 1,
    "notes": None,
    "section": "kits",
    "version": 7,
}

LOOP = """{% import "fieldkit_page.html" as p %}{% for f in fields %}
{%- if f.kind == "choice" %}{{ p.select(f.name, f.label, f.choices, row[f.name], help=f.help) }}
{%- elif f.kind == "check" %}{{ p.check(f.name, f.label, row[f.name], help=f.help) }}
{%- elif f.kind == "long" %}{{ p.textarea(f.name, f.label, row[f.name], help=f.help) }}
{%- else %}{{ p.text(f.name, f.label, row[f.name], required=f.required, help=f.help,
  placeholder=f.placeholder, maxlength=f.get("maxlength"), inputmode="decimal" if f.kind == "decimal" else "") }}
{%- endif %}{% endfor %}"""


def form():
    return forms.phone(FIELDS, ROW, ROW["version"], title=ROW["name"], submit="Apply")


@pytest.fixture
def client():
    app = FastAPI()
    api.errors(app)

    @app.put("/api/v1/sources/1")
    def change(body: dict):
        name = forms.typed(body, "name")
        if forms.typed(body, "seen") != "7":
            raise forms.stale(form())
        return {"name": name}

    return TestClient(app)


def test_the_phone_is_sent_the_form_it_decodes():
    sent = form()
    assert sent == json.loads(FIXTURE.read_text(encoding="utf-8"))
    (group,) = sent["groups"]
    assert set(sent) == FORM_KEYS and set(group) == GROUP_KEYS
    assert all(set(f) == FIELD_KEYS for f in group["fields"])
    assert {f["kind"] for f in group["fields"]} == KINDS == set(forms.KINDS)


def test_a_form_with_no_row_starts_empty_and_carries_no_version():
    sent = forms.phone(FIELDS)
    assert {f["value"] for f in sent["groups"][0]["fields"]} == {""}
    assert sent["seen"] is None and sent["submit_label"] == "Save" and sent["title"] is None


def test_a_kind_the_phone_does_not_know_is_refused_when_the_list_is_written():
    with pytest.raises(ValueError, match="link: kind must be one of text"):
        forms.field("link", "Link", "url")


def test_choices_are_kept_as_pairs_whatever_shape_they_are_listed_in():
    pairs = [("on", "On"), ("no", "No")]
    assert forms.field("x", "X", "choice", choices=pairs)["choices"] == pairs
    assert forms.field("x", "X", "choice", choices={"on": "On", "no": "No"})["choices"] == pairs
    assert forms.field("x", "X", "choice", choices=["on", "no"])["choices"] == [
        ("on", "on"),
        ("no", "no"),
    ]
    assert forms.field("x", "X", "choice", choices=[(1, "One"), 2])["choices"] == [
        ("1", "One"),
        ("2", "2"),
    ]


@pytest.mark.parametrize("choices", [[("a", "b", "c")], [None], [("a",)]])
def test_choices_of_another_shape_are_refused_by_the_field_s_name(choices):
    with pytest.raises(ValueError, match="section: choices are"):
        forms.field("section", "Section", "choice", choices=choices)


def test_the_page_macros_draw_the_same_list():
    env = jinja2.Environment(autoescape=True)
    pages.register(env, "okimono", [("shelf", "Shelf", "/")])
    html = env.from_string(LOOP).render(fields=FIELDS, row=ROW)
    assert 'name="name"' in html and 'value="Model Yard"' in html and 'maxlength="120"' in html
    assert 'maxlength=""' not in html  # a field with no limit writes no attribute
    assert 'name="limit"' in html and 'inputmode="decimal"' in html and "From 1 to 100." in html
    assert 'type="checkbox" name="enabled"' in html and " checked" in html
    assert '<textarea class="input" id="fk-notes" name="notes"' in html
    assert '<option value="kits" selected>Kits</option>' in html
    assert '<option value="">None</option>' in html  # the page keeps the choice the phone words


def test_a_sent_field_is_read_as_text(client):
    assert client.put("/api/v1/sources/1", json={"name": " Yard ", "seen": "7"}).json() == {
        "name": "Yard"
    }
    assert client.put("/api/v1/sources/1", json={"seen": "7"}).json() == {"name": ""}


@pytest.mark.parametrize("body", ['{"name": "\\ud83d", "seen": "7"}', '{"name": 5, "seen": "7"}'])
def test_text_that_cannot_be_stored_is_refused_in_words(client, body):
    answer = client.put(
        "/api/v1/sources/1", content=body, headers={"Content-Type": "application/json"}
    )
    assert answer.status_code == 422
    assert answer.json() == {"error": 'Send "name" as text.', "field": "name"}


def test_a_stale_write_is_answered_with_the_form_drawn_again(client):
    answer = client.put("/api/v1/sources/1", json={"name": "Yard", "seen": "6"})
    assert answer.status_code == 409
    assert answer.json() == {"error": forms.STALE, "current": "7", "form": form()}
    assert forms.stale(form(), "Newer text is saved.").error == "Newer text is saved."
