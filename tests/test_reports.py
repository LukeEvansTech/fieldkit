"""Reports: each section's shape as it is sent, the phone's route and the shared page.

``tests/fixtures/phone/reports.json`` is the route's exact answer, for the phone's decoder to be held to.
"""

import datetime as dt
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from fieldkit import chart, pages, reports
from markupsafe import Markup

FIXTURE = Path(__file__).parent / "fixtures" / "phone" / "reports.json"
NOW = dt.date(2026, 12, 1)
UTC = dt.timezone.utc
GRADED = [
    ("2026-11-20", 12.5, "Example card, Set A"),
    (dt.date(2026, 11, 25), 10),
    (dt.datetime(2026, 11, 28, 8, 30, tzinfo=dt.timezone(dt.timedelta(hours=1))), 11),
]
HOSTILE = '<script>alert("x")</script>'
ESCAPED = "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;"


def sections():
    """One of each kind and an empty one, as an app's ``build`` returns them."""
    return [
        reports.stats(
            "Sets",
            [("Sets completed", "3 of 21", "14% of those started", "ok"), ("Cards held", 1234)],
            note="Sets with at least one card held.",
        ),
        reports.bars(
            "Listings per agent", [("Example Estates", 42), ("Placeholder Homes", 21, "", "warn")]
        ),
        reports.trend(
            "Price trend",
            {"Graded 10": GRADED, "Raw": []},
            money="$",
            now=NOW,
            what="Median sold price",
            noun="sale",
            empty="No sales yet.",
        ),
        reports.table(
            "Largest cuts",
            ["Home", "Was", "Now", "Cut"],
            [("Mill House", "£650,000", "£595,000", "8%")],
        ),
        reports.bars("Acres", [], empty="No homes with a plot size yet."),
    ]


def client(tmp_path, build, **more):
    app = FastAPI()
    tpl = Jinja2Templates(directory=str(tmp_path))
    pages.register(tpl.env, "okimono", [("reports", "Reports", "/reports")])
    reports.mount(app, tpl, build=build, **more)
    return TestClient(app)


def test_stats_are_sent_as_text_with_an_optional_note_and_tone():
    got = reports.stats(
        "Sets",
        [("Sets completed", "3 of 21", "14% of those started", "ok"), ("Cards held", 1234)]
        + [("Median price", None), ("Mean", float("nan")), ("Loud", 2.5, "", "loud")],
        note="Sets with at least one card held.",
    )
    assert got == {
        "kind": "stats",
        "title": "Sets",
        "note": "Sets with at least one card held.",
        "empty": "Nothing to show yet.",
        "items": [
            {
                "label": "Sets completed",
                "value": "3 of 21",
                "note": "14% of those started",
                "tone": "ok",
            },
            {"label": "Cards held", "value": "1,234"},
            {"label": "Median price", "value": "none"},
            {"label": "Mean", "value": "none"},
            {"label": "Loud", "value": "2.50"},  # a tone that is not one of the three is left out
        ],
    }


def test_bars_keep_their_order_and_measure_against_the_largest():
    got = reports.bars(
        "Listings per agent", [("Example Estates", 42), ("Placeholder Homes", 21, "", "warn")]
    )
    assert got == {
        "kind": "bars",
        "title": "Listings per agent",
        "empty": "Nothing to show yet.",
        "rows": [
            {"label": "Example Estates", "value": 42, "text": "42", "share": 1.0},
            {"label": "Placeholder Homes", "value": 21, "text": "21", "share": 0.5, "tone": "warn"},
        ],
    }


def test_a_share_is_never_divided_by_zero_and_stays_between_nought_and_one():
    held = reports.bars("Held", [("Base", 42), ("Jungle", 150), ("Fossil", -5)], of=100, unit="%")
    assert [(r["text"], r["share"]) for r in held["rows"]] == [
        ("42%", 0.42),
        ("150%", 1.0),
        ("-5%", 0.0),
    ]
    for rows, of in (([("a", 0), ("b", 0)], None), ([("a", -3), ("b", -1)], None), ([("a", 5)], 0)):
        assert {r["share"] for r in reports.bars("None", rows, of=of)["rows"]} == {0.0}
    spend = reports.bars("Spend", [("Shop", 1250.5), ("Fair", 300, "about £300")], money="£")
    assert [r["text"] for r in spend["rows"]] == ["£1,250.50", "about £300"]
    # an average SQL could not work out has no bar, and a Decimal is a number like any other
    mean = reports.bars(
        "Mean", [("a", None), ("b", Decimal("14.10")), ("c", float("nan"))], money="£"
    )
    assert [(r["label"], r["text"], r["share"]) for r in mean["rows"]] == [("b", "£14.10", 1.0)]
    assert mean["rows"][0]["value"] == 14.1 and isinstance(mean["rows"][0]["value"], float)


def test_bands_put_a_value_on_an_edge_in_the_band_that_starts_there():
    got = reports.bands([0, 9.9, 10, 24, 25, 100, 250, None, float("nan")], [25, 10, 100])
    assert got == [("Under 10", 2), ("10 to 25", 2), ("25 to 100", 1), ("100 or more", 2)]
    priced = reports.bands([], [100, 250], money="£")
    assert [label for label, _ in priced] == ["Under £100", "£100 to £250", "£250 or more"]
    plots = reports.bands([12], [10, 25], unit=" acres")
    assert plots == [("Under 10 acres", 0), ("10 to 25 acres", 1), ("25 acres or more", 0)]
    with pytest.raises(ValueError):
        reports.bands([1], [])


def test_a_trend_is_one_panel_for_each_series_in_the_shape_the_phone_decodes():
    got = reports.trend(
        "Price trend",
        {"Graded 10": GRADED, "Raw": []},
        money="$",
        now=NOW,
        what="Median sold price",
        noun="sale",
        empty="No sales yet.",
    )
    assert got == {
        "kind": "trend",
        "title": "Price trend",
        "empty": "No sales yet.",
        "panels": [
            {
                "title": "Graded 10",
                "sentence": "Median sold price over the last 30 days is $11 (3 sales); "
                "too few sales in the 30 days before to compare (0).",
                "tone": "plain",
                "emptyText": "No sales yet.",
                "points": [
                    {
                        "at": "2026-11-20",
                        "value": 12.5,
                        "label": "20 Nov 2026 · $12.50 · Example card, Set A",
                    },
                    {"at": "2026-11-25", "value": 10.0, "label": "25 Nov 2026 · $10"},
                    {"at": "2026-11-28T07:30:00Z", "value": 11.0, "label": "28 Nov 2026 · $11"},
                ],
                "ticks": [
                    {"value": 10.0, "label": "$10"},
                    {"value": 11.0, "label": "$11"},
                    {"value": 12.0, "label": "$12"},
                    {"value": 13.0, "label": "$13"},
                ],
                "refs": [],
            },
            {
                "title": "Raw",
                "sentence": "",
                "tone": "plain",
                "emptyText": "No sales yet.",
                "points": [],
                "ticks": [],
                "refs": [],
            },
        ],
        "figuresLabel": "Show the figures",
    }
    assert "figuresLabel" not in reports.trend("Price trend", GRADED, figures="")
    for late in (dt.time(23, 59, 59, 900000), dt.time.max):  # each stays on the day it names
        at = dt.datetime.combine(dt.date(2026, 11, 22), late, tzinfo=UTC)
        (point,) = reports.panel("Late", [(at, 1)])["points"]
        assert (point["at"], point["label"]) == ("2026-11-22T23:59:59Z", "22 Nov 2026 · 1")
    (alone,) = reports.trend("Listed each week", [("2026-11-30", 7)], now=NOW)["panels"]
    assert alone["title"] == "" and alone["points"][0]["label"] == "30 Nov 2026 · 7"
    assert alone["sentence"] == "Too few readings in the last 30 days to show a trend (1 reading)."


def test_a_panel_takes_the_line_and_level_the_two_apps_send_and_keeps_chart_lines_axis():
    sales = [("2026-11-08", 420, "Boxed"), ("2026-11-01", 400), ("2026-11-15", None)]
    smooth, level = chart.rolling_median(sales), (379, "Cheapest listed now $379")
    got = reports.panel(
        "Price trend", sales, money="$", line=("Median of the last 5 sales", smooth), refs=[level]
    )
    assert [p["at"] for p in got["points"]] == ["2026-11-01", "2026-11-08"]  # oldest first
    assert got["line"] == {
        "label": "Median of the last 5 sales",
        "points": [{"at": "2026-11-01", "value": 400.0}, {"at": "2026-11-08", "value": 410.0}],
    }
    assert got["refs"] == [
        {"label": "Cheapest listed now $379", "value": 379.0, "valueLabel": "$379"}
    ]
    unknown = [(None, "Cheapest listed now"), (float("inf"), "No limit")]  # no level to draw
    assert reports.panel("Price trend", sales, refs=unknown)["refs"] == []
    both = [{"points": smooth, "draw": "line", "table": False}, {"points": sales}]
    drawn = chart.line(both, money="$", refs=[level])
    assert [t["label"] for t in got["ticks"]] == [y["label"] for y in drawn["y"]]
    # the page plots from the panel alone, and shows the panel's own words
    plotted = reports.drawn(got)
    assert [y["label"] for y in plotted["y"]] == [t["label"] for t in got["ticks"]]
    assert [(y["at"]) for y in plotted["y"]] == [y["at"] for y in drawn["y"]]
    dots = plotted["series"][-1]["dots"]
    assert [d["title"] for d in dots] == ["1 Nov 2026 · $400", "8 Nov 2026 · $420 · Boxed"]
    assert [(d["x"], d["y"]) for d in dots] == [
        (d["x"], d["y"]) for d in drawn["series"][1]["dots"]
    ]
    assert plotted["rows"] == [] and plotted["refs"] == drawn["refs"]


def test_a_table_is_rows_of_strings_under_its_head():
    got = reports.table(
        "Largest cuts", ["Home", "Was", "Now", "Cut"], [("Mill House", "£650,000", 595000, None)]
    )
    assert got == {
        "kind": "table",
        "title": "Largest cuts",
        "empty": "Nothing to show yet.",
        "head": ["Home", "Was", "Now", "Cut"],
        "rows": [["Mill House", "£650,000", "595000", ""]],
    }


def test_a_section_with_nothing_in_it_carries_the_words_to_show():
    empty = [
        reports.stats("Sets", []),
        reports.bars("Acres", [], empty="No homes with a plot size yet."),
        reports.trend("Price trend", {}),
        reports.trend("Price trend", [], empty="No sales yet."),
        reports.table("Largest cuts", ["Home", "Cut"], []),
    ]
    assert [s["empty"] for s in empty] == [
        "Nothing to show yet.",
        "No homes with a plot size yet.",
        "Nothing to show yet.",
        "No sales yet.",
        "Nothing to show yet.",
    ]
    assert empty[3]["panels"][0]["emptyText"] == "No sales yet."
    assert not any(s.get("items") or s.get("rows") for s in empty)
    assert not any(p["points"] for s in empty for p in s.get("panels", []))


def test_the_phone_reads_what_build_returned_and_the_page_draws_the_same(tmp_path):
    web = client(tmp_path, sections, context=lambda request: {"nav": "reports", "version": "1"})
    got = web.get("/api/v1/reports").json()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", got["generated"])
    assert got == {"generated": got["generated"], "sections": sections()}
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert got["sections"] == recorded["sections"] and set(got) == set(recorded)

    page = web.get("/reports")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    html = page.text
    assert "<h1>Reports</h1>" in html and 'aria-current="page"' in html
    assert '<span class="label ok">14% of those started</span>' in html  # a tile's toned note
    assert '<li class="warn"><span class="bars-label">Placeholder Homes</span>' in html
    assert 'aria-hidden="true"><i style="width: 50.0%"></i>' in html
    assert '<span class="bars-text num">42</span>' in html
    assert html.count('<figure class="chart">') == 1 and "<h3>Graded 10</h3>" in html
    assert '<span class="chart-y" style="top: 0.0%" aria-hidden="true">$13</span>' in html
    assert '<b class="num">$12.50</b> 20 Nov 2026<span>Example card, Set A</span>' in html
    assert "<li>20 Nov 2026 · $12.50 · Example card, Set A</li>" in html  # the figures, in a fold
    named = recorded["sections"][2]["figuresLabel"]  # the fold is called what the phone is sent
    assert f'<summary>{named}<span class="muted num">3</span></summary>' in html
    assert '<td>Mill House</td><td data-label="Was">£650,000</td>' in html
    # the series with no sale, then the section with no row, each with its own words
    assert html.count('<p class="muted">No sales yet.</p>') == 1
    assert '<p class="muted">No homes with a plot size yet.</p>' in html


def test_a_trends_fold_takes_the_sections_words_and_is_left_out_with_none(tmp_path):
    def one(**more):
        return [reports.trend("Price trend", GRADED, money="$", now=NOW, **more)]

    named = client(tmp_path, lambda: one(figures="List the sales")).get("/reports").text
    assert '<summary>List the sales<span class="muted num">3</span></summary>' in named
    bare = client(tmp_path, lambda: one(figures="")).get("/reports").text
    assert '<figure class="chart">' in bare and 'class="fold"' not in bare


def test_every_string_of_a_section_is_escaped_on_the_page(tmp_path):
    hostile = [
        reports.stats(HOSTILE, [(HOSTILE, HOSTILE, HOSTILE)], note=HOSTILE),
        reports.bars(HOSTILE, [(HOSTILE, 1, HOSTILE)]),
        reports.trend(
            HOSTILE, {HOSTILE: [("2026-11-30", 7, HOSTILE)]}, now=NOW, noun=HOSTILE, figures=HOSTILE
        ),
        reports.table(HOSTILE, [HOSTILE, HOSTILE], [(HOSTILE, HOSTILE)]),
        reports.table("Empty", [], [], empty=HOSTILE),
        # text an app marked as safe HTML is still text here: the phone could not draw it
        reports.stats(Markup("<b>Sets</b>"), [("Held", Markup("<b>3</b>"))]),
        reports.bars("No rows", [], empty=Markup("<b>none</b>")),
        reports.bars("Area", [("Plot", 12)], unit=Markup(" m<b>2</b>")),
        reports.trend(
            "One of two", {"a": [("2026-11-30", 7)], "b": []}, now=NOW, empty=Markup("<b>")
        ),
        # a section an app wrote by hand: neither the tone nor the share reaches the markup
        {
            "kind": "bars",
            "title": "By hand",
            "rows": [{"label": "a", "text": "1", "share": '1"><b>', "tone": '"><b>'}],
        },
        {"kind": "later", "title": "A kind this page does not know"},
    ]
    html = client(tmp_path, lambda: hostile).get("/reports").text
    assert "<script>" not in html.split("</head>")[1] and html.count(ESCAPED) >= 14
    assert f"<summary>{ESCAPED}<span" in html  # the name an app gives a chart's fold
    assert '<li><span class="bars-label">a</span>' in html and 'style="width: 0.0%"' in html
    assert "<b>" not in html and "A kind this page does not know" not in html


def test_page_false_adds_the_phones_route_alone_and_no_section_is_not_an_error(tmp_path):
    web = client(tmp_path, lambda: [], page=False)
    assert web.get("/reports").status_code == 404
    assert web.get("/api/v1/reports").json()["sections"] == []
    shown = client(tmp_path, lambda: [], title="Figures", path="/figures").get("/figures").text
    assert "<h1>Figures</h1>" in shown and '<p class="muted">Nothing to show yet.</p>' in shown
