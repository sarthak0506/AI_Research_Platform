"""Check relative links in the repository's Markdown files (`make lint`).

Every `[text](path)` and `[text](path#anchor)` that is not a URL must point to a file in the
repository, and an anchor must match a heading there (GitHub's slug rules). External links are
not fetched: that needs the network and fails for reasons that have nothing to do with the repo.
"""

import re
import subprocess
import sys
from pathlib import Path

LINK = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~)")
HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
SKIP_SCHEMES = ("http://", "https://", "mailto:", "tel:")


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, punctuation dropped, spaces to hyphens."""
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def prose_lines(text: str) -> list[tuple[int, str]]:
    """Lines outside fenced code blocks, with their 1-based numbers."""
    out, fenced = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line.strip()):
            fenced = not fenced
            continue
        if not fenced:
            out.append((number, line))
    return out


def anchors(path: Path) -> set[str]:
    found: set[str] = set()
    for _, line in prose_lines(path.read_text(encoding="utf-8")):
        match = HEADING.match(line)
        if match:
            base = slug(match.group(1))
            anchor, n = base, 1
            while anchor in found:  # GitHub numbers repeated headings: x, x-1, x-2
                anchor, n = f"{base}-{n}", n + 1
            found.add(anchor)
    return found


def markdown_files(root: Path) -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.md"],  # noqa: S607
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return [root / name for name in listed if (root / name).is_file()]


def check(root: Path) -> list[str]:
    problems: list[str] = []
    for md in markdown_files(root):
        for number, line in prose_lines(md.read_text(encoding="utf-8")):
            line = re.sub(r"`[^`]*`", "", line)  # links inside inline code are examples
            for target in LINK.findall(line):
                if target.startswith(SKIP_SCHEMES):
                    continue
                where = f"{md.relative_to(root)}:{number}"
                file_part, _, anchor = target.partition("#")
                dest = (md.parent / file_part).resolve() if file_part else md
                if not dest.exists():
                    problems.append(f"{where}: {target} does not exist")
                elif anchor and dest.suffix == ".md" and anchor not in anchors(dest):
                    problems.append(f"{where}: no heading for #{anchor} in {file_part or md.name}")
    return problems


def main() -> int:
    problems = check(Path(__file__).resolve().parent.parent)
    for problem in problems:
        print(problem)
    print(f"{len(problems)} broken link(s)" if problems else "Markdown links ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
