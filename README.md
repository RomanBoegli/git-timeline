# Git Timeline

Visualizes commits of multiple repositories at once.

![demo](./doc/demo.png)

Each marker is a commit: the date runs along the x axis, the time of day along
the y axis. Colors distinguish repositories, symbols distinguish the base
directories they were found in, and bigger markers mean more changed lines.
A `*` in front of a repository name marks uncommitted changes or unpushed
commits.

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
uv run git-timeline
```

`uv run` keeps `.venv` in sync with `uv.lock` before each run, so there is no
environment to activate. The script writes `commit_history_timeline.html` to the
current directory and opens it in the browser.

| Option | Effect |
| --- | --- |
| `--config PATH` | Use a specific config file. |
| `--days N` | Scan the last `N` days, overriding the config value. |
| `--output PATH` | Write the HTML file somewhere else. |
| `--no-open` | Write the HTML file without opening a browser. |
| `--cdn` | Load plotly.js from a CDN instead of embedding it. The file shrinks from several MB to well under 1 MB but needs an internet connection to be viewed. |

Without `--config`, the config file is looked up in this order: `config.json`
in the current directory, `~/.config/git-timeline/config.json`, and
`config.json` in the cloned repository.

The generated HTML file contains commit messages, committer email addresses and
repository names, so check it before sharing.

### Without cloning

The tool can also be run straight from GitHub. Put your config at
`~/.config/git-timeline/config.json` first.

```bash
uvx --from git+https://github.com/RomanBoegli/git-timeline git-timeline
```

## Configuration

Copy `config.json.template` to `config.json` and edit the local copy.
`config.json` is ignored by git so personal paths, browsers, and committer
patterns stay local.

```json
{
  "base_dirs": ["~/projects/work", "~/projects/personal"],
  "branches": ["_all_"],
  "committers": ["(?i).*jondoe|jonny.*"],
  "days": 45,
  "start_hour": 5,
  "end_hour": 22
}
```

- `base_dirs`: directories that are recursively scanned for git repositories.
  Each one becomes a group with its own marker symbol.
- `committers`: regular expressions matched against the start of committer
  email addresses.
- `branches`: optional, local branches to include. Defaults to `"_all_"`, which
  includes every local branch in each repository.
- `days`: optional, how far back to scan. Defaults to `45`.
- `start_hour` / `end_hour`: optional inclusive hour filter. Defaults to `5`
  through `22`.
- `browser`: optional browser name passed to Python's `webbrowser` module, for
  example `"safari"` or `"firefox"`. Defaults to the system browser.
- `include_nested_repos`: optional. Set to `true` to also find repositories
  that live inside another repository's working tree. Off by default because it
  makes the scan much slower; dependency folders such as `node_modules` and
  `.venv` are always skipped.

## Alfred workflow

[`alfred/GitTimeline.alfredworkflow`](./alfred/GitTimeline.alfredworkflow)
generates and opens the timeline from [Alfred](https://www.alfredapp.com/)
(Powerpack required).

1. Clone this repository, create its `config.json` and install uv as described
   above.
2. Download the workflow file and double-click it to import it into Alfred.
3. Pick your clone as the *Repository folder* in the workflow's configuration.

Then type `gittimeline` in Alfred. A notification reports the result, or what
went wrong.
