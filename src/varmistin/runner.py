"""Entry point executed inside `varmistin-runner:1` (design 13 §2.4).

Reads the job from stdin, runs one scenario with the bundled Chromium, writes media and
`runner-result.json` under /out and prints the result JSON on stdout.
"""

from __future__ import annotations

import json
import platform
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def _chromium_label(pw) -> str | None:
    try:
        for part in reversed(Path(pw.chromium.executable_path).parts):
            if part.startswith("chromium-"):
                return part.removeprefix("chromium-")
    except Exception:  # noqa: BLE001 - version label is informational only
        pass
    return None


def main() -> int:
    job = json.loads(sys.stdin.read())
    out = Path(job["out"])
    doc = job["scenario"]

    from playwright.sync_api import sync_playwright

    from .driver import run_browser

    with sync_playwright() as pw:
        chromium = _chromium_label(pw)
    result = run_browser(doc, job["base_url"], out, None, job.get("secrets"))
    payload = {
        "scenario": doc["id"],
        "criteria": result["criteria"],
        "evidence": result["evidence"],
        "steps_error": result["steps_error"],
        "tool_versions": {
            "python": platform.python_version(),
            "playwright": _playwright_version(),
            "chromium": chromium,
        },
    }
    (out / "scenarios" / doc["id"] / "runner-result.json").write_text(
        json.dumps(payload, indent=2) + "\n")
    print(json.dumps(payload))
    return 0


def _playwright_version() -> str | None:
    try:
        return version("playwright")
    except PackageNotFoundError:
        return None


if __name__ == "__main__":
    raise SystemExit(main())
