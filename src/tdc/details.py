"""Set list and musicians, read from an NPR page or a YouTube description (same layout)."""
from __future__ import annotations

import html as htmllib
import re

_HEADING = re.compile(r"^(set ?list|musicians|performers|personnel|credits|tiny desk team)\s*:?$", re.I)
_TIME = r"\(?\b\d{1,2}(?::\d{2}){1,2}\)?"
_QUOTES = {'"': '"', "“": "”", "‘": "’"}


def html_to_text(html):
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"<(?:li|br)\b[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"</?(?:p|ul|ol|div|h\d|aside|section)\b[^>]*>", "\n\n", s, flags=re.I)
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s)).replace("\xa0", " ")


def _song(line):
    line = re.sub(rf"^{_TIME}\s*[-–—]?\s*|\s*[-–—]?\s*{_TIME}$", "", line).strip()
    if len(line) > 2 and _QUOTES.get(line[0]) == line[-1] and not re.search('["“”]', line[1:-1]):
        line = line[1:-1].strip()
    return line


def parse_details(text):
    """{"setlist": [song], "musicians": ["Name: instruments"]}; empty lists if not given."""
    found = {"setlist": [], "musicians": []}
    section, started = None, False
    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip(" •\t")
        m = _HEADING.match(line)
        if m:
            name = m.group(1).lower().replace(" ", "")
            section = ("setlist" if name == "setlist" else
                       "musicians" if name in ("musicians", "performers", "personnel") else None)
            started = bool(section and found[section])
            if started:      # a second list of the same kind: keep the first
                section = None
            continue
        if not section:
            continue
        if not line:         # blank lines before the list are fine, after it they end it
            if started:
                section = None
            continue
        started = True
        entry = _song(line) if section == "setlist" else line
        if entry and len(entry) <= 200 and len(found[section]) < 100 and (section == "setlist" or ":" in entry):
            found[section].append(entry)
    return found


def about_text(meta):
    """Everything known about the concert, as one readable text for the description tag."""
    parts = [meta.get("description")]
    if meta.get("setlist"):
        parts.append("Set list:\n" + "\n".join(f"{n}. {s}" for n, s in enumerate(meta["setlist"], 1)))
    if meta.get("musicians"):
        parts.append("Musicians:\n" + "\n".join(meta["musicians"]))
    return "\n\n".join(p for p in parts if p)


def performers(meta):
    """'Tom: vocals, guitar' -> 'Tom (vocals, guitar)', the usual form of PERFORMER tags."""
    pairs = (m.split(":", 1) for m in meta.get("musicians") or [])
    return [f"{n.strip()} ({i.strip()})" if i.strip() else n.strip() for n, i in pairs]
