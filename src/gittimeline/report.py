"""Turn the collected commits into the HTML report.

Python only prepares the data: the page (report.html, report.css, report.js) draws everything itself.
"""
import base64
import hashlib
import json
import os
import re
import sys
import webbrowser
from collections import Counter
from importlib import metadata, resources
from pathlib import Path

# Number of colours the page's palette offers; a repository is given one slot
PALETTE_SIZE = 24
# Commit messages are cut to this length; the page shows the subject line and a hover preview
MESSAGE_LIMIT = 400
PLACEHOLDER = re.compile(r"\{\{(css|payload|plotly|js)\}\}")

def format_committer(email):
    """Shorten GitHub's no-reply addresses to the account part."""
    name, _, domain = email.partition("@")
    return name if domain == "users.noreply.github.com" else email

def repo_key(repo):
    return f"{repo['folder']}/{repo['name']}"

def colour_cache_path():
    cache_home = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache_home) / "git-timeline" / "colors.json"

def assign_colours(keys, cache_path=None):
    """Give every repository a palette slot and remember it, so its colour is the same on every run.

    A repository that was seen before keeps its slot. A new one takes the slot that is least used
    among the repositories of this report, so colours repeat as late as possible. New repositories
    are served in the order given; the first slots hold the strongest colours, so the most
    important repositories should come first.
    """
    remembered = {}
    if cache_path is not None:
        try:
            stored = json.loads(cache_path.read_text(encoding="utf-8"))
            remembered = {
                key: slot for key, slot in stored.items()
                if isinstance(slot, int) and not isinstance(slot, bool) and 0 <= slot < PALETTE_SIZE
            }
        except (OSError, ValueError, AttributeError):
            remembered = {}

    slots = {key: remembered[key] for key in keys if key in remembered}
    usage = Counter(slots.values())
    for key in keys:
        if key not in slots:
            slots[key] = min(range(PALETTE_SIZE), key=lambda slot: (usage[slot], slot))
            usage[slots[key]] += 1

    if cache_path is not None and any(key not in remembered for key in slots):
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps({**remembered, **slots}, indent=1, sort_keys=True), encoding="utf-8")
        except OSError as error:
            print(f"Could not remember the repository colours in {cache_path}: {error}", file=sys.stderr)
    return slots

def package_version():
    try:
        return metadata.version("git-timeline")
    except metadata.PackageNotFoundError:
        return ""

def build_payload(repos, days, start_hour, end_hour, generated, colours, demo=False):
    """Describe the report as plain data. Nothing in it reveals where the repositories live on disk."""
    folders = sorted({repo['folder'] for repo in repos})
    payload_repos, commits = [], []
    for index, repo in enumerate(sorted(repos, key=lambda repo: (repo['folder'], repo['name']))):
        payload_repos.append({
            'folder': folders.index(repo['folder']),
            'name': repo['name'],
            'branches': sorted({branch for commit in repo['commits'] for branch in commit['branches']}),
            'pending': bool(repo['pending']),
            'colour': colours[repo_key(repo)],
        })
        for commit in repo['commits']:
            commits.append([
                index,
                commit['date'].strftime("%Y-%m-%d %H:%M:%S"),  # local wall-clock time, shown as is
                commit['hash'],
                format_committer(commit['committer']),
                ", ".join(commit['branches']),
                commit['insertions'],
                commit['deletions'],
                commit['files'],
                int(commit['is_merge']),
                commit['message'][:MESSAGE_LIMIT],
            ])
    commits.sort(key=lambda row: (row[1], row[0], row[2]))
    return {
        'meta': {
            'generated': generated.strftime("%Y-%m-%d %H:%M:%S"),
            'days': days,
            'startHour': start_hour,
            'endHour': end_hour,
            'demo': demo,
            'version': package_version(),
        },
        'folders': folders,
        'repos': payload_repos,
        'commits': commits,
    }

def embed_json(payload):
    """Serialise the payload so that no text in it can end the surrounding script element."""
    data = json.dumps(payload, separators=(",", ":"), allow_nan=False)
    return data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

def plotly_script(use_cdn=False):
    from plotly.offline import get_plotlyjs, get_plotlyjs_version

    source = get_plotlyjs()
    if use_cdn:
        digest = base64.b64encode(hashlib.sha256(source.encode("utf-8")).digest()).decode("ascii")
        url = f"https://cdn.plot.ly/plotly-{get_plotlyjs_version()}.min.js"
        return f'<script charset="utf-8" src="{url}" integrity="sha256-{digest}" crossorigin="anonymous"></script>'
    if re.search(r"</script|<!--", source, re.IGNORECASE):
        raise RuntimeError("The bundled plotly.js cannot be embedded safely; use --cdn instead.")
    return f"<script>{source}</script>"

def read_page_file(name):
    return resources.files("gittimeline").joinpath(name).read_text(encoding="utf-8")

def render_report(payload, use_cdn=False):
    """Return the complete, self-contained HTML page."""
    parts = {
        'css': read_page_file("report.css"),
        'payload': embed_json(payload),
        'plotly': plotly_script(use_cdn),
        'js': read_page_file("report.js"),
    }
    # One pass with a function: nothing inside the inserted parts is interpreted again
    return PLACEHOLDER.sub(lambda match: parts[match.group(1)], read_page_file("report.html"))

def write_report(payload, output_path, use_cdn=False):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_report(payload, use_cdn), encoding="utf-8")

def open_in_browser(output_path, browser=None):
    url = output_path.resolve().as_uri()
    if browser:
        try:
            webbrowser.get(browser).open(url)
            return
        except webbrowser.Error:
            print(f"Browser '{browser}' is not available, using the default browser instead.", file=sys.stderr)
    webbrowser.open(url)
