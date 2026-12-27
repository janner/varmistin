"""Browser driver: Playwright, role/label locators, four matchers, media evidence.

Phase 0 scope: browser driver only, assertion checks only, no LLM judge.
"""

from __future__ import annotations

import json
import subprocess
import traceback
from pathlib import Path

from .config import ConfigError
from .evidence import redact
from .scenario import substitute

# Only the requests a user journey makes (not fonts/images), and a hard cap so a chatty
# page cannot flood the run directory.
_HTTP_TYPES = ("document", "xhr", "fetch")
_HTTP_MAX = 200


def http_entry(method: str, url: str, status: int, content_type: str | None,
               duration_ms: float | None = None) -> dict:
    """One HTTP log row: method, path (query stripped), status and duration (design 11 §6)."""
    path = url.split("?", 1)[0].split("://", 1)[-1]
    return {"request": {"method": method, "url": path},
            "response": {"status": status, "content_type": content_type,
                         "duration_ms": round(duration_ms, 1)
                         if duration_ms is not None else None}}


def _response_ms(request) -> float | None:
    """Time to the last timing mark, ms. Playwright's marks are offsets from `startTime`."""
    timing = request.timing or {}
    end = timing.get("responseEnd", -1)
    if end < 0:
        end = timing.get("responseStart", -1)
    return end if end >= 0 else None


def _duration_s(path: Path) -> float | None:
    try:
        proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                               "-of", "default=nw=1:nk=1", str(path)],
                              capture_output=True, text=True, timeout=30)
        return float(proc.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


_CUT = "mpdecimate,setpts=N/FRAME_RATE/TB"
_SLOW = "mpdecimate,setpts=N/4/TB"


def _encode(source: Path, target: Path, video_filter: str) -> bool:
    try:
        proc = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
             "-vf", video_filter, "-an", str(target)],
            capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and target.is_file() and target.stat().st_size > 0


def _too_short(path: Path) -> bool:
    duration = _duration_s(path)
    return duration is not None and duration < 1.0


def short_video(scenario_dir: Path) -> str | None:
    """`video-short.webm`: idle frames dropped with ffmpeg; a missing ffmpeg is not fatal."""
    source = Path(scenario_dir) / "video.webm"
    target = Path(scenario_dir) / "video-short.webm"
    if not source.is_file():
        return None
    if not _encode(source, target, _CUT):
        target.unlink(missing_ok=True)
        return None
    # A screen recording that barely changes collapses under mpdecimate (12 s -> 0.3 s): a
    # slower timeline keeps it readable, where a byte copy of video.webm is a duplicate file.
    if _too_short(target) and not _encode(source, target, _SLOW):
        target.unlink(missing_ok=True)
        return None
    if _too_short(target):
        # No readable cut: no short at all rather than an identical second copy of the video.
        target.unlink(missing_ok=True)
        return None
    return target.name


def _one_line(exc: Exception) -> str:
    return (str(exc).splitlines() or [exc.__class__.__name__])[0][:300]


def _locator(page, spec: dict):
    if spec.get("role"):
        return page.get_by_role(spec["role"], name=spec.get("name"), exact=True)
    if spec.get("label"):
        return page.get_by_label(spec["label"], exact=True)
    if spec.get("text"):
        return page.get_by_text(spec["text"], exact=True)
    raise ConfigError("locator needs role, label or text")


def _step(page, step: dict, base_url: str, repo: Path, secrets: dict | None = None) -> None:
    action = step["action"]
    if action == "goto":
        page.goto(substitute(step["url"], base_url, repo, secrets))
    elif action == "reload":
        page.reload()
    elif action == "click":
        _locator(page, step).click()
    elif action == "fill":
        _locator(page, step).fill(substitute(step["value"], base_url, repo, secrets))
    else:
        raise ConfigError(f"unsupported action: {action}")


def _masks(page, doc: dict) -> list:
    return [page.locator(selector) for selector in doc.get("mask_selectors") or []]


def _observed(page, check: dict):
    try:
        locator = _locator(page, check)
        if check.get("matcher") == "have_value":
            return locator.input_value(timeout=1000)
        return locator.inner_text(timeout=1000).strip()
    except Exception:
        return None


def _evaluate(page, criterion: dict, scenario_id: str, run_dir: Path, doc: dict,
              secrets: dict | None = None) -> dict:
    from playwright.sync_api import expect

    criterion_id = criterion["id"]
    check = criterion["check"]
    timeout = check.get("timeout_ms", 5000)
    result = {"id": criterion_id, "outcome": "passed", "observed": None, "evidence": []}
    if check["kind"] == "visual":
        # The rubric is judged from the screenshot later; the driver never decides it.
        result["outcome"] = "inconclusive"
        result["reason"] = "visual criterion waits for the judge"
    else:
        try:
            locator = _locator(page, check)
            matcher = check["matcher"]
            expected = check.get("expected")
            if matcher == "have_text":
                expect(locator).to_have_text(str(expected), timeout=timeout)
            elif matcher == "contain_text":
                expect(locator).to_contain_text(str(expected), timeout=timeout)
            elif matcher == "be_visible":
                expect(locator).to_be_visible(timeout=timeout)
            elif matcher == "have_value":
                expect(locator).to_have_value(str(expected), timeout=timeout)
            else:
                raise ConfigError(f"unsupported matcher: {matcher}")
        except ConfigError:
            raise
        except Exception as exc:
            result["outcome"] = "bugs"
            seen = _observed(page, check)
            # A missing locator has no observed value; "None" is not a reading.
            result["observed"] = redact(seen, secrets) if seen is not None else None
            result["error"] = redact(_one_line(exc), secrets)

    shot_rel = f"scenarios/{scenario_id}/screenshots/{criterion_id.lower()}.png"
    log_rel = f"scenarios/{scenario_id}/logs/{criterion_id.lower()}.log"
    try:
        page.screenshot(path=str(run_dir / shot_rel), full_page=True, mask=_masks(page, doc))
        result["evidence"].append(shot_rel)
    except Exception as exc:  # noqa: BLE001 - a passed verdict needs a screenshot
        if result["outcome"] == "passed":
            result["outcome"] = "inconclusive"
            result["reason"] = f"no screenshot evidence: {_one_line(exc)}"
    (run_dir / log_rel).write_text(
        redact(json.dumps(
            {
                "criterion": criterion_id,
                "outcome": result["outcome"],
                "expected": str(check.get("expected")),
                "observed": result["observed"],
                "error": result.get("error"),
            },
            ensure_ascii=False,
            indent=2,
        ), secrets)
        + "\n"
    )
    result["evidence"].append(log_rel)
    return result


def run_browser(doc: dict, base_url: str, run_dir, chromium=None,
                secrets: dict | None = None) -> dict:
    """Run one scenario; returns criteria, evidence entries and a step error if any.

    `chromium=None` uses the browser bundled with the runner image's Playwright.
    `secrets` maps {{secret:NAME}} placeholders to values; nothing is written to disk.
    """
    from playwright.sync_api import sync_playwright

    run_dir = Path(run_dir)
    scenario_id = doc["id"]
    scenario_dir = run_dir / "scenarios" / scenario_id
    shots = scenario_dir / "screenshots"
    logs = scenario_dir / "logs"
    http = scenario_dir / "http"
    shots.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    http.mkdir(parents=True, exist_ok=True)
    http_rows = []

    def record(response) -> None:
        # Collect now and write after the browser closes: `request.timing` carries the full
        # duration only once the response finished (design 11 §6).
        try:
            if len(http_rows) >= _HTTP_MAX:
                return
            if response.request.resource_type not in _HTTP_TYPES:
                return
            http_rows.append((response.request, response.url, response.status,
                              response.headers.get("content-type")))
        except Exception:  # noqa: BLE001 - logging is best effort
            pass

    criteria = []
    evidence = []
    steps_error = None

    with sync_playwright() as pw:
        launch = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
        if chromium:
            launch["executable_path"] = str(chromium)
        browser = pw.chromium.launch(**launch)
        try:
            context = browser.new_context(
                viewport={"width": 1280, "height": 720},
                record_video_dir=str(scenario_dir),
                record_video_size={"width": 1280, "height": 720},
            )
            context.tracing.start(screenshots=True, snapshots=True, sources=False)
            page = context.new_page()
            page.on("response", record)
            page.set_default_timeout(5000)
            try:
                for step in doc["steps"]:
                    _step(page, step, base_url, run_dir, secrets)
            except Exception as exc:
                steps_error = _one_line(exc)
                (logs / "steps.log").write_text(redact(traceback.format_exc(), secrets))

            if steps_error:
                shot_rel = f"scenarios/{scenario_id}/screenshots/steps-failure.png"
                try:
                    page.screenshot(path=str(run_dir / shot_rel), full_page=True)
                    evidence.append((scenario_id, None, shot_rel))
                except Exception:
                    pass
                steps_rel = f"scenarios/{scenario_id}/logs/steps.log"
                if (run_dir / steps_rel).is_file():
                    evidence.append((scenario_id, None, steps_rel))
                for criterion in doc["expected"]:
                    criteria.append(
                        {
                            "id": criterion["id"],
                            "outcome": "blocked",
                            "observed": None,
                            "evidence": [f"scenarios/{scenario_id}/logs/steps.log"],
                            "error": steps_error,
                        }
                    )
            else:
                for criterion in doc["expected"]:
                    result = _evaluate(page, criterion, scenario_id, run_dir, doc, secrets)
                    criteria.append(result)
                    for rel_path in result["evidence"]:
                        evidence.append((scenario_id, criterion["id"], rel_path))

            try:
                context.tracing.stop(path=str(scenario_dir / "trace.zip"))
            finally:
                context.close()
        finally:
            browser.close()

    for index, (request, url, status, content_type) in enumerate(http_rows, start=1):
        # The browser's own network log is evidence (design 11 §6); a failed write must never
        # turn a verdict into a blocked one.
        try:
            row = http_entry(request.method, url, status, content_type, _response_ms(request))
            (http / f"{index:03d}.json").write_text(
                redact(json.dumps(row, indent=2, ensure_ascii=False)) + "\n")
        except Exception:  # noqa: BLE001 - logging is best effort
            pass

    video_files = sorted(scenario_dir.glob("*.webm"), key=lambda p: p.stat().st_mtime)
    if video_files:
        video_files[-1].replace(scenario_dir / "video.webm")
        evidence.append((scenario_id, None, f"scenarios/{scenario_id}/video.webm"))
        if short_video(scenario_dir):
            evidence.append((scenario_id, None,
                             f"scenarios/{scenario_id}/video-short.webm"))
    if (scenario_dir / "trace.zip").is_file():
        evidence.append((scenario_id, None, f"scenarios/{scenario_id}/trace.zip"))
    for path in sorted(http.glob("*.json")):
        evidence.append((scenario_id, None, f"scenarios/{scenario_id}/http/{path.name}"))

    return {"criteria": criteria, "steps_error": steps_error, "evidence": evidence}
