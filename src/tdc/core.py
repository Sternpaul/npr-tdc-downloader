"""Download core of NPR Tiny Desk Downloader (no GUI code).

Saves NPR Tiny Desk concerts as audio or video in the best quality NPR offers.

NPR pages embed a JW Player video. JW Player's media API exposes a
"Passthrough" source: the original upload (1080p H.264, ~320 kbps AAC at
48 kHz). The streams that browsers and yt-dlp use are re-encoded copies with
~112 kbps audio. This app copies the original streams without re-encoding,
then tags the file (artist, title, date, cover). Pages without a JW Player
video fall back to yt-dlp, and pages NPR refuses to show to apps (most from
before mid-2024) to the Internet Archive's copy of the page, which still leads to
NPR's original file, and last to NPR Music's YouTube channel.
"""
from __future__ import annotations

import html as htmllib
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import youtube
from .ffmpeg import ffmpeg
from .details import about_text, html_to_text, parse_details, performers

try:
    from _version import __version__  # noqa: F401  (written by build.py)
except ImportError:
    __version__ = "dev"

APP_NAME = "NPR Tiny Desk Downloader"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
FROZEN = getattr(sys, "frozen", False)
APP_DIR = os.path.dirname(sys.executable) if FROZEN else os.getcwd()
BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # no console window for ffmpeg
ALBUM = "NPR Tiny Desk Concerts"


@dataclass(frozen=True)
class Format:
    key: str
    label: str
    video: bool
    jw_label: str | None  # JW Player source label to use (None = passthrough)
    suffix: str = ""

    @property
    def ext(self):
        return ".mp4" if self.video else ".m4a"


FORMATS = [
    Format("audio", "Audio  ·  original quality  (M4A)", False, None),
    Format("video", "Video  ·  original quality  (MP4, ~2 GB)", True, None),
    Format("video1080", "Video  ·  1080p compressed  (MP4, ~500 MB)", True, "1080p", " (1080p)"),
    Format("video720", "Video  ·  720p compressed  (MP4, ~300 MB)", True, "720p", " (720p)"),
]
FORMAT_BY_KEY = {f.key: f for f in FORMATS}


# ======================================================================= NPR / JW
def fetch(url, binary=False, timeout=60, tries=3):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(quote_url(url), headers=UA)  # some links have letters like "и"
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
            return data if binary else data.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == tries - 1:
                raise
        time.sleep(1.5 * (attempt + 1))


def safe_filename(name):
    name = name.replace(":", " -")
    return re.sub(r'[<>"/\\|?*\x00-\x1f]+', "", name).strip(" .") or "Tiny Desk Concert"


def page_title(html):
    m = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', html)
    return htmllib.unescape(m.group(1)).replace(" : NPR", "").strip() if m else None


def split_artist(full):
    """'Jungle: Tiny Desk Concert' -> ('Jungle', 'Tiny Desk Concert')."""
    m = re.match(r"^(.+?)\s*:\s*(Tiny Desk.*)$", full, re.I)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    m = re.match(r"^(Tiny Desk[^:]*?)\s*:\s*(.+)$", full, re.I)
    if m:
        return m.group(2).strip(), m.group(1).strip()
    return None, full


def page_date(html, url):
    m = re.search(r'"(?:datePublished|uploadDate)"\s*:\s*"(\d{4}-\d{2}-\d{2})', html)
    if m:
        return m.group(1)
    m = re.search(r"npr\.org/(\d{4})/(\d{2})/(\d{2})/", url)
    return "-".join(m.groups()) if m else None


def jw_media_id(html):
    # cdn.jwplayer.com today, content.jwplatform.com on ~2018 pages
    m = re.search(r"(?:cdn\.jwplayer\.com|content\.jwplatform\.com)\\?/(?:manifests|v2/media|players)"
                  r"\\?/([A-Za-z0-9]{8})", html)
    return m.group(1) if m else None


def jw_item(mid):
    return json.loads(fetch(f"https://cdn.jwplayer.com/v2/media/{mid}"))["playlist"][0]


def pick_source(item, fmt: Format):
    """Return the JW source dict that best matches the requested format."""
    srcs = item.get("sources", [])
    if fmt.jw_label:
        for s in srcs:
            if s.get("label") == fmt.jw_label:
                return s
    for s in srcs:
        if s.get("label") == "Passthrough":
            return s
    mp4s = [s for s in srcs if s.get("type") == "video/mp4"]
    if not fmt.video:
        mp4s += [s for s in srcs if s.get("type") == "audio/mp4"]
    return max(mp4s, key=lambda s: s.get("filesize", 0), default=None)


def _unescape_json_url(u):
    return htmllib.unescape(u.replace("\\/", "/"))


def quote_url(u):
    return urllib.parse.quote(u, safe=":/?&=%#+,;@")


def npr_direct_source(html):
    """Media file of NPR's own (pre-JW Player) player, or None.

    Returns {"file", "label", "kind": "mp4"|"mp3", "duration"}.
    2014-2018 pages carry a 720p MP4 (often with ~320 kbps AAC); some older
    pages only have an MP3.
    """
    dur = re.search(r'"duration"\s*:\s*"?(\d+)', html)
    duration = float(dur.group(1)) if dur else 0
    files = [_unescape_json_url(f) for f in re.findall(r'"file"\s*:\s*"([^"]+)"', html)]
    mp4s = [f for f in files if re.search(r"\.mp4(\?|$)", f)]
    if mp4s:
        def rate(f):
            m = re.search(r"-n-(\d+)\.mp4", f)
            return int(m.group(1)) if m else 0
        best = max(mp4s, key=rate)
        return {"file": quote_url(best), "label": "NPR video (720p)", "kind": "mp4", "duration": duration}
    m = re.search(r'https?://ondemand\.npr\.org/[^"\'\s<>?]+\.mp3(?:\?[^"\'\s<>]*)?', html)
    if m:
        url = htmllib.unescape(m.group(0))
        d = re.search(r"[?&]d=(\d+)", url)
        return {"file": quote_url(url.split("?")[0]), "label": "NPR audio (MP3, 128 kbps)", "kind": "mp3",
                "duration": duration or (float(d.group(1)) if d else 0)}
    return None


def youtube_url(html):
    m = re.search(r"youtube(?:-nocookie)?\.com(?:\\?/embed\\?/|\\?/watch\?v=)([A-Za-z0-9_-]{11})", html)
    return f"https://www.youtube.com/watch?v={m.group(1)}" if m else None


def collect_meta(html, url, full_title, item):
    """Best effort: missing pieces are simply left out."""
    artist, title = split_artist(full_title)
    d = re.search(r'<meta[^>]+(?:property="og:description"|name="description")[^>]+content="([^"]+)"', html)
    meta = {"artist": artist, "title": title, "date": page_date(html, url),
            "url": url, "cover": None, "description": htmllib.unescape(d.group(1)).strip() if d else None,
            **parse_details(html_to_text(html))}
    imgs = [i for i in (item or {}).get("images", []) if "jpeg" in i.get("type", "")]
    if imgs:
        meta["cover"] = max(imgs, key=lambda i: i.get("width", 0))["src"]
    else:
        m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', html)
        meta["cover"] = m.group(1) if m else None
    return meta


def full_title_of(artist):
    """Page title as NPR writes it, for a concert known only by its catalogue name."""
    if re.search(r"tiny desk", artist, re.I):
        return artist
    name = re.sub(r"\s*\(home\) concert$", "", artist, flags=re.I)
    return f"{name}: Tiny Desk Concert" if name == artist else f"{name}: Tiny Desk (Home) Concert"


def youtube_meta(info, url, concert):
    artist, title = split_artist(full_title_of(concert["artist"]))
    cover = [f"https://i.ytimg.com/vi/{info['id']}/{n}default.jpg" for n in ("maxres", "sd", "hq")]
    return {"artist": artist, "title": title, "date": concert.get("date"), "url": url, "cover": cover,
            "description": concert.get("teaser"), **parse_details(info.get("description") or "")}


def fetch_cover(meta, log):
    """(bytes, mime type) of the first picture that loads, or None."""
    urls = meta.get("cover") or []
    error = None
    for u in [urls] if isinstance(urls, str) else urls:
        try:
            data = fetch(u, binary=True, timeout=30)
            return data, "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
        except Exception as e:
            error = e
    if error:
        log(f"Note: cover picture could not be added ({error}).")
    return None


def _log_tags(meta, log):
    shown = [f"{k}: {meta[k]}" for k in ("artist", "title", "date") if meta.get(k)]
    shown += [f"{len(meta[k])} {n}" for k, n in (("setlist", "songs"), ("musicians", "musicians")) if meta.get(k)]
    log(f"Tags added ({', '.join(shown)}).")


def write_tags(path, meta, log, video=False):
    """Tag a finished file. Never raises: problems are only logged."""
    try:
        if path.lower().endswith(".mp3"):
            _tag_mp3(path, meta, log)
            return
        if not path.lower().endswith((".m4a", ".mp4")):
            from mutagen import File
            f = File(path, easy=True)
            if f.tags is None:
                f.add_tags()
            values = {"artist": meta.get("artist"), "title": meta.get("title"), "date": meta.get("date"),
                      "album": ALBUM}
            if hasattr(f.tags, "vendor"):  # Opus / Ogg / FLAC: any field name is allowed
                values.update(albumartist=meta.get("artist"), genre=meta.get("genres") or "Live", organization="NPR",
                              description=about_text(meta), comment=meta.get("url"), performer=performers(meta))
                cover = fetch_cover(meta, log)
                if cover:
                    from mutagen.flac import Picture
                    pic = Picture()
                    pic.type, pic.data, pic.mime = 3, *cover
                    if hasattr(f, "add_picture"):  # FLAC
                        f.clear_pictures()
                        f.add_picture(pic)
                    else:
                        values["metadata_block_picture"] = base64.b64encode(pic.write()).decode("ascii")
            for k, v in values.items():
                if v:
                    f[k] = v
            f.save()
            _log_tags(meta, log)
            return
        from mutagen.mp4 import MP4, MP4Cover
        f = MP4(path)
        tags = {
            "\xa9nam": meta.get("title"), "\xa9ART": meta.get("artist"),
            "aART": meta.get("artist"), "\xa9alb": ALBUM, "\xa9day": meta.get("date"),
            "\xa9gen": meta.get("genres") or "Live", "cprt": "NPR", "\xa9pub": "NPR", "\xa9cmt": meta.get("url"),
            "desc": (meta.get("description") or "")[:255], "ldes": about_text(meta),
        }
        for k, v in tags.items():
            if v:
                f[k] = v if isinstance(v, list) else [v]
        if video:
            f["stik"] = [6]  # media kind: music video
        if performers(meta):
            f["----:com.apple.iTunes:PERFORMER"] = [p.encode("utf-8") for p in performers(meta)]
        cover = fetch_cover(meta, log)
        if cover:
            png = cover[1] == "image/png"
            f["covr"] = [MP4Cover(cover[0], imageformat=MP4Cover.FORMAT_PNG if png else MP4Cover.FORMAT_JPEG)]
        f.save()
        _log_tags(meta, log)
    except Exception as e:
        log(f"Note: the file is fine, but tags could not be added ({e}).")


def _tag_mp3(path, meta, log):
    from mutagen.id3 import APIC, COMM, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPUB, TXXX, ID3NoHeaderError
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    frames = [(TIT2, meta.get("title")), (TPE1, meta.get("artist")), (TPE2, meta.get("artist")),
              (TALB, ALBUM), (TDRC, meta.get("date")), (TCON, meta.get("genres") or "Live"), (TPUB, "NPR")]
    for cls, v in frames:
        if v:
            tags.add(cls(encoding=3, text=v))
    if meta.get("url"):
        tags.add(COMM(encoding=3, lang="eng", desc="", text=meta["url"]))
    if about_text(meta):
        tags.add(TXXX(encoding=3, desc="DESCRIPTION", text=about_text(meta)))
    if performers(meta):
        tags.add(TXXX(encoding=3, desc="PERFORMER", text=performers(meta)))
    cover = fetch_cover(meta, log)
    if cover:
        tags.add(APIC(encoding=3, mime=cover[1], type=3, desc="Cover", data=cover[0]))
    tags.save(path)
    _log_tags(meta, log)


def _remove(p):
    try:
        os.remove(p)
    except OSError:
        pass


REFUSED = (401, 403, 404, 410)
ARCHIVE = "https://web.archive.org/web/{year}id_/{url}"  # the page as saved closest to that year
_archived = {}  # concert link -> (html, source, JW item), for a download after a preview


def archived_page(url, fmt, log=lambda m: None, sleep=time.sleep):
    """Find NPR's own media file through the Internet Archive's copy of a concert page.

    NPR refuses apps on older pages, but still serves the files they link to.
    Returns (html, source, JW item), or None if there is no copy with a file that still exists.
    """
    if url in _archived and not fmt.jw_label:
        return _archived[url]
    waits = [15, 30, 60]
    for year in (2024, 2019):
        while True:
            try:
                html = fetch(ARCHIVE.format(year=year, url=url), timeout=40, tries=1)
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500:
                    html = ""
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                pass
            if not waits:
                log("The Internet Archive does not answer.")
                return None
            log(f"The Internet Archive is busy – trying again in {waits[0]} seconds …")
            sleep(waits.pop(0))
        if not page_title(html):
            continue
        try:
            src, item = resolve(html, fmt)
            if src and media_exists(src["file"]):
                if not fmt.jw_label:
                    _archived[url] = html, src, item
                return html, src, item
        except (urllib.error.URLError, TimeoutError, ConnectionError, KeyError, IndexError, ValueError):
            pass  # the video was removed since the page was saved
    return None


SHARED = "https://raw.githubusercontent.com/Sternpaul/npr-tdc-downloader/main/assets/"
_shared = {}


def shared(name):
    """A list from this project's GitHub repository (see tools/backfill_*.py); {} if unavailable."""
    if name not in _shared:
        try:
            data = json.loads(fetch(SHARED + name, timeout=20, tries=2))
            _shared[name] = data if isinstance(data, dict) else {}
        except urllib.error.HTTPError:
            _shared[name] = {}  # not published yet
        except Exception:
            return {}           # offline: try again next time
    return _shared[name]


def listed_media(url, fmt):
    """(list entry, source, JW item) if the shared list knows NPR's file and it still exists, else None."""
    e = shared("media.json").get(url)
    try:
        if not e or not isinstance(e["title"], str):
            return None
        if "jw" in e:
            if not re.fullmatch(r"[A-Za-z0-9]{8}", e["jw"]):
                return None
            src, item = resolve(f"cdn.jwplayer.com/players/{e['jw']}", fmt)
        else:
            src, item = {"file": e["file"], "kind": e["kind"], "duration": float(e["duration"]),
                         "label": "NPR's own file", "filesize": 0, "passthrough": False, "suffix": ""}, None
            if not re.match(r"https?://ondemand\.npr\.org/", src["file"]) or src["kind"] not in ("mp4", "mp3"):
                return None
        return (e, src, item) if src and media_exists(src["file"]) else None
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        return None


def sound_label(entry):
    """How good NPR's own sound is, for the catalogue: "317 kbps", "Lossless" or ""."""
    kbps = (entry or {}).get("kbps")
    if not isinstance(kbps, (int, float)) or kbps <= 0:
        return ""
    return "Lossless" if kbps > LOSSLESS_KBPS else f"{kbps:.0f} kbps"


GOOD_KBPS = 180  # clearly more than YouTube's ~130


def better_audio(saved, media):
    """Links of concerts saved with YouTube's sound although NPR's own file is clearly better.

    `saved` is History.data, `media` the shared list. Only YouTube audio is stored as Opus.
    """
    out = set()
    for url, files in saved.items():
        path, e = files.get("audio") or "", media.get(url) or {}
        if path.lower().endswith(".opus") and (e.get("kbps") or 0) >= GOOD_KBPS and os.path.exists(path):
            out.add(url)
    return out


def listed_meta(entry, url, concert, item):
    artist, title = split_artist(entry["title"])
    cover = collect_meta("", url, entry["title"], item)["cover"] or entry.get("cover")
    return {"artist": artist, "title": title, "date": (concert or {}).get("date"), "url": url, "cover": cover,
            "description": (concert or {}).get("teaser"), "setlist": entry.get("setlist") or [],
            "musicians": entry.get("musicians") or []}


def genres(artist):
    """Genres from MusicBrainz, if known: {"genres": [...]}, else {}."""
    name = re.sub(r"\s*\(home\) concert$", "", artist or "", flags=re.I).strip()
    found = (shared("artists.json").get(name) or {}).get("genres")
    return {"genres": [g.title() for g in found]} if found else {}


def media_exists(url):
    req = urllib.request.Request(url, headers={**UA, "Range": "bytes=0-0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status in (200, 206)
_youtube_ids = {}  # concert link -> video found earlier (preview, then download)


class _Quiet:
    """yt-dlp logger; without one it writes to a console the exe does not have."""

    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def ytdlp_options(**more):
    return {"logger": _Quiet(), "noplaylist": True, "noprogress": True, **more}


def youtube_candidates(url, concert):
    """[(video id, exact name match)]; raises if there is none."""
    if url in _youtube_ids:
        return [(_youtube_ids[url], True)]
    found = youtube.search(concert["artist"], ytdlp_options()) if concert else []
    if not found:
        raise RuntimeError("This concert was not found on NPR Music's YouTube channel.")
    return found


def date_filter(concert, exact):
    """yt-dlp match_filter: skip videos that were not uploaded around the concert's date."""
    def check(info, *, incomplete=False):
        if incomplete and not info.get("upload_date"):
            return None
        return None if youtube.date_fits(info.get("upload_date"), concert["date"], exact) else "other date"
    return check


NOT_THIS_DATE = ("NPR Music's YouTube channel only has other concerts by this artist, "
                 "or the date does not match. Nothing was downloaded.")


def resolve(html, fmt):
    """Best source on the page as (source dict, JW item or None); (None, None) if none."""
    mid = jw_media_id(html)
    if mid:
        item = jw_item(mid)
        s = pick_source(item, fmt)
        if s:
            passthrough = s.get("label") == "Passthrough"
            return {"file": s["file"], "filesize": s.get("filesize") or 0,
                    "label": "original upload" if passthrough else (s.get("label") or "best"),
                    "passthrough": passthrough, "kind": "mp4",
                    "duration": float(item.get("duration") or 0),
                    "suffix": "" if passthrough else fmt.suffix}, item
    s = npr_direct_source(html)
    if s:
        s.update(filesize=0, passthrough=False, suffix="")
        return s, None
    return None, None


LOSSLESS_KBPS = 1000  # only uncompressed sound is above this


def _header(url):
    """What ffmpeg says about a file, "" if it cannot be read. Reads only its header."""
    try:
        return subprocess.run([ffmpeg(), "-hide_banner", "-rw_timeout", "30000000", "-i", url],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=60, creationflags=NO_WINDOW).stderr
    except (OSError, subprocess.TimeoutExpired):
        return ""


def stream_codecs(url):
    """(video codec, audio codec) of a file, "" where unknown."""
    text = _header(url)
    found = [re.search(rf"Stream #\S+: {kind}: (\w+)", text) for kind in ("Video", "Audio")]
    return tuple(f.group(1) if f else "" for f in found)


def sound_details(text):
    """{"rate", "bits", "duration"} from _header(), without what is unknown.

    AAC and MP3 have no bit depth of their own; 24 bits keep all of what they decode to.
    """
    out = {}
    m = re.search(r"Stream #\S+: Audio: .*?(\d+) Hz, [^,\n]+, (\w+)(?: \((\d+) bit\))?", text)
    if m:
        out = {"rate": int(m.group(1)), "bits": int(m.group(3) or (16 if m.group(2) in ("s16", "s16p") else 24))}
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    if m:
        out["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return out


def usable_source(src, item, fmt, log=lambda m: None, kbps=None):
    """(source, file ending) that players can open. `kbps` is the measured sound quality, if known.

    About 50 original uploads are raw camera or studio files with uncompressed sound.
    Their sound is kept lossless as FLAC, also inside a video. If the picture is in a raw
    format as well, NPR's largest normal MP4 is used for video.
    """
    if src["kind"] == "mp3":
        return src, ".mp3"
    normal = ".mp4" if fmt.video else ".m4a"
    if not src["passthrough"]:
        return src, normal
    video, audio = stream_codecs(src["file"])
    raw = audio.startswith("pcm") or (not audio and (kbps or 0) > LOSSLESS_KBPS)  # header not readable in time
    if not fmt.video:
        return ({**src, "sound": "flac"}, ".flac") if raw else (src, normal)
    if raw and video in ("h264", "hevc"):
        return {**src, "sound": "flac"}, normal
    if raw or video in ("dvvideo", "prores", "mpeg2video", "dnxhd", "mjpeg"):
        s = pick_source({"sources": [x for x in item["sources"] if x.get("label") != "Passthrough"]}, fmt)
        if s:
            log("NPR's original is a raw studio file that most players cannot open – "
                f"using NPR's {s.get('label') or 'web'} version.")
            return {**src, "file": s["file"], "filesize": s.get("filesize") or 0, "passthrough": False,
                    "label": s.get("label") or "best", "suffix": f" ({s['label']})" if s.get("label") else ""}, normal
    return src, normal


def original_source(url, concert):
    """NPR's best file for listening, with its "rate" and "bits". The preview if there is no such file."""
    audio = FORMAT_BY_KEY["audio"]
    found = listed_media(url, audio)
    src = found[1] if found else None
    if not src:
        try:
            src = resolve(fetch(url), audio)[0]
        except urllib.error.HTTPError as e:
            if e.code not in REFUSED:
                raise
            found = archived_page(url, audio, sleep=lambda s: time.sleep(min(s, 5)))
            src = found[1] if found else None
    if not src:
        return preview_source(url, concert)
    details = sound_details(_header(src["file"]))
    return {"file": src["file"], **details, "duration": src.get("duration") or details.get("duration") or 0}


def preview_source(url, concert):
    """Small audio stream for listening: {"file", "duration", "headers"}."""
    concert = concert or youtube.concert_from_url(url)
    try:
        html = fetch(url)
    except urllib.error.HTTPError as e:
        if e.code not in REFUSED:
            raise
        audio = FORMAT_BY_KEY["audio"]
        found = listed_media(url, audio)
        if found:
            html = f"cdn.jwplayer.com/players/{found[0]['jw']}" if "jw" in found[0] else ""
            if not html:
                src = found[1]
                return src if src["duration"] else {**src, **sound_details(_header(src["file"]))}
        else:
            found = archived_page(url, audio, sleep=lambda s: time.sleep(min(s, 5)))
            html = found[0] if found else ""
    mid = jw_media_id(html)
    if mid:
        item = jw_item(mid)
        srcs = [s for s in item.get("sources", []) if s.get("type") in ("audio/mp4", "video/mp4")
                and s.get("label") != "Passthrough"]
        if srcs:
            best = min(srcs, key=lambda s: (s["type"] != "audio/mp4", s.get("filesize") or 0))
            return {"file": best["file"], "duration": float(item.get("duration") or 0)}
    src = npr_direct_source(html)
    if src:
        return src
    embedded = youtube_url(html)
    import yt_dlp
    for vid, exact in [(embedded, None)] if embedded else youtube_candidates(url, concert):
        try:
            with yt_dlp.YoutubeDL(ytdlp_options(format="bestaudio[ext=m4a]/bestaudio/best")) as ydl:
                info = ydl.extract_info(embedded or f"https://www.youtube.com/watch?v={vid}", download=False)
        except yt_dlp.utils.DownloadError as e:
            raise youtube.explain(e) from None
        if embedded or youtube.date_fits(info.get("upload_date"), concert["date"], exact):
            if not embedded:
                _youtube_ids[url] = vid
            return {"file": info["url"], "duration": float(info.get("duration") or 0),
                    "headers": info.get("http_headers")}
    raise RuntimeError(NOT_THIS_DATE)


class Cancelled(Exception):
    pass


class Job:
    """One download. Runs in a worker thread; talks to the UI via callbacks."""

    def __init__(self, url, fmt: Format, out_dir, log, progress, concert=None):
        self.sound = "copy"  # audio codec for ffmpeg
        self.concert = concert or youtube.concert_from_url(url)  # {"artist", "date", "teaser"}
        self.url, self.fmt, self.out_dir = url, fmt, out_dir
        self.log, self.progress = log, progress
        self.proc = None
        self.cancelled = False

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            self.proc.kill()

    def resolve(self, html):
        return resolve(html, self.fmt)

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancelled:
                raise Cancelled()
            time.sleep(0.2)

    def run(self):
        self.log("Reading the NPR page …")
        entry = None
        try:
            html = fetch(self.url)
        except urllib.error.HTTPError as e:
            if e.code not in REFUSED:
                raise
            self.log(f"NPR's website does not let apps open this page (HTTP {e.code}) – "
                     "looking for the original file …")
            found = listed_media(self.url, self.fmt)
            if found:
                entry = found[0]
            else:
                found = archived_page(self.url, self.fmt, self.log, self._sleep)
            if not found or (self.fmt.video and found[1]["kind"] == "mp3"):
                self.log("NPR's own file was not found – using NPR Music's YouTube channel "
                         "(lower sound quality) …")
                return self.run_youtube()
            html, src, item = "" if entry else found[0], *found[1:]
        else:
            src, item = self.resolve(html)
        if src and src["kind"] == "mp3" and self.fmt.video:
            yt = youtube_url(html)
            if yt:
                self.log("NPR only has audio for this concert – getting the video from YouTube …")
                return self.run_ytdlp(html, yt)
            raise RuntimeError("NPR only offers audio for this concert (no video). "
                               "Choose audio instead.")
        if not src:
            yt = youtube_url(html)
            self.log("No NPR player on this page – trying the fallback (yt-dlp) …")
            return self.run_ytdlp(html, yt or self.url)

        full_title = (entry or {}).get("title") or page_title(html) or (item or {}).get("title") or "Tiny Desk Concert"
        try:
            meta = (listed_meta(entry, self.url, self.concert, item) if entry
                    else collect_meta(html, self.url, full_title, item))
        except Exception as e:
            meta = None
            self.log(f"Note: could not read concert details ({e}).")

        src, ext = usable_source(src, item, self.fmt, self.log, (entry or {}).get("kbps"))
        self.sound = src.get("sound", "copy")
        duration = src["duration"]
        out = os.path.join(self.out_dir, safe_filename(full_title) + src["suffix"] + ext)
        if os.path.exists(out):
            self.log(f"Already downloaded:\n  {out}")
            self.progress(100, None)
            return out

        size = src["filesize"]
        need = size if self.fmt.video else size * 0.05
        free = shutil.disk_usage(self.out_dir).free
        if need and free < need * 1.1:
            raise RuntimeError(f"Not enough disk space: about {need / 1e9:.1f} GB needed, "
                               f"{free / 1e9:.1f} GB free.")

        self.log(f"Concert:  {full_title}")
        if duration:
            self.log(f"Length:   {int(duration // 60)}:{int(duration % 60):02d} min")
        self.log(f"Source:   {src['label']}" + (f", {size / 1e9:.2f} GB" if size else ""))
        if not self.fmt.video and src["passthrough"]:
            self.log("The whole original file is streamed to extract its audio – "
                     + ("this can take an hour or more." if size > 8e9 else "this takes a few minutes."))

        tmp = out + ".part" + ext
        attempts = 3
        for attempt in range(1, attempts + 1):
            self.log("Downloading …" if attempt == 1 else f"Retrying (attempt {attempt} of {attempts}) …")
            rc, got, err = self._ffmpeg(src["file"], tmp, duration)
            if self.cancelled:
                _remove(tmp)
                raise Cancelled()
            # ffmpeg may treat a dropped connection as end of file: never trust rc alone
            complete = rc == 0 and (not duration or got >= duration - 3)
            if complete:
                break
            _remove(tmp)
            if rc != 0:
                reason = err.strip()[-500:] or f"ffmpeg exit code {rc}"
            else:
                reason = (f"connection dropped after {int(got // 60)}:{int(got % 60):02d} "
                          f"of {int(duration // 60)}:{int(duration % 60):02d}")
            self.log(f"Download incomplete: {reason}")
            if attempt == attempts:
                raise RuntimeError("The download kept getting interrupted. "
                                   "Please check the internet connection and try again.")
            self.progress(0, None)
        self.progress(100, None)
        if meta:
            self.log("Adding artist, title, date and cover …")
            meta.update(genres((self.concert or {}).get("artist") or meta.get("artist")))
            write_tags(tmp, meta, self.log, video=self.fmt.video)
        os.replace(tmp, out)  # last: tagging moves data inside the file, so closing the app now would damage it
        return out

    def _ffmpeg(self, url, tmp, duration):
        """Copy streams from url into tmp. Returns (exit code, seconds written, stderr)."""
        maps = ["-map", "0:v:0", "-map", "0:a:0"] if self.fmt.video else ["-map", "0:a:0", "-vn"]
        cmd = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostats", "-y",
               "-progress", "pipe:1",
               # resume (HTTP range request) when the server drops the connection
               "-reconnect", "1", "-reconnect_streamed", "1",
               "-reconnect_on_network_error", "1", "-reconnect_delay_max", "30",
               "-rw_timeout", "60000000",
               "-i", url, *maps, "-c", "copy", "-c:a", self.sound,
               *(["-movflags", "+faststart"] if tmp.endswith((".m4a", ".mp4")) else []), tmp]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, creationflags=NO_WINDOW)
        err_lines = []
        t = threading.Thread(target=lambda: err_lines.extend(self.proc.stderr), daemon=True)
        t.start()
        start = time.monotonic()
        got = 0.0
        for line in self.proc.stdout:
            if line.startswith("out_time_us="):
                try:
                    got = max(got, int(line.split("=")[1]) / 1e6)
                except ValueError:
                    continue
                if duration:
                    pct = min(99.9, got / duration * 100)
                    elapsed = time.monotonic() - start
                    self.progress(pct, elapsed / pct * (100 - pct) if pct > 1 else None)
        rc = self.proc.wait()
        t.join(timeout=5)
        return rc, got, "".join(err_lines)

    def existing(self, stem):
        """An earlier download of this concert under that name, whatever its audio type."""
        for ext in (".mp4",) if self.fmt.video else (".m4a", ".flac", ".opus", ".mp3", ".ogg", ".aac"):
            path = os.path.join(self.out_dir, stem + ext)
            if os.path.exists(path):
                self.log(f"Already downloaded:\n  {path}")
                self.progress(100, None)
                return path
        return None

    def run_youtube(self):
        """The concert's video on NPR Music's YouTube channel, if name and date fit."""
        candidates = youtube_candidates(self.url, self.concert)
        done = self.existing(safe_filename(full_title_of(self.concert["artist"])))
        if done:
            return done
        for vid, exact in candidates:
            if self.cancelled:
                raise Cancelled()
            path = self.run_ytdlp("", f"https://www.youtube.com/watch?v={vid}", date_filter(self.concert, exact))
            if path:
                _youtube_ids[self.url] = vid
                return path
        raise RuntimeError(NOT_THIS_DATE)

    def run_ytdlp(self, html, target=None, match=None):
        """Download with yt-dlp. With `match`, None means the video was skipped by it."""
        import yt_dlp

        def hook(d):
            if self.cancelled:
                raise Cancelled()
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total:
                    self.progress(min(99.9, d.get("downloaded_bytes", 0) / total * 100), d.get("eta"))

        title = full_title_of(self.concert["artist"]) if match else page_title(html)
        # unfinished files stay in this folder, which is always removed
        work = tempfile.mkdtemp(prefix=".tdc-", dir=self.out_dir)
        opts = ytdlp_options(
            outtmpl=(safe_filename(title).replace("%", "%%") if title else "%(title)s") + ".%(ext)s",
            paths={"home": self.out_dir, "temp": work},
            ffmpeg_location=ffmpeg(),
            progress_hooks=[hook],
            windowsfilenames=True,
            retries=5, fragment_retries=5,
            postprocessors=[{"key": "FFmpegMetadata", "add_metadata": False, "add_chapters": True,
                             "add_infojson": False}],
        )
        if match:
            opts["match_filter"] = match
        if self.fmt.video:
            height = {"video1080": 1080, "video720": 720}.get(self.fmt.key)
            opts["format"] = f"bv*[height<={height}]+ba/b" if height else "bv*+ba/b"
            opts["merge_output_format"] = "mp4"
        else:
            opts["format"] = "bestaudio/best"
            opts["postprocessors"].insert(0, {"key": "FFmpegExtractAudio", "preferredcodec": "best"})
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target or self.url, download=True)
        except yt_dlp.utils.DownloadError as e:
            if self.cancelled:
                raise Cancelled()
            raise youtube.explain(e) from None
        finally:
            shutil.rmtree(work, ignore_errors=True)
        downloads = info.get("requested_downloads")
        if match and not downloads:
            return None
        path = (downloads or [{}])[0].get("filepath")
        self.progress(100, None)
        if path:
            try:
                if match:
                    q = info.get("height") if self.fmt.video else None
                    self.log("Source:   YouTube, NPR Music channel" + (f", {q}p" if q else ""))
                    meta = youtube_meta(info, self.url, self.concert)
                else:
                    meta = collect_meta(html, self.url, page_title(html) or info.get("title", ""), None)
                    for k, v in parse_details(info.get("description") or "").items():
                        meta[k] = meta.get(k) or v
                meta.update(genres((self.concert or {}).get("artist") or meta.get("artist")))
                write_tags(path, meta, self.log, video=self.fmt.video)
            except Exception as e:
                self.log(f"Note: the file is fine, but tags could not be added ({e}).")
        return path or self.out_dir


# ======================================================================= settings
def settings_path():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "NPR Tiny Desk Downloader", "settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(data):
    try:
        os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
        with open(settings_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def data_path(name):
    return os.path.join(os.path.dirname(settings_path()), name)


def load_json(name, default):
    try:
        with open(data_path(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name, data):
    try:
        os.makedirs(os.path.dirname(data_path(name)), exist_ok=True)
        tmp = data_path(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, data_path(name))
    except Exception:
        pass


class History:
    """Remembers which concert was saved where: {url: {format_key: path}}."""

    def __init__(self):
        self.data = load_json("history.json", {})

    def add(self, url, fmt_key, path):
        self.data.setdefault(url, {})[fmt_key] = path
        save_json("history.json", self.data)

    def saved(self, url):
        """Format keys of this concert whose files still exist."""
        return {k for k, p in self.data.get(url, {}).items() if p and os.path.exists(p)}
