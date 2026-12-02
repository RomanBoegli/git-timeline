import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from gittimeline.collect import collect_commits, find_git_repos, name_folders

EVERYONE = [re.compile(".*@example.com")]


@pytest.fixture(scope="module")
def repos(base_dirs):
    return find_git_repos(base_dirs)


@pytest.fixture(scope="module")
def collected(repos):
    since = datetime.now() - timedelta(days=5)
    result = collect_commits(repos, ["_all_"], EVERYONE, since, 0, 23)
    return {(repo["folder"], repo["name"]): repo for repo in result}


def test_discovery_stops_at_repository_roots(repos):
    labels = sorted(f"{repo.folder}/{repo.name}" for repo in repos)
    assert labels == [
        "private/same-name", "work/ahead", "work/clean", "work/container", "work/dirty", "work/gone",
        "work/local-only", "work/never-pushed", "work/same-name", "work/stats", "work/team/same-name",
    ]


def test_nested_repositories_are_opt_in(base_dirs):
    nested = find_git_repos(base_dirs, include_nested=True)
    inside_container = sorted(repo.name for repo in nested if repo.name.startswith("container"))
    assert inside_container == ["container", "container/vendor/deep/nested"]  # node_modules is never searched


def test_same_base_dir_twice_does_not_duplicate(base_dirs, repos):
    assert len(find_git_repos(base_dirs + base_dirs[:1])) == len(repos)


def test_missing_base_dir_is_skipped(base_dirs, repos, capsys):
    assert len(find_git_repos(base_dirs + ["/nonexistent/place"])) == len(repos)
    assert "not a directory" in capsys.readouterr().err


@pytest.mark.parametrize("base_dirs, labels", [
    (["~/Documents/GitHub", "~/Documents/GitLab"], ["GitHub", "GitLab"]),
    (["~/a/src", "~/b/src", "~/c"], ["a/src", "b/src", "c"]),
    (["/x/a/b/src", "/y/c/b/src"], ["a/b/src", "c/b/src"]),
    (["~/x", "~/x"], ["x", "x"]),
    (["~/x/"], ["x"]),
])
def test_folder_labels_only_grow_where_they_clash(base_dirs, labels):
    assert name_folders(base_dirs) == labels


@pytest.mark.parametrize("name, pending", [
    ("local-only", False),    # no remote at all: local by design
    ("ahead", True),          # unpushed commit on a tracked branch
    ("never-pushed", True),   # branch without upstream holding commits no remote has
    ("clean", False),         # branch without upstream, but nothing unpublished on it
    ("dirty", True),          # untracked file
    ("gone", False),          # upstream deleted, commits are on the remote's main
    ("stats", False),
    ("container", True),      # the nested repositories are untracked content
])
def test_pending_flag(collected, name, pending):
    assert collected[("work", name)]["pending"] is pending


def test_change_statistics(collected):
    commits = {commit["message"].splitlines()[0]: commit for commit in collected[("work", "stats")]["commits"]}
    assert len(commits) == 7
    assert commits["first commit"]["message"] == "first commit\n\nwith a body line"
    big = commits["add big file"]
    assert (big["insertions"], big["deletions"], big["files"], big["is_merge"]) == (300, 0, 1, False)
    rename = commits["rename only"]
    assert (rename["insertions"], rename["deletions"], rename["files"]) == (0, 0, 1)
    binary = commits["add binary"]
    assert (binary["insertions"], binary["deletions"], binary["files"]) == (0, 0, 1)
    merge = commits["merge side"]
    assert merge["is_merge"] and merge["insertions"] == merge["deletions"] == 0


def test_branches_and_order(collected):
    stats = collected[("work", "stats")]["commits"]
    by_subject = {commit["message"].splitlines()[0]: commit for commit in stats}
    assert by_subject["side work"]["branches"] == ["main", "side"]
    assert by_subject["main work"]["branches"] == ["main"]
    dates = [commit["date"] for commit in stats]
    assert dates == sorted(dates, reverse=True)
    assert all(len(commit["hash"]) == 40 for commit in stats)


def test_filters(repos):
    since = datetime.now() - timedelta(days=5)
    only_feature = collect_commits(repos, ["feature"], EVERYONE, since, 0, 23)
    assert [repo["name"] for repo in only_feature] == ["never-pushed"]
    assert {branch for commit in only_feature[0]["commits"] for branch in commit["branches"]} == {"feature"}

    assert collect_commits(repos, ["_all_"], [re.compile("nobody@")], since, 0, 23) == []

    other_hour = (datetime.now().hour + 2) % 24
    assert collect_commits(repos, ["_all_"], EVERYONE, since, other_hour, other_hour) == []

    assert collect_commits(repos, ["_all_"], EVERYONE, datetime.now() + timedelta(hours=1), 0, 23) == []


def test_unreadable_repository_is_skipped(workspace, base_dirs, collected, capsys):
    broken = Path(workspace) / "work" / "broken" / ".git"
    broken.mkdir(parents=True)
    try:
        since = datetime.now() - timedelta(days=5)
        result = collect_commits(find_git_repos(base_dirs), ["_all_"], EVERYONE, since, 0, 23)
    finally:
        broken.rmdir()
        broken.parent.rmdir()
    assert len(result) == len(collected)
    assert "Skipping" in capsys.readouterr().err
