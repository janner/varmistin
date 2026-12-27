"""ChangeMap and driver selection (design 12 §1)."""

import subprocess
from pathlib import Path

from varmistin.repo_analysis import analyze

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
}


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=GIT_ENV)


def make_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "init")
    return repo


def test_browser_surface_change_selects_browser_and_maps_routes(tmp_path):
    repo = make_repo(tmp_path, {
        "src/pages/cart.astro": "<h1>Cart</h1>\n",
        "src/pages/product/canvas-tote.astro": "<h1>Tote</h1>\n",
        "src/scripts/shop.js": "export function initCart() { return 1; }\n",
        "README.md": "# demo\n",
    })
    (repo / "src/scripts/shop.js").write_text("export function initCart() { return 2; }\n")
    change_map = analyze(repo)
    assert change_map["material"] is True
    assert change_map["driver"] == "browser"
    assert "/cart" in change_map["routes"]
    assert "/product/canvas-tote" in change_map["routes"]
    assert "initCart" in change_map["symbols"]
    assert "shop.js" in str(change_map["changed_files"])


def test_page_route_change_is_browser(tmp_path):
    repo = make_repo(tmp_path, {"src/pages/cart.astro": "<h1>Cart</h1>\n"})
    (repo / "src/pages/cart.astro").write_text("<h1>Cart v2</h1>\n")
    change_map = analyze(repo)
    assert (change_map["driver"], change_map["driver_reason"]) == (
        "browser", "a page route changed")


def test_python_module_change_selects_cli_and_entrypoint(tmp_path):
    repo = make_repo(tmp_path, {
        "pkg/__init__.py": "",
        "pkg/export.py": "def run(week):\n    return 7\n",
    })
    (repo / "pkg/export.py").write_text("def run(week):\n    return 8\n")
    change_map = analyze(repo)
    assert change_map["driver"] == "cli"
    assert "python -m pkg.export" in change_map["entrypoints"]
    assert change_map["symbols"] == ["run"]


def test_api_handler_change_selects_http(tmp_path):
    repo = make_repo(tmp_path, {"app/api/orders/route.ts": "export async function POST(){}\n"})
    (repo / "app/api/orders/route.ts").write_text("export async function POST(){ return 2; }\n")
    change_map = analyze(repo)
    assert change_map["driver"] == "http"
    assert change_map["material"] is True


def test_docs_only_diff_is_not_material(tmp_path):
    repo = make_repo(tmp_path, {"README.md": "# demo\n", "src/pages/a.astro": "x\n"})
    (repo / "README.md").write_text("# demo v2\n")
    change_map = analyze(repo)
    assert change_map["material"] is False
    assert change_map["driver_reason"] == "diff only touches docs/CI/build"


def test_clean_tree_is_not_material(tmp_path):
    repo = make_repo(tmp_path, {"src/pages/a.astro": "x\n"})
    change_map = analyze(repo)
    assert change_map["material"] is False
    assert change_map["changed_files"] == []


def test_validation_change_is_flagged_for_lint_l6(tmp_path):
    repo = make_repo(tmp_path, {"pkg/validate.py": "def validate(code):\n    return True\n"})
    (repo / "pkg/validate.py").write_text("def validate(code):\n    return False\n")
    assert analyze(repo)["validation_change"] is True


def test_removed_guard_is_a_validation_change_without_the_word_validate(tmp_path):
    """An empty-name guard is a validation change even when the file says "checkout"."""
    repo = make_repo(tmp_path, {"src/scripts/checkout.js": (
        "export function checkout({ name }) {\n"
        "  if (!String(name).trim()) {\n"
        "    return { ok: false, field: 'name', error: 'Name is required' };\n"
        "  }\n  return { ok: true };\n}\n")})
    (repo / "src/scripts/checkout.js").write_text(
        "export function checkout({ name }) {\n  return { ok: true };\n}\n")
    change_map = analyze(repo)
    assert change_map["validation_change"] is True


def test_sources_are_the_modules_behind_the_expected_values(tmp_path):
    """Prices live in the imported module, not in the diff (design 12 §1)."""
    repo = make_repo(tmp_path, {
        "demo/src/pages/cart.astro": (
            "<ul aria-label=\"Items\"></ul><script>\n"
            "import { initCart } from '../scripts/shop.js';\ninitCart();\n</script>\n"),
        "demo/src/scripts/shop.js": "import { PRICE } from './store.js';\nexport const a = 1;\n",
        "demo/src/scripts/store.js": "export const PRICE = 10000;\n",
    })
    (repo / "demo/src/scripts/shop.js").write_text(
        "import { PRICE } from './store.js';\nexport const a = 2;\n")
    change_map = analyze(repo)
    assert [(item["path"], item.get("version")) for item in change_map["sources"]] == [
        ("demo/src/scripts/shop.js", "before"),      # intended behaviour, not the diff
        ("demo/src/scripts/store.js", None)]         # the module the value is read from
    assert change_map["target_route"] == "/cart"


def test_build_copies_never_supply_pages_or_routes(tmp_path):
    """A stale dist/ copy would hand the model pre-patch markup and a wrong locator."""
    repo = make_repo(tmp_path, {
        "demo/src/pages/cart.astro": (
            "<script>import { initCart } from '../scripts/shop.js';</script>\n"),
        "demo/src/scripts/shop.js": "export const a = 1;\n",
        "demo/dist/pages/cart.astro": (
            "<script>import { initCart } from '../scripts/shop.js';</script>\n"),
        "demo/dist/pages/extra.astro": "<h1>stale</h1>\n",
    })
    (repo / "demo/src/scripts/shop.js").write_text("export const a = 2;\n")
    change_map = analyze(repo)
    assert [item["path"] for item in change_map["related_pages"]] == [
        "demo/src/pages/cart.astro"]
    assert "/extra" not in change_map["routes"]


def test_nested_app_routes_and_importing_pages(tmp_path):
    """A demo/app subdirectory maps the same way as a root app (design 12 §1)."""
    repo = make_repo(tmp_path, {
        "demo/shop/src/pages/cart.astro": (
            "---\nimport Base from '../layouts/Base.astro';\n---\n"
            "<Base><label for=\"coupon\">Coupon code</label><script>\n"
            "import { initCart } from '../scripts/shop.js';\ninitCart();\n</script></Base>\n"),
        "demo/shop/src/scripts/shop.js": "export function initCart() { return 1; }\n",
        "demo/shop/README.md": "# demo\n\nTest accounts: alice@example.test / alicepass\n",
    })
    (repo / "demo/shop/src/scripts/shop.js").write_text(
        "export function initCart() { return 2; }\n")
    change_map = analyze(repo)
    assert "/cart" in change_map["routes"]
    assert change_map["driver"] == "browser"
    related = change_map["related_pages"]
    assert [item["path"] for item in related] == ["demo/shop/src/pages/cart.astro"]
    assert "Coupon code" in related[0]["head"]
    project = [item for item in change_map["docs"] if item["scope"] == "project"]
    assert "demo/shop/README.md" in [item["path"] for item in project]

