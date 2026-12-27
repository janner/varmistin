"""Git revision and dirty-patch fingerprint for the run manifest (design 11 §8.4)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
    ).stdout


def git_revision(repo: Path) -> dict:
    """Head, branch, dirty flag and a stable sha256 over the local changes."""
    try:
        head = _git(repo, "rev-parse", "HEAD").decode().strip()
        branch = _git(repo, "rev-parse", "--abbrev-ref", "HEAD").decode().strip()
        status = _git(repo, "status", "--porcelain").decode()
        diff = _git(repo, "diff", "HEAD")
        untracked = [rel for rel in
                     _git(repo, "ls-files", "-o", "--exclude-standard", "-z").decode().split("\0")
                     if rel]
    except subprocess.CalledProcessError:
        return {"head": None, "dirty": None, "patch_sha256": None, "branch": None}

    dirty = bool(status.strip())
    if dirty:
        digest = hashlib.sha256(diff)
        for rel in sorted(untracked):
            path = repo / rel
            if path.is_file():
                digest.update(rel.encode() + b"\0")
                digest.update(path.read_bytes())
        patch_sha256 = "sha256:" + digest.hexdigest()
    else:
        patch_sha256 = None
    return {"head": head, "dirty": dirty, "patch_sha256": patch_sha256, "branch": branch}
