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

    def open_page(options="", size="1600,1000"):
        key = (options, size)
        if key not in cache:
            address = page.as_uri() + "#" + "&".join(filter(None, [options, "dump"]))
            result = subprocess.run(
                [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
                 f"--user-data-dir={folder / 'profile'}", f"--window-size={size}",
                 "--virtual-time-budget=8000", "--dump-dom", address],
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
        assert [data[2] for data in trace["customdata"]] == [row[2][:8] for row in rows]
        assert [data[5] for data in trace["customdata"]] == [expected_change(row) for row in rows]
        star = "* " if repo["pending"] else ""
        assert {data[0] for data in trace["customdata"]} == {star + repo_label(payload, repo)}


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
    dom, dump = load()
    messages = [data[4] for trace in dump["traces"] for data in trace["customdata"]]
    hostile = [message for message in messages if "script" in message or "onerror" in message or "%{x}" in message]
    assert len(hostile) == 3
    assert all("<" not in message and ">" not in message for message in messages)
    without_payload = re.sub(r'<script type="application/json" id="payload">.*?</script>', "", dom, flags=re.S)
    without_dump = re.sub(r'<script id="dump" type="application/json">.*?</script>', "", without_payload, flags=re.S)
    assert "<img src=x" not in without_dump and "<img src=\"x\"" not in without_dump
    assert "alert(1)</script>" not in without_dump
