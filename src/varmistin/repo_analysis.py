"""ChangeMap: diff -> symbols -> entrypoints -> user flows, and the driver choice.

Design 12 §1. Graft is optional: it is used only when the repo already has a graph.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import ConfigError
from .revision import git_revision

_NOISE = re.compile(
    r"(^docs/|^\.github/|^README|^AGENTS\.md$|^LICENSE|^\.gitignore$|^PREMISE\.md$"
    r"|lock\.(json|yaml|lockb)$|(^|/)package-lock\.json$|(^|/)pyproject\.toml$)"
)
_PAGE_EXT = (".astro", ".tsx", ".jsx", ".mdx", ".vue", ".svelte", ".html")
_CODE_NET = (".js", ".mjs", ".ts", ".tsx", ".jsx", ".astro", ".css", ".html")
_CLI_NET = (".py", ".sh", ".bash")
_SYMBOL_RE = re.compile(
    r"(?m)^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)"
    r"|^\s*export\s+(?:const|let)\s+([A-Za-z_$][\w$]*)"
)
_VALIDATION_RE = re.compile(r"(?i)\b(valid(ate|ation)?|schema|parse|guard)\b")
# A removed rejection (an error answer, a 4xx, a throw) is a validation change even when the
# file name says nothing about validation: the diff is the evidence here. Case normalisation is
# not one: it makes the code accept more, so its boundary test is an accepted, not a rejected,
# value (design 15 §1, bug family 3).
_GUARD_RE = re.compile(r"(?im)^-(?!--).*(\berror:|status:\s*4\d\d|\bthrow\b)")
# Build/output copies are stale (pre-patch pages, env snapshots) and must never supply locators
# or facts: their markup can be a whole version behind the changed code.
_IGNORED_DIRS = {"node_modules", "dist", "build", ".git", ".work", ".astro", "coverage"}


def _ignored(rel: str) -> bool:
    return any(part in _IGNORED_DIRS for part in Path(rel).parts)


def _git(repo: Path, *args: str) -> str:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout if proc.returncode == 0 else ""


def _changed(repo: Path) -> list[dict]:
    changed = []
    for line in _git(repo, "diff", "HEAD", "--name-status").splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            changed.append({"status": parts[0][:1], "path": parts[-1]})
    for rel in _git(repo, "ls-files", "-o", "--exclude-standard", "-z").split("\0"):
        if rel:
            changed.append({"status": "?", "path": rel})
    return sorted(changed, key=lambda item: item["path"])


def _symbols(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return []
    if path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return []
        return [node.name for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))][:20]
    if path.suffix in (".js", ".mjs", ".ts", ".tsx", ".jsx", ".astro"):
        found = [a or b for a, b in _SYMBOL_RE.findall(text)]
        return sorted(set(found))[:20]
    return []


# `import { x } from './y'`, `import './y'` and `export { x } from './y'` all bind a module.
_IMPORT_RE = re.compile(r"""(?:\bfrom\s+|^\s*import\s+)['"]([^'"]+)['"]""", re.M)


def _route_of(rel: str) -> str | None:
    parts = Path(rel).parts
    if not parts:
        return None
    # A nested app (demo/shop/src/pages/...) has the same route contract as a root app.
    for prefix in ("src/pages/", "pages/", "app/"):
        marker = rel.find(prefix)
        if marker == 0 or (marker > 0 and rel[marker - 1] == "/"):
            rest = rel[marker + len(prefix):]
            if prefix == "app/" and not rest.endswith(
                    ("page.tsx", "page.ts", "page.jsx", "page.js")):
                continue
            if prefix == "app/":
                rest = rest.rsplit("/", 1)[0] if "/" in rest else ""
                if not rest:
                    return "/"
            if Path(rest).suffix not in _PAGE_EXT:
                return None
            route = "/" + re.sub(r"\.(astro|tsx|jsx|mdx|vue|svelte|html|ts|js)$", "", rest)
            route = re.sub(r"/(index|page)$", "", route) or "/"
            route = re.sub(r"\[([^\]]+)\]", r":\1", route)
            return route
    return None


# Public name: the generator must map routes exactly as the ChangeMap does.
route_of = _route_of


def _routes(repo: Path) -> list[str]:
    found = set()
    for path in repo.rglob("*"):
        rel = path.relative_to(repo).as_posix()
        if not path.is_file() or _ignored(rel):
            continue
        route = _route_of(rel)
        if route:
            found.add(route)
    return sorted(found)[:50]


def _module_name(repo: Path, rel: str) -> str | None:
    path = repo / rel
    if path.suffix != ".py" or path.name == "__init__.py":
        return None
    directory = path.parent
    parts = [path.stem]
    while directory != repo and (directory / "__init__.py").is_file():
        parts.insert(0, directory.name)
        directory = directory.parent
    return ".".join(parts) if len(parts) > 1 else None


def _entrypoints(repo: Path, changed: list[dict]) -> list[str]:
    entries: list[str] = []
    for item in changed:
        rel = item["path"]
        module = _module_name(repo, rel)
        if module:
            entries.append(f"python -m {module}")
        if rel.startswith("bin/") or rel.endswith((".sh", ".bash")):
            entries.append(f"./{rel}")
        if Path(rel).name in ("package.json", "pyproject.toml"):
            entries.extend(_declared_scripts(repo / rel))
    return sorted(set(entries))[:20]


def _declared_scripts(path: Path) -> list[str]:
    text = path.read_text(errors="replace") if path.is_file() else ""
    if path.name == "package.json":
        try:
            import json

            return [f"npm run {name}" for name in (json.loads(text).get("scripts") or {})]
        except ValueError:
            return []
    section = text.split("[project.scripts]", 1)[-1]
    names = re.findall(r"""(?m)^\s*([A-Za-z0-9_.-]+)\s*=\s*['"][^'"]+['"]""", section)
    return [f"bin {name}" for name in names]


def _tests(repo: Path, changed: list[dict]) -> list[str]:
    symbols = {symbol for item in changed for symbol in item["symbols"]}
    stems = {Path(item["path"]).stem for item in changed}
    found: list[str] = []
    for path in repo.rglob("*"):
        rel = path.relative_to(repo).as_posix()
        if not path.is_file() or _ignored(rel):
            continue
        if not re.search(r"(^|/)(test[_-]|.*[._](test|spec)\.)", rel):
            continue
        if path.stem in stems or stems & set(re.findall(r"[A-Za-z_][\w]*", path.stem)):
            found.append(rel)
        elif symbols and any(symbol in path.read_text(errors="replace") for symbol in symbols):
            found.append(rel)
    return sorted(set(found))[:20]


def _docs(repo: Path, changed: list[dict] | None = None) -> list[dict]:
    """Short doc hits only: long README prose pulls the model away from the diff."""
    docs = []
    for name, limit in (("README.md", 600), ("AGENTS.md", 300)):
        path = repo / name
        if path.is_file():
            docs.append({"path": name, "scope": "repo",
                         "head": path.read_text(errors="replace")[:limit]})
    for path in sorted((repo / "docs").glob("*.md"))[:10] if (repo / "docs").is_dir() else []:
        headings = [line for line in path.read_text(errors="replace").splitlines()
                    if line.startswith("#")][:8]
        docs.append({"path": path.relative_to(repo).as_posix(), "scope": "repo",
                     "headings": headings})
    # The changed project's own README carries its test data (accounts, fixtures) and routes
    # (design 12 §1). Scoped to the project so a tooling README cannot pull the model away.
    seen = set()
    for item in changed or []:
        path = repo / item["path"]
        for parent in path.parents:
            if parent == repo or repo not in parent.parents:
                break
            readme = parent / "README.md"
            if readme.is_file():
                rel = readme.relative_to(repo).as_posix()
                if rel not in seen and rel != "README.md":
                    seen.add(rel)
                    docs.append({"path": rel, "scope": "project",
                                 # The app README is the spec: prices, coupons, shipping, test
                                 # accounts. The v1 900-char cut dropped exactly those facts.
                                 "head": readme.read_text(errors="replace")[:3000]})
                break
    return docs


def _graft(repo: Path, symbols: list[str]) -> list[str]:
    """Optional: use an existing graft graph for callers; never build one here."""
    if not (repo / "graft").is_dir() or not shutil.which("graft") or not symbols:
        return []
    callers = []
    for symbol in symbols[:5]:
        try:
            proc = subprocess.run(["graft", "callers", symbol, str(repo)], capture_output=True,
                                  text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return []
        if proc.returncode == 0 and proc.stdout.strip():
            callers.append(f"{symbol}: {proc.stdout.strip().splitlines()[0][:200]}")
    return callers


def choose_driver(changed: list[dict], routes: list[str],
                  entrypoints: list[str]) -> tuple[str, str]:
    touched = [item["path"] for item in changed]
    if any(_route_of(rel) for rel in touched):
        return "browser", "a page route changed"
    if any("/api/" in rel or rel.endswith(("route.ts", "route.js")) for rel in touched):
        return "http", "an API handler changed"
    if entrypoints:
        return "cli", "a CLI entrypoint or script changed"
    if any(rel.endswith(_CODE_NET) for rel in touched):
        return "browser", "browser code changed"
    if any(rel.endswith(_CLI_NET) for rel in touched):
        return "cli", "a runnable module changed"
    if routes:
        return "browser", "the repo serves routes"
    return "cli", "no browser surface found"


def _importers(repo: Path, changed: list[dict]) -> list[dict]:
    """Pages/components that import a changed module: the markup the scenario must target.

    Design 12 §1: changed file -> symbols -> callers -> pages. Without the caller's markup
    the generator cannot know real locators and would invent them.
    """
    modules = {Path(item["path"]).stem: item["path"] for item in changed
               if Path(item["path"]).suffix in (".js", ".mjs", ".ts")}
    if not modules:
        return []
    # Two hops: changed module -> module that imports it -> page that imports that module
    # (demo/shop/src/scripts/coupon.js <- shop.js <- cart.astro).
    wanted = set(modules)
    for _ in range(2):
        for path in repo.rglob("*"):
            rel = path.relative_to(repo).as_posix()
            if (not path.is_file() or _ignored(rel)
                    or path.suffix not in _PAGE_EXT + (".js", ".mjs", ".ts")):
                continue
            try:
                text = path.read_text(errors="replace")
            except OSError:
                continue
            imported = {Path(item).stem for item in _IMPORT_RE.findall(text)}
            if imported & wanted:
                wanted.add(path.stem)
    found: list[dict] = []
    for path in repo.rglob("*"):
        rel = path.relative_to(repo).as_posix()
        if not path.is_file() or _ignored(rel) or path.suffix not in _PAGE_EXT:
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        for importer in _IMPORT_RE.findall(text):
            if Path(importer).stem in wanted:
                found.append({"path": path.relative_to(repo).as_posix(),
                              "imports": modules.get(Path(importer).stem, Path(importer).stem),
                              # The whole page: a 900-char cut hides the last aria-labels, and
                              # a missing label rejected the criterion that proved the bug.
                              "head": text[:1600]})
                break
    return sorted(found, key=lambda item: item["path"])[:2]


_REL_IMPORT_RE = re.compile(r"""(?:from|import)\s+['"](\.[^'"]+)['"]""")


def _before(repo: Path, changed: list[dict]) -> list[dict]:
    """The changed files as they were before the diff: the intended behaviour, not the bug.

    `git show HEAD:<path>` is the same baseline `git diff HEAD` compares against, so a value
    that the change should have kept (a message, a guard) is still visible to the gate.
    """
    found = []
    for item in changed:
        if item["status"] == "?":
            continue
        text = _git(repo, "show", f"HEAD:{item['path']}")
        if text:
            found.append({"path": item["path"], "head": text[:1200], "version": "before"})
    return found


def _sources(repo: Path, changed: list[dict], related: list[dict]) -> list[dict]:
    """Modules the changed code and its pages import — the constants behind expected values.

    Design 12 §1: a price, a discount or a shipping fee lives in the imported module, not in
    the diff. Without it the model can only invent numbers (v1: $15.00 shipping, +$20.00).
    The changed files themselves stay out: their current content is the suspect change.
    """
    bases = [item["path"] for item in changed] + [item["path"] for item in related]
    skip = {item["path"] for item in changed}
    found: list[dict] = []
    seen: set[str] = set()
    for base in bases:
        path = repo / base
        if not path.is_file():
            continue
        for spec in _REL_IMPORT_RE.findall(path.read_text(errors="replace")):
            target = path.parent / spec
            for candidate in (target, target.with_suffix(".js"), target.with_suffix(".ts"),
                              target.with_suffix(".astro"), target / "index.js"):
                if not candidate.is_file():
                    continue
                # `../scripts/x.js` must normalise to the real path, or the changed file
                # itself would enter the facts through a symlink-free but unnormalised path.
                rel = Path(os.path.normpath(candidate)).relative_to(repo).as_posix()
                if rel in skip or rel in seen or _ignored(rel):
                    continue
                seen.add(rel)
                found.append({"path": rel, "head": candidate.read_text(errors="replace")[:1200]})
                break
    # The changed modules' imports first (prices, fees, messages live there), clipped because
    # a long tail of helpers only dilutes the prompt.
    return [*_before(repo, changed),
            *sorted(found, key=lambda item: item["path"])][:8]


def _target_route(changed: list[dict], related: list[dict]) -> str | None:
    """The route a browser scenario must open: the page that renders the changed module."""
    for item in list(changed) + list(related):
        route = _route_of(str(item["path"]))
        if route:
            return route
    return None


def analyze(repo: Path) -> dict:
    """Build the ChangeMap. A diff that cannot affect behaviour is `material: false`."""
    repo = Path(repo).resolve()
    revision = git_revision(repo)
    changed = []
    for item in _changed(repo):
        changed.append(dict(item, symbols=_symbols(repo / item["path"])))
    routes = _routes(repo)
    entrypoints = _entrypoints(repo, changed)
    driver, reason = choose_driver(changed, routes, entrypoints)
    touched = [item["path"] for item in changed]
    material = bool(touched) and not all(_NOISE.search(rel) for rel in touched)
    if not touched:
        material, reason = False, "no diff to generate from"
    elif not material:
        reason = "diff only touches docs/CI/build"
    diff = _git(repo, "diff", "HEAD", "--unified=2")[:20000]
    for item in changed:
        if item["status"] == "?":
            path = repo / item["path"]
            if path.is_file():
                head = path.read_text(errors="replace")[:2000]
                diff += f"\n--- new file: {item['path']}\n" + head
    symbols = sorted({symbol for item in changed for symbol in item["symbols"]})
    related = _importers(repo, changed)
    return {
        "repo": repo.name,
        "revision": revision,
        "changed_files": changed,
        "symbols": symbols,
        "routes": routes,
        "related_pages": related,
        "sources": _sources(repo, changed, related),
        "target_route": _target_route(changed, related),
        "entrypoints": entrypoints,
        "tests": _tests(repo, changed),
        "docs": _docs(repo, changed),
        "graft": _graft(repo, symbols),
        "driver": driver,
        "driver_reason": reason,
        "material": material,
        "validation_change": bool(
            any(_VALIDATION_RE.search(rel) for rel in touched) or _VALIDATION_RE.search(diff)
            or _GUARD_RE.search(diff)
        ),
        "user_flows": _user_flows(changed, routes, entrypoints, symbols),
        "diff": diff,
    }


def _user_flows(changed: list[dict], routes: list[str], entrypoints: list[str],
                symbols: list[str]) -> list[str]:
    flows = []
    for item in changed[:10]:
        route = _route_of(str(item["path"]))
        if route:
            flows.append(f"visit {route}")
    for entry in entrypoints[:5]:
        flows.append(f"run {entry}")
    for symbol in symbols[:10]:
        flows.append(f"exercise {symbol}")
    for route in routes[:3]:
        flows.append(f"browse {route}")
    return flows[:20]


def load_repo(repo) -> Path:
    repo = Path(repo)
    if not repo.is_dir():
        raise ConfigError(f"repo not found: {repo}")
    return repo
