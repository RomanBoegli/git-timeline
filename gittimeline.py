import os
import sys
import json
import argparse
import html
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import pandas as pd
import plotly.express as px
import re
import webbrowser

ALL_BRANCHES = "_all_"
MAX_WORKERS = 8
FIELD_SEP = "\x1f"
RECORD_SEP = "\x1e"
LOG_FORMAT = FIELD_SEP.join(["%H", "%ce", "%ct", "%B"]) + RECORD_SEP
# Dependency folders that are never searched for nested repositories
SKIPPED_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".tox", ".cache", "site-packages"}

def load_config(config_file_path):
    with open(config_file_path) as config_file:
        return json.load(config_file)

def normalize_branches(branches):
    if isinstance(branches, str):
        return [branches]
    return branches

def find_git_repos(base_dirs, include_nested=False):
    """Return (path, group) for every git repository below the base directories."""
    repos = []
    for base_dir in base_dirs:
        expanded_base_dir = os.path.expanduser(base_dir)
        base_folder_name = os.path.basename(os.path.normpath(base_dir))
        for root, dirs, _files in os.walk(expanded_base_dir):
            dirs.sort()
            if '.git' in dirs:
                repos.append((root, base_folder_name))
                if not include_nested:
                    dirs[:] = []  # A repository's working tree is not searched any further
                    continue
            dirs[:] = [d for d in dirs if d != '.git' and d not in SKIPPED_DIRS]
    return repos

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
    """Map each local branch to its upstream status, e.g. '[ahead 2]', '[gone]' or ''."""
    output = run_git(
        repo_path, "for-each-ref", "--format=%(refname:lstrip=2)%09%(upstream:track)", "refs/heads"
    )
    return dict(line.split("\t", 1) for line in output.splitlines() if line)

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
    return any("ahead" in local_branches[branch] for branch in branches)

def read_branch_commits(repo_path, branch, since):
    output = run_git(repo_path, "log", f"--since={since}", f"--format={LOG_FORMAT}", f"refs/heads/{branch}", "--")
    for record in output.split(RECORD_SEP):
        record = record.lstrip("\n")
        if not record:
            continue
        commit_hash, email, timestamp, message = record.split(FIELD_SEP, 3)
        yield commit_hash, email, datetime.fromtimestamp(int(timestamp)), message

def read_change_sizes(repo_path, commit_hashes):
    """Return the number of changed lines per commit, using a single git call."""
    output = run_git(
        repo_path, "log", "--no-walk=unsorted", "--stdin", "--numstat", "--no-renames",
        "--diff-merges=first-parent", "--format=%x00%H",
        stdin="\n".join(commit_hashes) + "\n",
    )
    sizes = {}
    for block in output.split("\x00")[1:]:
        lines = block.splitlines()
        total = 0
        for row in lines[1:]:
            columns = row.split("\t")
            if len(columns) >= 3:  # binary files are reported as "-" and count as 0
                total += sum(int(value) for value in columns[:2] if value.isdigit())
        sizes[lines[0]] = total
    return sizes

def collect_repo_commits(repo_path, base_folder, branches, committers_patterns, time_back_scope, start_hour, end_hour):
    local_branches = list_local_branches(repo_path)
    repo_branches = resolve_branches(local_branches, branches)
    since = time_back_scope.strftime("%Y-%m-%d %H:%M:%S")

    commits = {}
    for branch in repo_branches:
        for commit_hash, email, commit_time, message in read_branch_commits(repo_path, branch, since):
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
                'group': base_folder,
            }
    if not commits:
        return []

    # Only repositories that show up in the plot pay for the stats and the status check
    sizes = read_change_sizes(repo_path, list(commits))
    display_name = os.path.basename(repo_path)
    if has_pending_changes(repo_path, local_branches, repo_branches):
        display_name = f"* {display_name}"
    for commit in commits.values():
        commit['repo'] = display_name
        commit['change_lines'] = sizes.get(commit['hash'], 0)
        commit['change_size_cat'] = categorize_commit_size(commit['change_lines'])
    return list(commits.values())

def collect_commits(repos, branches, committers_patterns, time_back_scope, start_hour, end_hour):
    def collect(repo):
        repo_path, base_folder = repo
        try:
            return collect_repo_commits(
                repo_path, base_folder, branches, committers_patterns, time_back_scope, start_hour, end_hour
            )
        except (subprocess.CalledProcessError, OSError) as error:
            detail = (getattr(error, "stderr", None) or str(error)).strip().splitlines()[-1]
            print(f"Skipping {repo_path}: {detail}", file=sys.stderr)
            return []

    # The work is done by git subprocesses, so threads scale well here
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return [commit for repo_commits in pool.map(collect, repos) for commit in repo_commits]

def is_valid_committer(email, committers_patterns):
    return any(pattern.match(email) for pattern in committers_patterns)

def categorize_commit_size(diff):
    if diff < 20:
        return 'small'
    elif diff < 100:
        return 'normal'
    else:
        return 'big'

def create_commit_dataframe(commits):
    df = pd.DataFrame(commits)
    if df.empty:
        raise KeyError("No relevant commits found")
    if 'date' not in df.columns:
        raise KeyError("'date' column is missing from the DataFrame")
    return df.sort_values(by='date')

def format_hover_text(value, max_length=None):
    text = " ".join(str(value).split())
    if max_length is not None and len(text) > max_length:
        text = f"{text[:max_length - 3].rstrip()}..."
    return html.escape(text)

def format_committer(email):
    if "@" not in email:
        return format_hover_text(email, 48)

    name, domain = email.split("@", 1)
    if domain == "users.noreply.github.com":
        email = name
    return format_hover_text(email, 56)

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
    end_date = df['date'].max() + timedelta(days=1)
    start_date = end_date - timedelta(days=8)

    tick_start = datetime(2000, 1, 1, start_hour)
    tick_end = datetime(2000, 1, 1, end_hour) + timedelta(hours=1)
    hourly_ticks = pd.date_range(tick_start, tick_end, freq="h").strftime('%H:%M')
    all_possible_ticks = pd.date_range(tick_start, tick_end, freq="1min").strftime('%H:%M')

    df = df.copy()
    df['time'] = pd.Categorical(df['time'], categories=all_possible_ticks, ordered=True)

    df = df.sort_values(by=['group', 'repo'])
    df = add_repo_legend_labels(df)

    size_map = {'small': 1, 'normal': 2, 'big': 4}
    df['change_size_num'] = df['change_size_cat'].map(size_map)
    df['short_hash'] = df['hash'].str[:8]
    df['repo_hover'] = df['repo'].map(format_hover_text)
    df['branch_hover'] = df['branch'].map(format_hover_text)
    df['committer_hover'] = df['committer'].map(format_committer)
    df['message_hover'] = df['message'].map(lambda message: format_hover_text(message, 110))

    accepted_symbols = ['circle', 'square', 'diamond', 'cross', 'x', 'triangle-up']
    color_sequence = (
        px.colors.qualitative.Bold
        + px.colors.qualitative.Dark24
        + px.colors.qualitative.Alphabet
    )
    fig = px.scatter(
        df,
        x='date',
        y='time',
        color='repo_label',
        symbol='group',
        symbol_sequence=accepted_symbols,
        color_discrete_sequence=color_sequence,
        size='change_size_num',
        size_max=18,
        title='Commit History Timeline',
        labels={'date': 'Date', 'time': 'Time of Day'},
        custom_data=[
            'repo_hover',
            'branch_hover',
            'short_hash',
            'committer_hover',
            'message_hover',
            'change_lines',
            'change_size_cat',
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
        marker=dict(line=dict(width=1.25, color='black'), opacity=0.68),
        hovertemplate=(
            "<b>%{customdata[0]}</b><br>"
            "Branch: %{customdata[1]}<br>"
            "Commit: %{customdata[2]}<br>"
            "Committer: %{customdata[3]}<br>"
            "When: %{x|%b %d, %Y} at %{y}<br>"
            "Change: %{customdata[5]} lines (%{customdata[6]})<br>"
            "<br>%{customdata[4]}"
            "<extra></extra>"
        ),
    )

    return fig

def save_and_open_plot(fig, html_file_path, browser):
    fig.write_html(
        html_file_path,
        config={'responsive': True},
        default_width='100%',
        default_height='100vh',
    )
    print(f"Timeline plot saved to {html_file_path}. Open this file in a web browser to view the interactive plot.")
    browser_path = webbrowser.get(browser)
    browser_path.open('file:///' + os.path.abspath(html_file_path))

def parse_args():
    parser = argparse.ArgumentParser(description="Visualize commits from multiple git repositories.")
    parser.add_argument("--config", default="config.json", help="Path to the JSON config file.")
    return parser.parse_args()

def get_work_hours(config):
    start_hour = config.get("start_hour", 5)
    end_hour = config.get("end_hour", 22)
    if not isinstance(start_hour, int) or not isinstance(end_hour, int):
        raise ValueError("start_hour and end_hour must be integers.")
    if start_hour < 0 or end_hour > 23 or start_hour > end_hour:
        raise ValueError("start_hour and end_hour must define a valid hour range between 0 and 23.")
    return start_hour, end_hour

def main():
    args = parse_args()
    config = load_config(args.config)
    base_dirs = config['base_dirs']
    branches = normalize_branches(config['branches'])
    committers_patterns = [re.compile(pattern) for pattern in config['committers']]
    days = config['days']
    browser = config['browser']
    start_hour, end_hour = get_work_hours(config)

    repos = find_git_repos(base_dirs, config.get("include_nested_repos", False))
    time_back_scope = datetime.now() - timedelta(days=days)
    commits = collect_commits(repos, branches, committers_patterns, time_back_scope, start_hour, end_hour)
    df = create_commit_dataframe(commits)
    print(df)
    fig = generate_plot(df, start_hour, end_hour)
    save_and_open_plot(fig, 'commit_history_timeline.html', browser)

if __name__ == "__main__":
    main()
