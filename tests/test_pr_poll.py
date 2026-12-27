"""PR trigger rules: selection, one comment patched per phase, same head, supersede."""

import json

import pytest
import yaml

from varmistin.ledger import Ledger
from varmistin.triggers import (
    MARKER,
    SKIP_TEXT,
    comment_body,
    is_command,
    material_files,
    poll,
    trigger_comment,
)

RESULT = {
    "run_id": "r-9",
    "outcome": "bugs",
    "result": {"run_id": "r-9", "outcome": "bugs", "scenarios": [
        {"id": "s1", "outcome": "bugs",
         "criteria": [{"id": "E1", "outcome": "bugs",
                       "evidence": ["scenarios/s1/screenshots/e1.png"]}]},
    ]},
}


def pr(number=1, head="aaa1111", draft=False, state="OPEN", merged=False,
       author="janner", fork=False, files=("src/app.ts",), body="", is_bot=False):
    return {"number": number, "title": "Change", "isDraft": draft, "state": state,
            "mergedAt": "2026-12-23T10:00:00Z" if merged else None,
            "author": {"login": author, "is_bot": is_bot}, "headRefOid": head,
            "headRefName": "feature",
            "isCrossRepository": fork, "files": [{"path": path} for path in files],
            "url": "https://github.com/janner/demo/pull/1", "body": body}


def comment(cid=11, body="@varmistin verify", login="janner"):
    return {"id": cid, "body": body, "user": {"login": login},
            "created_at": "2026-12-23T10:00:00Z"}


class FakeGh:
    def __init__(self, prs, visibility="private", comments=None, permission="write"):
        self.prs = prs
        self.visibility = visibility
        self.comments = comments or []
        self.comment_pages = None  # set to a list of pages to fake `--paginate --slurp`
        self.permission = permission
        self.calls = []
        self.posted = []
        self.patched = {}
        self.next_id = 900

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("repo", "view"):
            return json.dumps({"visibility": self.visibility})
        if args[:2] == ("pr", "list"):
            return json.dumps(self.prs)
        if args[0] == "api":
            rest = list(args[1:])
            if rest[:2] == ["-X", "POST"]:
                self.posted.append(args[-1].removeprefix("body="))
                self.next_id += 1
                return json.dumps({"id": self.next_id})
            if rest[:2] == ["-X", "PATCH"]:
                comment_id = rest[2].rsplit("/", 1)[-1]
                self.patched.setdefault(comment_id, []).append(args[-1].removeprefix("body="))
                return "{}"
            url = next(item for item in rest if not item.startswith("--"))
            if "/collaborators/" in url:
                return json.dumps({"permission": self.permission})
            if url.endswith("/comments"):
                if "--slurp" in rest:
                    return json.dumps(self.comment_pages or [self.comments])
                return json.dumps(self.comments)
        raise AssertionError(f"unexpected gh call: {args}")


class Runner:
    def __init__(self, phases=("testing", "aggregating")):
        self.calls = []
        self.phases = phases

    def __call__(self, repo_path, instructions, on_phase):
        self.calls.append((repo_path, instructions))
        for phase in self.phases:
            on_phase(phase, RESULT["run_id"])
        return RESULT


def make_home(tmp_path, auto_run=True):
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (home / "repos.yaml").write_text(yaml.safe_dump({"repos": [
        {"name": "demo", "path": str(repo), "github": "janner/demo", "auto_run": auto_run},
    ]}))
    return home, repo


def run_poll(home, gh, runner, dry_run=False):
    return poll(home, gh=gh, runner=runner, dry_run=dry_run, out=lambda *_: None)


def test_public_repos_are_never_tested(tmp_path):
    home, _ = make_home(tmp_path)
    gh, runner = FakeGh([pr()], visibility="public"), Runner()
    summary = run_poll(home, gh, runner)
    assert runner.calls == [] and gh.posted == [] and gh.patched == {}
    assert summary["skipped"] == [{"pr": 1, "reason": "public repository"}]


def test_draft_bot_fork_and_closed_are_skipped(tmp_path):
    home, _ = make_home(tmp_path)
    prs = [pr(1, draft=True), pr(2, author="dependabot[bot]"), pr(3, fork=True),
           pr(4, state="closed", merged=True)]
    gh, runner = FakeGh(prs), Runner()
    summary = run_poll(home, gh, runner)
    assert runner.calls == []
    reasons = {item["reason"] for item in summary["skipped"]}
    assert reasons == {"draft", "bot author", "fork", "closed or merged"}


def test_a_command_comment_runs_and_one_comment_is_patched_each_phase(tmp_path):
    home, repo = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr()], comments=[comment()]), Runner()
    summary = run_poll(home, gh, runner)
    assert len(runner.calls) == 1 and runner.calls[0][0].is_relative_to(home / "work")
    assert len(gh.posted) == 1 and MARKER in gh.posted[0]
    patches = gh.patched["901"]
    assert "Phase: `testing`" in patches[0] and "Phase: `aggregating`" in patches[1]
    assert "Outcome: **bugs** (1 bugs)" in patches[2]
    assert "| Scenario | Outcome | Evidence |" in patches[-1]
    assert summary["started"][0]["run_id"] == "r-9"


def test_same_head_second_command_keeps_the_finished_result(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr()], comments=[comment()]), Runner()
    run_poll(home, gh, runner)
    before = list(gh.patched["901"])
    gh.comments = [comment(12)]
    summary = run_poll(home, gh, runner)
    assert len(runner.calls) == 1
    assert gh.patched["901"] == before  # a done run's results table is never replaced
    assert "| Scenario | Outcome | Evidence |" in gh.patched["901"][-1]
    assert summary["started"] == []


def test_a_new_head_reuses_the_pr_comment(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr(head="aaa1111")], comments=[comment(11)]), Runner()
    run_poll(home, gh, runner)
    assert len(gh.posted) == 1
    gh.prs = [pr(head="bbb2222")]
    gh.comments = [comment(11), comment(12)]
    run_poll(home, gh, runner)
    assert len(runner.calls) == 2
    assert len(gh.posted) == 1  # one Varmistin comment per PR, patched for the new run
    assert "Outcome: **bugs**" in gh.patched["901"][-1]


def test_result_comment_links_fix_prompt_only_when_the_file_exists(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr()], comments=[comment()]), Runner()
    run_poll(home, gh, runner)
    assert "fix-prompt" not in gh.patched["901"][-1]
    (home / "runs" / "r-9").mkdir(parents=True)
    (home / "runs" / "r-9" / "fix-prompt.md").write_text("# Fix\n")
    gh.prs = [pr(head="bbb2222")]
    gh.comments = [comment(11), comment(12)]
    run_poll(home, gh, runner)
    assert "fix-prompt: `fix-prompt.md`" in gh.patched["901"][-1]


def test_comment_body_mentions_fix_prompt_only_when_present():
    result = {"run_id": "r-1", "outcome": "passed", "scenarios": []}
    body = comment_body(7, "abcdef1234", result=result)
    assert "Run: `r-1`" in body and "fix-prompt" not in body
    with_fix = comment_body(7, "abcdef1234", result=result, fix_prompt=True)
    assert "fix-prompt: `fix-prompt.md`" in with_fix


def test_the_default_runner_builds_the_environment_before_verify(tmp_path, monkeypatch):
    from varmistin import cli
    from varmistin.triggers import TriggerError, default_runner

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(RECIPE))
    home = tmp_path / "home"
    monkeypatch.setenv("VARMISTIN_HOME", str(home))
    calls = []

    def fake_main(argv):
        calls.append(list(argv))
        return 0 if argv[:2] == ["env", "build"] else 5

    monkeypatch.setattr(cli, "main", fake_main)
    with pytest.raises(TriggerError):
        default_runner(repo, None, lambda phase, run_id: None)
    assert calls[0][:2] == ["env", "build"]
    assert calls[1][:3] == ["verify", "--repo", str(repo)]


def test_gh_uppercase_visibility_and_state_are_accepted(tmp_path):
    """Real `gh` prints PRIVATE/OPEN, not private/open (verdict kohta 1)."""
    home, repo = make_home(tmp_path, auto_run=False)
    gh = FakeGh([pr(state="OPEN")], visibility="PRIVATE", comments=[comment()])
    runner = Runner()
    run_poll(home, gh, runner)
    assert len(runner.calls) == 1 and runner.calls[0][0] != repo


def test_a_bot_author_is_skipped_through_author_is_bot(tmp_path):
    home, _ = make_home(tmp_path)
    bot = pr(author="app/dependabot", is_bot=True)
    gh, runner = FakeGh([bot]), Runner()
    summary = run_poll(home, gh, runner)
    assert runner.calls == []
    assert summary["skipped"] == [{"pr": 1, "reason": "bot author"}]


def test_auto_run_happens_only_once_per_pr(tmp_path):
    """M3: a push to a new head does not start another automatic run."""
    home, _ = make_home(tmp_path, auto_run=True)
    gh, runner = FakeGh([pr(head="aaa1111")]), Runner()
    run_poll(home, gh, runner)
    gh.prs = [pr(head="bbb2222")]
    summary = run_poll(home, gh, runner)
    assert len(runner.calls) == 1
    assert summary["skipped"][0]["reason"] == "auto-run already used"


def test_a_skip_comment_is_posted_once_per_head(tmp_path):
    home, _ = make_home(tmp_path, auto_run=True)
    gh, runner = FakeGh([pr(files=("docs/a.md",))]), Runner()
    for _ in range(3):
        run_poll(home, gh, runner)
    assert len(gh.posted) == 1


def test_a_failed_run_is_terminal_until_a_new_command(tmp_path):
    home, _ = make_home(tmp_path, auto_run=True)
    gh = FakeGh([pr()])

    class Boom:
        calls = 0

        def __call__(self, *args):
            Boom.calls += 1
            raise RuntimeError("env not ready")

    for _ in range(3):
        run_poll(home, gh, Boom())
    assert Boom.calls == 1 and len(gh.posted) == 1
    gh.comments = [comment(12)]  # a new command still starts a run
    runner = Runner()
    run_poll(home, gh, runner)
    assert len(runner.calls) == 1


def test_a_dead_poll_row_is_marked_failed_and_the_command_runs(tmp_path):
    home, _ = make_home(tmp_path, auto_run=True)
    db = Ledger(home / "ledger.db")
    db.pr_set("demo", 1, "aaa1111", "", "777", "running")  # a poll died before the run
    db.close()
    gh, runner = FakeGh([pr(head="aaa1111")], comments=[comment()]), Runner()
    run_poll(home, gh, runner)
    assert len(runner.calls) == 1


def test_an_uppercase_command_does_not_break_the_round(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh = FakeGh([pr()], comments=[comment(body="@Varmistin verify keskity kassaan")])
    runner = Runner()
    run_poll(home, gh, runner)
    assert runner.calls[0][1] == "keskity kassaan"


def test_the_runner_gets_a_work_tree_not_the_repo_path(tmp_path):
    home, repo = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr(head="deadbeefcafe")], comments=[comment()]), Runner()
    run_poll(home, gh, runner)
    work = runner.calls[0][0]
    assert work != repo and work.is_relative_to(home / "work")
    assert "local work tree" in gh.posted[0]  # never claims a head it did not check out


def test_a_new_head_supersedes_a_row_without_a_stored_run_id(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    db = Ledger(home / "ledger.db")
    db.create_run("r-dead", "demo", {"head": "old"}, "fp", trigger="pr")
    db.pr_set("demo", 1, "old", "", "777", "running")
    db.close()
    run_poll(home, FakeGh([pr(head="new")]), Runner())
    db = Ledger(home / "ledger.db")
    try:
        assert db.run("r-dead")["outcome"] == "superseded"
        assert db.pr_run("demo", 1, "old")["run_id"] == "r-dead"
    finally:
        db.close()


def test_paginated_comments_are_flattened(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh = FakeGh([pr()], comments=[comment(10)])
    gh.comment_pages = [[comment(10)], [comment(12)]]
    runner = Runner()
    run_poll(home, gh, runner)
    assert len(runner.calls) == 1


RECIPE = {
    "version": 1, "repo": "demo",
    "environment": {"kind": "docker", "mode": "service", "machine": "S",
                    "image": "node:24-bookworm-slim", "setup": ["true"],
                    "start": ["npm", "run", "dev"], "ready": {"url": "http://app:4321/"},
                    "secrets": []},
}


def test_default_runner_refuses_the_previous_run_when_verify_creates_none(tmp_path, monkeypatch):
    """verify exit 5 (needs_preparation) leaves no row: the poll must not reuse the old one."""
    from varmistin import cli
    from varmistin.triggers import TriggerError, default_runner

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(RECIPE))
    home = tmp_path / "home"
    db = Ledger(home / "ledger.db")
    db.create_run("r-old", "demo", {"head": "old"}, "fp", trigger="pr")
    db.finish("r-old", "passed", home / "runs" / "r-old" / "manifest.json")
    db.close()
    monkeypatch.setenv("VARMISTIN_HOME", str(home))
    monkeypatch.setattr(cli, "main", lambda argv: 5)
    with pytest.raises(TriggerError):
        default_runner(repo, None, lambda phase, run_id: None)


def test_a_handled_comment_never_starts_a_second_run(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr()], comments=[comment()]), Runner()
    run_poll(home, gh, runner)
    gh.comments = [comment(body="@varmistin verify (edited)")]
    run_poll(home, gh, runner)
    assert len(runner.calls) == 1


def test_a_new_head_supersedes_the_unfinished_run(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    db = Ledger(home / "ledger.db")
    db.create_run("r-old", "demo", {"head": "old"}, "fp", trigger="pr")
    db.pr_set("demo", 1, "old", "r-old", "777", "running")
    db.close()
    gh, runner = FakeGh([pr(head="new")], comments=[]), Runner()
    summary = run_poll(home, gh, runner)
    db = Ledger(home / "ledger.db")
    old = db.pr_run("demo", 1, "old")
    run = db.run("r-old")
    db.close()
    assert run["outcome"] == "superseded" and old["state"] == "superseded"
    assert "superseded by head" in gh.patched["777"][-1]
    assert summary["superseded"] == ["r-old"]


def test_no_material_changes_posts_the_skip_comment(tmp_path):
    home, _ = make_home(tmp_path)
    gh, runner = FakeGh([pr(files=("docs/guide.md", "tests/test_app.py"))]), Runner()
    summary = run_poll(home, gh, runner)
    assert runner.calls == []
    assert SKIP_TEXT in gh.posted[0] and "no application code changed" in gh.posted[0]
    assert summary["skipped"][0]["reason"].startswith("no application code changed")


def test_at_varmistin_in_the_pr_body_overrides_the_file_filter(tmp_path):
    home, _ = make_home(tmp_path)
    gh, runner = FakeGh([pr(files=("docs/guide.md",), body="@varmistin please")]), Runner()
    run_poll(home, gh, runner)
    assert len(runner.calls) == 1


def test_a_commenter_without_write_access_is_skipped(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr()], comments=[comment(login="stranger")], permission="read"), Runner()
    summary = run_poll(home, gh, runner)
    assert runner.calls == []
    assert "no write access" in summary["skipped"][0]["reason"]


def test_dry_run_reads_but_mutates_nothing(tmp_path):
    home, _ = make_home(tmp_path, auto_run=False)
    gh, runner = FakeGh([pr()], comments=[comment()]), Runner()
    summary = run_poll(home, gh, runner, dry_run=True)
    assert runner.calls == [] and gh.posted == [] and gh.patched == {}
    assert summary["started"][0]["dry_run"] is True


def test_comment_parsing_rules():
    from varmistin.triggers import Comment

    assert is_command("@varmistin verify --instructions focus on checkout")
    assert not is_command("```\n@varmistin verify\n```")
    assert not is_command("please @varmistin verify this")
    seen = {"11"}
    comments = [Comment("11", "@varmistin verify", "janner", ""),
                Comment("12", "nice", "janner", ""),
                Comment("13", "@varmistin verify", "janner", "")]
    assert trigger_comment([], set()) is None
    assert trigger_comment(comments, seen).id == "13"
    assert trigger_comment([Comment("11", "@varmistin verify", "janner", "")], seen) is None
    assert material_files(["src/a.ts", "docs/x.md", ".github/workflows/ci.yml"]) == ["src/a.ts"]
    body = comment_body(7, "abcdef1234", reasons=["draft"])
    assert SKIP_TEXT in body and "abcdef1" in body
