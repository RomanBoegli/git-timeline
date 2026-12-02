"""Turn the collected commits into the HTML report."""
import html
import math
import sys
import webbrowser
from datetime import datetime, timedelta

import pandas as pd
import plotly.express as px

# Marker diameter in pixels: grows with the order of magnitude of the changed lines
MARKER_MIN_SIZE = 7
MARKER_SIZE_PER_MAGNITUDE = 3.5
MARKER_MAX_MAGNITUDE = 4

def flatten_repos(repos):
    """Convert repositories with their commits into the flat commit records the chart expects."""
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
