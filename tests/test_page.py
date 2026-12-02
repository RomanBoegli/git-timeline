"""Load the generated report in headless Chrome and check what the page's own script drew.

Skipped when no Chrome or Chromium is installed.
"""
import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

from gittimeline import report
from gittimeline.demo import generate_demo_repos

NOW = datetime(2026, 12, 2, 18, 0)
SYMBOLS = ["circle", "square", "diamond", "cross", "x", "triangle-up"]


def find_chrome():
    candidates = [
        os.environ.get("CHROME"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    return next((path for path in candidates if path and Path(path).exists()), None)


CHROME = find_chrome()
pytestmark = pytest.mark.skipif(CHROME is None, reason="needs Chrome or Chromium")


@pytest.fixture(scope="module")
def payload():
    repos = generate_demo_repos(45, 5, 22, NOW)
    colours = report.assign_colours([report.repo_key(repo) for repo in repos])
    return report.build_payload(repos, 45, 5, 22, NOW, colours, demo=True)


@pytest.fixture(scope="module")
def load(payload, tmp_path_factory):
    """Return a function that opens the report with the given address options and returns (dom, dump)."""
    folder = tmp_path_factory.mktemp("page")
    page = folder / "report.html"
    report.write_report(payload, page, use_cdn=False)
    cache = {}

    def open_page(options="", size="1600,1000", flags=()):
        key = (options, size, tuple(flags))
        if key not in cache:
            address = page.as_uri() + "#" + "&".join(filter(None, [options, "dump"]))
            # a fresh browser profile each time, so remembered preferences cannot leak between checks
            result = subprocess.run(
                [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
                 f"--user-data-dir={folder / f'profile-{len(cache)}'}", f"--window-size={size}",
                 "--virtual-time-budget=8000", *flags, "--dump-dom", address],
                capture_output=True, text=True, timeout=120,
            )
            dom = result.stdout
            match = re.search(r'<script id="dump" type="application/json">(.*?)</script>', dom, re.S)
            cache[key] = (dom, json.loads(match.group(1)) if match else None)
        return cache[key]

    return open_page


def repo_label(payload, repo):
    return f"{payload['folders'][repo['folder']]}/{repo['name']}"


def expected_change(row):
    if row[8]:
        return "merge commit"
    files = "1 file" if row[7] == 1 else f"{row[7]:,} files"
    return f"+{row[5]:,} / −{row[6]:,} lines in {files}"


def test_page_draws_without_errors(load):
    dom, dump = load()
    assert 'data-ready="1"' in dom
    assert 'data-errors="0"' in dom
    assert dump is not None


def test_timeline_matches_the_payload(load, payload):
    _dom, dump = load()
    assert len(dump["traces"]) == len(payload["repos"])
    for index, (repo, trace) in enumerate(zip(payload["repos"], dump["traces"])):
        rows = [row for row in payload["commits"] if row[0] == index]
        # x keeps the full timestamp (commits drift right during the day), y is the time of day
        assert trace["x"] == [row[1] for row in rows]
        assert trace["y"] == [row[1][11:16] for row in rows]
        assert trace["symbol"] == SYMBOLS[repo["folder"] % len(SYMBOLS)]
        sizes = [7 + 3.5 * min(math.log10(1 + row[5] + row[6]), 4) for row in rows]
        assert trace["size"] == pytest.approx(sizes)
        # Plotly reports the hovered commit but draws no label of its own; the page shows a card instead
        assert trace["hoverinfo"] == "none"
        assert trace["tips"] == [expected_tip(payload, row) for row in rows]


WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def expected_tip(payload, row):
    """What the hover card says about a commit."""
    repo = payload["repos"][row[0]]
    lines = row[9].split("\n")
    body = " ".join(" ".join(lines[1:]).split())
    if len(body) > 180:
        body = body[:177].rstrip() + "..."
    when = datetime.strptime(row[1], "%Y-%m-%d %H:%M:%S")
    return {
        "repo": repo_label(payload, repo),
        "pending": repo["pending"],
        "subject": " ".join(lines[0].split()),
        "body": body,
        "when": f"{WEEKDAY_NAMES[when.weekday()]}, {when:%b} {when.day}, {when.year} · {when:%H:%M}",
        "branches": row[4],
        "change": expected_change(row),
        "hash": row[2][:8],
        "committer": row[3],
    }


def test_hover_card(load, payload):
    # the commit whose message tries to inject markup, with its repository shown alone
    repo_index, commit_index, row = next(
        (row[0], [r for r in payload["commits"] if r[0] == row[0]].index(row), row)
        for row in payload["commits"] if "<script>" in row[9]
    )
    dom, dump = load(f"only={repo_index}&act=hover:{repo_index}:{commit_index}")
    tip = dump["tip"]
    facts = expected_tip(payload, row)
    assert tip["hidden"] is False
    assert tip["text"] == [
        facts["repo"], facts["subject"], *([facts["body"]] if facts["body"] else []),
        "When", facts["when"], "Branch", facts["branches"], "Change", facts["change"],
        "Commit", facts["hash"], "Committer", facts["committer"],
    ]
    assert "<script>alert(1)</script>" in facts["subject"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in dom  # shown as text, not run

    added = half_up(5 * row[5] / (row[5] + row[6]))
    added = min(max(added, 1 if row[5] else 0), 4 if row[6] else 5)
    assert tip["blocks"] == ["is-added"] * added + ["is-removed"] * (5 - added)

    left, top, right, bottom = tip["box"]
    width, height = tip["viewport"]
    assert 0 <= left < right <= width and 0 <= top < bottom <= height
    ring_left, ring_top, ring_size = tip["ring"]
    assert ring_size == pytest.approx(7 + 3.5 * min(math.log10(1 + row[5] + row[6]), 4) + 10, abs=0.01)
    plot = dump["plot"]
    assert plot["left"] <= ring_left <= plot["left"] + plot["width"]
    assert plot["top"] <= ring_top <= plot["top"] + plot["height"]


@pytest.mark.parametrize("options", ["", "range=14", "range=30", "range=all"])
def test_x_axis_has_a_row_of_hours_and_a_row_of_days(load, options):
    _dom, dump = load(options)
    start, end = (datetime.strptime(text, "%Y-%m-%d %H:%M:%S") for text in dump["range"])
    pixels_per_day = dump["plot"]["width"] / ((end - start) / timedelta(days=1))
    hours = next((step for step in (1, 2, 3, 6, 12) if pixels_per_day * step / 24 >= 26), None)
    days = next((step for step in (1, 2, 7, 14) if pixels_per_day * step >= 88), 28)
    assert dump["steps"] == {"hours": hours, "days": days}
    axis = dump["axis"]
    assert axis["dayStep"] == days
    assert axis["dayLabels"] == ("period" if days == 1 else "instant")
    assert axis["hoursShown"] is (hours is not None)
    if hours:
        assert axis["hourStep"] == hours
    assert axis["sameRange"] is True


def test_default_view_labels_every_day_and_every_sixth_hour(load):
    _dom, dump = load()
    assert dump["steps"] == {"hours": 6, "days": 1}
    _dom, month = load("range=30")
    assert month["steps"]["hours"] is None and month["steps"]["days"] > 1
    # zooming out later relabels the axis the same way
    _dom, zoomed = load("act=preset:30")
    assert zoomed["steps"] == month["steps"]
    assert zoomed["axis"] == month["axis"]


def test_repository_list_fits_its_names_and_can_be_resized(load):
    _dom, dump = load()
    panel = dump["panel"]
    # opened at the width that fits the longest name: every row on one line, nothing cut off
    assert panel["width"] == panel["fitted"] == pytest.approx(panel["actual"], abs=1)
    assert len(set(panel["rowHeights"])) == 1 and panel["cutOff"] == 0
    assert panel["svg"] == pytest.approx(panel["chart"], abs=1)

    _dom, wider = load("act=key:ArrowLeft;key:ArrowLeft")
    assert wider["panel"]["width"] == panel["width"] + 48
    assert wider["panel"]["actual"] == pytest.approx(panel["actual"] + 48, abs=1)
    # the timeline gives up the room and is redrawn at its new width
    assert wider["panel"]["chart"] == pytest.approx(panel["chart"] - 48, abs=1)
    assert wider["panel"]["svg"] == pytest.approx(wider["panel"]["chart"], abs=1)
    assert wider["plot"]["width"] == pytest.approx(dump["plot"]["width"] - 48, abs=1)

    _dom, narrow = load("act=key:End")
    assert narrow["panel"]["width"] == 220 and narrow["panel"]["cutOff"] > 0
    assert len(set(narrow["panel"]["rowHeights"])) == 1  # still one line each, cut with an ellipsis

    _dom, widest = load("act=key:Home")
    assert widest["panel"]["width"] == widest["panel"]["max"]
    assert widest["panel"]["chart"] >= 420

    _dom, refit = load("panel=500&act=fit")
    assert refit["panel"]["width"] == refit["panel"]["fitted"]

    _dom, given = load("panel=500")
    assert given["panel"]["width"] == 500


LIGHT_PALETTE = [
    "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948",
    "#03478f", "#a73b04", "#00764f", "#a97204", "#aa4c71", "#014b01", "#381b95", "#a10f1c",
    "#7eace8", "#feb397", "#92d9b6", "#fece8c", "#fec3d6", "#71ad6c", "#918fe3", "#fb9992",
]
DARK_PALETTE = [
    "#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9", "#e66767",
    "#1d66b9", "#ae3c03", "#017954", "#9e6700", "#aa3462", "#067d06", "#7065be", "#ba4a4b",
    "#8fbefb", "#f6a486", "#8bcbac", "#eec28a", "#f49eb7", "#89d083", "#c6c3fe", "#feb4b1",
]
LIGHT = {"page": "rgb(243, 245, 248)", "chart": "#ffffff", "outline": "#000000", "palette": LIGHT_PALETTE}
DARK = {"page": "rgb(30, 35, 43)", "chart": "#272d37", "outline": "#14181d", "palette": DARK_PALETTE}


def assert_theme(dump, payload, expected):
    theme = dump["theme"]
    assert theme["page"] == expected["page"]
    assert theme["chart"] == expected["chart"] and theme["outline"] == expected["outline"]
    colours = [expected["palette"][repo["colour"]] for repo in payload["repos"]]
    assert theme["swatches"] == colours
    assert [trace["colour"] for trace in dump["traces"]] == colours
    assert theme["bars"] > 0  # the bars of the visible window carry the theme's accent


def test_light_and_dark_theme(load, payload):
    _dom, default = load()
    assert default["theme"]["choice"] == "auto" and default["theme"]["attribute"] is None
    assert default["theme"]["pressed"] == ["Auto"]
    assert_theme(default, payload, LIGHT)  # the test browser's system setting is light

    _dom, dark = load("theme=dark")
    assert dark["theme"]["attribute"] == "dark" and dark["theme"]["pressed"] == ["Dark"]
    assert_theme(dark, payload, DARK)
    assert dark["tiles"] == default["tiles"] and dark["range"] == default["range"]

    _dom, light = load("theme=light")
    assert light["theme"]["attribute"] == "light"
    assert_theme(light, payload, LIGHT)


def test_switching_the_theme_keeps_the_view(load, payload):
    _dom, before = load("range=14&hide=2&highlight=5")
    _dom, after = load("range=14&hide=2&highlight=5&act=theme:dark")
    assert_theme(after, payload, DARK)
    assert after["theme"]["choice"] == "dark" and after["theme"]["pressed"] == ["Dark"]
    for key in ("range", "preset", "hidden", "tiles", "steps"):
        assert after[key] == before[key]
    assert [trace["visible"] for trace in after["traces"]] == [trace["visible"] for trace in before["traces"]]
    assert [trace["opacity"] for trace in after["traces"]] == [trace["opacity"] for trace in before["traces"]]
    assert [trace["x"] for trace in after["traces"]] == [trace["x"] for trace in before["traces"]]


def test_auto_follows_a_dark_system(load, payload):
    _dom, dump = load(flags=("--force-dark-mode",))
    if dump["theme"]["active"] != "dark":
        pytest.skip("this browser does not report a dark system setting when asked to")
    assert dump["theme"]["choice"] == "auto" and dump["theme"]["attribute"] is None
    assert_theme(dump, payload, DARK)
    # an explicit choice wins over the system
    _dom, light = load("theme=light", flags=("--force-dark-mode",))
    assert_theme(light, payload, LIGHT)


def test_no_hover_card_without_hovering(load):
    _dom, dump = load()
    assert dump["tip"]["hidden"] is True and dump["crosshair"]["hidden"] is True


@pytest.mark.parametrize("x, y", [(0.5, 0.25), (0.1, 0.9)])
def test_live_coordinates_follow_the_pointer(load, payload, x, y):
    _dom, dump = load(f"act=move:{x}:{y}")
    assert dump["crosshair"]["hidden"] is False
    plot = dump["plot"]
    # synthetic mouse events land on whole pixels, so allow one pixel of slack on either axis
    start, end = (datetime.strptime(text, "%Y-%m-%d %H:%M:%S") for text in dump["range"])
    expected = start + (end - start) * x
    weekday, rest = dump["crosshair"]["date"].split(", ")
    shown = datetime.strptime(f"{expected.year} {rest}", "%Y %b %d · %H:%M")
    assert abs(shown - expected) <= (end - start) / plot["width"] + timedelta(minutes=1)
    assert weekday == WEEKDAY_NAMES[shown.weekday()]
    # the y axis counts minutes from the first hour; the top of the plot is the end of its range
    low, high = dump["yrange"]
    minute = payload["meta"]["startHour"] * 60 + (high - (high - low) * y)
    hours, minutes = map(int, dump["crosshair"]["time"].split(":"))
    assert abs(hours * 60 + minutes - minute) <= (high - low) / plot["height"] + 1


def test_timeline_opens_on_the_latest_eight_days(load, payload):
    _dom, dump = load()
    last = datetime.strptime(max(row[1] for row in payload["commits"]), "%Y-%m-%d %H:%M:%S")
    end = last + timedelta(days=1)
    assert dump["range"] == [
        (end - timedelta(days=8)).strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"),
    ]
    assert dump["categories"] == (22 + 1 - 5) * 60 + 1
    assert dump["tickvals"] == [f"{hour:02d}:00" for hour in range(5, 24)]


def view_stats(payload, start, end):
    """Per repository: commits, lines and latest commit inside [start, end], and over the whole period."""
    stats = []
    for index, repo in enumerate(payload["repos"]):
        rows = [row for row in payload["commits"] if row[0] == index]
        seen = [row for row in rows if start <= row[1] <= end]
        stats.append({
            "index": index,
            "label": repo_label(payload, repo),
            "pending": repo["pending"],
            "count": len(seen),
            "lines": sum(row[5] + row[6] for row in seen),
            "last": max((row[1] for row in seen), default=""),
            "total_count": len(rows),
            "total_lines": sum(row[5] + row[6] for row in rows),
            "total_last": max(row[1] for row in rows),
        })
    return stats


def descending(text):
    """Sort key that orders strings from high to low."""
    return [-ord(character) for character in text] + [0]


def recent_key(stat):
    return (descending(stat["last"]) if stat["last"] else [1], descending(stat["total_last"]), stat["label"])


SORT_KEYS = {
    "recent": recent_key,
    "name": lambda stat: stat["label"],
    "commits": lambda stat: (-stat["count"], -stat["total_count"], stat["label"]),
    "lines": lambda stat: (-stat["lines"], -stat["total_lines"], stat["label"]),
    "pending": lambda stat: (not stat["pending"], recent_key(stat)),
}


def test_repository_list_replaces_the_legend(load, payload):
    _dom, dump = load()
    assert dump["showlegend"] is False
    assert dump["sort"] == "recent"
    rows = {row["index"]: row for row in dump["rows"]}
    stats = view_stats(payload, *dump["range"])
    for index, repo in enumerate(payload["repos"]):
        branches = repo["branches"][:3]
        extra = f", +{len(repo['branches']) - 3}" if len(repo["branches"]) > 3 else ""
        assert rows[index]["text"] == f"{repo_label(payload, repo)} ({', '.join(branches)}{extra})"
        assert rows[index]["pending"] is repo["pending"]
        assert rows[index]["count"] == f"{stats[index]['count']:,}"
        assert rows[index]["pressed"] == "true"


@pytest.mark.parametrize("sort", ["recent", "name", "commits", "lines", "pending"])
def test_sort_orders(load, payload, sort):
    _dom, dump = load(f"sort={sort}")
    assert dump["sort"] == sort
    expected = [stat["index"] for stat in sorted(view_stats(payload, *dump["range"]), key=SORT_KEYS[sort])]
    assert [row["index"] for row in dump["rows"]] == expected


def test_hiding_and_highlighting(load, payload):
    _dom, dump = load("hide=1,4&highlight=2")
    assert dump["hidden"] == [1, 4]
    assert [trace["visible"] for trace in dump["traces"]] == [i not in (1, 4) for i in range(len(payload["repos"]))]
    assert [trace["opacity"] for trace in dump["traces"]] == [1 if i == 2 else 0.12 for i in range(len(payload["repos"]))]
    pressed = {row["index"]: row["pressed"] for row in dump["rows"]}
    assert pressed[1] == pressed[4] == "false" and pressed[0] == "true"

    _dom, only = load("only=3")
    assert [trace["visible"] for trace in only["traces"]] == [i == 3 for i in range(len(payload["repos"]))]


def half_up(value):
    return math.floor(value + 0.5)


def median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else half_up((ordered[middle - 1] + ordered[middle]) / 2)


def clock(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def expected_tiles(payload, start, end, hidden=()):
    """What the summary tiles must show for the visible range and the repositories switched on."""
    rows = [row for row in payload["commits"] if row[0] not in hidden and start <= row[1] <= end]
    days = {}
    for row in rows:
        minute = int(row[1][11:13]) * 60 + int(row[1][14:16])
        first, last = days.get(row[1][:10], (minute, minute))
        days[row[1][:10]] = (min(first, minute), max(last, minute))
    parse = lambda text: datetime.strptime(text, "%Y-%m-%d %H:%M:%S")  # noqa: E731
    generated = parse(payload["meta"]["generated"])
    low = max(parse(start), generated - timedelta(days=payload["meta"]["days"]))
    high = min(parse(end), generated)
    days_in_view = 0 if high <= low else ((high - timedelta(seconds=1)).date() - low.date()).days + 1
    shown = [repo for index, repo in enumerate(payload["repos"]) if index not in hidden]
    per_day = Decimal(len(rows)) / Decimal(len(days)) if days else None
    return {
        "commits": f"{len(rows):,}",
        "commits-note": f"{per_day.quantize(Decimal('0.1'), ROUND_HALF_UP)} per active day" if days else "none in view",
        "days": f"{len(days)} of {days_in_view}",
        "repos": str(len({row[0] for row in rows})),
        "repos-note": f"of {len(shown)} shown, {len(hidden)} hidden" if hidden else f"of {len(shown)} in this report",
        "lines": f"+{sum(row[5] for row in rows):,} −{sum(row[6] for row in rows):,}",
        "hours": f"{clock(median([d[0] for d in days.values()]))} – {clock(median([d[1] for d in days.values()]))}" if days else "–",
        "pending": f"{sum(repo['pending'] for repo in shown)} of {len(shown)}",
    }


@pytest.mark.parametrize("options, hidden", [
    ("", ()),
    ("range=all", ()),
    ("range=14&hide=1,4", (1, 4)),
    ("only=7", tuple(i for i in range(14) if i != 7)),
])
def test_tiles_describe_the_selection(load, payload, options, hidden):
    _dom, dump = load(options)
    assert dump["hidden"] == list(hidden)
    assert dump["tiles"] == expected_tiles(payload, *dump["range"], hidden=hidden)


def test_period_buttons(load, payload):
    _dom, opened = load()
    assert opened["presets"] == ["7 days", "14 days", "30 days", "All"]
    assert opened["preset"] == 7

    _dom, everything = load("act=preset:all")
    assert everything["preset"] == "all"
    first, last = min(row[1] for row in payload["commits"]), max(row[1] for row in payload["commits"])
    assert everything["range"][0] < first and everything["range"][1] > last
    assert everything["tiles"]["commits"] == f"{len(payload['commits']):,}"
    assert everything["tiles"] == expected_tiles(payload, *everything["range"])
    # the list's counts follow the visible period too
    counts = {row["index"]: row["count"] for row in everything["rows"]}
    assert counts == {s["index"]: f"{s['total_count']:,}" for s in view_stats(payload, *everything["range"])}

    _dom, month = load("range=30")
    assert month["preset"] == 30


def test_clicking_rows(load, payload):
    everyone = list(range(len(payload["repos"])))
    _dom, toggled = load("act=click:3;click:5;click:3")
    assert toggled["hidden"] == [5]
    assert toggled["tiles"] == expected_tiles(payload, *toggled["range"], hidden=(5,))

    _dom, isolated = load("act=click:3;dblclick:5")
    assert isolated["hidden"] == [i for i in everyone if i != 5]

    _dom, restored = load("act=dblclick:5;dblclick:5")
    assert restored["hidden"] == []

    _dom, shown = load("act=click:2;click:9;showall;sort:name")
    assert shown["hidden"] == [] and shown["sort"] == "name"
    assert [row["index"] for row in shown["rows"]] == everyone


def test_commits_per_day(load, payload):
    _dom, dump = load("hide=2")
    generated = datetime.strptime(payload["meta"]["generated"], "%Y-%m-%d %H:%M:%S")
    days = [(generated - timedelta(days=back)).strftime("%Y-%m-%d") for back in range(payload["meta"]["days"], -1, -1)]
    assert dump["daily"]["days"] == days
    counts = {day: 0 for day in days}
    for row in payload["commits"]:
        if row[0] != 2:
            counts[row[1][:10]] += 1
    assert dump["daily"]["counts"] == [counts[day] for day in days]
    start, end = dump["range"]
    assert dump["daily"]["emphasised"] == [f"{day} 23:59:59" >= start and f"{day} 00:00:00" < end for day in days]
    assert any(dump["daily"]["emphasised"]) and not all(dump["daily"]["emphasised"])


def test_choosing_a_day_zooms_the_timeline(load, payload):
    latest = datetime.strptime(max(row[1] for row in payload["commits"])[:10], "%Y-%m-%d")
    day = (latest - timedelta(days=3)).strftime("%Y-%m-%d")
    following = (latest - timedelta(days=2)).strftime("%Y-%m-%d")
    _dom, dump = load(f"act=day:{day}")
    assert dump["range"] == [f"{day} 00:00:00", f"{following} 00:00:00"]
    assert dump["preset"] is None
    assert dump["tiles"]["commits"] == str(sum(row[1].startswith(day) for row in payload["commits"]))
    assert dump["tiles"]["days"] == "1 of 1"
    assert dump["daily"]["emphasised"] == [candidate == day for candidate in dump["daily"]["days"]]


@pytest.mark.parametrize("options, hidden", [("", ()), ("range=all&hide=0,7", (0, 7))])
def test_weekday_by_hour(load, payload, options, hidden):
    _dom, dump = load(options)
    start, end = dump["range"]
    first_hour, last_hour = payload["meta"]["startHour"], payload["meta"]["endHour"]
    counts = [[0] * (last_hour - first_hour + 1) for _ in range(7)]
    for row in payload["commits"]:
        if row[0] not in hidden and start <= row[1] <= end:
            when = datetime.strptime(row[1], "%Y-%m-%d %H:%M:%S")
            counts[when.weekday()][when.hour - first_hour] += 1
    assert dump["heat"]["counts"] == counts
    busiest = max(max(row) for row in counts)
    levels = [[0 if count == 0 else max(1, math.ceil(count / busiest * 7)) for count in row] for row in counts]
    assert dump["heat"]["levels"] == levels
    assert sum(map(sum, counts)) == int(dump["tiles"]["commits"].replace(",", ""))
    weekday, hour = next((w, h) for w, row in enumerate(counts) for h, count in enumerate(row) if count == busiest)
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    plural = "commit" if busiest == 1 else "commits"
    assert dump["heat"]["note"] == f"Busiest: {names[weekday]} {first_hour + hour:02d}:00, {busiest} {plural}"
    first = counts[0][0]
    assert dump["heat"]["firstCell"] == f"Mon {first_hour:02d}:00–{first_hour + 1:02d}:00: {first} commit{'' if first == 1 else 's'}"


def expected_list_rows(payload, start, end, hidden=(), query=""):
    """The commits of the selection, newest first, as the table shows them."""
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    rows = []
    for row in reversed(payload["commits"]):
        repo = payload["repos"][row[0]]
        label = repo_label(payload, repo)
        haystack = "\n".join([row[9], label, row[4], row[3], row[2]]).lower()
        if row[0] in hidden or not start <= row[1] <= end or query not in haystack:
            continue
        when = datetime.strptime(row[1], "%Y-%m-%d %H:%M:%S")
        rows.append({
            "hash": row[2],
            "cells": [
                f"{names[when.weekday()]}, {when:%b} {when.day} · {when:%H:%M}",
                label,
                row[4],
                " ".join(row[9].split("\n")[0].split()),
                "merge" if row[8] else f"+{row[5]:,} −{row[6]:,}",
                row[2][:8],
            ],
        })
    return rows


def test_commit_list(load, payload):
    _dom, dump = load("range=all&hide=1")
    expected = expected_list_rows(payload, *dump["range"], hidden=(1,))
    assert len(expected) > 100
    assert dump["list"]["count"] == f"100 of {len(expected):,}"
    assert dump["list"]["hashes"] == [row["hash"] for row in expected[:100]]
    assert dump["list"]["rows"] == [row["cells"] for row in expected[:3]]
    assert dump["list"]["moreHidden"] is False and dump["list"]["more"] == "Show 100 more"

    _dom, more = load("range=all&hide=1&act=more")
    assert more["list"]["hashes"] == [row["hash"] for row in expected[:200]]

    _dom, default = load()
    in_view = expected_list_rows(payload, *default["range"])
    assert default["list"]["count"] == f"{len(in_view):,}" and default["list"]["moreHidden"] is True
    assert default["list"]["hashes"] == [row["hash"] for row in in_view]


def test_commit_search(load, payload):
    _dom, dump = load("range=all&act=search:Checkout")
    expected = expected_list_rows(payload, *dump["range"], query="checkout")
    assert 0 < len(expected) < len(payload["commits"])
    assert dump["list"]["query"] == "checkout"
    assert dump["list"]["hashes"] == [row["hash"] for row in expected][:100]

    _dom, by_repo = load("range=all&q=oss/cli-toolkit")
    assert set(row[1] for row in by_repo["list"]["rows"]) == {"oss/cli-toolkit"}

    _dom, nothing = load("range=all&q=no-such-text-anywhere")
    assert nothing["list"]["count"] == "0" and nothing["list"]["emptyHidden"] is False


def test_text_from_repositories_never_becomes_markup(load):
    dom, dump = load("range=all")
    subjects = [tip["subject"] for trace in dump["traces"] for tip in trace["tips"]]
    hostile = [subject for subject in subjects if "<script>" in subject or "onerror" in subject or "%{x}" in subject]
    assert len(hostile) == 3
    # the commit list shows them, as text
    assert "&lt;img src=x onerror=alert(1)&gt;" in dom
    without_payload = re.sub(r'<script type="application/json" id="payload">.*?</script>', "", dom, flags=re.S)
    without_dump = re.sub(r'<script id="dump" type="application/json">.*?</script>', "", without_payload, flags=re.S)
    assert "<img src=x" not in without_dump and "<img src=\"x\"" not in without_dump
    assert "alert(1)</script>" not in without_dump
