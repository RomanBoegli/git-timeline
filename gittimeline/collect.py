"""Find git repositories and read their commits."""
import os
import subprocess
import sys
from collections import Counter, namedtuple
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

ALL_BRANCHES = "_all_"
MAX_WORKERS = 8
FIELD_SEP = "\x1f"
RECORD_SEP = "\x1e"
LOG_FORMAT = FIELD_SEP.join(["%H", "%ce", "%ct", "%B"]) + RECORD_SEP
# Dependency folders that are never searched for nested repositories
SKIPPED_DIRS = {"node_modules", ".venv", "venv", "__pycache__", ".tox", ".cache", "site-packages"}
# A repository is shown as "folder/name": the label of its base directory and its path below it
Repo = namedtuple("Repo", ["path", "folder", "name"])

def name_folders(base_dirs):
    """Label each base directory with its last folder, adding parent folders only where labels clash."""
    parts = [os.path.normpath(base_dir).split(os.sep) for base_dir in base_dirs]
    depths = [1] * len(parts)
    while True:
        labels = ["/".join(path[-depth:]) for path, depth in zip(parts, depths)]
        clashes = Counter(labels)
        extendable = [
            index for index, label in enumerate(labels)
            if clashes[label] > 1 and depths[index] < len(parts[index])
            and any(parts[other] != parts[index] for other, other_label in enumerate(labels) if other_label == label)
        ]
        if not extendable:
            return labels
        for index in extendable:
            depths[index] += 1

def find_git_repos(base_dirs, include_nested=False):
    """Return every git repository below the base directories."""
    repos = []
    seen = set()
    for base_dir, folder in zip(base_dirs, name_folders(base_dirs)):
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
                    repos.append(Repo(root, folder, relative_path.replace(os.sep, "/")))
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
            'is_merge': len(parents.split()) > 1,
        }
    return stats

def collect_repo_commits(repo, branches, committers_patterns, time_back_scope, start_hour, end_hour):
    """Return the repository with its matching commits (newest first), or None if it has none."""
    local_branches = list_local_branches(repo.path)
    repo_branches = resolve_branches(local_branches, branches)
    since = time_back_scope.strftime("%Y-%m-%d %H:%M:%S")

    commits = {}
    for branch in repo_branches:
        for commit_hash, email, commit_time, message in read_branch_commits(repo.path, branch, since):
            if commit_hash in commits:
                commits[commit_hash]['branches'].append(branch)
                continue
            if commit_time < time_back_scope or not start_hour <= commit_time.hour <= end_hour:
                continue
            if not is_valid_committer(email, committers_patterns):
                continue
            commits[commit_hash] = {
                'hash': commit_hash,
                'committer': email,
                'branches': [branch],
                'message': message.strip(),
                'date': commit_time,
            }
    if not commits:
        return None

    # Only repositories that show up in the report pay for the stats and the status check
    stats = read_change_stats(repo.path, list(commits))
    no_changes = {'insertions': 0, 'deletions': 0, 'files': 0, 'is_merge': False}
    for commit in commits.values():
        commit.update(stats.get(commit['hash'], no_changes))
    return {
        'folder': repo.folder,
        'name': repo.name,
        'pending': has_pending_changes(repo.path, local_branches, repo_branches),
        'commits': sorted(commits.values(), key=lambda commit: commit['date'], reverse=True),
    }

def collect_commits(repos, branches, committers_patterns, time_back_scope, start_hour, end_hour):
    """Return every repository that has matching commits, each with its commits."""
    def collect(repo):
        try:
            return collect_repo_commits(repo, branches, committers_patterns, time_back_scope, start_hour, end_hour)
        except (subprocess.CalledProcessError, OSError) as error:
            detail = (getattr(error, "stderr", None) or str(error)).strip().splitlines()[-1]
            print(f"Skipping {repo.path}: {detail}", file=sys.stderr)
            return None

    # The work is done by git subprocesses, so threads scale well here
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        return [repo_commits for repo_commits in pool.map(collect, repos) if repo_commits]

def is_valid_committer(email, committers_patterns):
    return any(pattern.match(email) for pattern in committers_patterns)
