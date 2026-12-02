"""Throwaway git repositories that cover the cases the collector has to handle."""
import os
import subprocess
from pathlib import Path

import pytest

GIT_ENV = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Dev",
    "GIT_AUTHOR_EMAIL": "dev@example.com",
    "GIT_COMMITTER_NAME": "Dev",
    "GIT_COMMITTER_EMAIL": "dev@example.com",
}


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, env={**os.environ, **GIT_ENV}, check=True, capture_output=True, text=True
    ).stdout


def commit(repo, name, content, message=None):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message or f"add {name}")


@pytest.fixture(scope="session")
def workspace(tmp_path_factory):
    """Two base directories, `work` and `private`, filled with small repositories."""
    root = tmp_path_factory.mktemp("workspace")
    previous = {key: os.environ.get(key) for key in GIT_ENV}
    os.environ.update(GIT_ENV)

    def make(path, remote=False):
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        commit(path, "a.txt", "one\ntwo\nthree\n", "first commit\n\nwith a body line")
        if remote:
            bare = root / "remotes" / f"{path.parent.name}-{path.name}.git"
            bare.parent.mkdir(parents=True, exist_ok=True)
            git(root, "init", "-q", "--bare", str(bare))
            git(path, "remote", "add", "origin", str(bare))
            git(path, "push", "-q", "-u", "origin", "main")
        return path

    work, private = root / "work", root / "private"
    make(work / "local-only")

    ahead = make(work / "ahead", remote=True)
    commit(ahead, "b.txt", "x\n")

    never_pushed = make(work / "never-pushed", remote=True)
    git(never_pushed, "checkout", "-q", "-b", "feature")
    commit(never_pushed, "f.txt", "f\n")
    git(never_pushed, "checkout", "-q", "main")

    clean = make(work / "clean", remote=True)
    git(clean, "checkout", "-q", "-b", "synced-no-upstream")
    git(clean, "checkout", "-q", "main")

    dirty = make(work / "dirty", remote=True)
    (dirty / "untracked.txt").write_text("u")

    gone = make(work / "gone", remote=True)
    git(gone, "checkout", "-q", "-b", "topic")
    git(gone, "push", "-q", "-u", "origin", "topic")
    git(gone, "push", "-q", "origin", "--delete", "topic")
    git(gone, "fetch", "-q", "--prune")
    git(gone, "checkout", "-q", "main")

    stats = make(work / "stats", remote=True)
    commit(stats, "big.txt", "".join(f"line {i}\n" for i in range(300)), "add big file")
    git(stats, "mv", "big.txt", "renamed.txt")
    git(stats, "commit", "-q", "-m", "rename only")
    commit(stats, "img.bin", bytes(range(256)) * 20, "add binary")
    git(stats, "checkout", "-q", "-b", "side")
    commit(stats, "side.txt", "s\n" * 50, "side work")
    git(stats, "checkout", "-q", "main")
    commit(stats, "main2.txt", "m\n", "main work")
    git(stats, "merge", "-q", "--no-ff", "side", "-m", "merge side")
    git(stats, "push", "-q", "origin", "main", "side")
    git(stats, "branch", "-q", "-u", "origin/side", "side")

    container = make(work / "container")
    make(container / "vendor" / "deep" / "nested")
    make(container / "node_modules" / "pkg")

    make(work / "same-name")
    make(work / "team" / "same-name")
    make(private / "same-name")
    (work / "not-a-repo" / "sub").mkdir(parents=True)

    yield root

    for key, value in previous.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@pytest.fixture(scope="session")
def base_dirs(workspace):
    return [str(Path(workspace) / "work"), str(Path(workspace) / "private")]
