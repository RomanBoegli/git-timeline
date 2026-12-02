import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from gittimeline import report
from gittimeline.demo import generate_demo_repos

NOW = datetime(2026, 12, 2, 18, 0)


@pytest.fixture(scope="module")
def repos():
    return generate_demo_repos(45, 5, 22, NOW)


@pytest.fixture(scope="module")
def payload(repos):
    colours = report.assign_colours([report.repo_key(repo) for repo in repos])
    return report.build_payload(repos, 45, 5, 22, NOW, colours, demo=True)


def test_payload_shape(repos, payload):
    assert payload["meta"]["days"] == 45 and payload["meta"]["demo"] is True
    assert payload["meta"]["generated"] == "2026-12-02 18:00:00"
    assert payload["folders"] == sorted({repo["folder"] for repo in repos})
    labels = [f"{payload['folders'][repo['folder']]}/{repo['name']}" for repo in payload["repos"]]
    assert labels == sorted(labels)
    assert len(payload["commits"]) == sum(len(repo["commits"]) for repo in repos)
    times = [row[1] for row in payload["commits"]]
    assert times == sorted(times)
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", time) for time in times)
    assert all(0 <= row[0] < len(payload["repos"]) for row in payload["commits"])


def test_payload_holds_no_paths_and_bounded_messages(repos):
    long_message = "x" * 5000
    repos = [dict(repos[0], commits=[dict(repos[0]["commits"][0], message=long_message)])]
    payload = report.build_payload(repos, 45, 5, 22, NOW, {report.repo_key(repos[0]): 0})
    assert len(payload["commits"][0][9]) == report.MESSAGE_LIMIT
    assert str(Path.home()) not in json.dumps(payload)


def test_committer_formatting():
    assert report.format_committer("4242+dev@users.noreply.github.com") == "4242+dev"
    assert report.format_committer("dev@example.com") == "dev@example.com"
    assert report.format_committer("no-at-sign") == "no-at-sign"


def test_embedded_json_cannot_close_its_script_element():
    data = report.embed_json({"message": "</script><img src=x onerror=alert(1)> & <!-- {{js}}"})
    assert "<" not in data and ">" not in data and "&" not in data
    assert json.loads(data)["message"] == "</script><img src=x onerror=alert(1)> & <!-- {{js}}"


@pytest.mark.parametrize("use_cdn", [False, True])
def test_rendered_page(payload, use_cdn):
    page = report.render_report(payload, use_cdn=use_cdn)
    assert "{{" + "payload" + "}}" not in page and "{{" + "js" + "}}" not in page
    # only the page's own three script elements exist, whatever the commit messages contain
    assert len(re.findall(r"</script", page, re.IGNORECASE)) == 3
    assert "<img src=x" not in page
    embedded = re.search(r'<script type="application/json" id="payload">(.*?)</script>', page, re.S).group(1)
    assert json.loads(embedded) == payload
    if use_cdn:
        assert re.search(r'src="https://cdn\.plot\.ly/plotly-\d+\.\d+\.\d+\.min\.js" integrity="sha256-[A-Za-z0-9+/=]+"', page)
        assert len(page) < 1_000_000
    else:
        assert "cdn.plot.ly/plotly-" not in page[:5000] and len(page) > 3_000_000


def test_placeholder_text_in_a_commit_message_is_not_expanded(repos):
    repo = dict(repos[0], commits=[dict(repos[0]["commits"][0], message="{{js}} {{plotly}}")])
    payload = report.build_payload([repo], 45, 5, 22, NOW, {report.repo_key(repo): 0})
    page = report.render_report(payload, use_cdn=True)
    assert len(re.findall(r"</script", page, re.IGNORECASE)) == 3
    assert page.count("Plotly.newPlot") == 1


def test_colours_are_remembered(tmp_path):
    cache = tmp_path / "nested" / "colors.json"
    first = report.assign_colours(["a/one", "a/two", "b/three"], cache)
    assert sorted(first.values()) == [0, 1, 2]
    assert json.loads(cache.read_text()) == first

    # a new repository does not shift the others, even when it comes first
    second = report.assign_colours(["a/aaa", "a/one", "a/two", "b/three"], cache)
    assert {key: second[key] for key in first} == first
    assert second["a/aaa"] == 3

    # repositories that are not part of this report keep their slot for later
    third = report.assign_colours(["a/two", "c/new"], cache)
    assert third["a/two"] == first["a/two"]
    assert third["c/new"] not in {third["a/two"]}
    assert json.loads(cache.read_text())["a/one"] == first["a/one"]


def test_colours_repeat_only_when_the_palette_is_exhausted(tmp_path):
    keys = [f"f/repo-{index:02d}" for index in range(report.PALETTE_SIZE + 3)]
    slots = report.assign_colours(keys, tmp_path / "colors.json")
    assert len(set(slots.values())) == report.PALETTE_SIZE
    assert all(0 <= slot < report.PALETTE_SIZE for slot in slots.values())


def test_colours_without_or_with_broken_cache(tmp_path):
    keys = ["b/busiest", "a/quiet"]  # new repositories are served in the order given
    assert report.assign_colours(keys) == {"b/busiest": 0, "a/quiet": 1}
    broken = tmp_path / "colors.json"
    broken.write_text("{not json")
    assert report.assign_colours(keys, broken) == {"b/busiest": 0, "a/quiet": 1}
    broken.write_text(json.dumps({"a/quiet": 99, "b/busiest": "blue", "other": True}))
    assert report.assign_colours(keys, broken) == {"b/busiest": 0, "a/quiet": 1}
