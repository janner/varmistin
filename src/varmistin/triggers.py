"""PR trigger: one `gh` poll round (design 14 §2).

A poll reads open PRs and issue comments, decides whether a run is allowed, and keeps
exactly one comment per PR (`<!-- varmistin:run -->`) patched through the run phases.
Auto-run only on private repos and at most once per PR (M3); public repos, forks, drafts,
bot-authored, closed and merged PRs are skipped, and an explicit `@varmistin verify`
comment is the only way past the file-selection filter.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import RepoConfig, load_repos
from .ledger import Ledger

MARKER = "<!-- varmistin:run -->"
COMMAND = "@varmistin verify"
SKIP_TEXT = "No Verify tests were run."
_GH_FIELDS = ("number,title,isDraft,state,mergedAt,author,headRefOid,headRefName,"
              "isCrossRepository,files,url,body")
_IGNORED_PREFIXES = ("docs/", "test/", "tests/", ".github/", ".varmistin/", "scripts/")
_IGNORED_PARTS = ("/test/", "/tests/", "/__tests__/", "/docs/")
_IGNORED_SUFFIXES = (".md", ".mdx", ".txt", ".rst", ".lock", "lock.json", "lock.yaml")
_WRITE_PERMISSIONS = ("admin", "write", "maintain")


class TriggerError(Exception):
    """A gh call or its payload failed; the poll reports it and moves on."""


@dataclass(frozen=True)
class Comment:
    id: str
    body: str
    login: str
    created_at: str


def _gh(*args: str) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[-300:]
        raise TriggerError(f"gh {' '.join(args[:3])}: {detail}")
    return proc.stdout


def _json(*args: str):
    try:
        return json.loads(_gh(*args))
    except json.JSONDecodeError as exc:
        raise TriggerError(f"gh returned invalid JSON: {exc}") from exc


def ignored_path(path: str) -> bool:
    lowered = path.lower()
    return (lowered.startswith(_IGNORED_PREFIXES)
            or any(part in lowered for part in _IGNORED_PARTS)
            or lowered.endswith(_IGNORED_SUFFIXES))


def material_files(files: list[str]) -> list[str]:
    """Code-ish changes; docs, tests, CI, build and infra-only PRs do not auto-run."""
    return [path for path in files if not ignored_path(path)]


def is_command(body: str) -> bool:
    """A line starting with `@varmistin verify`, outside fenced code blocks."""
    fenced = False
    for line in (body or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fenced = not fenced
            continue
        if not fenced and stripped.lower().startswith(COMMAND):
            return True
    return False


def trigger_comment(comments: list[Comment], seen: set[str]) -> Comment | None:
    """Newest unseen command comment wins; an edited or already-handled comment never re-runs."""
    candidates = [comment for comment in comments
                  if str(comment.id) not in seen and is_command(comment.body)]
    return candidates[-1] if candidates else None


def instructions_of(body: str) -> str | None:
    """Text after `@varmistin verify`; the command itself is matched case-insensitively."""
    parts = re.split(re.escape(COMMAND), body or "", maxsplit=1, flags=re.IGNORECASE)
    return parts[1].strip() or None if len(parts) > 1 else None


def comment_body(pr: int, head: str, phase: str | None = None, result: dict | None = None,
                 reasons: list[str] | None = None, head_checked: bool = True,
                 fix_prompt: bool = False) -> str:
    short = head[:7]
    mark = f"tested `{short}`" if head_checked else "local work tree (head not checked out)"
    lines = [MARKER, f"**Varmistin** — PR #{pr} · {mark}", ""]
    if reasons:
        lines += [SKIP_TEXT, "", "Reasons:"] + [f"- {reason}" for reason in reasons]
    elif result:
        counts: dict[str, int] = {}
        for scenario in result.get("scenarios") or []:
            counts[scenario["outcome"]] = counts.get(scenario["outcome"], 0) + 1
        summary = " · ".join(f"{count} {outcome}" for outcome, count in sorted(counts.items()))
        lines += [f"Outcome: **{result.get('outcome')}** ({summary})", "",
                  "| Scenario | Outcome | Evidence |", "|---|---|---|"]
        for scenario in result.get("scenarios") or []:
            evidence = sum(len(item.get("evidence") or [])
                           for item in scenario.get("criteria") or [])
            lines.append(f"| {scenario['id']} | {scenario['outcome']} | {evidence} file(s) |")
        lines += [""]
    else:
        lines.append(f"Phase: `{phase or 'queued'}`")
    if result:
        run_line = f"Run: `{result.get('run_id')}`"
        if fix_prompt:
            run_line += " · fix-prompt: `fix-prompt.md`"
        lines += [run_line, ""]
    lines.append("")
    return "\n".join(lines)


def _comments(gh, slug: str, pr: int) -> list[Comment]:
    # `--paginate` matters: a busy PR has hundreds of comments and the first page is 30.
    pages = json.loads(gh("api", "--paginate", "--slurp",
                          f"repos/{slug}/issues/{pr}/comments"))
    return [Comment(str(item["id"]), item.get("body") or "",
                    (item.get("user") or {}).get("login") or "", item.get("created_at") or "")
            for page in pages for item in page]


def _can_write(gh, slug: str, login: str) -> bool:
    try:
        payload = json.loads(gh("api", f"repos/{slug}/collaborators/{login}/permission"))
    except (TriggerError, json.JSONDecodeError):
        return False
    return (payload or {}).get("permission") in _WRITE_PERMISSIONS


def _post_comment(gh, slug: str, pr: int, body: str) -> str:
    payload = json.loads(gh("api", "-X", "POST", f"repos/{slug}/issues/{pr}/comments",
                            "-f", f"body={body}"))
    return str(payload["id"])


def _patch_comment(gh, slug: str, comment_id: str, body: str) -> None:
    gh("api", "-X", "PATCH", f"repos/{slug}/issues/comments/{comment_id}", "-f", f"body={body}")


def head_worktree(home: Path, repo: RepoConfig, pr: int, head: str) -> tuple[Path, bool]:
    """Check the PR head out under `work/` (design 11 §6); `False` means a plain copy.

    shortcut: the head is only fetched from `origin`; when the repo has no .git or the
    commit is not fetchable the local tree is copied and the comment says so instead of
    claiming the head was tested. Upgrade when a PR head must be guaranteed.
    """
    work = Path(home) / "work" / f"{repo.name}-{pr}-{head[:7] or 'local'}"
    shutil.rmtree(work, ignore_errors=True)
    work.parent.mkdir(parents=True, exist_ok=True)
    if (repo.path / ".git").exists():
        subprocess.run(["git", "-C", str(repo.path), "fetch", "--quiet", "origin"],
                       capture_output=True, check=False, timeout=300)
        added = subprocess.run(["git", "-C", str(repo.path), "worktree", "add", "--detach",
                                str(work), head], capture_output=True, text=True, check=False)
        if added.returncode == 0:
            return work, True
    try:
        shutil.copytree(repo.path, work, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git", "node_modules", ".venv",
                                                      "__pycache__"))
    except OSError as exc:
        raise TriggerError(f"cannot prepare a work tree for PR #{pr}: {exc}") from exc
    return work, False


def discard_worktree(repo: RepoConfig, work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)
    if (repo.path / ".git").exists():
        subprocess.run(["git", "-C", str(repo.path), "worktree", "prune"],
                       capture_output=True, check=False)


def default_runner(repo_path: Path, instructions: str | None, on_phase) -> dict:
    """Run `varmistin verify` in-process and report each ledger phase as it happens."""
    from . import cli
    from .config import resolve_settings

    home = Path(os.environ.get("VARMISTIN_HOME") or Path.home() / ".varmistin")
    repo_name = resolve_settings(home=home, repo=repo_path).spec.repo
    argv = ["verify", "--repo", str(repo_path), "--json", "--trigger", "pr"]
    if instructions:
        argv += ["--instructions", instructions]
    box: dict = {}
    build_code = cli.main(["env", "build", "--repo", str(repo_path)])
    if build_code != 0:
        raise TriggerError(f"environment build failed with exit {build_code}")

    def work():
        try:
            box["code"] = cli.main(argv)
        except SystemExit as exc:  # argparse usage error -> config exit code
            box["code"] = exc.code

    db = Ledger(home / "ledger.db")
    # Run ids that already existed: a verify that exits without creating a row (exit 5,
    # e.g. needs_preparation) must not be reported as the previous run's result.
    before = {item["id"] for item in db.runs(repo=repo_name, limit=50)}
    thread = threading.Thread(target=work, daemon=True)
    seen_phase = None
    row = None
    try:
        thread.start()
        while thread.is_alive():
            row = next((item for item in db.runs(repo=repo_name, limit=50)
                        if item["id"] not in before), None)
            if row and row["phase"] != seen_phase:
                seen_phase = row["phase"]
                on_phase(row["phase"], row["id"])
            thread.join(0.5)
        thread.join()
        row = next((item for item in db.runs(repo=repo_name, limit=50)
                    if item["id"] not in before), None)
    finally:
        db.close()
    if row is None:
        raise TriggerError(f"verify finished with exit {box.get('code')} but no run was recorded")
    result_path = home / "runs" / row["id"] / "result.json"
    result = json.loads(result_path.read_text()) if result_path.is_file() else None
    return {"run_id": row["id"], "outcome": row["outcome"], "result": result}


def _latest_comment_id(db, repo_name: str, pr: int) -> str | None:
    """The PR's existing Varmistin comment, so a new head reuses one comment per PR."""
    for row in db.pr_runs(repo_name):
        if int(row["pr"]) == pr and row["comment_id"]:
            return str(row["comment_id"])
    return None


def poll(home, only: str | None = None, dry_run: bool = False, gh=_gh,
         runner=None, out=print) -> dict:
    """One poll round; `dry_run` reads gh but never mutates a PR or starts a run."""
    home = Path(home)
    runner = runner or default_runner
    repos = [repo for repo in load_repos(home)
             if repo.github and (only is None or only in (repo.name, repo.github))]
    db = Ledger(home / "ledger.db")
    summary: dict = {"repos": [], "started": [], "skipped": [], "superseded": [], "errors": []}
    try:
        for repo in repos:
            summary["repos"].append(repo.github)
            try:
                visibility = json.loads(gh("repo", "view", repo.github, "--json", "visibility"))
                visibility = (visibility or {}).get("visibility", "public")
                prs = json.loads(gh("pr", "list", "--repo", repo.github, "--state", "open",
                                    "--json", _GH_FIELDS))
                for pr in prs:
                    _handle_pr(home, db, repo, pr, visibility, dry_run, gh, runner,
                               summary, out)
            except TriggerError as exc:  # one broken repo must not stop the round
                summary["errors"].append({"repo": repo.github, "error": str(exc)})
                out(f"  {repo.github}: {exc}")
    finally:
        db.close()
    return summary


def _handle_pr(home, db, repo: RepoConfig, pr: dict, visibility: str, dry_run: bool,
               gh, runner, summary: dict, out) -> None:
    number, slug = int(pr["number"]), repo.github or ""
    head = pr.get("headRefOid") or ""
    fork = bool(pr.get("isCrossRepository"))
    state = (pr.get("state") or "OPEN").lower()
    merged = bool(pr.get("mergedAt"))
    author = pr.get("author") or {}
    bot = bool(author.get("is_bot")) or (author.get("login") or "").endswith(("[bot]", "-bot"))

    # A newer head supersedes any unfinished run for this PR (design 11 §8.6).
    for row in db.pr_runs(repo.name):
        if row["pr"] != number or row["head"] == head:
            continue
        if row["state"] in ("done", "superseded"):
            continue
        # Rows written before the run id was stored up front carry ""; find the run itself
        # so the superseded run is marked in `runs` too, not only in `pr_runs`.
        run_id = row["run_id"] or _unfinished_run(db, repo.name)
        summary["superseded"].append(run_id)
        out(f"  PR #{number}: superseded {run_id} ({row['head'][:7]} -> {head[:7]})")
        if dry_run:
            continue
        if run_id:
            db.stop(run_id)
        db.pr_set(repo.name, number, row["head"], run_id, row["comment_id"], "superseded")
        if row["comment_id"]:
            _patch_comment(gh, slug, row["comment_id"],
                           comment_body(number, row["head"],
                                        reasons=[f"superseded by head {head[:7]}"]))

    comments = _comments(gh, slug, number)
    seen = db.pr_seen(repo.name, number)
    command = trigger_comment(comments, seen)
    existing = db.pr_run(repo.name, number, head)

    # A queued/running row without a run id is a poll that died before verify recorded its
    # run: a live run stores the id on its first phase, so nothing is running for this head.
    if existing and existing["state"] in ("queued", "running") and not existing["run_id"]:
        db.pr_set(repo.name, number, head, "", existing["comment_id"], "failed")
        existing = db.pr_run(repo.name, number, head)

    if existing and existing["state"] == "done":
        if command:  # only mark it handled: a second command must not replace the results
            db.pr_mark(repo.name, number, command.id)
            out(f"  PR #{number}: already tested {head[:7]}")
        return

    if existing and existing["state"] in ("queued", "running"):
        if command:
            db.pr_mark(repo.name, number, command.id)
            if not dry_run:
                _patch_comment(gh, slug, existing["comment_id"], comment_body(
                    number, head, reasons=[f"already testing `{head[:7]}`"]))
            out(f"  PR #{number}: already testing {head[:7]}")
        return

    # `skipped` and `failed` are terminal until a new command: otherwise the same head
    # would post a skip comment and retry the run every poll round.
    if existing and existing["state"] in ("skipped", "failed") and command is None:
        return

    if visibility.lower() != "private":
        summary["skipped"].append({"pr": number, "reason": "public repository"})
        return
    if fork:
        summary["skipped"].append({"pr": number, "reason": "fork"})
        return
    if state != "open" or merged:
        summary["skipped"].append({"pr": number, "reason": "closed or merged"})
        return

    if command:
        if not _can_write(gh, slug, command.login):
            db.pr_mark(repo.name, number, command.id)
            summary["skipped"].append({"pr": number, "reason": f"no write access: {command.login}"})
            out(f"  PR #{number}: comment by {command.login} has no repo write; skipped")
            return
        instructions = instructions_of(command.body)
    else:
        if not repo.auto_run:
            return
        if pr.get("isDraft"):
            summary["skipped"].append({"pr": number, "reason": "draft"})
            return
        if bot:
            summary["skipped"].append({"pr": number, "reason": "bot author"})
            return
        if db.pr_run(repo.name, number):  # M3: auto-run at most once per PR
            summary["skipped"].append({"pr": number, "reason": "auto-run already used"})
            return
        instructions = None

    files = [item.get("path") or "" for item in pr.get("files") or []]
    selected = material_files(files)
    override = command is not None or "@varmistin" in (pr.get("body") or "")
    if not selected and not override:
        reasons = ["no application code changed", f"{len(files)} file(s) are docs/tests/CI/build"]
        summary["skipped"].append({"pr": number, "reason": "; ".join(reasons)})
        out(f"  PR #{number}: skip comment ({'; '.join(reasons)})")
        if not dry_run:
            body = comment_body(number, head, reasons=reasons)
            comment_id = _latest_comment_id(db, repo.name, number)
            if comment_id:
                _patch_comment(gh, slug, comment_id, body)
            else:
                comment_id = _post_comment(gh, slug, number, body)
            db.pr_set(repo.name, number, head, "", comment_id, "skipped")
            if command:
                db.pr_mark(repo.name, number, command.id)
        return

    if dry_run:
        out(f"  PR #{number}: would run head {head[:7]} ({len(selected)} code file(s))")
        summary["started"].append({"pr": number, "head": head, "dry_run": True})
        return
    work, head_checked = head_worktree(home, repo, number, head)
    queued = comment_body(number, head, phase="queued", head_checked=head_checked)
    comment_id = _latest_comment_id(db, repo.name, number)
    if comment_id:
        _patch_comment(gh, slug, comment_id, queued)
    else:
        comment_id = _post_comment(gh, slug, number, queued)
    db.pr_set(repo.name, number, head, "", comment_id, "running")
    if command:
        db.pr_mark(repo.name, number, command.id)

    def on_phase(phase: str, run_id: str) -> None:
        # Store the run id while the run is alive so a later poll can supersede it.
        db.pr_set(repo.name, number, head, run_id, comment_id, "running")
        _patch_comment(gh, slug, comment_id,
                       comment_body(number, head, phase=phase, head_checked=head_checked))

    out(f"  PR #{number}: run started for head {head[:7]}")
    try:
        run = runner(work, instructions, on_phase)
    except Exception as exc:  # a broken run must still close the comment
        known = (db.pr_run(repo.name, number, head) or {}).get("run_id") or ""
        db.pr_set(repo.name, number, head, known, comment_id, "failed")
        _patch_comment(gh, slug, comment_id,
                       comment_body(number, head, reasons=[f"run failed: {exc}"[:300]],
                                    head_checked=head_checked))
        summary["skipped"].append({"pr": number, "reason": f"run failed: {exc}"[:200]})
        return
    finally:
        discard_worktree(repo, work)
    result = run.get("result") or {"run_id": run.get("run_id"), "outcome": run.get("outcome"),
                                   "scenarios": []}
    run_id = run.get("run_id") or result.get("run_id") or ""
    fix_prompt = bool(run_id and (home / "runs" / run_id / "fix-prompt.md").is_file())
    _patch_comment(gh, slug, comment_id,
                   comment_body(number, head, result=result, head_checked=head_checked,
                                fix_prompt=fix_prompt))
    db.pr_set(repo.name, number, head, run.get("run_id") or "", comment_id, "done")
    summary["started"].append({"pr": number, "head": head, "run_id": run.get("run_id"),
                               "outcome": run.get("outcome")})


def _unfinished_run(db, repo_name: str) -> str:
    """Id of the newest unfinished `pr`-triggered run of a repo ("" when there is none)."""
    return next((item["id"] for item in db.runs(repo=repo_name, limit=20)
                 if item["trigger"] == "pr" and item["outcome"] is None), "")
