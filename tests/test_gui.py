"""GUI tests for app.py layout and post-load quality display."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
    pytest.skip("No DISPLAY available for Tkinter GUI tests", allow_module_level=True)

import app
import downloader as dl


def _sample_video(vid: str = "abc123", title: str = "Sample 4K Video") -> dl.VideoInfo:
    return dl.parse_video_info({
        "id": vid,
        "webpage_url": f"https://www.youtube.com/watch?v={vid}",
        "title": title,
        "uploader": "Test Channel",
        "duration": 185,
        "thumbnail": None,
        "formats": [
            {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128},
            {"format_id": "401", "ext": "mp4", "vcodec": "av01", "acodec": "none", "width": 3840, "height": 2160, "fps": 60, "filesize": 200_000_000},
            {"format_id": "137", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 1920, "height": 1080, "fps": 30, "filesize": 50_000_000},
        ],
    })


@pytest.fixture
def gui_app():
    a = app.App()
    a.update()
    yield a
    a.destroy()


def test_initial_empty_state_and_placeholder(gui_app: app.App):
    assert not hasattr(gui_app, "quality_combo")
    assert not gui_app.quality_info_row.winfo_ismapped()
    assert not gui_app.preview_outer.winfo_ismapped()
    assert not gui_app.scope_row.winfo_ismapped()
    assert gui_app.go.enabled is False
    assert gui_app.go.text == "Download MP4"
    assert gui_app.get_url_text() == ""

    gui_app.set_url_text("https://youtu.be/abc123")
    assert gui_app.get_url_text() == "https://youtu.be/abc123"


def test_format_toggle_switches_between_mp3_and_mp4(gui_app: app.App):
    assert gui_app.fmt.get() == "mp4"
    # Left half clicks MP3
    gui_app.format_toggle._on_click(SimpleNamespace(x=20, y=22))
    gui_app.update()
    assert gui_app.fmt.get() == "mp3"
    assert gui_app.go.text == "Download MP3"

    # Right half clicks MP4
    gui_app.format_toggle._on_click(SimpleNamespace(x=150, y=22))
    gui_app.update()
    assert gui_app.fmt.get() == "mp4"
    assert gui_app.go.text == "Download MP4"


def test_post_load_quality_display_and_clear(gui_app: app.App):
    video = _sample_video()
    gui_app.videos.append(video)
    gui_app.selected = [video]
    gui_app.refresh_table()
    gui_app.update_preview()
    gui_app.update_ui()
    gui_app.update()

    assert gui_app.preview_outer.winfo_ismapped()
    assert gui_app.quality_info_row.winfo_ismapped()
    assert not gui_app.scope_row.winfo_ismapped()
    mp4_text = gui_app.quality_info_label.cget("text")
    assert "2160p" in mp4_text and "4K" in mp4_text
    assert gui_app.go.enabled is True
    assert gui_app.go.text == "Download MP4"

    # Toggle to MP3 after loading
    gui_app.format_toggle._on_click(SimpleNamespace(x=20, y=22))
    gui_app.update()
    mp3_text = gui_app.quality_info_label.cget("text")
    assert "320 kbps" in mp3_text and "128 kbps" in mp3_text
    assert gui_app.go.text == "Download MP3"

    # Clear queue hides preview & quality info and disables Download
    gui_app.clear_queue()
    gui_app.update()
    assert not gui_app.preview_outer.winfo_ismapped()
    assert not gui_app.quality_info_row.winfo_ismapped()
    assert gui_app.go.enabled is False


def test_multi_video_shows_scope_row(gui_app: app.App):
    v1 = _sample_video("vid1", "First")
    v2 = _sample_video("vid2", "Second")
    gui_app.videos.extend([v1, v2])
    gui_app.selected = []
    gui_app.refresh_table()
    gui_app.update_preview()
    gui_app.update_ui()
    gui_app.update()

    assert gui_app.scope_row.winfo_ismapped()
    assert gui_app.quality_info_row.winfo_ismapped()
    assert gui_app.go.text == "Download 2 MP4s"
    assert "each video" in gui_app.quality_info_label.cget("text")
