# YouTube Downloader

Simple desktop GUI for downloading YouTube videos as **MP4** or **MP3** — automatically using the highest available quality.

- **MP4 (video)**: automatically downloads the highest resolution available on the video (4K/2160p, 1440p, 1080p, etc., including 60fps and HDR when offered).
- **MP3 (audio)**: automatically downloads the best audio stream and converts it to **320 kbps MP3**.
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

- Paste a YouTube URL (or click **Paste**), toggle **MP3** or **MP4**, and press **Enter** or click **Add / Convert**.
  - Watch URLs with `&list=` are treated as a single video so YouTube Mixes don't accidentally queue dozens of tracks. Paste a `/playlist?list=...` URL to add an entire playlist.
- Once loaded, the preview card shows the video's thumbnail, channel, duration, and the detected highest quality that will be downloaded automatically.
- Verify the **Save to** folder (defaults to `Downloads`) and click **Download MP4** / **Download MP3**. You can click **Cancel** at any time during a fetch or download.
- For playlists or multiple queued videos, choose **All videos** or **Selected only**.
- **Double-click** a queued item (or click **Open on YouTube**) to open it in your browser. Press **Delete** / **Backspace** to remove selected items.
- Existing files are never overwritten. New files get a ` (2)` suffix instead.

## Quality notes

- For **MP4**, the highest available video stream is merged with the best audio stream into `.mp4` (preferring H.264 + AAC at 1080p and below, and AV1/VP9 for 1440p, 4K, 8K, and HDR).
- For **MP3**, the highest-quality audio stream is downloaded and converted with `libmp3lame` at 320 kbps, embedding basic metadata.

## Updating `yt-dlp`

YouTube changes periodically, so if downloads stop working or return fewer formats, update `yt-dlp`:

```bash
pip install -U "yt-dlp[default]"
```
