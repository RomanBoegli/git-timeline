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
