"""fix-prompt.md for every `bugs`/`failed` scenario (design 12 §8, M15)."""

from __future__ import annotations

from pathlib import Path

from .evidence import redact

_NEEDS_FIX = ("bugs", "failed")


def _steps(doc: dict) -> str:
    lines = []
    for index, step in enumerate(doc.get("steps") or [], start=1):
        detail = {key: value for key, value in step.items() if key != "action"}
        rendered = ", ".join(f"{key}={value!r}" for key, value in detail.items())
        lines.append(f"{index}. `{step['action']}` {rendered}".rstrip())
    return "\n".join(lines)


def fix_prompt(run_id: str, repo: str, revision: dict, spec, scenario_results: list[dict],
               docs: dict[str, dict], secrets: dict | None = None) -> str:
    failing = [s for s in scenario_results if s["outcome"] in _NEEDS_FIX]
    if not failing:
        return ""
    parts = [
        f"# Fix prompt: {repo} ({run_id})",
        "",
    ]
    dirty = revision.get("dirty")
    patch = str(revision.get("patch_sha256"))
    parts += [f"Revision: `{revision.get('head')}` branch `{revision.get('branch')}`"
              f"{' (dirty patch ' + patch + ')' if dirty else ''}",
              f"Environment: `{getattr(spec, 'repo', repo)}` "
              f"mode `{getattr(spec, 'mode', '?')}`",
              "",
              "Reproduce with the same run:",
              "",
              "```bash",
              "varmistin verify --json --repo .",
              "```"]
    for scenario in failing:
        doc = docs.get(scenario["id"]) or {}
        parts += ["", f"## Scenario `{scenario['id']}`: {scenario['outcome']}",
                  "", doc.get("goal", "")]
        if doc.get("steps"):
            parts += ["", "Steps:", "", _steps(doc)]
        broken = [c for c in scenario.get("criteria") or []
                  if c["outcome"] not in ("passed", "inconclusive")]
        for criterion in broken:
            ears = next((item["ears"] for item in doc.get("expected", [])
                         if item["id"] == criterion["id"]), "")
            parts += ["", f"### {criterion['id']} {criterion['outcome']}", "",
                      f"- Expected: {ears or 'see scenario'}"]
            if criterion.get("observed") is not None:
                parts.append(f"- Observed: {criterion['observed']}")
            if criterion.get("error"):
                parts.append(f"- Error: {criterion['error']}")
            if criterion.get("evidence"):
                parts.append("- Evidence: " + ", ".join(f"`{p}`" for p in criterion["evidence"]))
        if not broken:
            parts += ["", "The scenario failed without a classified criterion; check the run log."]
    parts += ["", "Fix the application, then re-run the same scenario and confirm every criterion "
                  "passes with evidence.", ""]
    return redact("\n".join(parts), secrets)


def write_fix_prompt(run_dir: Path, text: str) -> Path | None:
    if not text:
        return None
    path = Path(run_dir) / "fix-prompt.md"
    path.write_text(text)
    return path
