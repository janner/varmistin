import os

import pytest

from varmistin.evidence import (
    evidence_row,
    finalize_criteria,
    sha256_file,
    unlisted_criterion_evidence,
    verify_evidence,
)


def test_invariant_1_passed_without_evidence_becomes_inconclusive(tmp_path):
    criteria = [
        {"id": "E1", "outcome": "passed", "evidence": []},
        {"id": "E2", "outcome": "passed", "evidence": ["scenarios/s/screenshots/nope.png"]},
    ]
    demoted = finalize_criteria(criteria, tmp_path)
    assert demoted == ["E1", "E2"]
    assert [c["outcome"] for c in criteria] == ["inconclusive", "inconclusive"]


def test_passed_with_existing_evidence_stays_passed(tmp_path):
    shot = tmp_path / "scenarios" / "s" / "screenshots" / "e1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    criteria = [{"id": "E1", "outcome": "passed", "evidence": ["scenarios/s/screenshots/e1.png"]}]
    assert finalize_criteria(criteria, tmp_path) == []
    assert criteria[0]["outcome"] == "passed"


def test_evidence_row_hashes_file(tmp_path):
    file_path = tmp_path / "shot.png"
    file_path.write_bytes(b"12345")
    row = evidence_row(tmp_path, "s", "E1", "shot.png")
    assert row["kind"] == "screenshot"
    assert row["bytes"] == 5
    assert row["sha256"] == sha256_file(file_path)


def test_evidence_row_rejects_paths_outside_run(tmp_path):
    with pytest.raises(ValueError):
        evidence_row(tmp_path, "s", "E1", "/etc/passwd")
    with pytest.raises(ValueError):
        evidence_row(tmp_path, "s", "E1", "../outside.png")


def test_invariant_2_all_paths_relative_existing_regular(tmp_path):
    shot = tmp_path / "scenarios" / "s" / "e1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    row = evidence_row(tmp_path, "s", "E1", "scenarios/s/e1.png")
    manifest = {"evidence": [row]}
    assert verify_evidence(manifest, tmp_path) == []

    manifest["evidence"] = [dict(row, path="/abs/e1.png")]
    assert verify_evidence(manifest, tmp_path)

    manifest["evidence"] = [dict(row, path="../e1.png")]
    assert verify_evidence(manifest, tmp_path)


def test_invariant_5_tampered_evidence_is_detected(tmp_path):
    shot = tmp_path / "scenarios" / "s" / "e1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    row = evidence_row(tmp_path, "s", "E1", "scenarios/s/e1.png")
    shot.write_bytes(b"changed after the run")
    problems = verify_evidence({"evidence": [row]}, tmp_path)
    assert problems and "sha256 mismatch" in problems[0]


def test_symlink_evidence_is_detected(tmp_path):
    target = tmp_path / "target.png"
    target.write_bytes(b"png")
    link = tmp_path / "link.png"
    os.symlink(target, link)
    row = {"path": "link.png", "sha256": sha256_file(target)}
    problems = verify_evidence({"evidence": [row]}, tmp_path)
    assert problems and "symlink" in problems[0]


def test_criterion_evidence_must_be_hashed_into_the_manifest(tmp_path):
    """Phase-1 fix 7: a criterion may not cite a file the manifest never hashed."""
    shot = tmp_path / "scenarios" / "s" / "e1.png"
    shot.parent.mkdir(parents=True)
    shot.write_bytes(b"png")
    row = evidence_row(tmp_path, "s", "E1", "scenarios/s/e1.png")
    scenario_results = [{"id": "s", "criteria": [
        {"id": "E1", "outcome": "passed", "evidence": ["scenarios/s/e1.png"]},
        {"id": "E2", "outcome": "passed", "evidence": ["scenarios/s/ghost.png"]},
    ]}]
    problems = unlisted_criterion_evidence(scenario_results, [row])
    assert problems == ["s/E2: scenarios/s/ghost.png"]
