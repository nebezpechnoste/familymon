"""The docs link to each other a lot; a moved page or a renamed heading must
fail here and not on the parent who follows the link."""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.MULTILINE | re.DOTALL)
LINK = re.compile(r"(?<!!)\]\(([^)\s]+)\)")
HTML_ANCHOR = re.compile(r"<a (?:id|name)=\"([^\"]+)\"")


def _pages() -> list[Path]:
    pages = [*ROOT.glob("*.md"), ROOT / "android" / "README.md"]
    return sorted([*pages, *(ROOT / "docs").rglob("*.md")])


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading (links and code marks reduced to text)."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def _anchors(page: Path) -> set[str]:
    text = page.read_text(encoding="utf-8")
    found = set(HTML_ANCHOR.findall(text))
    seen: dict[str, int] = {}
    for heading in re.findall(r"^#{1,6} (.*)$", FENCE.sub("", text), re.MULTILINE):
        slug = _slug(heading)
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        found.add(f"{slug}-{n}" if n else slug)
    return found


def _broken(page: Path) -> list[str]:
    bad = []
    for link in LINK.findall(FENCE.sub("", page.read_text(encoding="utf-8"))):
        if re.match(r"[a-z]+:", link):
            continue
        path, _, anchor = link.partition("#")
        target = (page.parent / path).resolve() if path else page
        if not target.exists():
            bad.append(f"{link}: no such file")
        elif anchor and target.suffix == ".md" and anchor not in _anchors(target):
            bad.append(f"{link}: no such heading")
    return bad


@pytest.mark.parametrize("page", _pages(), ids=lambda p: str(p.relative_to(ROOT)))
def test_links_lead_somewhere(page: Path):
    assert _broken(page) == []


def test_every_page_is_reachable_from_the_index():
    """GitHub shows no sidebar: a page the index does not name is lost."""
    index = ROOT / "docs" / "README.md"
    linked = {
        (index.parent / link.partition("#")[0]).resolve()
        for link in LINK.findall(index.read_text(encoding="utf-8"))
        if not re.match(r"[a-z]+:", link) and not link.startswith("#")
    }
    pages = {p.resolve() for p in (ROOT / "docs").rglob("*.md")} - {index.resolve()}
    assert sorted(str(p.relative_to(ROOT)) for p in pages - linked) == []


def test_code_names_existing_pages():
    named = subprocess.run(
        ["git", "grep", "-hoE", r"docs/[A-Za-z/_-]+\.md", "--", "familymon", "scripts", "deploy"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert [n for n in sorted(set(named)) if not (ROOT / n).exists()] == []


def test_slug_matches_github():
    assert _slug("2. `familymonctl health`") == "2-familymonctl-health"
    assert _slug("Trust the certificate on the parent's computers") == (
        "trust-the-certificate-on-the-parents-computers"
    )
