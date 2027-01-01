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
from fieldkit.db import DB
from markupsafe import Markup

FIXTURE = Path(__file__).parent / "fixtures" / "phone" / "reports.json"
NOW = dt.date(2026, 12, 1)  # a Tuesday: its week began on Monday 30 November
UTC = dt.timezone.utc
# a part week, a week of two, a week of none, a week of one, then the week in progress
SEEN = ["2026-11-03 09:00:00", "2026-11-10", dt.date(2026, 11, 12), "2026-11-26T23:30:00Z"]
SEEN += [dt.datetime(2026, 11, 30, 8, tzinfo=UTC), None, "not a date"]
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
        reports.weekly(
            "New cards each week",
            SEEN,
            noun="card",
            now=NOW,
            note="Cards first seen in each whole week, Monday to Sunday.",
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
            {"label": "Loud", "value": "2.5"},  # a tone that is not one of the three is left out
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
    priced = reports.bands([120], [100, 250], money="£")
    assert [label for label, _ in priced] == ["Under £100", "£100 to £250", "£250 or more"]
    plots = reports.bands([12], [10, 25], unit=" acres")
    assert plots == [("Under 10 acres", 0), ("10 to 25 acres", 1), ("25 acres or more", 0)]
    with pytest.raises(ValueError):
        reports.bands([1], [])


def test_bands_of_nothing_are_no_rows_so_the_section_says_its_empty_words():
    assert reports.bands([], [10, 25]) == reports.bands([None, float("nan")], [10, 25]) == []
    empty = reports.bars("Acres", reports.bands([], [1, 5]), empty="No plot size yet.")
    assert empty["rows"] == [] and empty["empty"] == "No plot size yet."
    with pytest.raises(ValueError):
        reports.bands([], [])


def test_a_pair_of_units_says_one_of_them_in_the_singular():
    acres = (" acre", " acres")
    assert reports.bands([0.5, 1, 30], [1, 5, 25], unit=acres) == [
        ("Under 1 acre", 1),
        ("1 to 5 acres", 1),
        ("5 to 25 acres", 0),
        ("25 acres or more", 1),
    ]
    days = reports.bands([3], [1], unit=(" day", " days"))
    assert days == [("Under 1 day", 0), ("1 day or more", 1)]
    assert reports.bands([3], [1], unit=" days")[0][0] == "Under 1 days"  # as written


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


def test_a_count_with_no_money_reads_as_a_count_and_its_axis_is_whole_numbers():
    listed = [("2026-11-23", 1), ("2026-11-30", 2)]
    (count,) = reports.trend("Listed each week", listed, now=NOW)["panels"]
    assert count["sentence"].startswith("Median over the last 30 days is 1.5 (2 readings);")
    assert [p["label"] for p in count["points"]] == ["23 Nov 2026 · 1", "30 Nov 2026 · 2"]
    assert count["ticks"] == [{"value": 1.0, "label": "1"}, {"value": 2.0, "label": "2"}]
    # the page draws the axis the phone is sent, not chart.line's quarters
    assert [(y["at"], y["label"]) for y in reports.drawn(count)["y"]] == [(100.0, "1"), (0.0, "2")]
    assert [d["y"] for d in reports.drawn(count)["series"][0]["dots"]] == [100.0, 0.0]
    (price,) = reports.trend("Sold", listed, money="$", now=NOW)[
        "panels"
    ]  # a price keeps its pence
    assert [t["label"] for t in price["ticks"]] == ["$1.00", "$1.25", "$1.50", "$1.75", "$2.00"]
    assert [y["label"] for y in reports.drawn(price)["y"]] == [t["label"] for t in price["ticks"]]
    (acres,) = reports.trend("Acres", [("2026-11-23", 1), ("2026-11-30", 1.5)], now=NOW)["panels"]
    assert [t["label"] for t in acres["ticks"]] == [
        "1",
        "1.2",
        "1.4",
        "1.6",
    ]  # a measure, in tenths
    assert acres["points"][1]["label"] == "30 Nov 2026 · 1.5"


def test_weekly_counts_each_whole_week_monday_to_sunday():
    got = reports.weekly("New cards each week", SEEN, noun="card", now=NOW, empty="No week yet.")
    points = [
        {"at": "2026-11-09", "value": 2.0, "label": "Week of 9 Nov 2026 · 2 cards"},
        {"at": "2026-11-16", "value": 0.0, "label": "Week of 16 Nov 2026 · 0 cards"},
        {"at": "2026-11-23", "value": 1.0, "label": "Week of 23 Nov 2026 · 1 card"},
    ]
    assert got == {
        "kind": "trend",
        "title": "New cards each week",
        "empty": "No week yet.",
        "panels": [
            {
                "title": "",
                "sentence": "1 card in the last whole week, against 0 in the week before.",
                "tone": "plain",
                "emptyText": "No week yet.",
                "points": points,
                "ticks": [
                    {"value": 0.0, "label": "0"},
                    {"value": 1.0, "label": "1"},
                    {"value": 2.0, "label": "2"},
                ],
                "refs": [],
                # a line with no label: the phone joins the weeks and draws no legend
                "line": {"points": [{"at": p["at"], "value": p["value"]} for p in points]},
            }
        ],
        "figuresLabel": "Show the figures",
    }
    assert "figuresLabel" not in reports.weekly("New", SEEN, now=NOW, figures="")
    # a stamp far ahead is in no week that is over, and is not where counting began
    ahead = reports.weekly("New", SEEN + ["9999-12-31"], noun="card", now=NOW)
    assert ahead["panels"][0]["points"] == points
    assert reports.weekly("New", ["9999-12-31"], now=NOW)["panels"][0]["points"] == []
    # the first week is left out as a part week even when counting began on its Monday
    monday = reports.weekly("New", ["2026-11-16", "2026-11-24"], now=NOW)["panels"][0]
    assert [(p["at"], p["value"]) for p in monday["points"]] == [("2026-11-23", 1.0)]
    assert monday["sentence"] == "1 item in the last whole week."


def test_weekly_puts_a_stamp_near_midnight_in_the_week_it_fell_in_there():
    late = "2026-11-22T23:30:00Z"  # Sunday night in London, Monday morning in Paris
    sunday = dt.datetime(2026, 11, 29, 23, 30, tzinfo=UTC)  # and so is this, a week on

    def weeks(tz):
        (one,) = reports.weekly("New", ["2026-11-01", late], now=sunday, tz=tz)["panels"]
        return [(p["at"], p["value"]) for p in one["points"]]

    assert weeks("UTC") == [("2026-11-02", 0.0), ("2026-11-09", 0.0), ("2026-11-16", 1.0)]
    assert weeks("America/New_York") == weeks("UTC")
    # in Paris the stamp is in the week of the 23rd, and that week is already over
    assert weeks("Europe/Paris") == weeks("UTC")[:2] + [("2026-11-16", 0.0), ("2026-11-23", 1.0)]
    # the calendar's last day has no day in a zone ahead, nor its first in one behind: left out
    for end, tz in (("9999-12-31T23:59:59Z", "Europe/Paris"), ("0001-01-01", "America/New_York")):
        stamp = end if "T" in end else f"{end}T00:00:00Z"
        (one,) = reports.weekly("New", ["2026-11-01", late, stamp], now=sunday, tz=tz)["panels"]
        assert [(p["at"], p["value"]) for p in one["points"]] == weeks(tz)
    # a time with no zone is UTC, and a date is that day wherever the app is
    naive = reports.weekly(
        "New", ["2026-11-01", "2026-11-22 23:30:00"], now=sunday, tz="Asia/Tokyo"
    )
    assert [p["value"] for p in naive["panels"][0]["points"]] == [0.0, 0.0, 0.0, 1.0]
    dated = reports.weekly("New", ["2026-11-01", "2026-11-22"], now=sunday, tz="Asia/Tokyo")
    assert [p["value"] for p in dated["panels"][0]["points"]] == [0.0, 0.0, 1.0, 0.0]


def test_weekly_goes_back_no_further_than_its_weeks_and_says_whole_numbers():
    daily = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(0, 330, 2)]
    (year,) = reports.weekly("New", daily, noun="cel", now=NOW)["panels"]
    assert len(year["points"]) == 12 and year["points"][0]["at"] == "2026-09-07"
    assert [p["value"] for p in year["points"]] == [3.0, 4.0] * 5 + [3.0, 2.0]
    assert year["sentence"] == (
        "2 cels in the last whole week, against a median of 3 a week over the 11 weeks before."
    )
    assert [t["label"] for t in year["ticks"]] == ["2", "3", "4"]
    assert len(reports.weekly("New", daily, now=NOW, weeks=4)["panels"][0]["points"]) == 4

    def said(*counts, **words):
        stamps = [
            NOW - dt.timedelta(weeks=len(counts) - i)
            for i, n in enumerate(counts)
            for _ in range(n)
        ]
        first = [NOW - dt.timedelta(weeks=len(counts) + 1)]  # the part week counting began in
        return reports.weekly("New", first + stamps, now=NOW, **words)["panels"][0]["sentence"]

    assert said(5) == "5 items in the last whole week."
    assert said(3, 0, noun="match", plural="matches") == (
        "No matches in the last whole week, against 3 in the week before."
    )
    # an even number of earlier weeks would put the median between two of them: 30.5
    assert said(9, 30, 31, 1234, 35, noun="cel") == (
        "35 cels in the last whole week, against a median of 31 a week over the 3 weeks before."
    )
    assert said(3, 0, noun="") == "0 in the last whole week, against 3 in the week before."
    thousands = said(1, 2000, 2000, 2000, 1500, noun="cel")
    assert thousands.startswith("1,500 cels in the last whole week, against a median of 2,000 a ")


def test_weekly_draws_one_chart_for_each_name_over_the_same_weeks():
    seen = {"Yahoo": ["2026-11-03", "2026-11-10"], "eBay": ["2026-11-17"] * 3, "Mercari": []}
    got = reports.weekly("New cels each week", seen, noun="cel", now=NOW)
    assert [p["title"] for p in got["panels"]] == ["Yahoo", "eBay", "Mercari"]
    weeks = [[(p["at"], p["value"]) for p in one["points"]] for one in got["panels"]]
    # counting began with Yahoo's first cel, so eBay's week of none is a true nought
    assert weeks[0] == [("2026-11-09", 1.0), ("2026-11-16", 0.0), ("2026-11-23", 0.0)]
    assert weeks[1] == [("2026-11-09", 0.0), ("2026-11-16", 3.0), ("2026-11-23", 0.0)]
    assert weeks[2] == [("2026-11-09", 0.0), ("2026-11-16", 0.0), ("2026-11-23", 0.0)]
    assert got["panels"][2]["sentence"] == (
        "No cels in the last whole week, against 0 in the week before."
    )


def test_weekly_with_no_whole_week_yet_shows_the_sections_empty_words(tmp_path):
    none = reports.weekly("New", [], now=NOW, empty="No whole week of tracking yet.")
    begun = reports.weekly("New", ["2026-11-24", "2026-11-30"], now=NOW)  # last week and this
    for got in (none, begun):
        assert [(p["points"], p["sentence"]) for p in got["panels"]] == [([], "")]
    assert none["empty"] == none["panels"][0]["emptyText"] == "No whole week of tracking yet."
    assert reports.weekly("New", {}, now=NOW)["panels"] == []
    html = client(tmp_path, lambda: [none]).get("/reports").text
    assert '<p class="muted">No whole week of tracking yet.</p>' in html
    assert '<figure class="chart">' not in html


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


def test_join_sends_the_points_again_as_a_line_with_no_label():
    sales = [("2026-11-01", 20), ("2026-11-08", 100), ("2026-11-15", 25)]
    joined = reports.panel("Sold", iter(sales), join=True)  # a cursor is read only once
    assert joined["line"] == {
        "points": [{"at": p["at"], "value": p["value"]} for p in joined["points"]]
    }
    assert len(joined["line"]["points"]) == 3
    drawn = reports.drawn(joined)["series"]
    assert [(s["draw"], len(s["dots"]), s["d"][:5]) for s in drawn] == [("both", 3, "M0.0 ")]
    # a line of its own is sent and drawn as one, whatever it is called, and join adds no second
    smooth = reports.panel("Sold", sales, line=("", chart.rolling_median(sales)), join=True)
    assert smooth["line"]["label"] == ""
    assert [p["value"] for p in smooth["line"]["points"]] == [20.0, 60.0, 25.0]
    drawn = reports.drawn(smooth)["series"]
    assert [(s["draw"], len(s["dots"]), bool(s["d"])) for s in drawn] == [
        ("line", 0, True),
        ("points", 3, False),
    ]
    # it passes through the median of the second week, not its sale: 60 on an axis to 100
    assert drawn[0]["d"] == "M0.0 100.0L50.0 50.0L100.0 93.75"
    del smooth["line"]["label"]  # written by hand with no label: still its own points
    assert [s["draw"] for s in reports.drawn(smooth)["series"]] == ["line", "points"]


def test_the_page_keeps_a_panels_marks_when_a_value_passes_one_by_a_floats_rounding():
    mean = (12.4 + 12.8) / 2  # 12.600000000000001, a hair over the mark rounded to 12.6
    one = reports.panel("Sold", [("2026-11-23", 12.4), ("2026-11-30", mean)], money="£")
    assert mean > one["ticks"][-1]["value"] == 12.6
    drawn = reports.drawn(one)
    assert [y["label"] for y in drawn["y"]] == [t["label"] for t in one["ticks"]]
    assert drawn["y"][-1] == {"at": 0.0, "label": "£12.60"}


def test_a_panel_written_by_hand_with_no_marks_is_still_drawn(tmp_path):
    full = {"title": "Sold", "points": [{"at": "2026-11-23", "value": 3}], "refs": []}
    bare = {"title": "Raw", "points": [], "refs": [], "emptyText": "No sales yet."}
    assert reports.drawn(bare)["points"] == 0
    own = ["2.6", "2.8", "3", "3.2", "3.4"]  # chart.line's axis, in its words
    assert [y["label"] for y in reports.drawn(full)["y"]] == own
    hand = [{"kind": "trend", "title": "By hand", "panels": [full, bare]}]
    page = client(tmp_path, lambda: hand).get("/reports")
    assert page.status_code == 200 and '<p class="muted">No sales yet.</p>' in page.text


def test_the_page_words_its_own_axis_when_a_panels_marks_do_not_reach():
    one = reports.panel("New", [("2026-11-23", 3), ("2026-11-30", 11)], join=True)
    assert [t["label"] for t in one["ticks"]] == ["0", "5", "10", "15"]
    assert [y["label"] for y in reports.drawn(one)["y"]] == ["0", "5", "10", "15"]
    one["refs"] = [{"label": "Goal", "value": 21, "valueLabel": "21"}]  # added by hand, above them
    drawn = reports.drawn(one)
    assert [y["label"] for y in drawn["y"]] == ["0", "10", "20", "30"]  # four again, and its own
    assert drawn["refs"] == [{"at": 30.0, "label": "Goal"}]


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


def test_an_empty_section_draws_its_empty_words_and_not_its_note(tmp_path):
    note, words = "Covers 0 of 203 cards.", "No owned card has a price yet."

    def page(rows):
        one = reports.table("Prices", ["Card", "Price"], rows, note=note, empty=words)
        assert one["note"] == note  # the phone is still sent it
        return client(tmp_path, lambda: [one]).get("/reports").text

    bare = page([])
    assert "<h2>Prices</h2>" in bare and f'<p class="muted">{words}</p>' in bare
    assert note not in bare
    full = page([("Example card", "$12.50")])
    assert f'<p class="lead muted">{note}</p>' in full and words not in full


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
    assert html.count('<figure class="chart">') == 2 and "<h3>Graded 10</h3>" in html
    assert '<span class="chart-y" style="top: 0.0%" aria-hidden="true">$13</span>' in html
    assert '<b class="num">$12.50</b> 20 Nov 2026<span>Example card, Set A</span>' in html
    assert "<li>20 Nov 2026 · $12.50 · Example card, Set A</li>" in html  # the figures, in a fold
    named = recorded["sections"][2]["figuresLabel"]  # the fold is called what the phone is sent
    assert f'<summary>{named}<span class="muted num">3</span></summary>' in html
    # the weeks are joined by one line through their dots, with whole marks and no legend
    assert '<path class="chart-line chart-s0" d="M0.0 0.0L50.0 100.0L100.0 50.0">' in html
    assert html.count('class="chart-line') == 1 and "chart-legend" not in html
    assert '<span class="chart-y" style="top: 50.0%" aria-hidden="true">1</span>' in html
    assert '<b class="num">2 cards</b> Week of 9 Nov 2026</span>' in html
    assert "<li>Week of 16 Nov 2026 · 0 cards</li>" in html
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


def test_with_a_db_every_section_is_counted_from_the_same_moment(tmp_path):
    db = DB(tmp_path / "homes.db", "CREATE TABLE IF NOT EXISTS homes (id INTEGER PRIMARY KEY);")
    db.run("INSERT INTO homes DEFAULT VALUES")

    def build(con):  # sections made one at a time are still all made inside the transaction
        for name in ("One", "Two"):
            homes = con.execute("SELECT COUNT(*) n FROM homes").fetchone()["n"]
            yield reports.stats(name, [("Homes", homes)])
            db.run("INSERT INTO homes DEFAULT VALUES")  # a sweep lands between two sections

    def loose():  # the same reads on one connection with no transaction round them
        with db.tx() as con:
            yield from build(con)

    def counted(sent):
        return [s["items"][0]["value"] for s in sent]

    web = client(tmp_path, build, db=db)
    assert counted(web.get("/api/v1/reports").json()["sections"]) == ["1", "1"]
    assert db.one("SELECT COUNT(*) n FROM homes")["n"] == 3  # the writes landed and were not seen
    assert web.get("/reports").text.count('<span class="value num">3</span>') == 2  # nor here
    assert counted(client(tmp_path, loose).get("/api/v1/reports").json()["sections"]) == ["5", "6"]


def test_page_false_adds_the_phones_route_alone_and_no_section_is_not_an_error(tmp_path):
    web = client(tmp_path, lambda: [], page=False)
    assert web.get("/reports").status_code == 404
    assert web.get("/api/v1/reports").json()["sections"] == []
    shown = client(tmp_path, lambda: [], title="Figures", path="/figures").get("/figures").text
    assert "<h1>Figures</h1>" in shown and '<p class="muted">Nothing to show yet.</p>' in shown
