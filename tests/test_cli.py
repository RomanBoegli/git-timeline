import json
from datetime import datetime
from pathlib import Path

import pytest

from gittimeline import cli
from gittimeline.demo import generate_demo_repos

VALID = {"base_dirs": ["~/code"], "committers": [".*"]}


def test_defaults():
    settings = cli.read_settings(VALID)
    assert settings["branches"] == ["_all_"]
    assert (settings["days"], settings["start_hour"], settings["end_hour"]) == (45, 5, 22)
    assert settings["browser"] is None
    assert settings["include_nested_repos"] is False


def test_single_strings_are_accepted():
    settings = cli.read_settings({"base_dirs": "~/code", "committers": "me@", "branches": "main"})
    assert settings["base_dirs"] == ["~/code"]
    assert settings["branches"] == ["main"]


@pytest.mark.parametrize("config", [
    {"committers": ["a"]},
    {"base_dirs": ["~/code"]},
    {**VALID, "base_dirs": []},
    {**VALID, "committers": ["("]},
    {**VALID, "days": 0},
    {**VALID, "days": True},
    {**VALID, "start_hour": 23, "end_hour": 2},
    {**VALID, "end_hour": 24},
    {**VALID, "browser": 5},
    [1],
])
def test_invalid_configs_are_rejected(config):
    with pytest.raises(cli.ConfigError):
        cli.read_settings(config)


def test_config_lookup(tmp_path, monkeypatch):
    with pytest.raises(cli.ConfigError):
        cli.find_config(str(tmp_path / "missing.json"))

    (tmp_path / "config.json").write_text(json.dumps(VALID))
    monkeypatch.chdir(tmp_path)
    assert cli.find_config() == tmp_path / "config.json"

    (tmp_path / "broken.json").write_text("{nope")
    with pytest.raises(cli.ConfigError):
        cli.load_config(tmp_path / "broken.json")


def test_config_lookup_falls_back_to_the_clone(tmp_path, monkeypatch):
    clone = Path(__file__).resolve().parent.parent
    if clone not in Path(cli.__file__).resolve().parents:
        pytest.skip("the package is not running from the clone")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    try:
        found = cli.find_config()
    except cli.ConfigError as error:  # a clone without its own config.json
        assert str(clone / "config.json") in str(error)
    else:
        assert found == clone / "config.json"


def test_demo_data_is_deterministic_and_respects_hours():
    now = datetime(2026, 12, 2, 18, 0)
    repos = generate_demo_repos(45, 9, 17, now)
    assert repos == generate_demo_repos(45, 9, 17, now)
    commits = [commit for repo in repos for commit in repo["commits"]]
    assert len(commits) > 200
    assert all(9 <= commit["date"].hour <= 17 and commit["date"] <= now for commit in commits)
    assert any(commit["is_merge"] for commit in commits)
    assert any("<script>" in commit["message"] for commit in commits)
    assert any(repo["pending"] for repo in repos)
