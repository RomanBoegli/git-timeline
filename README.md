# Git Timeline

Shows the commits of many repositories at once, as a single self-contained HTML
report: when you worked, on what, and how much.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./doc/demo-dark.png">
  <img alt="The report: summary tiles, the commit timeline and the repository list" src="./doc/demo.png">
</picture>

**[Live demo with sample data](https://romanboegli.github.io/git-timeline/)**

## What the report shows

- **Timeline:** every commit is a marker. The date runs along the x axis, the time
  of day along the y axis, so the commits of a day drift to the right as the day
  goes on. Bigger markers mean more changed lines. Hovering a commit shows its
  details, and a crosshair shows the date and time under the pointer.
- **Repository list:** each row reads `folder/repo (branches)`. The colour
  identifies the repository and stays the same between runs; the marker shape
  identifies the base directory. Sort the list by most recent commit, name,
  commits, changed lines or pending changes. Click a row to hide or show a
  repository, double-click to show only that one, hover to highlight its commits.
  A `pending` badge marks uncommitted changes or unpushed commits. Drag the
  divider to give the list more or less room.
- **Summary:** commits, active days, repositories, changed lines, the typical
  first and last commit of the day, and repositories with pending changes.
- **Commits per day** and a **weekday by hour** view of when commits happen.
- **Commit list:** searchable, newest first.

Everything describes the selection: the dates visible in the timeline plus the
repositories switched on in the list. Zoom, drag the range slider or use the
7 / 14 / 30 days buttons, and all numbers follow. The report has a light and a
dark theme and follows the system setting.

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
environment to activate. The command writes `commit_history_timeline.html` to the
current directory and opens it in the browser.

To look at the report without any setup, build it from generated sample data:

```bash
uv run git-timeline --demo
```

| Option | Effect |
| --- | --- |
| `--config PATH` | Use a specific config file. |
| `--days N` | Scan the last `N` days, overriding the config value. |
| `--output PATH` | Write the HTML file somewhere else. |
| `--no-open` | Write the HTML file without opening a browser. |
| `--demo` | Build the report from generated sample data. Needs no config file and reads no repository. |
| `--cdn` | Load plotly.js from a CDN instead of embedding it. The file shrinks from several MB to well under 1 MB but needs an internet connection to be viewed. |

Without `--config`, the config file is looked up in this order: `config.json`
in the current directory, `~/.config/git-timeline/config.json`, and
`config.json` in the cloned repository.

The generated HTML file contains commit messages, committer email addresses and
repository names, so check it before sharing. It does not contain the paths of
your repositories.

The colour of each repository is remembered in `~/.cache/git-timeline/colors.json`.
Delete that file to have the colours assigned afresh.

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
  Each one becomes a folder in the report, with its own marker shape.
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
generates and opens the report from [Alfred](https://www.alfredapp.com/)
(Powerpack required).

1. Clone this repository, create its `config.json` and install uv as described
   above.
2. Download the workflow file and double-click it to import it into Alfred.
3. Pick your clone of this repository as the *git-timeline folder* in the
   workflow's configuration. The repositories to scan are not set there; they
   are listed in `config.json`.

Then type `gittimeline` in Alfred. A notification tells you that the timeline
is being generated, then the report opens in your browser. If something is
missing or the run fails, the notification says what. The report file is
`commit_history_timeline.html` in the repository folder.

## Development

```bash
uv run pytest
```

The tests build throwaway git repositories for the collection logic and load
the sample report in headless Chrome to check what the page draws; the browser
tests are skipped when no Chrome or Chromium is installed.

Python collects the commits and writes them as JSON into the page
(`src/gittimeline/report.html`, `report.css`, `report.js`), which draws everything
itself with [Plotly](https://plotly.com/javascript/). There is no build step.
