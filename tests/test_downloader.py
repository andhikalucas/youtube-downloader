"""Unit tests for downloader.py backend."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
import yt_dlp

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import downloader as dl


# ---------------------------------------------------------------- URL handling


@pytest.mark.parametrize(
    "raw,expected_host",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "www.youtube.com"),
        ("http://youtube.com/watch?v=dQw4w9WgXcQ&list=PL123", "youtube.com"),
        ("https://youtu.be/dQw4w9WgXcQ", "youtu.be"),
        ("https://www.youtu.be/dQw4w9WgXcQ?t=12", "www.youtu.be"),
        ("https://www.youtube.com/shorts/abcdefghijk", "www.youtube.com"),
        ("https://music.youtube.com/watch?v=dQw4w9WgXcQ", "music.youtube.com"),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "m.youtube.com"),
        ("https://www.youtube.com/playlist?list=PL123456", "www.youtube.com"),
        ("youtube.com/watch?v=dQw4w9WgXcQ", "youtube.com"),
        ("  youtu.be/dQw4w9WgXcQ  ", "youtu.be"),
    ],
)
def test_normalize_url_accepts_youtube_links(raw: str, expected_host: str):
    normalized = dl.normalize_url(raw)
    assert normalized.startswith(("http://", "https://"))
    assert expected_host in normalized


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "--exec calc",
        "-o evil",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://evil.com/watch?v=123",
        "https://youtube.com.evil.com/watch?v=123",
        "https://www.youtube.com/",
        "not a url at all",
    ],
)
def test_normalize_url_rejects_invalid_or_unsafe(raw: str):
    with pytest.raises(ValueError):
        dl.normalize_url(raw)


def test_is_playlist_url():
    assert dl.is_playlist_url("https://www.youtube.com/playlist?list=PL123") is True
    assert dl.is_playlist_url("https://music.youtube.com/playlist/?list=PL123") is True
    # Watch URL with list= must be treated as single video (avoid queuing Mixes)
    assert dl.is_playlist_url("https://www.youtube.com/watch?v=abc&list=RDabc") is False
    assert dl.is_playlist_url("https://youtu.be/abc?list=PL123") is False


# ---------------------------------------------------------------- filenames & safe move


@pytest.mark.parametrize(
    "name,expected",
    [
        ('My Video: "Best" <4K> / Test?.mp4', "My Video_ _Best_ _4K_ _ Test_.mp4"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("com1", "_com1"),
        ("   ...   ", "youtube_download"),
        ("trailing dots and spaces...  ", "trailing dots and spaces"),
    ],
)
def test_sanitize_filename(name: str, expected: str):
    assert dl.sanitize_filename(name) == expected


def test_sanitize_filename_truncates_long_names():
    long_name = "a" * 300
    assert len(dl.sanitize_filename(long_name, max_len=150)) == 150


def test_move_to_unique_path_suffixes_and_never_overwrites(tmp_path: Path):
    dest_dir = tmp_path / "out"
    dest_dir.mkdir()

    src1 = tmp_path / "s1.mp4"
    src1.write_bytes(b"first")
    p1 = dl._move_to_unique_path(str(src1), str(dest_dir), "song", "mp4")
    assert Path(p1).name == "song.mp4"
    assert Path(p1).read_bytes() == b"first"

    src2 = tmp_path / "s2.mp4"
    src2.write_bytes(b"second")
    p2 = dl._move_to_unique_path(str(src2), str(dest_dir), "song", "mp4")
    assert Path(p2).name == "song (2).mp4"
    assert Path(p1).read_bytes() == b"first"
    assert Path(p2).read_bytes() == b"second"

    # Existing symlink is never followed or overwritten
    link_path = dest_dir / "song (3).mp4"
    link_path.symlink_to(p1)
    src3 = tmp_path / "s3.mp4"
    src3.write_bytes(b"third")
    p3 = dl._move_to_unique_path(str(src3), str(dest_dir), "song", "mp4")
    assert Path(p3).name == "song (4).mp4"
    assert link_path.is_symlink()
    assert Path(p1).read_bytes() == b"first"

    # Moving a symlink source is refused
    src_link = tmp_path / "bad.mp4"
    src_link.symlink_to(p1)
    with pytest.raises(ValueError, match="symlink"):
        dl._move_to_unique_path(str(src_link), str(dest_dir), "bad", "mp4")


# ---------------------------------------------------------------- format parsing


def _mock_raw_video() -> dict:
    return {
        "id": "abc123",
        "webpage_url": "https://www.youtube.com/watch?v=abc123",
        "title": "Sample 4K HDR Video",
        "uploader": "Test Channel",
        "duration": 120,
        "thumbnail": "https://i.ytimg.com/vi/abc123/hqdefault.jpg",
        "formats": [
            # Storyboard (must be skipped)
            {"format_id": "sb0", "ext": "mhtml", "protocol": "mhtml", "vcodec": "none", "acodec": "none"},
            # DRM stream (must be skipped)
            {"format_id": "drm1", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 3840, "height": 2160, "has_drm": True},
            # Audio streams
            {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129.0, "filesize": 2_000_000},
            {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 160.0, "filesize": 2_500_000},
            # 144p
            {"format_id": "160", "ext": "mp4", "vcodec": "avc1.4d400c", "acodec": "none", "width": 256, "height": 144, "fps": 30, "tbr": 100},
            # 360p progressive
            {"format_id": "18", "ext": "mp4", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "width": 640, "height": 360, "fps": 30, "filesize": 8_000_000},
            # 720p
            {"format_id": "136", "ext": "mp4", "vcodec": "avc1.4d401f", "acodec": "none", "width": 1280, "height": 720, "fps": 30, "filesize": 25_000_000},
            # 1080p: both VP9 (higher bitrate) and H.264 — H.264 should win for MP4 compatibility
            {"format_id": "248", "ext": "webm", "vcodec": "vp9", "acodec": "none", "width": 1920, "height": 1080, "fps": 30, "tbr": 3500},
            {"format_id": "137", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none", "width": 1920, "height": 1080, "fps": 30, "tbr": 3000, "filesize": 50_000_000},
            # 1080p 60fps
            {"format_id": "299", "ext": "mp4", "vcodec": "avc1.64002a", "acodec": "none", "width": 1920, "height": 1080, "fps": 60, "filesize": 80_000_000},
            # 4K 60fps VP9 & AV1 — AV1 ranks above VP9
            {"format_id": "315", "ext": "webm", "vcodec": "vp9", "acodec": "none", "width": 3840, "height": 2160, "fps": 60, "filesize": 300_000_000},
            {"format_id": "401", "ext": "mp4", "vcodec": "av01.0.13M.08", "acodec": "none", "width": 3840, "height": 2160, "fps": 60, "filesize": 260_000_000},
            # 4K 60fps HDR
            {"format_id": "701", "ext": "mp4", "vcodec": "av01.0.13M.10", "acodec": "none", "width": 3840, "height": 2160, "fps": 60, "dynamic_range": "HDR10", "filesize": 320_000_000},
        ],
    }


def test_parse_video_info_groups_and_sorts_highest_first():
    info = dl.parse_video_info(_mock_raw_video())
    assert info.title == "Sample 4K HDR Video"
    assert info.best_audio_kbps == 160
    assert info.thumbnail_url == "https://i.ytimg.com/vi/abc123/hqdefault.jpg"

    # Highest first: 2160p HDR 60fps -> 2160p 60fps -> 1080p 60fps -> 1080p -> 720p -> 360p -> 144p
    ids = [q.format_id for q in info.video_qualities]
    assert ids == ["701", "401", "299", "137", "136", "18", "160"]
    assert "HDR" in info.video_qualities[0].label
    assert "4K" in info.video_qualities[0].short_label
    assert "60fps" in info.video_qualities[0].short_label

    # 360p progressive carries audio
    q360 = next(q for q in info.video_qualities if q.format_id == "18")
    assert q360.has_audio is True
    # 1080p H.264 wins over VP9 and adds audio size estimate
    q1080 = next(q for q in info.video_qualities if q.format_id == "137")
    assert q1080.has_audio is False
    assert q1080.approx_bytes == 52_500_000


def test_parse_video_info_handles_vertical_shorts():
    raw = {
        "id": "short1",
        "title": "Vertical Short",
        "formats": [
            {"format_id": "v1080", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 1080, "height": 1920, "fps": 30},
            {"format_id": "v720", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 720, "height": 1280, "fps": 30},
        ],
    }
    info = dl.parse_video_info(raw)
    assert [q.height for q in info.video_qualities] == [1080, 720]
    assert "1080p (Full HD)" in info.video_qualities[0].short_label


def test_parse_video_info_rejects_untrusted_thumbnail_host():
    raw = _mock_raw_video()
    raw["thumbnail"] = "http://evil.example.com/thumb.jpg"
    raw["thumbnails"] = [
        {"url": "https://evil.example.com/a.jpg"},
        {"url": "https://img.youtube.com/vi/abc123/default.jpg"},
    ]
    info = dl.parse_video_info(raw)
    assert info.thumbnail_url == "https://img.youtube.com/vi/abc123/default.jpg"


# ---------------------------------------------------------------- option builders


def test_build_mp4_and_mp3_options_single_multi_empty():
    v1 = dl.parse_video_info(_mock_raw_video())
    v2 = dl.parse_video_info({
        "id": "v2",
        "title": "Second",
        "formats": [
            {"format_id": "22", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 1280, "height": 720},
            {"format_id": "18", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 640, "height": 360},
        ],
    })

    # Single video -> exact formats
    single_mp4 = dl.build_mp4_options([v1])
    assert single_mp4[0][1] == {"mode": "best"}
    assert "recommended" in single_mp4[0][0]
    assert len(single_mp4) == 1 + len(v1.video_qualities)
    assert single_mp4[1][1]["format_id"] == "701"

    # Multi video -> distinct heights across queue
    multi_mp4 = dl.build_mp4_options([v1, v2])
    assert multi_mp4[0][1] == {"mode": "best"}
    heights = [spec["height"] for _label, spec in multi_mp4[1:]]
    assert heights == [2160, 1080, 720, 360, 144]

    # Empty queue -> standard resolutions
    empty_mp4 = dl.build_mp4_options([])
    assert empty_mp4[0][1] == {"mode": "best"}
    assert [spec["height"] for _label, spec in empty_mp4[1:]] == list(dl.STANDARD_RESOLUTIONS)

    # MP3 options
    single_mp3 = dl.build_mp3_options([v1])
    assert single_mp3[0][1] == {"mode": "mp3", "kbps": 320}
    assert "source 160 kbps" in single_mp3[0][0]
    assert [spec["kbps"] for _label, spec in single_mp3] == [320, 256, 192, 128, 96, 64]

    empty_mp3 = dl.build_mp3_options([])
    assert empty_mp3[0][1] == {"mode": "mp3", "kbps": 320}


# ---------------------------------------------------------------- yt-dlp option acceptance


@pytest.mark.parametrize(
    "fmt,spec,expected_format",
    [
        ("mp4", {"mode": "best"}, "bestvideo+bestaudio[ext=m4a]/bestvideo+bestaudio/best"),
        ("mp4", {"mode": "format", "format_id": "137", "has_audio": False}, "137+bestaudio[ext=m4a]/137+bestaudio/137"),
        ("mp4", {"mode": "format", "format_id": "18", "has_audio": True}, "18"),
        (
            "mp4",
            {"mode": "max_height", "height": 1080},
            "bestvideo[height<=1080]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        ),
        ("mp3", {"mode": "mp3", "kbps": 320}, "bestaudio/best"),
        ("mp3", {"mode": "mp3", "kbps": 192}, "bestaudio/best"),
    ],
)
def test_build_download_opts_accepted_by_yt_dlp(tmp_path: Path, fmt: str, spec: dict, expected_format: str):
    opts = dl.build_download_opts(str(tmp_path), fmt, spec)
    assert opts["format"] == expected_format
    assert opts["noplaylist"] is True
    # Confirm yt-dlp constructs postprocessors without TypeError/KeyError
    with yt_dlp.YoutubeDL(opts) as ydl:
        assert ydl.params["format"] == expected_format


def test_fetch_thumbnail_bytes_blocks_untrusted_host():
    assert dl.fetch_thumbnail_bytes("http://i.ytimg.com/vi/abc/hqdefault.jpg") is None
    assert dl.fetch_thumbnail_bytes("https://evil.example.com/vi/abc/hqdefault.jpg") is None
    assert dl.fetch_thumbnail_bytes("") is None


def test_find_js_runtimes_finds_bundled_deno():
    runtimes = dl.find_js_runtimes()
    assert "deno" in runtimes
    assert os.path.isfile(runtimes["deno"]["path"])
