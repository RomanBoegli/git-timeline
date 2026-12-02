"""Command line entry point and config handling."""
import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from .collect import ALL_BRANCHES, collect_commits, find_git_repos
from .demo import generate_demo_repos
from .report import assign_colours, build_payload, colour_cache_path, open_in_browser, repo_key, write_report

CONFIG_NAME = "config.json"
DEFAULT_OUTPUT = "commit_history_timeline.html"
DEFAULT_DAYS = 45
DEFAULT_START_HOUR = 5
DEFAULT_END_HOUR = 22

class ConfigError(Exception):
    pass

def find_config(explicit_path=None):
    if explicit_path:
        path = Path(explicit_path).expanduser()
        if not path.is_file():
            raise ConfigError(f"{path} does not exist.")
        return path

    candidates = [
        Path.cwd() / CONFIG_NAME,
        Path.home() / ".config" / "git-timeline" / CONFIG_NAME,
    ]
    clone_dir = Path(__file__).resolve().parents[2]  # this file is src/gittimeline/cli.py
    if (clone_dir / "config.json.template").is_file():  # Running from a clone of the repository
        candidates.append(clone_dir / CONFIG_NAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    searched = "\n".join(f"  {candidate}" for candidate in candidates)
    raise ConfigError(
        f"no {CONFIG_NAME} found. Looked in:\n{searched}\n"
        f"Copy config.json.template to one of these locations or pass --config."
    )

def load_config(config_file_path):
    try:
        with open(config_file_path) as config_file:
            return json.load(config_file)
    except json.JSONDecodeError as error:
        raise ConfigError(f"{config_file_path} is not valid JSON ({error}).") from error

def as_list(value):
    if isinstance(value, str):
        return [value]
    return value

def read_string_list(config, key, default=None):
    if key not in config and default is None:
        raise ConfigError(f"'{key}' is missing.")
    values = as_list(config.get(key, default))
    if not isinstance(values, list) or not values or not all(isinstance(value, str) for value in values):
        raise ConfigError(f"'{key}' must be a string or a non-empty list of strings.")
    return values

def read_settings(config):
    """Validate the raw config and fill in the defaults."""
    if not isinstance(config, dict):
        raise ConfigError("the config file must contain a JSON object.")

    committers = read_string_list(config, 'committers')
    try:
        committers_patterns = [re.compile(pattern) for pattern in committers]
    except re.error as error:
        raise ConfigError(f"'committers' contains an invalid regular expression ({error}).") from error

    days = config.get('days', DEFAULT_DAYS)
    if isinstance(days, bool) or not isinstance(days, (int, float)) or days <= 0:
        raise ConfigError("'days' must be a positive number.")

    browser = config.get('browser')
    if browser is not None and not isinstance(browser, str):
        raise ConfigError("'browser' must be a string.")

    try:
        start_hour, end_hour = get_work_hours(config)
    except ValueError as error:
        raise ConfigError(str(error)) from error

    return {
        'base_dirs': read_string_list(config, 'base_dirs'),
        'branches': read_string_list(config, 'branches', [ALL_BRANCHES]),
        'committers_patterns': committers_patterns,
        'days': days,
        'start_hour': start_hour,
        'end_hour': end_hour,
        'browser': browser or None,
        'include_nested_repos': bool(config.get('include_nested_repos', False)),
    }

def get_work_hours(config):
    start_hour = config.get("start_hour", DEFAULT_START_HOUR)
    end_hour = config.get("end_hour", DEFAULT_END_HOUR)
    if not isinstance(start_hour, int) or not isinstance(end_hour, int):
        raise ValueError("start_hour and end_hour must be integers.")
    if start_hour < 0 or end_hour > 23 or start_hour > end_hour:
        raise ValueError("start_hour and end_hour must define a valid hour range between 0 and 23.")
    return start_hour, end_hour

def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive number")
    return number

def parse_args():
    parser = argparse.ArgumentParser(
        prog="git-timeline", description="Visualize commits from multiple git repositories."
    )
    parser.add_argument(
        "--config",
        help=f"Path to the JSON config file. Defaults to {CONFIG_NAME} in the current directory, "
             f"in ~/.config/git-timeline, or in the cloned repository.",
    )
    parser.add_argument("--days", type=positive_int, help="How far back to scan. Overrides the config value.")
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"Where to write the HTML file. Defaults to {DEFAULT_OUTPUT} in the current directory.",
    )
    parser.add_argument("--no-open", action="store_true", help="Write the HTML file without opening a browser.")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Build the report from generated sample data. Needs no config file and reads no repository.",
    )
    parser.add_argument(
        "--cdn",
        action="store_true",
        help="Load plotly.js from a CDN instead of embedding it. The file gets much smaller "
             "but needs an internet connection to be viewed.",
    )
    return parser.parse_args()

def main():
    args = parse_args()
    now = datetime.now()
    if args.demo:
        days = args.days if args.days is not None else DEFAULT_DAYS
        start_hour, end_hour, browser = DEFAULT_START_HOUR, DEFAULT_END_HOUR, None
        now = now.replace(hour=18, minute=0, second=0, microsecond=0)
        repos = generate_demo_repos(days, start_hour, end_hour, now)
    else:
        try:
            settings = read_settings(load_config(find_config(args.config)))
        except ConfigError as error:
            sys.exit(f"Config error: {error}")
        if shutil.which("git") is None:
            sys.exit("git was not found on the PATH.")

        days = args.days if args.days is not None else settings['days']
        start_hour, end_hour, browser = settings['start_hour'], settings['end_hour'], settings['browser']

        found = find_git_repos(settings['base_dirs'], settings['include_nested_repos'])
        time_back_scope = now - timedelta(days=days)
        repos = collect_commits(
            found, settings['branches'], settings['committers_patterns'], time_back_scope, start_hour, end_hour
        )
        if not repos:
            sys.exit(f"No matching commits in the last {days:g} days ({len(found)} repositories searched).")

    # Real repositories keep their colour between runs (the sample report always looks the same).
    # The busiest ones are served first, so they get the strongest colours.
    by_activity = sorted(repos, key=lambda repo: (-len(repo['commits']), repo_key(repo)))
    colours = assign_colours([repo_key(repo) for repo in by_activity], None if args.demo else colour_cache_path())
    payload = build_payload(repos, days, start_hour, end_hour, now, colours, demo=args.demo)
    output_path = Path(args.output).expanduser()
    write_report(payload, output_path, use_cdn=args.cdn)
    print(f"Timeline with {len(payload['commits'])} commits from {len(repos)} repositories saved to {output_path}")
    if not args.no_open:
        open_in_browser(output_path, browser)
