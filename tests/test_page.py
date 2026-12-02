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
