# Git Timeline

Visualizes commits of multiple repositories at once.

![demo](./doc/demo.png)

## Setup

Dependencies are managed with [uv](https://docs.astral.sh/uv/).

```bash
uv sync
cp config.json.template config.json
```

`uv sync` creates a project-local `.venv` with the exact versions pinned in
`uv.lock`. To change dependencies, use `uv add <package>` / `uv remove <package>`,
or `uv lock --upgrade` to refresh the pinned versions.

## Usage

```bash
uv run gittimeline.py
```

`uv run` keeps `.venv` in sync with `uv.lock` before each run, so there is no
environment to activate.

Use a different config file with:

```bash
uv run gittimeline.py --config path/to/config.json
```

The script writes `commit_history_timeline.html` and opens it in the configured
browser.

## Configuration

Copy `config.json.template` to `config.json` and edit the local copy.
`config.json` is ignored by git so personal paths, browsers, and committer
patterns stay local.

```json
{
  "base_dirs": ["~/Documents/GitLab", "~/Documents/GitHub"],
  "branches": ["_all_"],
  "committers": ["(?i).*example.com"],
  "days": 45,
  "start_hour": 5,
  "end_hour": 22,
  "browser": "safari"
}
```

- `base_dirs`: directories that are recursively scanned for git repositories.
- `branches`: local branches to include. Use `"_all_"` or `["_all_"]` to include
  every local branch in each repository.
- `committers`: regular expressions matched against committer email addresses.
- `days`: how far back to scan.
- `start_hour` / `end_hour`: optional inclusive hour filter. Defaults to `5`
  through `22`.
- `browser`: browser name passed to Python's `webbrowser` module.
