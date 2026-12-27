"""Record the ~2 min UI demo (docs/demo/varmistin-demo.webm) from a finished benchmark home.

    ~/.varmistin/venv/bin/python scripts/record-demo.py --home benchmark/.work/round1/home

Starts `varmistin serve` with a reader token, records a Chromium session over the runs list,
one bug run with its evidence and fix-prompt, and stops the server. The narration is in
docs/demo.md; the video is silent.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from varmistin import auth  # noqa: E402


def wait_for(url: str, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.3)
    raise SystemExit(f"server did not answer: {url}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--home", required=True, help="VARMISTIN_HOME with the runs to show")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--out", default=str(ROOT / "docs/demo/varmistin-demo.webm"))
    args = parser.parse_args()
    home = Path(args.home).resolve()
    base = f"http://127.0.0.1:{args.port}"
    # Re-recording reuses the token: auth.yaml keeps plain values and add_token refuses a duplicate.
    existing = next((t for t in auth.load_tokens(home) if t.name == "demo-video"), None)
    token = existing.value if existing else auth.add_token(home, "demo-video", "reader")
    server = subprocess.Popen([sys.executable, "-m", "varmistin", "serve", "--home", str(home),
                               "--host", "127.0.0.1", "--port", str(args.port)],
                              cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    video_dir = Path(tempfile.mkdtemp(prefix="varmistin-demo-"))
    library = ROOT
    try:
        wait_for(base + "/")
        # A fresh benchmark home has no repos.yaml; the Skenaariot view resolves the repo there.
        request = urllib.request.Request(base + "/api/runs",
                                         headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(request, timeout=5) as response:
            repos = {run["repo"] for run in json.load(response)["runs"]}
        repos_file = home / "repos.yaml"
        # Point the Skenaariot view at the frozen benchmark library, not the repo's own two.
        frozen = list((ROOT / "benchmark/frozen").glob("*/*.yaml"))
        if frozen:
            library = Path(tempfile.mkdtemp(prefix="varmistin-demo-lib-"))
            (library / ".varmistin/scenarios").mkdir(parents=True)
            for path in frozen:
                shutil.copyfile(path, library / ".varmistin/scenarios" / path.name)
        if not repos_file.is_file():
            repos_file.write_text(yaml.safe_dump({"repos": [
                {"name": name, "path": str(library), "github": None, "auto_run": False}
                for name in sorted(repos)]}))
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(viewport={"width": 1280, "height": 800},
                                          record_video_dir=str(video_dir),
                                          record_video_size={"width": 1280, "height": 800})
            context.add_init_script(
                f"localStorage.setItem('varmistin_token', {token!r});")
            page = context.new_page()
            page.goto(base + "/")
            # Wait for the rows, then walk the list: a fixed pause would film the loading screen.
            page.wait_for_selector("#rows tr", timeout=30000)
            page.wait_for_timeout(4000)
            page.mouse.wheel(0, 500)
            page.wait_for_timeout(4000)
            page.mouse.wheel(0, -500)
            page.wait_for_timeout(4000)
            bug = page.locator('a[href^="#/run/"]').first
            for index in range(page.locator('a[href^="#/run/"]').count()):
                row = page.locator('a[href^="#/run/"]').nth(index)
                if "bugs" in row.inner_text():
                    bug = row
                    break
            bug.click()
            page.wait_for_timeout(2000)
            page.wait_for_selector(".scenario", timeout=15000)
            for _ in range(5):
                page.mouse.wheel(0, 400)
                page.wait_for_timeout(5000)
            fix = page.locator("button[data-fixprompt]").first
            if fix.count():
                fix.click()
                page.wait_for_timeout(20000)
                page.keyboard.press("Escape")
            page.mouse.wheel(0, 1600)
            page.wait_for_timeout(12000)
            page.goto(base + "/#/scenarios")
            page.wait_for_timeout(15000)
            page.goto(base + "/#/")
            page.wait_for_timeout(12000)
            video = page.video
            context.close()
            browser.close()
            source = Path(video.path())
        target = Path(args.out)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        print(f"video: {target} ({target.stat().st_size // 1024} KiB)")
    finally:
        server.terminate()
        server.wait(timeout=10)
        shutil.rmtree(video_dir, ignore_errors=True)
        if library != ROOT:
            shutil.rmtree(library, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
