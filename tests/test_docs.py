"""The docs hold together: every relative link in a Markdown file points at a file that exists, and every
page of docs/ is reachable from the site's navigation (mkdocs.yml)."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SKIPPED_DIRS = {".venv", ".git", "node_modules", ".pytest_cache", ".ruff_cache", "backups", "secrets"}
MARKDOWN = sorted(
    path
    for path in ROOT.rglob("*.md")
    if not SKIPPED_DIRS & set(path.relative_to(ROOT).parts) and "templates" not in path.parts
)
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")  # [text](target)
FENCE = re.compile(r"^```.*?^```", re.S | re.M)


def _relative_links(path: Path) -> list[str]:
    text = FENCE.sub("", path.read_text())  # links inside code blocks are examples, not links
    targets = [match.group(1) for match in LINK.finditer(text)]
    return [t for t in targets if not t.startswith(("http://", "https://", "mailto:", "#"))]


@pytest.mark.parametrize("path", MARKDOWN, ids=lambda p: str(p.relative_to(ROOT)))
def test_relative_links_resolve(path: Path):
    broken = [target for target in _relative_links(path) if not (path.parent / target.split("#", 1)[0]).exists()]
    assert not broken, f"{path.relative_to(ROOT)} links to missing files: {broken}"


def test_every_docs_page_is_in_the_navigation():
    nav = yaml.load((ROOT / "mkdocs.yml").read_text(), Loader=_MkdocsLoader)["nav"]
    listed = set(_pages_in(nav))
    pages = {str(p.relative_to(ROOT / "docs")) for p in (ROOT / "docs").rglob("*.md")}
    assert not pages - listed, f"pages missing from mkdocs.yml nav: {sorted(pages - listed)}"
    assert not listed - pages, f"mkdocs.yml nav names missing pages: {sorted(listed - pages)}"


class _MkdocsLoader(yaml.SafeLoader):
    """SafeLoader that reads mkdocs.yml's `!!python/name:...` tags as plain text instead of importing them."""


_MkdocsLoader.add_multi_constructor("tag:yaml.org,2002:python/", lambda loader, suffix, node: suffix)


def _pages_in(node) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, list):
        return [page for item in node for page in _pages_in(item)]
    return [page for value in node.values() for page in _pages_in(value)]
