# Changelog

The section of a version becomes the "What's new" text of its GitHub release
(see `tools/release_notes.py`). Add it before pushing the tag.

## 2.4.0

- **Play through your DAC's own driver (ASIO).** If the maker's driver is installed, it is listed in the new sound menu next to
  the player, and Windows' sound system is bypassed completely.
- Direct to DAC: 24-bit sound for devices that take it in 32-bit slots now leaves the spare bits empty, as other players do.
- Skipping can no longer fall back to normal Windows sound because the device was still busy.
- The log says which device the sound goes to, in which format, and whether the Windows volume changes it.

## 2.3.0

- **The player shows the waveform of the whole concert**, so you can see where songs start and end. Click anywhere to skip
  there; pointing at it shows the time. Newer concerts take a few seconds. Concerts that NPR only has as a video, mostly from
  before 2019, fill in from left to right within about a minute or two.

## 2.2.0

- **Direct to DAC:** a new switch next to the player. It plays NPR's original file instead of a small preview, and sends it to
  your sound device at its own sample rate, without Windows converting it. The player shows what is sent, e.g. "48 kHz, 24 bit".
  Turn your amplifier down first, because the Windows volume may have no effect. Other programs are silent meanwhile.
- Skipping also works for older concerts whose length NPR does not state.
- Built differently to avoid false virus alarms: Microsoft Defender could mistake 2.1.4 for a trojan.

## 2.1.4

- Skipping to another place while listening works. It always jumped back to the beginning.
- Much smoother on big screens: a window filling a 4K screen is drawn about four times faster, so it no longer shows black areas for over a second.

## 2.1.3

- Closing the app at the very end of a download can no longer leave a damaged file that looks finished.

## 2.1.2

- Four older concerts (Lightning Dust, Adam Arcuragi, The Low Anthem, Wye Oak) keep their original picture and lossless FLAC
  sound when you download the video, instead of a smaller web version.
- Raw studio files are also recognised if NPR's server answers slowly.
- Concerts with unusual letters in their link (Yeиdry) can be opened.

## 2.1.1

- **New Sound column in the catalogue:** see how good NPR's own sound is before you download, e.g. "317 kbps",
  "128 kbps" or "Lossless". Click the heading to sort by it. New concerts are measured every week.
- **48 more concerts can be saved**, mostly from 2008 to 2010. NPR's originals of these are raw studio files, which the app could
  not save before. You now get their sound as lossless FLAC, and the video as NPR's best normal MP4.

## 2.1.0

- **Older concerts in NPR's own quality again.** NPR blocks apps on its older pages, but not the files
  behind them. The app now finds those files through the Internet Archive's copies of the pages. Sound
  is often about 320 kbps, compared to about 130 kbps from YouTube.
- YouTube is only used if NPR's own file cannot be found. The log tells you which source was used.
- The locations of these files and the genres of all artists (from MusicBrainz) are being collected on
  GitHub over the next days. The app uses them as soon as they are there, without an update: older
  concerts then start faster, and new downloads get a real genre instead of "Live".
- Already saved an older concert from YouTube? If NPR's own file sounds clearly better, the app marks the
  concert with ↑ in the Saved column and offers **Get better sound**. Your old file is kept.

## 2.0.0

**New**

- **Older concerts work again.** NPR's website now refuses to show most concerts from before mid-2024
  to apps. The app gets those from NPR Music's own YouTube channel instead, and only if artist and
  date match, so you never get a different concert by the same artist.
- **Listen before you download:** select a concert and click **Listen** (or double-click it). You can
  pause and jump to any point.
- **Queue tab:** see what is waiting, move a concert to the front, remove single ones, pause, and retry
  failed downloads. Unfinished downloads are still there after a restart.
- **Updates inside the app:** it tells you about a new version and installs it with one click.
- **More information in your files:** description, set list and musicians with their instruments. Files
  from YouTube also get chapters for the songs, if the video has them.

**Better**

- The app opens faster, and shows a small "Starting" window right away.
- No more black flash when you bring the window back from the taskbar.

**Good to know**

- Concerts from YouTube have YouTube's sound quality (about 130 kbps), not NPR's original. Their audio
  files usually end in `.opus`.
- To open faster, the app now keeps FFmpeg (about 130 MB) in
  `%LOCALAPPDATA%\NPR Tiny Desk Downloader`. You can delete that folder at any time.
- This update still has to be downloaded by hand. From now on, the app can update itself.

## 1.1.3

- New concerts are found again: NPR now blocks automated access to its archive pages, so the app
  reads NPR's RSS feed instead.
- The catalogue is also kept up to date on GitHub every week, so you don't miss concerts if you
  rarely open the app.
- The full catalogue is built in and there on first start. A list you already have is never replaced.
- The log tells you when concerts may be missing from the catalogue.

## 1.1.2

- Sharper icon in the taskbar and title bar, at every display scaling.

## 1.1.1

- The app checks for new concerts on every start and lists what it found in the log.
- The catalogue shows when it was last checked.

## 1.1.0

- New **Catalogue** tab with every concert since 2008: search, filter by year, sort, and see what
  you have already saved.
- Select several concerts and download them one after another.
- Older concerts work too, including pages that only have an MP3 or a YouTube video.
- MP3 files get artist, title, date and cover.

## 1.0.1

- Fixed the automatic build of the exe. No changes to the app itself.

## 1.0.0

- First release: save Tiny Desk concerts as audio or video in original quality, with tags and cover.
