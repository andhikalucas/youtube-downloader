"""YouTube metadata fetching, format selection, and MP4/MP3 download backend."""
from __future__ import annotations

from dataclasses import dataclass
import io
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from typing import Callable

from PIL import Image, ImageOps
import yt_dlp

ALLOWED_YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
})

ALLOWED_THUMB_HOSTS = frozenset({
    "i.ytimg.com",
    "i9.ytimg.com",
    "img.youtube.com",
    "yt3.ggpht.com",
    "lh3.googleusercontent.com",
})

STANDARD_RESOLUTIONS = (2160, 1440, 1080, 720, 480, 360, 240, 144)
MP3_BITRATES = (
    (320, "320 kbps"),
    (256, "256 kbps (High)"),
    (192, "192 kbps (Standard)"),
    (128, "128 kbps (Compact)"),
    (96, "96 kbps"),
    (64, "64 kbps (Smallest)"),
)

RES_TAGS = {
    4320: "8K",
    2160: "4K",
    1440: "2K",
    1080: "Full HD",
    720: "HD",
}

WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

MAX_THUMB_BYTES = 5 * 1024 * 1024
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class DownloadCancelled(Exception):
    """Raised when the user cancels a metadata fetch or download."""


@dataclass(frozen=True)
class VideoQuality:
    key: tuple[int, int, bool]
    label: str
    short_label: str
    height: int
    fps: int
    hdr: bool
    format_id: str
    has_audio: bool
    vcodec: str
    approx_bytes: int | None


@dataclass(frozen=True)
class AudioStream:
    format_id: str
    abr: float
    acodec: str
    ext: str
    approx_bytes: int | None


@dataclass(frozen=True)
class VideoInfo:
    video_id: str
    url: str
    title: str
    channel: str
    duration: int | None
    thumbnail_url: str | None
    video_qualities: list[VideoQuality]
    audio_streams: list[AudioStream]
    best_audio_kbps: int | None

    @property
    def best_quality_label(self) -> str:
        if self.video_qualities:
            return self.video_qualities[0].short_label
        if self.best_audio_kbps:
            return f"Audio ({self.best_audio_kbps} kbps)"
        return "Available"


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text).strip()


def _format_size(num_bytes: int | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return ""
    value = float(num_bytes)
    for unit in ("B", "KB", "MB"):
        if value < 1024:
            return f"~{value:.0f} {unit}" if unit == "B" else f"~{value:.1f} {unit}"
        value /= 1024
    return f"~{value:.2f} GB"


def _resolution_short_label(height: int, fps: int = 0, hdr: bool = False) -> str:
    tag = RES_TAGS.get(height)
    label = f"{height}p ({tag})" if tag else f"{height}p"
    parts = [label]
    if fps >= 45:
        parts.append(f"{fps}fps")
    if hdr:
        parts.append("HDR")
    return " · ".join(parts)


def normalize_url(raw: str) -> str:
    """Validate and normalize a YouTube URL, rejecting non-YouTube or unsafe input."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("Please enter a YouTube URL.")
    if text.startswith("-"):
        raise ValueError("Invalid URL: cannot start with '-'.")

    candidate = text
    if "://" not in candidate:
        host_part = candidate.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].lower()
        if host_part in ALLOWED_YOUTUBE_HOSTS:
            candidate = "https://" + candidate
        else:
            raise ValueError("Please enter a valid YouTube link (youtube.com or youtu.be).")

    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http:// and https:// YouTube links are supported.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_YOUTUBE_HOSTS:
        raise ValueError("Only YouTube links (youtube.com, music.youtube.com, or youtu.be) are supported.")
    if not parsed.path or parsed.path == "/":
        if not parsed.query:
            raise ValueError("Please paste a link to a YouTube video or playlist.")
    return urllib.parse.urlunsplit((parsed.scheme.lower(), parsed.netloc, parsed.path, parsed.query, ""))


def is_playlist_url(url: str) -> bool:
    """Return True only for explicit /playlist?list=... URLs (not watch?v=...&list=...)."""
    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qs(parsed.query)
    path = parsed.path.rstrip("/")
    return path == "/playlist" and bool(query.get("list")) and not query.get("v")


def find_js_runtimes() -> dict[str, dict]:
    """Locate available JavaScript runtimes for yt-dlp's YouTube challenge solver."""
    runtimes: dict[str, dict] = {}

    deno_path = None
    try:
        import deno  # type: ignore[import-untyped]
        deno_path = deno.find_deno_bin()
    except Exception:
        deno_path = None

    if not deno_path:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        for name in ("deno.exe", "deno"):
            candidate = os.path.join(exe_dir, name)
            if os.path.isfile(candidate):
                deno_path = candidate
                break

    if not deno_path:
        deno_path = shutil.which("deno")

    if deno_path and os.path.isfile(deno_path):
        runtimes["deno"] = {"path": deno_path}

    for key, binary in (("node", "node"), ("quickjs", "qjs"), ("bun", "bun")):
        path = shutil.which(binary)
        if path:
            runtimes[key] = {"path": path}

    return runtimes


def ensure_ffmpeg(status_cb: Callable[[str], None] | None = None) -> str | None:
    """Ensure ffmpeg and ffprobe are available, downloading static-ffmpeg on first use if needed."""
    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    if ffmpeg_path and ffprobe_path:
        return os.path.dirname(os.path.abspath(ffmpeg_path))

    if status_cb:
        status_cb("Setting up FFmpeg (first run only)…")

    try:
        import static_ffmpeg  # type: ignore[import-untyped]
        from static_ffmpeg import run as sf_run  # type: ignore[import-untyped]

        ffmpeg_exe, _ffprobe_exe = sf_run.get_or_fetch_platform_executables_else_raise()
        static_ffmpeg.add_paths(weak=True)
        if ffmpeg_exe and os.path.isfile(ffmpeg_exe):
            return os.path.dirname(os.path.abspath(ffmpeg_exe))
    except Exception as ex:
        raise RuntimeError(
            "FFmpeg is required to merge MP4 streams and convert MP3 files, "
            f"and automatic setup failed: {ex}\n\n"
            "Install FFmpeg manually (Windows: winget install Gyan.FFmpeg, "
            "macOS: brew install ffmpeg) and try again."
        ) from ex

    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    if ffmpeg_path and ffprobe_path:
        return os.path.dirname(os.path.abspath(ffmpeg_path))

    raise RuntimeError(
        "FFmpeg and ffprobe could not be found. "
        "Install FFmpeg (Windows: winget install Gyan.FFmpeg, macOS: brew install ffmpeg) and try again."
    )


def _codec_rank_for_mp4(vcodec: str) -> int:
    c = (vcodec or "").lower()
    if c.startswith(("avc1", "avc3", "h264")):
        return 3
    if c.startswith(("av01", "av1")):
        return 2
    if c.startswith(("vp9", "vp09")):
        return 1
    return 0


def _estimate_bytes(fmt: dict, duration: int | None) -> int | None:
    for key in ("filesize", "filesize_approx"):
        val = fmt.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr")
    if isinstance(tbr, (int, float)) and tbr > 0 and duration and duration > 0:
        return int(tbr * 1000 / 8 * duration)
    return None


def _is_valid_thumb_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return (
        parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() in ALLOWED_THUMB_HOSTS
    )


def parse_video_info(raw_info: dict) -> VideoInfo:
    """Convert raw yt-dlp info dict into a clean VideoInfo with grouped qualities."""
    video_id = str(raw_info.get("id") or "")
    url = raw_info.get("webpage_url") or raw_info.get("original_url") or (
        f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
    )
    title = str(raw_info.get("title") or video_id or "Untitled video").strip()
    channel = str(raw_info.get("uploader") or raw_info.get("channel") or "").strip()
    raw_duration = raw_info.get("duration")
    duration = int(round(raw_duration)) if isinstance(raw_duration, (int, float)) and raw_duration >= 0 else None

    thumb_url = raw_info.get("thumbnail")
    if not _is_valid_thumb_url(thumb_url):
        thumb_url = None
        for thumb in reversed(raw_info.get("thumbnails") or []):
            candidate = thumb.get("url") if isinstance(thumb, dict) else None
            if _is_valid_thumb_url(candidate):
                thumb_url = candidate
                break

    formats = raw_info.get("formats") or []
    audio_streams: list[AudioStream] = []
    for f in formats:
        if not isinstance(f, dict) or f.get("has_drm"):
            continue
        ext = str(f.get("ext") or "").lower()
        protocol = str(f.get("protocol") or "").lower()
        if ext == "mhtml" or protocol == "mhtml":
            continue
        vcodec = str(f.get("vcodec") or "none").lower()
        acodec = str(f.get("acodec") or "none").lower()
        if vcodec == "none" and acodec != "none":
            abr = float(f.get("abr") or f.get("tbr") or 0.0)
            audio_streams.append(
                AudioStream(
                    format_id=str(f.get("format_id") or ""),
                    abr=abr,
                    acodec=acodec,
                    ext=ext,
                    approx_bytes=_estimate_bytes(f, duration),
                )
            )

    audio_streams.sort(key=lambda a: (a.abr, 1 if a.ext in ("m4a", "mp4") else 0), reverse=True)
    best_audio_bytes = audio_streams[0].approx_bytes if audio_streams else None
    best_audio_kbps = int(round(audio_streams[0].abr)) if audio_streams and audio_streams[0].abr > 0 else None

    buckets: dict[tuple[int, int, bool], tuple[tuple, VideoQuality]] = {}
    for f in formats:
        if not isinstance(f, dict) or f.get("has_drm"):
            continue
        ext = str(f.get("ext") or "").lower()
        protocol = str(f.get("protocol") or "").lower()
        if ext == "mhtml" or protocol == "mhtml":
            continue
        vcodec = str(f.get("vcodec") or "none")
        acodec = str(f.get("acodec") or "none")
        if vcodec.lower() == "none":
            continue
        fmt_id = str(f.get("format_id") or "").strip()
        if not fmt_id:
            continue

        width = f.get("width")
        height = f.get("height")
        if isinstance(width, (int, float)) and isinstance(height, (int, float)) and width > 0 and height > 0:
            res = int(width if height > width else height)
        elif isinstance(height, (int, float)) and height > 0:
            res = int(height)
        else:
            continue
        if res <= 0:
            continue

        raw_fps = f.get("fps")
        fps = int(round(raw_fps)) if isinstance(raw_fps, (int, float)) and raw_fps > 0 else 0
        fps_tier = 60 if fps >= 45 else 30
        dynamic_range = f.get("dynamic_range")
        hdr = bool(dynamic_range and str(dynamic_range).upper() != "SDR")
        has_audio = acodec.lower() != "none"

        v_bytes = _estimate_bytes(f, duration)
        if has_audio:
            total_bytes = v_bytes
        elif v_bytes and best_audio_bytes:
            total_bytes = v_bytes + best_audio_bytes
        else:
            total_bytes = v_bytes

        key = (res, fps_tier, hdr)
        short_label = _resolution_short_label(res, fps=fps if fps >= 45 else 0, hdr=hdr)
        size_text = _format_size(total_bytes)
        label = f"{short_label} · {size_text}" if size_text else short_label

        # Prefer MP4-compatible codec (H.264 > AV1 > VP9), then higher bitrate/size.
        tbr = float(f.get("tbr") or f.get("vbr") or 0.0)
        score = (
            _codec_rank_for_mp4(vcodec),
            1 if ext == "mp4" else 0,
            1 if has_audio else 0,
            tbr,
            v_bytes or 0,
        )
        candidate = VideoQuality(
            key=key,
            label=label,
            short_label=short_label,
            height=res,
            fps=fps,
            hdr=hdr,
            format_id=fmt_id,
            has_audio=has_audio,
            vcodec=vcodec,
            approx_bytes=total_bytes,
        )
        prev = buckets.get(key)
        if prev is None or score > prev[0]:
            buckets[key] = (score, candidate)

    video_qualities = [entry[1] for entry in buckets.values()]
    video_qualities.sort(key=lambda q: (q.height, q.hdr, 60 if q.fps >= 45 else 30), reverse=True)

    return VideoInfo(
        video_id=video_id,
        url=url,
        title=title,
        channel=channel,
        duration=duration,
        thumbnail_url=thumb_url,
        video_qualities=video_qualities,
        audio_streams=audio_streams,
        best_audio_kbps=best_audio_kbps,
    )


def build_mp4_options(videos: list[VideoInfo]) -> list[tuple[str, dict]]:
    """Build dropdown options for MP4 mode, with highest available quality first."""
    if len(videos) == 1 and videos[0].video_qualities:
        top = videos[0].video_qualities[0]
        opts: list[tuple[str, dict]] = [
            (f"Best available ({top.short_label}) — recommended", {"mode": "best"})
        ]
        for q in videos[0].video_qualities:
            opts.append((
                q.label,
                {
                    "mode": "format",
                    "format_id": q.format_id,
                    "has_audio": q.has_audio,
                    "height": q.height,
                },
            ))
        return opts

    opts = [("Best available (highest quality) — recommended", {"mode": "best"})]
    if videos:
        heights = sorted(
            {q.height for v in videos for q in v.video_qualities if q.height > 0},
            reverse=True,
        )
    else:
        heights = []
    if not heights:
        heights = list(STANDARD_RESOLUTIONS)

    for h in heights:
        opts.append((_resolution_short_label(h), {"mode": "max_height", "height": h}))
    return opts


def build_mp3_options(videos: list[VideoInfo]) -> list[tuple[str, dict]]:
    """Build dropdown options for MP3 mode, defaulting to 320 kbps."""
    if len(videos) == 1 and videos[0].best_audio_kbps:
        first_label = f"Best available (320 kbps · source {videos[0].best_audio_kbps} kbps) — recommended"
    else:
        first_label = "Best available (320 kbps — recommended)"
    opts: list[tuple[str, dict]] = [(first_label, {"mode": "mp3", "kbps": 320})]
    for kbps, label in MP3_BITRATES[1:]:
        opts.append((label, {"mode": "mp3", "kbps": kbps}))
    return opts


def _base_ydl_opts() -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "no_color": True,
    }
    runtimes = find_js_runtimes()
    if runtimes:
        opts["js_runtimes"] = runtimes
    return opts


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise DownloadCancelled("Cancelled.")


def fetch_url(
    url: str,
    progress: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[VideoInfo]:
    """Fetch VideoInfo for a single YouTube video or an explicit playlist URL."""
    clean_url = normalize_url(url)
    _check_cancel(cancel_event)

    if is_playlist_url(clean_url):
        flat_opts = _base_ydl_opts()
        flat_opts["extract_flat"] = "in_playlist"
        with yt_dlp.YoutubeDL(flat_opts) as ydl:
            playlist = ydl.extract_info(clean_url, download=False)
        if not playlist:
            raise ValueError("Could not read playlist information.")
        entries = [e for e in (playlist.get("entries") or []) if isinstance(e, dict)]
        if not entries:
            raise ValueError("No downloadable videos found in this playlist.")

        results: list[VideoInfo] = []
        total = len(entries)
        for i, entry in enumerate(entries, 1):
            _check_cancel(cancel_event)
            entry_id = entry.get("id")
            entry_url = entry.get("url") or (
                f"https://www.youtube.com/watch?v={entry_id}" if entry_id else ""
            )
            if entry_url and "://" not in entry_url:
                entry_url = f"https://www.youtube.com/watch?v={entry_url}"
            if not entry_url:
                continue
            entry_title = str(entry.get("title") or entry_id or f"Video {i}")
            if progress:
                progress(i, total, entry_title)
            try:
                info = _fetch_single_video(entry_url)
                results.append(info)
            except yt_dlp.utils.DownloadError:
                continue
        if not results:
            raise ValueError("No downloadable videos found in this playlist (they may be private or removed).")
        return results

    if progress:
        progress(1, 1, "Fetching video details…")
    return [_fetch_single_video(clean_url)]


def _fetch_single_video(url: str) -> VideoInfo:
    opts = _base_ydl_opts()
    opts["noplaylist"] = True
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            raw = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as ex:
        raise RuntimeError(_strip_ansi(str(ex))) from ex
    if not raw:
        raise RuntimeError("Could not retrieve video information from YouTube.")
    if raw.get("_type") == "playlist":
        entries = [e for e in (raw.get("entries") or []) if isinstance(e, dict)]
        if not entries:
            raise RuntimeError("No video found at this URL.")
        raw = entries[0]
    return parse_video_info(raw)


def sanitize_filename(name: str, max_len: int = 150) -> str:
    """Create a cross-platform safe filename stem."""
    cleaned = _ILLEGAL_CHARS_RE.sub("_", (name or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip(" .")
    if not cleaned:
        cleaned = "youtube_download"
    stem_check = cleaned.split(".", 1)[0].upper()
    if stem_check in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned


def unique_path(folder: str, stem: str, ext: str) -> str:
    """Return a path in folder that does not currently exist (never follows symlinks)."""
    dot_ext = ext if ext.startswith(".") else f".{ext}"
    candidate = os.path.join(folder, f"{stem}{dot_ext}")
    if not os.path.lexists(candidate):
        return candidate
    n = 2
    while True:
        candidate = os.path.join(folder, f"{stem} ({n}){dot_ext}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def _move_to_unique_path(src: str, folder: str, stem: str, ext: str) -> str:
    """Move src into folder without overwriting existing files or symlinks."""
    if os.path.islink(src):
        raise ValueError("Refusing to move a symlink.")
    dot_ext = ext if ext.startswith(".") else f".{ext}"
    n = 1
    while True:
        name = f"{stem}{dot_ext}" if n == 1 else f"{stem} ({n}){dot_ext}"
        dest = os.path.join(folder, name)
        if os.path.lexists(dest):
            n += 1
            continue
        try:
            os.link(src, dest)
        except FileExistsError:
            n += 1
            continue
        except OSError:
            # Filesystems without hardlink support (e.g. exFAT/FAT32)
            if os.path.lexists(dest):
                n += 1
                continue
            shutil.move(src, dest)
            return dest
        try:
            os.unlink(src)
        except OSError:
            pass
        return dest


def build_download_opts(
    output_dir: str,
    fmt: str,
    quality_spec: dict,
    ffmpeg_location: str | None = None,
    progress_hook: Callable[[dict], None] | None = None,
    postprocessor_hook: Callable[[dict], None] | None = None,
) -> dict:
    """Build yt-dlp options for downloading MP4 or MP3 into output_dir/output.<ext>."""
    opts = _base_ydl_opts()
    opts["noplaylist"] = True
    opts["outtmpl"] = os.path.join(output_dir, "output.%(ext)s")
    opts["overwrites"] = True
    if ffmpeg_location:
        opts["ffmpeg_location"] = ffmpeg_location
    if progress_hook:
        opts["progress_hooks"] = [progress_hook]
    if postprocessor_hook:
        opts["postprocessor_hooks"] = [postprocessor_hook]

    fmt_lower = fmt.lower()
    if fmt_lower == "mp3":
        kbps = int(quality_spec.get("kbps") or 320)
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(kbps),
            },
            {"key": "FFmpegMetadata"},
        ]
    elif fmt_lower == "mp4":
        mode = quality_spec.get("mode", "best")
        if mode == "format" and quality_spec.get("format_id"):
            fid = str(quality_spec["format_id"])
            if quality_spec.get("has_audio"):
                opts["format"] = fid
            else:
                opts["format"] = f"{fid}+bestaudio[ext=m4a]/{fid}+bestaudio/{fid}"
        elif mode == "max_height" and quality_spec.get("height"):
            h = int(quality_spec["height"])
            opts["format"] = (
                f"bestvideo[height<={h}]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={h}]+bestaudio/"
                f"best[height<={h}]/best"
            )
        else:
            opts["format"] = "bestvideo+bestaudio[ext=m4a]/bestvideo+bestaudio/best"

        opts["merge_output_format"] = "mp4"
        opts["postprocessors"] = [
            {
                "key": "FFmpegVideoRemuxer",
                "preferedformat": "mp4",
            },
            {"key": "FFmpegMetadata"},
        ]
    else:
        raise ValueError(f"Unsupported output format: {fmt}")

    return opts


def _format_progress_detail(d: dict) -> tuple[float | None, str]:
    downloaded = d.get("downloaded_bytes") or 0
    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
    frac = min(max(float(downloaded) / float(total), 0.0), 1.0) if total > 0 else None

    parts: list[str] = []
    if frac is not None:
        parts.append(f"{frac * 100:.1f}%")
    speed = d.get("_speed_str")
    if speed:
        clean_speed = _strip_ansi(str(speed))
        if clean_speed and clean_speed.lower() != "unknown":
            parts.append(clean_speed)
    eta = d.get("_eta_str")
    if eta:
        clean_eta = _strip_ansi(str(eta))
        if clean_eta and clean_eta.lower() != "unknown":
            parts.append(f"ETA {clean_eta}")
    return frac, " · ".join(parts) if parts else "Downloading…"


def download_video(
    video: VideoInfo,
    folder: str,
    fmt: str,
    quality_spec: dict,
    ffmpeg_location: str | None = None,
    progress_cb: Callable[[float | None, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> str:
    """Download one video as MP4 or MP3 into folder without overwriting existing files."""
    _check_cancel(cancel_event)
    target_ext = fmt.lower()
    if target_ext not in ("mp4", "mp3"):
        raise ValueError(f"Unsupported format: {fmt}")

    os.makedirs(folder, exist_ok=True)
    stem = sanitize_filename(video.title)

    with tempfile.TemporaryDirectory(dir=folder, prefix=".ytdl_") as tmpdir:
        def on_progress(d: dict) -> None:
            _check_cancel(cancel_event)
            status = d.get("status")
            if status == "downloading" and progress_cb:
                frac, detail = _format_progress_detail(d)
                progress_cb(frac, detail)
            elif status == "finished" and progress_cb:
                label = "Converting to MP3…" if target_ext == "mp3" else "Merging to MP4…"
                progress_cb(None, label)

        def on_postprocess(d: dict) -> None:
            _check_cancel(cancel_event)
            if d.get("status") == "started" and progress_cb:
                pp_name = str(d.get("postprocessor") or "")
                if "ExtractAudio" in pp_name:
                    progress_cb(None, "Converting to MP3…")
                elif "Merger" in pp_name or "Remux" in pp_name:
                    progress_cb(None, "Finalizing MP4…")
                elif "Metadata" in pp_name:
                    progress_cb(None, "Writing metadata…")

        opts = build_download_opts(
            output_dir=tmpdir,
            fmt=target_ext,
            quality_spec=quality_spec,
            ffmpeg_location=ffmpeg_location,
            progress_hook=on_progress,
            postprocessor_hook=on_postprocess,
        )

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([video.url])
        except DownloadCancelled:
            raise
        except yt_dlp.utils.DownloadError as ex:
            raise RuntimeError(_strip_ansi(str(ex))) from ex

        _check_cancel(cancel_event)
        expected = os.path.join(tmpdir, f"output.{target_ext}")
        if not os.path.isfile(expected):
            # Fallback if yt-dlp produced a single file with a slightly different name
            candidates = [
                os.path.join(tmpdir, f)
                for f in os.listdir(tmpdir)
                if f.lower().endswith(f".{target_ext}") and os.path.isfile(os.path.join(tmpdir, f))
            ]
            if not candidates:
                raise RuntimeError(f"Expected .{target_ext} output was not created.")
            expected = candidates[0]

        return _move_to_unique_path(expected, folder, stem, target_ext)


def download_batch(
    videos: list[VideoInfo],
    folder: str,
    fmt: str,
    quality_spec: dict,
    progress_cb: Callable[[int, int, str, float | None, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[str]:
    """Download multiple videos into folder, returning the list of saved paths."""
    if not videos:
        return []

    def status_cb(msg: str) -> None:
        if progress_cb:
            progress_cb(0, len(videos), "Preparing…", None, msg)

    ffmpeg_loc = ensure_ffmpeg(status_cb=status_cb)
    saved_paths: list[str] = []
    total = len(videos)

    for idx, video in enumerate(videos, 1):
        _check_cancel(cancel_event)

        def item_progress(frac: float | None, detail: str) -> None:
            if progress_cb:
                progress_cb(idx, total, video.title, frac, detail)

        item_progress(0.0, "Starting…")
        saved = download_video(
            video=video,
            folder=folder,
            fmt=fmt,
            quality_spec=quality_spec,
            ffmpeg_location=ffmpeg_loc,
            progress_cb=item_progress,
            cancel_event=cancel_event,
        )
        saved_paths.append(saved)

    return saved_paths


def fetch_thumbnail_bytes(url: str, size: tuple[int, int] = (144, 81)) -> bytes | None:
    """Fetch a YouTube thumbnail over HTTPS from an allowed host and return PNG bytes."""
    if not _is_valid_thumb_url(url):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": "YouTubeDownloader/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read(MAX_THUMB_BYTES + 1)
        if len(data) > MAX_THUMB_BYTES:
            return None
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            fitted = ImageOps.fit(im, size, method=Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            fitted.save(buf, "PNG")
            return buf.getvalue()
    except Exception:
        return None
