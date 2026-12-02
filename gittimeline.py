import os
import sys
import json
import math
import random
import argparse
import html
import shutil
import subprocess
from collections import Counter, namedtuple
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd
import plotly.express as px
import re
import webbrowser

ALL_BRANCHES = "_all_"
CONFIG_NAME = "config.json"
DEFAULT_OUTPUT = "commit_history_timeline.html"
MAX_WORKERS = 8
FIELD_SEP = "\x1f"
RECORD_SEP = "\x1e"
LOG_FORMAT = FIELD_SEP.join(["%H", "%ce", "%ct", "%B"]) + RECORD_SEP
# Dependency folders that are never searched for nested repositories
SKIPPED_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".tox", ".cache", "site-packages"}
# Marker diameter in pixels: grows with the order of magnitude of the changed lines
MARKER_MIN_SIZE = 7
MARKER_SIZE_PER_MAGNITUDE = 3.5
MARKER_MAX_MAGNITUDE = 4

Repo = namedtuple("Repo", ["path", "group", "name"])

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
    script_dir = Path(__file__).resolve().parent
    if (script_dir / "config.json.template").is_file():  # Running from a clone of the repository
        candidates.append(script_dir / CONFIG_NAME)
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

def normalize_branches(branches):
    return as_list(branches)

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

    days = config.get('days', 45)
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
    start_hour = config.get("start_hour", 5)
    end_hour = config.get("end_hour", 22)
    if not isinstance(start_hour, int) or not isinstance(end_hour, int):
        raise ValueError("start_hour and end_hour must be integers.")
    if start_hour < 0 or end_hour > 23 or start_hour > end_hour:
        raise ValueError("start_hour and end_hour must define a valid hour range between 0 and 23.")
    return start_hour, end_hour

def name_groups(base_dirs):
    """Name each base directory by its last folder, or by its full path if that is ambiguous."""
    names = [os.path.basename(os.path.normpath(base_dir)) for base_dir in base_dirs]
    counts = Counter(names)
    return [name if counts[name] == 1 else base_dir for name, base_dir in zip(names, base_dirs)]

def name_repos(found):
    """Give every repository the shortest name that no other repository shares."""
    candidates = [
        (os.path.basename(path), relative_path, f"{group}/{relative_path}", path)
        for path, group, relative_path in found
    ]
    counts = [Counter(levels) for levels in zip(*candidates)]
    repos = []
    for (path, group, _relative_path), levels in zip(found, candidates):
        name = next((level for level, count in zip(levels, counts) if count[level] == 1), path)
        repos.append(Repo(path, group, name))
    return repos

def find_git_repos(base_dirs, include_nested=False):
    """Return every git repository below the base directories."""
    found = []
    seen = set()
    for base_dir, group in zip(base_dirs, name_groups(base_dirs)):
        expanded_base_dir = os.path.expanduser(base_dir)
        if not os.path.isdir(expanded_base_dir):
            print(f"Skipping base directory {base_dir}: not a directory", file=sys.stderr)
            continue
        for root, dirs, _files in os.walk(expanded_base_dir):
            dirs.sort()
            if '.git' in dirs:
                real_path = os.path.realpath(root)
                if real_path not in seen:
                    seen.add(real_path)
                    relative_path = os.path.relpath(root, expanded_base_dir)
                    if relative_path == os.curdir:
                        relative_path = os.path.basename(real_path)
                    found.append((root, group, relative_path))
                if not include_nested:
                    dirs[:] = []  # A repository's working tree is not searched any further
                    continue
            dirs[:] = [d for d in dirs if d != '.git' and d not in SKIPPED_DIRS]
    return name_repos(found)

def run_git(repo_path, *args, stdin=None):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", repo_path, *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return result.stdout

def list_local_branches(repo_path):
    """Map each local branch to (upstream, status); the status is e.g. '[ahead 2]', '[gone]' or ''."""
    output = run_git(
        repo_path, "for-each-ref", "--format=%(refname:lstrip=2)%09%(upstream)%09%(upstream:track)", "refs/heads"
    )
    branches = {}
    for line in output.splitlines():
        if line:
            name, upstream, track = line.split("\t", 2)
            branches[name] = (upstream, track)
    return branches

def resolve_branches(local_branches, branches):
    if ALL_BRANCHES in branches:
        return sorted(local_branches)
    return [branch for branch in dict.fromkeys(branches) if branch in local_branches]

def has_pending_changes(repo_path, local_branches, branches):
    """Check if a repo has uncommitted changes or unpushed commits."""
    # Uncommitted changes (staged, unstaged, or untracked)
    if run_git(repo_path, "status", "--porcelain").strip():
        return True

    # Unpushed commits on any of the tracked branches
    unpublished_branches = []
    for branch in branches:
        upstream, track = local_branches[branch]
        if "ahead" in track:
            return True
        if not upstream or "gone" in track:
            unpublished_branches.append(f"refs/heads/{branch}")

    # Branches without a usable upstream count if they hold commits that no remote has.
    # Repositories without any remote are local by design and are not flagged.
    if not unpublished_branches or not run_git(repo_path, "for-each-ref", "--count=1", "refs/remotes").strip():
        return False
    return bool(run_git(repo_path, "rev-list", "--max-count=1", *unpublished_branches, "--not", "--remotes").strip())

def read_branch_commits(repo_path, branch, since):
    output = run_git(repo_path, "log", f"--since={since}", f"--format={LOG_FORMAT}", f"refs/heads/{branch}", "--")
    for record in output.split(RECORD_SEP):
        record = record.lstrip("\n")
        if not record:
            continue
        commit_hash, email, timestamp, message = record.split(FIELD_SEP, 3)
        yield commit_hash, email, datetime.fromtimestamp(int(timestamp)), message

def read_change_stats(repo_path, commit_hashes):
    """Return insertions, deletions and changed files per commit, using a single git call.

    Renames are detected, so moving a file does not count as deleting and re-adding it.
    Merge commits carry no diff of their own and are reported with zero changes.
    """
    output = run_git(
        repo_path, "log", "--no-walk=unsorted", "--stdin", "--numstat", "-M", f"--format=%x00%H{FIELD_SEP}%P",
        stdin="\n".join(commit_hashes) + "\n",
    )
    stats = {}
    for block in output.split("\x00")[1:]:
        lines = block.splitlines()
        commit_hash, parents = lines[0].split(FIELD_SEP)
        insertions = deletions = files = 0
        for row in lines[1:]:
            columns = row.split("\t")
            if len(columns) < 3:
                continue
            files += 1
            if columns[0].isdigit():  # binary files are reported as "-"
                insertions += int(columns[0])
            if columns[1].isdigit():
                deletions += int(columns[1])
        stats[commit_hash] = {
            'insertions': insertions,
            'deletions': deletions,
            'files': files,
            'change_lines': insertions + deletions,
            'is_merge': len(parents.split()) > 1,
        }
    return stats

def collect_repo_commits(repo, branches, committers_patterns, time_back_scope, start_hour, end_hour):
    local_branches = list_local_branches(repo.path)
    repo_branches = resolve_branches(local_branches, branches)
    since = time_back_scope.strftime("%Y-%m-%d %H:%M:%S")

    commits = {}
    for branch in repo_branches:
        for commit_hash, email, commit_time, message in read_branch_commits(repo.path, branch, since):
            if commit_hash in commits:
                commits[commit_hash]['branch'] += f", {branch}"
                continue
            if commit_time < time_back_scope or not start_hour <= commit_time.hour <= end_hour:
                continue
            if not is_valid_committer(email, committers_patterns):
                continue
            commits[commit_hash] = {
                'committer': email,
                'branch': branch,
                'hash': commit_hash,
                'message': message,
                'date': commit_time,
                'time': commit_time.strftime('%H:%M'),
                'group': repo.group,
            }
    if not commits:
        return []

    # Only repositories that show up in the plot pay for the stats and the status check
    stats = read_change_stats(repo.path, list(commits))
    no_changes = {'insertions': 0, 'deletions': 0, 'files': 0, 'change_lines': 0, 'is_merge': False}
    display_name = repo.name
    if has_pending_changes(repo.path, local_branches, repo_branches):
        display_name = f"* {display_name}"
    for commit in commits.values():
        commit['repo'] = display_name
        commit.update(stats.get(commit['hash'], no_changes))
    return list(commits.values())

def collect_commits(repos, branches, committers_patterns, time_back_scope, start_hour, end_hour):
    def collect(repo):
        try:
            return collect_repo_commits(repo, branches, committers_patterns, time_back_scope, start_hour, end_hour)
        except (subprocess.CalledProcessError, OSError) as error:
            detail = (getattr(error, "stderr", None) or str(error)).strip().splitlines()[-1]
            print(f"Skipping {repo.path}: {detail}", file=sys.stderr)
            return []

    # The work is done by git subprocesses, so threads scale well here
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return [commit for repo_commits in pool.map(collect, repos) for commit in repo_commits]

def is_valid_committer(email, committers_patterns):
    return any(pattern.match(email) for pattern in committers_patterns)

def create_commit_dataframe(commits):
    return pd.DataFrame(commits).sort_values(by='date')

def format_hover_text(value, max_length=None):
    text = " ".join(str(value).split())
    if max_length is not None and len(text) > max_length:
        text = f"{text[:max_length - 3].rstrip()}..."
    # Plotly's hover text only decodes &amp; &lt; &gt;, so quotes must stay as they are
    return html.escape(text, quote=False)

def format_committer(email):
    if "@" not in email:
        return format_hover_text(email, 48)

    name, domain = email.split("@", 1)
    if domain == "users.noreply.github.com":
        email = name
    return format_hover_text(email, 56)

def format_change(insertions, deletions, files, is_merge):
    if is_merge:
        return "merge commit"
    file_count = "1 file" if files == 1 else f"{files:,} files"
    return f"+{insertions:,} / −{deletions:,} lines in {file_count}"

def marker_size(change_lines):
    magnitude = min(math.log10(1 + change_lines), MARKER_MAX_MAGNITUDE)
    return MARKER_MIN_SIZE + MARKER_SIZE_PER_MAGNITUDE * magnitude

def split_branch_names(branches):
    return [branch.strip() for branch in branches.split(",") if branch.strip()]

def add_repo_legend_labels(df):
    branches_by_repo = {}
    for repo, repo_branches in df.groupby('repo')['branch']:
        branches = sorted({
            branch
            for branch_list in repo_branches
            for branch in split_branch_names(branch_list)
        })
        branches_by_repo[repo] = f"{repo} ({', '.join(branches)})"

    df['repo_label'] = df['repo'].map(branches_by_repo)
    return df

def generate_plot(df, start_hour, end_hour):
    # Show the most recent 8 days initially; the range slider reaches the rest
    end_date = df['date'].max() + timedelta(days=1)
    start_date = end_date - timedelta(days=8)

    tick_start = datetime(2000, 1, 1, start_hour)
    tick_end = datetime(2000, 1, 1, end_hour) + timedelta(hours=1)
    # unique() drops the closing 00:00 tick when the range covers the whole day
    hourly_ticks = pd.date_range(tick_start, tick_end, freq="h").strftime('%H:%M').unique()
    all_possible_ticks = pd.date_range(tick_start, tick_end, freq="1min").strftime('%H:%M').unique()

    df = df.copy()
    df['time'] = pd.Categorical(df['time'], categories=all_possible_ticks, ordered=True)

    df = df.sort_values(by=['group', 'repo'])
    df = add_repo_legend_labels(df)

    df['marker_size'] = df['change_lines'].map(marker_size)
    df['short_hash'] = df['hash'].str[:8]
    df['repo_hover'] = df['repo'].map(format_hover_text)
    df['branch_hover'] = df['branch'].map(format_hover_text)
    df['committer_hover'] = df['committer'].map(format_committer)
    df['message_hover'] = df['message'].map(lambda message: format_hover_text(message, 110))
    df['change_hover'] = [
        format_change(*values)
        for values in zip(df['insertions'], df['deletions'], df['files'], df['is_merge'])
    ]

    accepted_symbols = ['circle', 'square', 'diamond', 'cross', 'x', 'triangle-up']
    color_sequence = (
        px.colors.qualitative.Bold
        + px.colors.qualitative.Dark24
        + px.colors.qualitative.Alphabet
    )
    fig = px.scatter(
        df,
        # The full timestamp is used on purpose: within a day, commits drift to the right as time passes
        x='date',
        y='time',
        color='repo_label',
        symbol='group',
        symbol_sequence=accepted_symbols,
        color_discrete_sequence=color_sequence,
        size='marker_size',
        title='Commit History Timeline',
        labels={'date': 'Date', 'time': 'Time of Day'},
        custom_data=[
            'repo_hover',
            'branch_hover',
            'short_hash',
            'committer_hover',
            'message_hover',
            'change_hover',
        ],
    )

    fig.update_layout(
        xaxis_title='Date',
        yaxis_title='Time of Day',
        xaxis_rangeslider_visible=True,
        autosize=True,
        margin=dict(l=72, r=28, t=72, b=58),
        plot_bgcolor='white',
        paper_bgcolor='white',
        hovermode='closest',
        hoverlabel=dict(
            bgcolor='rgba(255, 255, 255, 0.98)',
            bordercolor='#4b5563',
            align='left',
            font=dict(
                color='#111827',
                size=13,
                family='Arial, sans-serif',
            ),
        ),
        legend=dict(
            title_text='Repository',
            orientation='v',
            itemsizing='constant',
            font=dict(size=12),
        ),
        xaxis=dict(
            range=[start_date, end_date],
            tickformat="%b %d (%a)\n%Y",
            gridcolor='#eaeef2',
            zeroline=False,
            rangeslider=dict(
                bgcolor='rgba(241, 245, 249, 0.55)',
                bordercolor='#cbd5e1',
                borderwidth=1,
                thickness=0.08,
            ),
        ),
        yaxis=dict(
            categoryorder='array',
            categoryarray=all_possible_ticks,
            tickvals=hourly_ticks,
            gridcolor='#f1f3f5',
        ),
    )

    fig.update_traces(
        selector=dict(mode='markers'),
        marker=dict(
            # The size column already holds pixel diameters, independent of the other commits
            sizemode='diameter',
            sizeref=1,
            line=dict(width=1.25, color='black'),
            opacity=0.68,
        ),
        hovertemplate=(
            "<b>%{customdata[0]}</b><br>"
            "Branch: %{customdata[1]}<br>"
            "Commit: %{customdata[2]}<br>"
            "Committer: %{customdata[3]}<br>"
            "When: %{x|%b %d, %Y} at %{y}<br>"
            "Change: %{customdata[5]}<br>"
            "<br>%{customdata[4]}"
            "<extra></extra>"
        ),
    )

    return fig

def save_plot(fig, output_path, use_cdn=False):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.write_html(
        output_path,
        include_plotlyjs='cdn' if use_cdn else True,
        config={'responsive': True},
        default_width='100%',
        default_height='100vh',
    )

def open_in_browser(output_path, browser=None):
    url = output_path.resolve().as_uri()
    if browser:
        try:
            webbrowser.get(browser).open(url)
            return
        except webbrowser.Error:
            print(f"Browser '{browser}' is not available, using the default browser instead.", file=sys.stderr)
    webbrowser.open(url)

def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive number")
    return number

DEMO_REPOS = [
    # folder, name, branches, commits per active day, rhythm, pending changes
    ("work", "billing-api", ["main", "dev"], 2.2, "office", False),
    ("work", "web-app", ["main", "feature/checkout"], 2.6, "office", True),
    ("work", "infra", ["main"], 0.8, "office", False),
    ("work", "data-pipeline", ["main"], 1.1, "office", False),
    ("work", "mobile-app", ["main", "release/2.4"], 1.4, "office", False),
    ("work", "docs-site", ["main"], 0.5, "office", False),
    ("work", "team-tools/release-scripts", ["main"], 0.3, "office", False),
    ("personal", "dotfiles", ["main"], 0.3, "evening", True),
    ("personal", "blog", ["main"], 0.5, "evening", False),
    ("personal", "home-automation", ["main", "experiments"], 0.9, "evening", False),
    ("personal", "recipes", ["main"], 0.2, "evening", False),
    ("personal", "advent-of-code", ["main"], 0.6, "evening", False),
    ("oss", "cli-toolkit", ["main", "fix/windows-paths"], 0.7, "evening", True),
    ("oss", "markdown-lint", ["master"], 0.4, "evening", False),
]
DEMO_MESSAGES = [
    "Fix flaky retry test", "Add pagination to the list endpoint", "Refactor config loading",
    "Update dependencies", "Improve error message for a missing token", "Add dark mode toggle",
    "Cache exchange rates for an hour", "Handle empty response body", "Document local setup",
    "Remove dead feature flag", "Speed up cold start", "Tighten input validation",
    "Add smoke test for checkout", "Fix typo in README", "Extract date helpers",
    "Retry uploads on timeout", "Rename internal modules", "Add healthcheck endpoint",
    "Fix off-by-one in pager", "Log slow queries", "Make the importer idempotent",
    "Split settings page into tabs", "Drop Python 3.10 support", "Fix time zone handling in reports",
    "Add keyboard shortcuts\n\nArrow keys move between rows, Enter opens the details.",
    "Rework onboarding flow\n\nThe old wizard asked for data we never used.",
]
# Text that a careless report would run as markup; the page must show it as plain text
DEMO_HOSTILE_MESSAGES = [
    "Escape <script>alert(1)</script> in titles so </script> cannot close the page",
    'Add "strict" option & reject <img src=x onerror=alert(1)> in comments',
    "Support %{x} and <b>bold</b> placeholders in templates",
]

def poisson(rng, rate):
    """Draw a small Poisson-distributed count (Knuth's method)."""
    limit, count, product = math.exp(-rate), 0, rng.random()
    while product > limit:
        count += 1
        product *= rng.random()
    return count

def demo_commit_time(rng, day, rhythm, weekend, start_hour, end_hour):
    if rhythm == "office" and not weekend:
        hour = rng.choice([rng.gauss(10.3, 1.2), rng.gauss(15.2, 1.6)])
    elif weekend:
        hour = rng.gauss(14, 3)
    else:
        hour = rng.gauss(20, 1.2)
    hour = min(max(hour, start_hour), end_hour + 0.98)
    return datetime(day.year, day.month, day.day) + timedelta(seconds=int(hour * 3600))

def demo_commit(rng, when, branches, message=None, change_lines=None):
    is_merge = message is None and len(branches) > 1 and rng.random() < 0.04
    if is_merge:
        message, change_lines = f"Merge branch '{branches[1]}'", 0
    if change_lines is None:
        change_lines = min(int(rng.lognormvariate(3.3, 1.5)), 4000)
    insertions = round(change_lines * rng.uniform(0.5, 1))
    if len(branches) > 1 and not is_merge:
        roll = rng.random()
        commit_branches = [branches[1]] if roll < 0.25 else list(branches) if roll < 0.35 else [branches[0]]
    else:
        commit_branches = list(branches) if is_merge else [branches[0]]
    return {
        'hash': f"{rng.getrandbits(160):040x}",
        'committer': rng.choice(["dev@example.com", "dev@example.com", "4242+dev@users.noreply.github.com"]),
        'branches': commit_branches,
        'message': message or rng.choice(DEMO_MESSAGES),
        'date': when,
        'insertions': insertions,
        'deletions': change_lines - insertions,
        'files': 0 if is_merge else max(1, min(80, round(change_lines ** 0.5 * rng.uniform(0.2, 0.8)))),
        'is_merge': is_merge,
    }

def generate_demo_repos(days, start_hour, end_hour, now=None, seed=7):
    """Fabricate repositories and commits for --demo; nothing is read from disk."""
    rng = random.Random(seed)
    now = now or datetime.now().replace(hour=18, minute=0, second=0, microsecond=0)
    repos = []
    for folder, name, branches, rate, rhythm, pending in DEMO_REPOS:
        commits = []
        weekly_mood = {}
        for days_ago in range(days, -1, -1):
            day = (now - timedelta(days=days_ago)).date()
            weekend = day.weekday() >= 5
            # Work comes in bursts: every repository has busier and quieter weeks
            mood = weekly_mood.setdefault(day.isocalendar()[:2], rng.choice([0, 0.4, 1, 1, 1.8]))
            if rhythm == "office":
                day_rate = rate * mood * (0.05 if weekend else 1)
            else:
                day_rate = rate * mood * (1.6 if weekend else 0.7)
            for _ in range(poisson(rng, day_rate)):
                when = demo_commit_time(rng, day, rhythm, weekend, start_hour, end_hour)
                if when <= now:
                    commits.append(demo_commit(rng, when, branches))
        repos.append({'folder': folder, 'name': name, 'pending': pending, 'commits': commits})

    # A few fixed commits in the most recent days, so every report shows the edge cases
    def add(repo_index, days_ago, hour, message, change_lines):
        hour = min(max(hour, start_hour), end_hour)
        when = (now - timedelta(days=days_ago)).replace(hour=hour, minute=17, second=0)
        if when <= now and days_ago <= days:
            branches = DEMO_REPOS[repo_index][2]
            repos[repo_index]['commits'].append(demo_commit(rng, when, branches[:1], message, change_lines))

    add(1, 1, 11, DEMO_HOSTILE_MESSAGES[0], 46)
    add(12, 2, 20, DEMO_HOSTILE_MESSAGES[1], 18)
    add(0, 3, 14, DEMO_HOSTILE_MESSAGES[2], 73)
    add(0, 2, 16, "Vendor the generated API client", 12480)
    add(8, 4, 21, "Fix typo", 1)
    for repo in repos:
        repo['commits'].sort(key=lambda commit: commit['date'], reverse=True)
    return [repo for repo in repos if repo['commits']]

def flatten_demo_repos(repos):
    """Convert demo repositories into the flat commit records the chart expects."""
    commits = []
    for repo in repos:
        display_name = f"* {repo['name']}" if repo['pending'] else repo['name']
        for commit in repo['commits']:
            commits.append({
                'committer': commit['committer'],
                'branch': ", ".join(commit['branches']),
                'hash': commit['hash'],
                'message': commit['message'],
                'date': commit['date'],
                'time': commit['date'].strftime('%H:%M'),
                'group': repo['folder'],
                'repo': display_name,
                'insertions': commit['insertions'],
                'deletions': commit['deletions'],
                'files': commit['files'],
                'change_lines': commit['insertions'] + commit['deletions'],
                'is_merge': commit['is_merge'],
            })
    return commits

def parse_args():
    parser = argparse.ArgumentParser(description="Visualize commits from multiple git repositories.")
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
    if args.demo:
        settings = read_settings({'base_dirs': ["~"], 'committers': [".*"]})
        days = args.days if args.days is not None else settings['days']
        start_hour, end_hour = settings['start_hour'], settings['end_hour']
        commits = flatten_demo_repos(generate_demo_repos(days, start_hour, end_hour))
    else:
        try:
            settings = read_settings(load_config(find_config(args.config)))
        except ConfigError as error:
            sys.exit(f"Config error: {error}")
        if shutil.which("git") is None:
            sys.exit("git was not found on the PATH.")

        days = args.days if args.days is not None else settings['days']
        start_hour, end_hour = settings['start_hour'], settings['end_hour']

        repos = find_git_repos(settings['base_dirs'], settings['include_nested_repos'])
        time_back_scope = datetime.now() - timedelta(days=days)
        commits = collect_commits(
            repos, settings['branches'], settings['committers_patterns'], time_back_scope, start_hour, end_hour
        )
        if not commits:
            sys.exit(f"No matching commits in the last {days:g} days ({len(repos)} repositories searched).")

    df = create_commit_dataframe(commits)
    fig = generate_plot(df, start_hour, end_hour)
    output_path = Path(args.output).expanduser()
    save_plot(fig, output_path, use_cdn=args.cdn)
    print(f"Timeline with {len(df)} commits from {df['repo'].nunique()} repositories saved to {output_path}")
    if not args.no_open:
        open_in_browser(output_path, settings['browser'])

if __name__ == "__main__":
    main()
