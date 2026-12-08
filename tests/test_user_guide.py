"""The user guide (docs/user_guide/) holds together: every image it shows exists and every image is
shown, both languages show the same screenshots, its in-page and relative links resolve, and the
console's help links open it."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "user_guide"
PAGES = [GUIDE / "README.md", GUIDE / "README.zh-CN.md"]
GUIDE_URL = "https://github.com/RCHENLAB/AiScientist/blob/main/docs/user_guide/README.md"

_IMG = re.compile(r'<img src="(images/[^"]+)"')
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _images(page: Path) -> "list[str]":
    return _IMG.findall(page.read_text(encoding="utf-8"))


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces as hyphens."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_every_shown_image_exists_and_every_image_is_shown():
    files = {p.name for p in (GUIDE / "images").iterdir()}
    shown = {Path(s).name for s in _images(PAGES[0])}
    assert shown, "the guide shows no image"
    assert shown <= files, f"missing images: {sorted(shown - files)}"
    assert files <= shown, f"images no page shows: {sorted(files - shown)}"


def test_both_languages_show_the_same_screenshots_in_the_same_order():
    assert _images(PAGES[0]) == _images(PAGES[1])


def test_links_resolve():
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        anchors = {_slug(h) for h in re.findall(r"^#{1,4} (.+)$", text, re.M)}
        for target in _LINK.findall(text):
            if target.startswith("http"):
                continue
            if target.startswith("#"):
                assert target[1:] in anchors, f"{page.name}: no heading for {target}"
            else:
                assert (page.parent / target).resolve().exists(), f"{page.name}: {target} does not exist"


def test_console_help_links_open_the_guide():
    html = (ROOT / "frontend" / "console" / "index.html").read_text(encoding="utf-8")
    links = re.findall(r'<a [^>]*data-user-guide[^>]*>', html)
    assert len(links) == 2, "the top bar and the sign-in card each link the guide"
    for a in links:
        assert f'href="{GUIDE_URL}"' in a and 'target="_blank"' in a and 'rel="noopener"' in a
    assert (ROOT / GUIDE_URL.split("/blob/main/", 1)[1]).exists()


def test_readme_opens_with_the_guide():
    """The front page links both languages of the guide first, right under its title. README.zh-CN.md
    is not published, so the public mirror checks README.md only."""
    for name in ("README.md", "README.zh-CN.md"):
        readme = ROOT / name
        if not readme.exists():
            continue
        lines = readme.read_text(encoding="utf-8").splitlines()
        assert lines[0] == "# AiScientist"
        first = next(line for line in lines[1:] if line.strip())
        assert "](docs/user_guide/README.md)" in first and "](docs/user_guide/README.zh-CN.md)" in first, name
