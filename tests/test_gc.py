"""GC: 30/90-day media retention, 10 GB quota LRU, `--all-media`, evidence re-hash."""

import json
import os
import time

from varmistin.cli import main
from varmistin.gc import evidence_check, gc
from varmistin.ledger import Ledger

DAY = 86400


def make_run(home, run_id, outcome="passed", age_days=0):
    run_dir = home / "runs" / run_id
    scenario = run_dir / "scenarios" / "s1"
    (scenario / "screenshots").mkdir(parents=True)
    media = scenario / "screenshots" / "e1.png"
    media.write_bytes(b"png" * 10)
    (scenario / "video.webm").write_bytes(b"webm" * 10)
    (run_dir / "manifest.json").write_text(json.dumps({
        "run_id": run_id, "outcome": outcome,
        "evidence": [{"path": "scenarios/s1/screenshots/e1.png", "sha256": "0" * 64}]}))
    (run_dir / "result.json").write_text(json.dumps({"run_id": run_id, "outcome": outcome}))
    stamp = time.time() - age_days * DAY
    for path in [media, scenario / "video.webm"]:
        os.utime(path, (stamp, stamp))
    db = Ledger(home / "ledger.db")
    db.create_run(run_id, "demo", {"head": run_id}, "fp")
    db.finish(run_id, outcome, run_dir / "manifest.json")
    db.close()
    return run_dir


def test_old_media_is_deleted_and_manifests_stay(tmp_path):
    home = tmp_path / "home"
    old = make_run(home, "r-old", age_days=40)
    new = make_run(home, "r-new", age_days=1)
    summary = gc(home)
    assert summary["deleted"] == 2
    assert not (old / "scenarios/s1/screenshots/e1.png").exists()
    assert (old / "manifest.json").is_file() and (old / "result.json").is_file()
    assert (new / "scenarios/s1/video.webm").is_file()


def test_an_open_handoff_keeps_bug_media_for_90_days(tmp_path):
    home = tmp_path / "home"
    run_dir = make_run(home, "r-bug", outcome="bugs", age_days=40)
    db = Ledger(home / "ledger.db")
    db.handoff("h-1", "r-bug", "s1", "kanban", "t_1", "sha256:x")
    db.close()
    assert gc(home)["deleted"] == 0
    assert (run_dir / "scenarios/s1/video.webm").is_file()


def test_all_media_evicts_regardless_of_age(tmp_path):
    home = tmp_path / "home"
    run_dir = make_run(home, "r-new", age_days=0)
    summary = gc(home, all_media=True)
    assert summary["deleted"] == 2
    assert not (run_dir / "scenarios/s1/video.webm").exists()
    assert (run_dir / "manifest.json").is_file()


def test_all_media_keeps_the_scenario_record_and_records_the_eviction(tmp_path):
    home = tmp_path / "home"
    run_dir = make_run(home, "r-new", age_days=0)
    scenario = run_dir / "scenarios" / "s1"
    (scenario / "scenario.yaml").write_text("id: s1\n")
    (scenario / "runner-result.json").write_text("{}")
    summary = gc(home, all_media=True)
    assert summary["deleted"] == 2 and (scenario / "scenario.yaml").is_file()
    assert (scenario / "runner-result.json").is_file()
    db = Ledger(home / "ledger.db")
    try:
        events = [item for item in db.events("r-new") if item["kind"] == "gc"]
    finally:
        db.close()
    assert events and json.loads(events[0]["payload"])["deleted"] == 2


def test_quota_evicts_the_oldest_media_first(tmp_path):
    home = tmp_path / "home"
    old = make_run(home, "r-old", age_days=10)
    new = make_run(home, "r-new", age_days=0)
    summary = gc(home, quota_bytes=100)
    assert summary["deleted"] == 2
    assert not (old / "scenarios/s1/video.webm").exists()
    assert (new / "scenarios/s1/video.webm").is_file()


def test_evidence_check_detects_a_changed_file(tmp_path):
    home = tmp_path / "home"
    run_dir = make_run(home, "r-1")
    manifest = json.loads((run_dir / "manifest.json").read_text())
    import hashlib
    digest = hashlib.sha256((run_dir / "scenarios/s1/screenshots/e1.png").read_bytes()).hexdigest()
    manifest["evidence"][0]["sha256"] = digest
    (run_dir / "manifest.json").write_text(json.dumps(manifest))
    report, problems = evidence_check(home, "r-1")
    assert problems == [] and report["evidence"] == 1
    (run_dir / "scenarios/s1/screenshots/e1.png").write_bytes(b"tampered")
    report, problems = evidence_check(home, "r-1")
    assert problems and "sha256 mismatch" in problems[0]
    assert main(["evidence", "verify", "r-1", "--home", str(home)]) == 4
