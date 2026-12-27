# YouTube Downloader

Simple desktop GUI for downloading YouTube videos as **MP4** or **MP3** in all available qualities — defaulting to the highest quality provided.

- **MP4 (video)**: lists every quality available on the video (4K/2160p, 1440p, 1080p, 720p, 480p, 360p, 240p, 144p, including 60fps and HDR when offered), with **Best available** selected by default.
- **MP3 (audio)**: extracts audio to MP3 at 320, 256, 192, 128, 96, or 64 kbps, defaulting to **Best available (320 kbps)**.
- **Playlists & queues**: paste a single video, Shorts link, `youtu.be` link, YouTube Music link, or playlist URL to queue and batch download.

## Requirements

- **Python 3.11 or newer** (required by current `yt-dlp`)
- **Tkinter** (included with standard Windows/python.org installers)

FFmpeg and the JavaScript runtime (`deno`) required by modern `yt-dlp` are installed automatically via `requirements.txt` — no separate system setup needed. On first run, if FFmpeg is not already on your `PATH`, `static-ffmpeg` downloads it automatically.

## Run

### Windows

```powershell
pip install -r requirements.txt
python app.py
```

Or double-click `YouTube Downloader.pyw` to open it without a console window.

### macOS

Install Python 3.11+ with Tk support (if using Homebrew Python, run `brew install python-tk`), then from this folder run:

```zsh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Double-click `Run on Mac.command` to start the app. The launcher opens Terminal while the app runs; it automatically uses `.venv` if present or falls back to `python3`. You can also run `python3 app.py` directly from Terminal. On macOS, **⌘L** focuses the URL bar and **⌘A** selects all queued videos.

## Using it

- Paste a YouTube URL (or click **Paste**) and press **Enter** or click **Add**.
  - Watch URLs with `&list=` are treated as a single video so YouTube Mixes don't accidentally queue dozens of tracks. Paste a `/playlist?list=...` URL to add an entire playlist.
- Select a video in the list to preview its thumbnail, channel, duration, and available qualities.
- Choose **MP4 (video)** or **MP3 (audio)**, pick a quality (defaults to the highest available), choose **All videos** or **Selected only**, and verify the **Save to** folder (defaults to `Downloads`).
- Click **Download** to save the files. You can click **Cancel** at any time during a fetch or download.
- **Double-click** a queued item (or click **Open on YouTube**) to open it in your browser. Press **Delete** / **Backspace** to remove selected items.
- Existing files are never overwritten. New files get a ` (2)` suffix instead.

## Quality notes

- For **MP4**, 1080p and below prefer H.264 (`avc1`) + AAC (`m4a`) for smooth compatibility with QuickTime and Windows media players. Higher resolutions (1440p, 4K, 8K) and HDR select the best available VP9/AV1 stream and merge it with the best audio into `.mp4`.
- For **MP3**, the highest-quality audio stream is downloaded and converted with `libmp3lame` (320 kbps default), embedding basic metadata.

## Updating `yt-dlp`

YouTube changes periodically, so if downloads stop working or return fewer formats, update `yt-dlp`:

```bash
pip install -U "yt-dlp[default]"
```
