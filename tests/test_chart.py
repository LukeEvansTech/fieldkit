"""A chart drawn on the server: geometry and words in Python, the picture in a macro."""

import datetime as dt
import re

import pytest
from fieldkit import chart, design, pages

jinja2 = pytest.importorskip("jinja2")

EVIL = '<script>"x"</script>'
ENV = jinja2.Environment(loader=jinja2.DictLoader({}), autoescape=jinja2.select_autoescape())
pages.register(ENV, "sleeper", [("deals", "Deals", "/")])
D = dt.date(2026, 11, 1)


def render(snippet, **ctx):
    return ENV.from_string('{% import "fieldkit_page.html" as p %}' + snippet).render(**ctx)


def sales(*values, start=D, gap=3):
    return [(start + dt.timedelta(days=i * gap), v) for i, v in enumerate(values)]


@pytest.mark.parametrize(
    "lo, hi, expected",
    [
        (380, 455, [380, 400, 420, 440, 460]),
        (0.4, 9.6, [0, 2.5, 5, 7.5, 10]),
        (12, 1480, [0, 500, 1000, 1500]),
        (100, 100, [90, 95, 100, 105, 110]),
        (0, 0, [-1, -0.5, 0, 0.5, 1]),
    ],
)
def test_value_ticks_are_round_and_at_most_five(lo, hi, expected):
    ticks = chart.value_ticks(lo, hi)
    assert ticks == expected and len(ticks) <= 5 and ticks[0] <= lo and ticks[-1] >= hi


@pytest.mark.parametrize(
    "lo, hi, expected",
    [
        (1, 2, [1, 2]),  # where the plain ticks are 1, 1.25, 1.5, 1.75 and 2
        (0, 10, [0, 5, 10]),  # and here 0, 2.5, 5, 7.5 and 10
        (18, 162, [0, 50, 100, 150, 200]),
        (12, 1480, [0, 500, 1000, 1500]),
        (7, 7, [6, 7, 8]),
        (0, 0, [0, 1]),  # a count is never under nought
        (-3, -3, [-4, -3, -2]),
    ],
)
def test_whole_value_ticks_are_all_whole_numbers(lo, hi, expected):
    ticks = chart.value_ticks(lo, hi, whole=True)
    assert ticks == expected and len(ticks) <= 5 and ticks[0] <= lo and ticks[-1] >= hi


@pytest.mark.parametrize(
    "value, money, step, expected",
    [
        (123.45, "£", 1.0, "£123.45"),  # the pence survive at 100 and over
        (1234.5, "$", 1.0, "$1,234.50"),
        (-123.45, "£", 1.0, "-£123.45"),
        (99.5, "", 1.0, "99.5"),  # with no money it is no price: no pence are forced on it
        (1234.25, "", 1.0, "1,234.25"),
        (100.0, "", 0.5, "100"),  # nor on a tick of an axis in halves
        (0.1 + 0.2, "", 1.0, "0.3"),
        (-0.004, "", 0.5, "0"),
        (123.0, "£", 1.0, "£123"),  # a whole value stays short
        (1500, "£", 500.0, "£1,500"),
        (199.999, "£", 1.0, "£200"),  # whole once rounded to the penny
        (102.5, "£", 2.5, "£102.50"),  # a tick between whole values
        (100.0, "£", 0.5, "£100.00"),  # ticks in pence all carry them
        (-0.004, "£", 1.0, "£0"),  # no sign on a value that rounds to zero
        (-0.004, "£", 0.5, "£0.00"),
    ],
)
def test_amount_keeps_the_pence_whatever_the_size(value, money, step, expected):
    assert chart.amount(value, money, step) == expected


def test_date_ticks_use_days_for_weeks_and_months_for_a_year():
    lo = float(D.toordinal())
    assert [t[1] for t in chart.date_ticks(lo, lo + 2)] == ["1 Nov", "2 Nov", "3 Nov"]
    assert [t[1] for t in chart.date_ticks(lo, lo + 28)] == [
        "1 Nov",
        "8 Nov",
        "15 Nov",
        "22 Nov",
        "29 Nov",
    ]
    year = chart.date_ticks(lo, float(dt.date(2027, 10, 20).toordinal()))
    assert [t[1] for t in year] == ["Jan 2027", "Apr", "Jul", "Oct"]
    assert [t[1] for t in chart.date_ticks(lo, float(dt.date(2027, 3, 1).toordinal()))] == [
        "Dec 2026",
        "Jan 2027",
        "Feb",
        "Mar",
    ]


def test_line_scales_unsorted_points_into_the_plot_and_keeps_labels():
    c = chart.line(
        [{"name": "Sales", "points": [(D + dt.timedelta(days=10), 400, "PSA 10 copy"), (D, 500)]}],
        money="$",
    )
    dots = c["series"][0]["dots"]
    assert [(d["x"], d["y"]) for d in dots] == [(0.0, 0.0), (100.0, 100.0)]  # 400..500 is the axis
    assert dots[1]["title"] == "11 Nov 2026 · $400 · PSA 10 copy"
    assert [t["label"] for t in c["y"]] == ["$400", "$425", "$450", "$475", "$500"]
    assert c["rows"][0]["date"] == "11 Nov 2026" and c["labels"] and not c["legend"]
    assert c["series"][0]["d"] == ""  # points only: no line


def test_line_takes_the_axis_a_caller_has_placed():
    series = [{"name": "New", "points": sales(1, 2, 1)}]
    assert [(y["at"], y["label"]) for y in chart.line(series)["y"]] == [
        (100.0, "1"),
        (75.0, "1.25"),
        (50.0, "1.5"),
        (25.0, "1.75"),
        (0.0, "2"),
    ]
    said = [(0, "none"), (2, "a pair"), (4, "4")]  # the caller's marks, in the caller's words
    placed = chart.line(series, marks=said)
    assert [(y["at"], y["label"]) for y in placed["y"]] == [
        (100.0, "none"),
        (50.0, "a pair"),
        (0.0, "4"),
    ]
    assert [d["y"] for d in placed["series"][0]["dots"]] == [75.0, 50.0, 75.0]
    # no axis: one mark, two at one value, a point outside them, marks out of order, no number
    nan, inf = float("nan"), float("inf")
    for none in ([1], [2, 2], [0, 1], [1.5, 3], [0, 10, 5], [0, nan, 5], [0, inf], [-inf, 5]):
        marks = [(v, "mine") for v in none]
        assert chart.line(series, marks=marks)["y"] == chart.line(series)["y"]
    hair = [(1 + 1e-12, "1"), (2 - 1e-12, "2")]  # marks are rounded: a hair short still holds
    assert [y["label"] for y in chart.line(series, marks=hair)["y"]] == ["1", "2"]
    tiny = [{"name": "New", "points": sales(0, 1.5e-9)}]  # a hair is of the axis, not a fixed size
    assert chart.line(tiny, marks=[(0, "0"), (1e-9, "top")])["y"] == chart.line(tiny)["y"]
    goal = [(3, "Goal")]  # a level line is on the plot too
    short, enough = [(0, "0"), (2, "2")], [(0, "0"), (3, "3")]
    assert chart.line(series, refs=goal, marks=short) == chart.line(series, refs=goal)
    assert chart.line(series, refs=goal, marks=enough)["refs"] == [{"at": 0.0, "label": "Goal"}]


def test_one_point_and_equal_values_sit_in_the_middle():
    one = chart.line([{"name": "Sales", "points": [("2026-11-05", 250)], "draw": "both"}])
    assert one["points"] == 1 and one["series"][0]["dots"] == [
        {"x": 50.0, "y": 50.0, "title": "5 Nov 2026 · 250"}
    ]
    flat = chart.line([{"name": "Sales", "points": sales(80, 80, 80), "draw": "line"}])
    assert {d for d in flat["series"][0]["d"].replace("M", "L").split("L") if d} == {
        "0.0 50.0",
        "50.0 50.0",
        "100.0 50.0",
    }
    assert flat["series"][0]["dots"] == []


def test_nothing_to_draw_and_bad_values_are_left_out():
    assert chart.line([])["points"] == 0
    c = chart.line([{"name": "S", "points": [(D, None), (D, float("nan")), (D, 3)]}])
    assert c["points"] == 1
    with pytest.raises(ValueError):
        chart.line([{"name": "S", "points": [(D, 1)], "draw": "bars"}])


def test_two_series_get_a_legend_a_slot_each_and_rows_only_when_asked():
    c = chart.line(
        [
            {"name": "Median", "points": sales(1, 2, 3), "draw": "line", "table": False},
            {"name": "Sales", "points": sales(1, 2, 3)},
        ],
        refs=[(10, "Cheapest now")],
    )
    assert c["legend"] and [s["slot"] for s in c["series"]] == [0, 1]
    assert len(c["rows"]) == 3 and not c["named"]
    assert c["y"][-1]["label"] == "10" and c["refs"] == [{"at": 0.0, "label": "Cheapest now"}]


def test_many_points_stay_inside_the_plot():
    pts = [(D + dt.timedelta(hours=7 * i), 100 + (i * 37) % 900) for i in range(500)]
    c = chart.line([{"name": "S", "points": pts, "draw": "both"}])
    xs = [d["x"] for d in c["series"][0]["dots"]]
    ys = [d["y"] for d in c["series"][0]["dots"]]
    assert min(xs) == 0 and max(xs) == 100 and 0 <= min(ys) and max(ys) <= 100
    assert 2 <= len(c["x"]) <= 5 and len(c["y"]) <= 5
    assert [t["minor"] for t in c["x"]][:3] == [False, True, False]  # a phone shows every other


def test_rolling_median_takes_the_points_before_each_one():
    assert [v for _, v in chart.rolling_median(sales(10, 30, 20, 100, 5), size=3)] == [
        10,
        20,
        20,
        30,
        20,
    ]


NOW = dt.date(2026, 12, 7)


def back(*days_and_values):
    return [(NOW - dt.timedelta(days=d), v) for d, v in days_and_values]


def test_trend_says_how_far_the_median_moved():
    t = chart.trend(
        back((1, 400), (5, 412), (9, 430), (40, 470), (45, 468), (50, 480)), now=NOW, money="$"
    )
    assert t["change"] == -12.3
    assert t["text"] == (
        "Median sold price over the last 30 days is $412, down 12% on the 30 days before "
        "(3 and 3 sales)."
    )
    up = chart.trend(back((1, 110), (2, 110), (35, 100), (36, 100)), now=NOW, money="$")
    assert "up 10% on" in up["text"]
    level = chart.trend(back((1, 100), (2, 100), (35, 100), (36, 100)), now=NOW)
    assert "level with the 30 days before" in level["text"]


def test_trend_counts_whole_days_whatever_time_of_day_now_is():
    points = back((0, 7), (29, 7), (30, 5), (59, 5))
    noon = dt.datetime.combine(NOW, dt.time(12))
    assert chart.trend(points, now=noon) == chart.trend(points, now=NOW)
    assert chart.trend(points, now=NOW)["recent"] == 2


@pytest.mark.parametrize(
    "low, high", [(0.3, 0.1 + 0.2), (0, 0.1 + 0.2 - 0.3), (1e9, 1e9 + 1e-7), (1e-15, 2e-15)]
)
def test_values_apart_only_by_a_floats_rounding_are_drawn_as_one_level(low, high):
    drawn = chart.line([{"points": [("2026-11-01", low), ("2026-11-02", high)]}])
    marks = [y["at"] for y in drawn["y"]]
    assert len(set(marks)) == len(marks) > 1
    assert [round(d["y"]) for d in drawn["series"][0]["dots"]] == [50, 50]


@pytest.mark.parametrize("large", [1e9, 1e12])
def test_large_figures_one_apart_are_still_drawn_apart(large):
    drawn = chart.line([{"points": [("2026-11-01", large), ("2026-11-02", large + 1)]}])
    assert [d["y"] for d in drawn["series"][0]["dots"]] == [100.0, 0.0]


def test_a_days_last_instant_is_drawn_and_counted_in_that_day():
    last = dt.datetime.combine(NOW, dt.time.max)
    (dot,) = chart.line([{"points": [(last, 5)]}])["series"][0]["dots"]
    assert dot["title"] == "7 Dec 2026 · 5"
    assert chart.trend([(last, 5), (last, 7)], now=NOW)["recent"] == 2


@pytest.mark.parametrize("was, said", [(0, "0"), (-5, "-5")])
def test_trend_gives_no_percent_of_nothing_or_of_a_loss(was, said):
    t = chart.trend(back((1, 7), (2, 7), (35, was), (36, was)), now=NOW, what="Median", noun="week")
    assert t["change"] is None and (t["median"], t["was"]) == (7, was)
    assert t["text"] == (
        f"Median over the last 30 days is 7, against {said} over the 30 days before (2 and 2 weeks)."
    )


def test_trend_with_too_few_sales_says_so_instead_of_a_percent():
    assert chart.trend([], now=NOW)["text"] == "No sales in the last 30 days."
    one = chart.trend(back((3, 50)), now=NOW)
    assert one["text"] == "Too few sales in the last 30 days to show a trend (1 sale)."
    assert one["change"] is None
    before = chart.trend(back((3, 50), (4, 60), (40, 70)), now=NOW, money="$")
    assert before["text"] == (
        "Median sold price over the last 30 days is $55 (2 sales); too few sales in the "
        "30 days before to compare (1)."
    )


def test_trend_counts_today_and_the_window_edges_once():
    t = chart.trend(back((0, 10), (29, 10), (30, 20), (59, 20), (60, 99)), now=NOW)
    assert (t["recent"], t["before"]) == (2, 2)


def test_the_macro_draws_axes_points_line_and_the_figures():
    c = chart.line(
        [
            {"name": "Median", "points": sales(400, 410), "draw": "line", "table": False},
            {"name": "Sales", "points": [(D, 400, EVIL), (D + dt.timedelta(days=3), 410)]},
        ],
        money="$",
        refs=[(405, "Cheapest now $405")],
    )
    html = render('{{ p.chart(c, desc=d, value_head="Price", label_head="Listing") }}', c=c, d=EVIL)
    assert html.startswith('<figure class="chart">')
    assert 'role="img" aria-label="&lt;script&gt;' in html and "<script>" not in html
    assert 'preserveAspectRatio="none"' in html and html.count('class="chart-grid"') == len(c["y"])
    assert '<path class="chart-line chart-s0" d="M0.0 100.0L100.0 0.0">' in html
    assert '<g class="chart-dots chart-s1">' in html and 'd="M0.0 100.0h0"' in html
    assert html.index("chart-dots") < html.index("chart-line"), "the line is drawn over the dots"
    assert 'class="chart-y" style="top: 0.0%"' in html and "$410" in html
    assert (
        '<li class="chart-key chart-key-ref">Cheapest now $405</li>' in html
    )  # in the legend, off the plot
    assert (
        'class="chart-legend"' in html
        and 'class="chart-key chart-key-line chart-s0">Median' in html
    )
    assert "Show the figures" in html and '<th class="r">Price</th><th>Listing</th>' in html
    assert 'class="num r" data-label="Price">$410</td>' in html


LINKED = [
    (D, 400, "Blue kettle", "https://shop.example/1?a=1&b=2"),
    (D + dt.timedelta(days=3), 410, "Red kettle", "javascript:alert(1)"),
    (D + dt.timedelta(days=6), 420, "", "https://shop.example/3"),
]


def test_a_point_may_carry_a_link_everywhere_points_go():
    c = chart.line([{"name": "Sales", "points": LINKED}], money="$")
    urls = ["https://shop.example/1?a=1&b=2", None, "https://shop.example/3"]
    assert [d.get("url") for d in c["series"][0]["dots"]] == urls  # a script is no link
    assert [r.get("url") for r in c["rows"]] == urls[::-1]
    assert [v for _, v in chart.rolling_median(LINKED)] == [400, 405, 410]
    assert chart.trend(LINKED, now=D + dt.timedelta(days=6))["recent"] == 3


def test_a_dot_shows_its_words_and_opens_its_link():
    c = chart.line([{"name": "Sales", "points": LINKED}], money="$")
    html = render("{{ p.chart(c) }}", c=c)
    dots = re.findall(r'<(a|span) class="(chart-dot[^"]*)"([^>]*)>(.*?)</\1>(?=\s*<)', html)
    assert [d[0] for d in dots] == ["a", "span", "a"] and "javascript" not in html
    assert [d[1] for d in dots] == ["chart-dot start", "chart-dot", "chart-dot end under"]
    link = 'href="https://shop.example/1?a=1&amp;b=2" target="_blank" rel="noopener noreferrer"'
    assert link in dots[0][2] and all('aria-hidden="true"' in d[2] for d in dots)
    assert dots[0][2].endswith('tabindex="-1"')  # the keyboard's link is the one in the figures
    assert '<b class="num">$400</b>' in dots[0][3] and "<span>Blue kettle</span>" in dots[0][3]
    table = html.split("<tbody>")[1]
    assert f"<a {link}>Blue kettle</a>" in table and ">Red kettle</td>" in table
    assert ">$420</a></td>" in table  # no label: the value is the link


def test_a_series_off_the_table_has_no_link_and_a_blank_label_is_none():
    off = chart.line([{"name": "B", "points": LINKED, "table": False}])
    assert not any("url" in d for d in off["series"][0]["dots"])  # only a pointer could open it
    blank = chart.line([{"name": "B", "points": [(D, 400, "  ", "https://shop.example/1")]}])
    assert ">400</a></td>" in render("{{ p.chart(c) }}", c=blank)


def test_the_chart_draws_when_a_missing_value_is_an_error():
    env = jinja2.Environment(
        loader=jinja2.DictLoader({}), autoescape=True, undefined=jinja2.StrictUndefined
    )
    pages.register(env, "sleeper", [("deals", "Deals", "/")])
    page = env.from_string('{% import "fieldkit_page.html" as p %}{{ p.chart(c) }}')
    assert "chart-tip" in page.render(c=chart.line([{"name": "S", "points": sales(1, 2)}]))


def test_the_macro_with_nothing_to_draw_is_the_empty_state():
    html = render('{{ p.chart(c, empty_text="Not enough sales yet.") }}', c=chart.line([]))
    assert html == '<div class="state">\n  <p class="muted">Not enough sales yet.</p>\n</div>'
    assert "Not enough sales yet." in render(
        '{{ p.chart(none, empty_text="Not enough sales yet.") }}'
    )


def test_the_chart_is_styled_with_tokens_and_documented():
    sheet = (design.PATH / "app.css").read_text()
    block = sheet.split("/* Chart:")[1].split("@media (prefers-reduced-motion")[0]
    assert "vector-effect: non-scaling-stroke" in block and not re.search(
        r"#[0-9a-f]{3,8}\b", block
    )
    assert "var(--accent)" in block and "oklch" not in block
    assert "p.chart(" in (design.PATH / "reference.html").read_text()
    assert "**Chart**" in (design.PATH.parent.parent / "DESIGN.md").read_text()
