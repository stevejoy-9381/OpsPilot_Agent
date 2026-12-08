"""Check relative Markdown links in README.md, CONTRIBUTING.md, SECURITY.md, and docs/*.md."""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")


def main() -> int:
    targets = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "SECURITY.md",
        *sorted((REPO_ROOT / "docs").rglob("*.md")),
    ]
    broken: list[str] = []
    checked = 0

    for md_path in targets:
        if not md_path.is_file():
            continue
        text = md_path.read_text(encoding="utf-8", errors="replace")
        for match in LINK_RE.finditer(text):
            raw = match.group(1).strip()
            if not raw or raw.startswith(("#", "http://", "https://", "mailto:", "file://")):
                continue
            target_rel = raw.split("#", 1)[0].split("?", 1)[0]
            if not target_rel:
                continue
            checked += 1
            resolved = (md_path.parent / target_rel).resolve()
            if not resolved.exists():
                rel_src = md_path.relative_to(REPO_ROOT).as_posix()
                broken.append(f"{rel_src}: broken link '{raw}' -> {resolved}")

    if broken:
        for item in broken:
            print(f"BROKEN_DOC_LINK: {item}", file=sys.stderr)
        return 1

    print(f"DOCS_LINKS_OK: {checked} relative links verified across {len(targets)} markdown files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
