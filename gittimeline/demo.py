"""Sample data for --demo: fabricated repositories and commits, nothing is read from disk."""
import math
import random
from datetime import datetime, timedelta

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
