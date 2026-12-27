"""Notify: a missing `hermes` or a slow send never changes a run's exit code."""

from datetime import UTC, datetime

from varmistin import notify


def test_a_missing_hermes_is_reported_not_raised(tmp_path, monkeypatch):
    monkeypatch.setenv("VARMISTIN_NOTIFY_TARGET", "matrix")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert notify.maybe_notify("demo", "r-1", "bugs", None) is None


def test_the_monthly_warning_is_sent_once_per_month(tmp_path, monkeypatch):
    monkeypatch.setenv("VARMISTIN_NOTIFY_TARGET", "matrix")
    monkeypatch.setenv("PATH", str(tmp_path))  # send fails, but the marker is written first
    home = tmp_path / "home"
    assert notify.budget_notice(home, 1.0) is None  # under 80 %
    assert notify.budget_notice(home, 17.0) is None  # send failed, not an exception
    marker = home / f"budget-warn-{datetime.now(UTC):%Y-%m}"
    assert marker.is_file()
    assert notify.budget_notice(home, 19.0) is None  # already sent this month
