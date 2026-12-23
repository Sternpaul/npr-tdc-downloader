<div align="center">

<img src="assets/icon.png" width="96" alt="">

# NPR Tiny Desk Downloader

**Save NPR Tiny Desk concerts as audio or video – in the best quality NPR actually has.**
One click, no installation, Windows 10/11.

[![Latest release](https://img.shields.io/github/v/release/Sternpaul/npr-tdc-downloader?label=download&sort=semver)](https://github.com/Sternpaul/npr-tdc-downloader/releases/latest)
[![Build](https://github.com/Sternpaul/npr-tdc-downloader/actions/workflows/release.yml/badge.svg)](https://github.com/Sternpaul/npr-tdc-downloader/actions/workflows/release.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

<img src="assets/screenshot.png" width="620" alt="Screenshot of NPR Tiny Desk Downloader">

</div>

## Why?

The audio you get from the NPR website's player or from `yt-dlp` is a
re-encoded copy at **~112 kbps**. NPR's video player also keeps the **original
upload** around – and its audio track is **~320 kbps AAC at 48 kHz**, roughly
three times the bitrate. This app fetches exactly that file and copies the
streams **without re-encoding**, so nothing is lost.

| | Audio | Video |
|---|---|---|
| NPR website / yt-dlp `bestaudio` | AAC 112 kbps, 44.1 kHz | up to 1080p, 3.5 Mbit/s |
| **This app – original quality** | **AAC ~320 kbps, 48 kHz** | **1080p, ~15 Mbit/s** (the studio upload) |

## Features

- **The whole Tiny Desk catalogue built in** – every concert since 2008 (~1,850), searchable
  by artist or description, filterable by year. Select one or many and click
  **Download best audio** or **Download best video**; they are queued and saved one after another.
  New concerts are picked up automatically.
- **Listen first**: play any concert in the app before you download it, with a waveform to find the songs. Choose **Direct to DAC** to hear NPR's original file,
  sent to your sound device unchanged at its own sample rate (WASAPI exclusive mode), or your DAC's own **ASIO** driver.
- **Queue** you can reorder, pause and retry; unfinished downloads survive a restart.
- **Or paste a link** to any concert page.
- **Audio** (`.m4a`) or **video** (`.mp4`, always with its audio): original quality, or smaller 1080p / 720p versions.
- **"Saved" column** shows which concerts you already have; tick *Not saved yet* to hide them.
- **Tagged files**: artist, title, date, album *NPR Tiny Desk Concerts*, the cover picture,
  description, set list and musicians – they show up nicely in any music player. If tagging fails, the download is still kept.
- **Progress bar with time left**, cancel at any time (no half-finished files left behind).
- Skips concerts you already have, checks free disk space before big downloads.
- **Updates itself**: tells you about a new version and installs it with one click (checksum-verified).
- Light and dark mode (follows Windows), remembers your format and folder.
- **Everything is inside one `.exe`** – Python, FFmpeg and all libraries. Nothing to install.
- Works for older concerts too (see [sources by era](#older-concerts)).

## Download & use

1. Download **`NPR-TDC-Downloader.exe`** from the
   [latest release](https://github.com/Sternpaul/npr-tdc-downloader/releases/latest).
2. Put it in the folder where your concerts should go (e.g. `Music\Tiny Desk`) and double-click it.
3. In the **Catalogue** tab, search for an artist (or scroll), select one or more concerts
   (Ctrl/Shift + click), and click **Download best audio** or **Download best video**.
4. Or use **Paste a link**: copy a concert's address from your browser – the app pastes it
   for you – pick a format and click **Download**.

Files are saved next to the `.exe` unless you pick another folder with **Change…**.

> [!NOTE]
> **"Windows protected your PC"** – the first time you start it, Windows SmartScreen
> warns about apps that are not code-signed. Click **More info → Run anyway**.
> Each release lists the SHA-256 checksum of the exe if you want to verify your download.

> [!TIP]
> **Why does an audio download take a few minutes?** The original audio only exists
> inside the original video file (~2 GB for a 20-minute concert). The app streams that
> file and keeps only the sound. Speed depends on your internet connection.

### Formats

| Format | File | Typical size (20 min) | Notes |
|---|---|---|---|
| Audio · original quality | `.m4a`, rarely `.flac` | ~45 MB | best audio; download time ≈ original video |
| Video · original quality | `.mp4` | ~2 GB | the unmodified studio upload |
| Video · 1080p compressed | `.mp4` | ~500 MB | NPR's web version, 112 kbps audio |
| Video · 720p compressed | `.mp4` | ~300 MB | NPR's web version, 112 kbps audio |

### Command line

The exe also accepts a link, which fills it in and starts right away:

```bat
NPR-TDC-Downloader.exe "https://www.npr.org/2026/11/02/g-s1-148929/jungle-tiny-desk-concert" --format video
```

`--format` is one of `audio` (default), `video`, `video1080`, `video720`.

## How it works

1. Reads the NPR page and finds the embedded **JW Player** media ID
   (e.g. `cdn.jwplayer.com/manifests/PlKLO4B7.m3u8`), the title and the publish date.
2. Asks the public JW Player API (`cdn.jwplayer.com/v2/media/<id>`) for all renditions.
   Besides the usual 180p–1080p MP4s and HLS stream, it lists a **`Passthrough`** source:
   the originally uploaded file.
3. Runs `ffmpeg -c copy` on that source to remux the audio (or audio + video) into
   `.m4a` / `.mp4` – no re-encoding, so no quality loss.
4. Writes MP4 tags and cover art with [mutagen](https://github.com/quodlibet/mutagen).

### Older concerts

NPR's website refuses to show most concert pages from before mid-2024 to apps (HTTP 403), but the media
files behind them are still available. Their addresses were collected once from the
[Internet Archive](https://web.archive.org/)'s copies of the pages and are kept in
[`assets/media.json`](assets/media.json): **1,538 of 1,577** blocked concerts. The app reads that list from GitHub,
so these concerts come from NPR's own servers in the best quality NPR has.

For the other 39, the app looks at the Internet Archive itself and then at
[NPR Music's YouTube channel](https://www.youtube.com/@nprmusic) through [yt-dlp](https://github.com/yt-dlp/yt-dlp)
(audio about 130 kbps, `.opus`). It only accepts a video if the artist's name and the upload date fit the
concert; otherwise it says so and downloads nothing.

How good the sound is depends on what NPR kept. The **Sound** column in the catalogue shows it for each concert
(measured from the files; new concerts are added weekly). By year:

| Year | Sound of NPR's own file |
|---|---|
| 2008 – 2009 | three quarters lossless or 317 kbps, the rest mostly about 130 kbps |
| 2010 | a third lossless, the rest about 130 kbps |
| 2011 – 2014 | almost always about 95 – 130 kbps |
| 2015 | two thirds 250 kbps or better, the rest about 130 – 190 kbps |
| 2016 – 2017 | 317 kbps |
| 2018 | 60 % 317 kbps, the rest about 112 – 130 kbps |
| 2019 – today | 317 kbps |

48 concerts exist as raw studio files with uncompressed sound. Their audio is saved as lossless `.flac`. For video
the app takes NPR's largest normal MP4, because most players cannot open the raw file; four of them have a normal picture, which
is kept as it is, with lossless FLAC sound inside the `.mp4`.

In all other cases audio and video are copied as-is (no re-encoding), so the result is exactly what NPR stores.

### The catalogue

The list comes from NPR's archive pages
(`npr.org/series/tiny-desk-concerts/archive?date=MM-DD-YYYY`, 15 concerts per page, newest first).
The app ships with the full list (`assets/catalogue-seed.json`), so it is there instantly on first
start. It is only used if you have no saved list yet; an update never replaces yours. After that, the app checks for new concerts on
every start and when you click **Refresh** and writes the result to the log, e.g.
*Catalogue updated: 2 new concerts – Fat Joe (2026-11-05), Jungle (2026-11-02).*

Each check first merges the list kept in this repository, then reads NPR's public RSS feed
(`feeds.npr.org/92071316/rss.xml`, the 10 newest concerts) for anything newer. A weekly GitHub action
(`.github/workflows/catalogue.yml`) adds new concerts to the repository's list, so nothing is lost if
you don't open the app for months. If there is still a gap, the app tries NPR's archive pages. NPR may
refuse those (HTTP 403); the log then says which dates may be incomplete.

**Genres** in the file tags come from [MusicBrainz](https://musicbrainz.org) and are kept in
[`assets/artists.json`](assets/artists.json): 1,165 of 1,697 artists. If several MusicBrainz artists share a name, the right one was picked by comparing
them with NPR's description of the concert, or left out if unclear, because no genre is better than a wrong one. Artists without
genres are tagged "Live". The weekly action adds new artists, but only if their name is unique.

The **Saved** column comes from the app's download history: every finished download is recorded
with its file path, and a concert counts as saved while that file still exists. Files from
other tools, or ones you moved or renamed, are not recognised. The catalogue, your settings,
the queue and the download history live in `%APPDATA%\NPR Tiny Desk Downloader\`. FFmpeg is unpacked once to
`%LOCALAPPDATA%\NPR Tiny Desk Downloader\`, so that the app opens faster.

## Build it yourself

Requirements: Windows, Python 3.12+, and an `ffmpeg.exe`.

```bash
git clone https://github.com/Sternpaul/npr-tdc-downloader.git
cd npr-tdc-downloader
pip install -r requirements.txt
python -m unittest discover -s tests       # offline tests
python src/npr_tdc_downloader.py           # run from source (uses ffmpeg from PATH)
python build.py --ffmpeg C:\path\to\ffmpeg.exe --catalogue   # -> dist/NPR-TDC-Downloader.exe
```

`build.py` looks for `ffmpeg.exe` in `./ffmpeg/` or on `PATH` if `--ffmpeg` is not given.
The list in `assets/catalogue-seed.json` is always bundled; `--catalogue` first adds concerts published since
(optional; commit the changed file to keep them).

Code layout: `src/tdc/core.py` (finding sources, downloading, tagging),
`src/tdc/youtube.py` (finding older concerts), `src/tdc/details.py` (set list and musicians),
`src/tdc/catalogue.py` (RSS feed and archive scan), `src/tdc/jobqueue.py` (download queue),
`src/tdc/player.py` (preview), `src/tdc/direct.py` and `src/tdc/asio.py` (sound straight to the DAC),
`src/tdc/waveform.py` (waveform), `src/tdc/updater.py` (updates), `src/tdc/ffmpeg.py` (unpacks FFmpeg once),
`src/tdc/gui.py` (window),
`src/npr_tdc_downloader.py` (entry point).
The icon is generated by `tools/make_icon.py`, the start picture by `tools/make_splash.py`.

## Releases

Releases are built by GitHub Actions ([`release.yml`](.github/workflows/release.yml)).
First describe the changes in [`CHANGELOG.md`](CHANGELOG.md) under `## 1.2.0` and commit; that section
becomes the release description (without one, the commit titles are listed). Then push the tag:

```bash
git tag v1.2.0
git push origin v1.2.0
```

The workflow runs the tests, downloads the newest stable LGPL FFmpeg build from
[BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds) (checksum-verified),
adds new concerts to the bundled catalogue, builds the exe with version info, checks that it starts, scans it with
[VirusTotal](https://www.virustotal.com/) (repository secret `VT_API_KEY`; optional, the result is linked in the release), and publishes a release with
the exe, its SHA-256 checksum and the FFmpeg license. Tags with a `-` (e.g. `v1.1.0-beta.1`)
become pre-releases. Running the workflow manually builds a test exe as an artifact only.

## Disclaimer

This project is not affiliated with, endorsed by, or connected to NPR. Tiny Desk
concerts are © NPR and the performing artists. Use this tool only to save concerts for
your own personal listening, and respect NPR's
[terms of use](https://www.npr.org/about-npr/179876898/terms-of-use). Do not
redistribute downloaded recordings.

## License

[MIT](LICENSE) for the code in this repository. The release exe bundles third-party
software under its own licenses – see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
