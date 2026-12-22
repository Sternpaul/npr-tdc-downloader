"""Print the "What's new" text of a release (used by .github/workflows/release.yml).

    python tools/release_notes.py v1.2.0

Uses the version's section in CHANGELOG.md. Without one, it lists the commit
titles since the previous tag, so a release never goes out without changes.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ.get("GITHUB_REPOSITORY", "Sternpaul/npr-tdc-downloader")
SKIP = {"Update catalogue"}  # weekly automatic commits


def changelog_section(text, version):
    """Body of '## <version>' (also '## [v1.2.0] - 2026-01-31'), or None."""
    m = re.search(rf"^## \[?v?{re.escape(version)}\]?(?=\s|$)[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return (m.group(1).strip() or None) if m else None


def unwrap(text):
    """Join wrapped bullet lines: GitHub shows every line break in a release description."""
    return re.sub(r"\n[ \t]+(?![-*] |\s)", " ", text)


def commit_list(subjects):
    return "\n".join(f"- {s}" for s in subjects if s and s not in SKIP)


def git(*args):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return r.stdout.strip() if r.returncode == 0 else ""


def previous_tag(tag):
    """Tag before `tag`; a stable release skips pre-releases such as v1.2.0-beta.1."""
    skip = [] if "-" in tag else ["--exclude", "v*-*"]
    return git("describe", "--tags", "--abbrev=0", "--match", "v*", *skip, f"{tag}^")


def notes(tag):
    prev = previous_tag(tag)
    body = changelog_section((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), tag.lstrip("v"))
    body = body and unwrap(body)
    if not body:
        print(f"::warning::CHANGELOG.md has no section for {tag}; using commit titles", file=sys.stderr)
        body = commit_list(git("log", "--reverse", "--format=%s", f"{prev}..{tag}" if prev else tag).splitlines())
    out = f"## What's new\n{body or '- Small improvements'}\n"
    if prev:
        out += f"\n[All code changes since {prev}](https://github.com/{REPO}/compare/{prev}...{tag})\n"
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(notes(sys.argv[1]))
