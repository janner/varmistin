"""The phase-4 UI: static shell, run-scenario/fix-prompt endpoints, handoff list."""

import json
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml
from test_auth import WRITER, make_home, running

from varmistin.driver import _duration_s, _evaluate, http_entry, short_video
from varmistin.ledger import Ledger
from varmistin.serve import create_app

SCENARIO = {
    "id": "s1",
    "title": "Checkout",
    "driver": "browser",
    "steps": [{"action": "goto", "url": "{{base_url}}/"}],
    "expected": [{"id": "E1", "ears": "WHEN checkout THEN total SHALL be $80.00",
                  "check": {"kind": "assertion", "expected": "$80.00"}}],
}


def call(base, path, token=None):
    request = urllib.request.Request(base + path)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


@pytest.fixture()
def api(tmp_path):
    home = make_home(tmp_path)
    run = home / "runs" / "r-1"
    (run / "fix-prompt.md").write_text("# Fix\n\nrepro steps\n")
    (run / "scenarios" / "s1" / "scenario.yaml").write_text(yaml.safe_dump(SCENARIO))
    db = Ledger(home / "ledger.db")
    db.handoff("h-1", "r-1", "s1", "markdown", str(run / "handoff.md"), "sha256:abc")
    db.close()
    with running(create_app(home)) as base:
        yield base, home


def test_the_shell_loads_without_a_token_and_deep_links_serve_it(api):
    base, _ = api
    for path in ("/", "/runs/r-1", "/static/app.js", "/static/style.css"):
        status, body = call(base, path)
        assert status == 200 and body, path
    assert b"Varmistin" in call(base, "/")[1]
    assert call(base, "/static/../serve.py")[0] == 404


def test_run_scenario_returns_expected_values_for_the_ui(api):
    base, _ = api
    assert call(base, "/api/runs/r-1/scenarios/s1")[0] == 401
    status, body = call(base, "/api/runs/r-1/scenarios/s1", token=WRITER)
    assert status == 200
    doc = json.loads(body)
    assert doc["expected"][0]["check"]["expected"] == "$80.00"
    assert call(base, "/api/runs/r-1/scenarios/nope", token=WRITER)[0] == 404


def test_fix_prompt_is_plain_text_and_needs_the_repo(api):
    base, _ = api
    status, body = call(base, "/api/runs/r-1/fix-prompt", token=WRITER)
    assert status == 200 and body.startswith(b"# Fix")
    assert call(base, "/api/runs/r-1/fix-prompt")[0] == 401


def test_fix_prompt_and_scenario_are_404_without_the_files(tmp_path):
    home = make_home(tmp_path)
    with running(create_app(home)) as base:
        assert call(base, "/api/runs/r-1/fix-prompt", token=WRITER)[0] == 404
        assert call(base, "/api/runs/r-1/scenarios/missing", token=WRITER)[0] == 404


def test_handoffs_list_honours_the_repo_acl(tmp_path):
    home = make_home(tmp_path)
    db = Ledger(home / "ledger.db")
    db.handoff("h-1", "r-1", "s1", "kanban", "t_abc", "sha256:abc")
    db.close()
    (home / "auth.yaml").write_text(yaml.safe_dump({"tokens": [
        {"name": "other", "token": "other-token", "role": "reader", "repos": ["other"]},
        {"name": "writer", "token": WRITER, "role": "writer", "repos": []},
    ]}))
    (home / "auth.yaml").chmod(0o600)
    with running(create_app(home)) as base:
        mine = json.loads(call(base, "/api/handoffs", token=WRITER)[1])["handoffs"]
        assert mine[0]["repo"] == "demo"
        assert json.loads(call(base, "/api/handoffs", token="other-token")[1])["handoffs"] == []


def test_saved_scenarios_include_the_yaml(tmp_path):
    home = make_home(tmp_path)
    scenarios = tmp_path / "repo" / ".varmistin" / "scenarios"
    scenarios.mkdir(parents=True)
    (scenarios / "s1.yaml").write_text(yaml.safe_dump(SCENARIO))
    (home / "repos.yaml").write_text(yaml.safe_dump(
        {"repos": [{"name": "demo", "path": str(tmp_path / "repo")}]}))
    with running(create_app(home)) as base:
        saved = json.loads(call(base, "/api/scenarios?repo=demo", token=WRITER)[1])["saved"]
    assert saved == [{"id": "s1", "yaml": yaml.safe_dump(SCENARIO)}]


def test_http_entry_keeps_the_path_and_drops_the_query_and_host():
    row = http_entry("POST", "http://10.0.0.2:4321/cart?token=secret&x=1", 200,
                     "text/html", 12.34)
    assert row == {"request": {"method": "POST", "url": "10.0.0.2:4321/cart"},
                   "response": {"status": 200, "content_type": "text/html",
                                "duration_ms": 12.3}}


class _MissingLocatorPage:
    """A page whose locator collides (strict mode) — a search-field locator collision."""

    def get_by_role(self, *args, **kwargs):
        raise RuntimeError("strict mode violation: get_by_role resolved to 2 elements")

    def screenshot(self, path, **kwargs):
        Path(path).write_bytes(b"png")


def test_a_missing_locator_leaves_observed_null(tmp_path):
    (tmp_path / "scenarios" / "s1" / "logs").mkdir(parents=True)
    criterion = {"id": "E1", "check": {"kind": "assertion", "role": "status",
                                       "name": "Total", "matcher": "have_text",
                                       "expected": "$80.00"}}
    result = _evaluate(_MissingLocatorPage(), criterion, "s1", tmp_path, {})
    assert result["outcome"] == "bugs"
    assert result["observed"] is None
    log = (tmp_path / "scenarios" / "s1" / "logs" / "e1.log").read_text()
    assert json.loads(log)["observed"] is None
    assert '"observed": null' in log


def _make_video(path, source):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", source,
                    "-c:v", "libvpx", str(path)], check=True, timeout=120)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_short_video_trims_a_recording(tmp_path):
    _make_video(tmp_path / "video.webm", "testsrc=size=160x120:rate=10:duration=3")
    assert short_video(tmp_path) == "video-short.webm"
    assert (tmp_path / "video-short.webm").stat().st_size > 0
    empty = tmp_path / "empty"
    empty.mkdir()
    assert short_video(empty) is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_a_static_recording_keeps_a_usable_short_clip(tmp_path):
    _make_video(tmp_path / "video.webm", "color=c=white:s=160x120:rate=10:duration=2")
    assert short_video(tmp_path) == "video-short.webm"
    duration = _duration_s(tmp_path / "video-short.webm")
    assert duration is None or duration >= 1.0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_a_collapsed_cut_is_slowed_instead_of_copied(tmp_path):
    # 8 frames at 25 fps collapse to 0,2 s: the slowed second pass must stay readable and
    # must not be a byte copy of video.webm.
    _make_video(tmp_path / "video.webm", "testsrc=size=160x120:rate=25:duration=0.32")
    assert short_video(tmp_path) == "video-short.webm"
    short = tmp_path / "video-short.webm"
    assert short.read_bytes() != (tmp_path / "video.webm").read_bytes()
    duration = _duration_s(short)
    assert duration is not None and duration >= 1.0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_an_unreadable_cut_leaves_no_short_at_all(tmp_path):
    # 3 frames -> 0,2 s cut, 0,5 s slowed: still unreadable, and no identical second copy.
    _make_video(tmp_path / "video.webm", "testsrc=size=160x120:rate=10:duration=0.3")
    assert short_video(tmp_path) is None
    assert not (tmp_path / "video-short.webm").exists()
