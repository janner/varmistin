import subprocess
from pathlib import Path

from varmistin.revision import git_revision

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_invariant_4_dirty_patch_sha_is_recorded(tmp_path):
    git(tmp_path, "init", "-q")
    (tmp_path / "app.py").write_text("value = 1\n")
    (tmp_path / ".gitignore").write_text("")
    git(tmp_path, "add", ".")
    subprocess.run(
        ["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"],
        check=True,
        capture_output=True,
        env={**GIT_ENV},
    )

    clean = git_revision(tmp_path)
    assert clean["head"]
    assert clean["dirty"] is False
    assert clean["patch_sha256"] is None

    (tmp_path / "app.py").write_text("value = 2\n")
    dirty = git_revision(tmp_path)
    assert dirty["dirty"] is True
    assert dirty["patch_sha256"].startswith("sha256:")

    (tmp_path / "new.txt").write_text("untracked\n")
    with_untracked = git_revision(tmp_path)
    assert with_untracked["patch_sha256"] != dirty["patch_sha256"]


def test_untracked_directory_contents_change_the_patch_sha(tmp_path):
    """Phase-1 fix 4: `git status` shows only `?? newdir/`, so hash the files themselves."""
    git(tmp_path, "init", "-q")
    (tmp_path / "app.py").write_text("value = 1\n")
    git(tmp_path, "add", ".")
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"],
                   check=True, capture_output=True, env=GIT_ENV)
    (tmp_path / "newdir").mkdir()
    (tmp_path / "newdir" / "file.txt").write_text("AAA\n")
    first = git_revision(tmp_path)["patch_sha256"]
    (tmp_path / "newdir" / "file.txt").write_text("BBB\n")
    second = git_revision(tmp_path)["patch_sha256"]
    assert first != second


def test_non_git_directory_is_reported_not_crashed(tmp_path):
    revision = git_revision(tmp_path)
    assert revision == {"head": None, "dirty": None, "patch_sha256": None, "branch": None}
