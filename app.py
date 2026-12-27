"""YouTube Downloader: download YouTube videos as MP4 or MP3 in the highest available quality."""
from __future__ import annotations

import base64
import os
import platform
import stat
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

try:
    import downloader as dl
except ImportError as _import_err:
    _root = tk.Tk()
    _root.withdraw()
    messagebox.showerror(
        "Missing dependencies",
        f"Could not import required libraries:\n{_import_err}\n\n"
        "Run:\n  pip install -r requirements.txt\n\nand start the app again.",
    )
    raise SystemExit(1) from _import_err

PAGE_BG = "#f5f6f8"
CARD_BG = "#ffffff"
CARD_BORDER = "#dedede"
RED_BG = "#d62828"
RED_HOVER = "#b81d1d"
RED_DISABLED = "#e5b3b3"
DARK_PILL = "#141414"
THUMB_W, THUMB_H = 144, 81
PLACEHOLDER_TEXT = "youtube.com/watch?v=..."
IS_MAC = platform.system() == "Darwin"
SHORTCUT = "Command" if IS_MAC else "Control"
UI_FONT = "TkDefaultFont" if IS_MAC else "Segoe UI"


def open_path(path: str, expect_dir: bool = False, allowed_exts: tuple[str, ...] | None = None) -> None:
    """Open a validated non-symlink file or folder with the platform's default application."""
    full = os.path.abspath(path)
    st = os.lstat(full)
    if stat.S_ISLNK(st.st_mode):
        raise ValueError("Refusing to open a symlink.")
    if expect_dir:
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError("Target is not a regular folder.")
    else:
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Target is not a regular file.")
        if allowed_exts and not full.lower().endswith(allowed_exts):
            raise ValueError("Target file type is not allowed.")
    if IS_MAC:
        subprocess.Popen(["open", full])
    elif os.name == "nt":
        os.startfile(full)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", full])


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def short(text: str, limit: int = 56) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def format_duration(seconds: int | None) -> str:
    if seconds is None or seconds < 0:
        return "—"
    hrs, rem = divmod(seconds, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs else f"{mins}:{secs:02d}"


def default_download_dir() -> str:
    downloads = os.path.join(os.path.expanduser("~"), "Downloads")
    return downloads if os.path.isdir(downloads) else os.path.expanduser("~")


def to_photo(png_bytes: bytes) -> tk.PhotoImage:
    """PNG bytes -> tk.PhotoImage (avoids Pillow's Tk bridge DLL on Windows)."""
    return tk.PhotoImage(data=base64.b64encode(png_bytes))


def _rounded_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kwargs) -> int:
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


class ActionButton(tk.Canvas):
    """Cross-platform rounded button with custom colors (works identically on macOS and Windows)."""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command,
        width: int,
        height: int = 44,
        bg_color: str = RED_BG,
        hover_color: str = RED_HOVER,
        fg_color: str = "#ffffff",
        border_color: str = "",
        disabled_bg: str = RED_DISABLED,
        disabled_fg: str = "#ffffff",
        radius: int = 8,
        font=None,
        parent_bg: str = CARD_BG,
    ):
        super().__init__(
            master,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            takefocus=1,
            cursor="hand2",
        )
        self.text = text
        self._command = command
        self._btn_w = width
        self._btn_h = height
        self._bg_color = bg_color
        self._hover_color = hover_color
        self._fg_color = fg_color
        self._border_color = border_color
        self._disabled_bg = disabled_bg
        self._disabled_fg = disabled_fg
        self._radius = radius
        self._font = font or (UI_FONT, 11, "bold")
        self.enabled = True
        self._hovered = False

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", lambda _e: self.focus_set() if self.enabled else None)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", self._on_key)
        self.bind("<space>", self._on_key)
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        if self.enabled:
            fill = self._hover_color if self._hovered else self._bg_color
            fg = self._fg_color
            outline = self._border_color or fill
        else:
            fill = self._disabled_bg
            fg = self._disabled_fg
            outline = self._border_color if self._border_color else fill
        if self.focus_get() is self and self.enabled:
            outline = "#1a1a1a"
        _rounded_rect(self, 1, 1, self._btn_w - 1, self._btn_h - 1, self._radius, fill=fill, outline=outline, width=1)
        self.create_text(self._btn_w / 2, self._btn_h / 2, text=self.text, fill=fg, font=self._font)

    def _on_enter(self, _e) -> None:
        self._hovered = True
        self._draw()

    def _on_leave(self, _e) -> None:
        self._hovered = False
        self._draw()

    def _on_release(self, e) -> None:
        if self.enabled and 0 <= e.x <= self._btn_w and 0 <= e.y <= self._btn_h:
            self._command()

    def _on_key(self, _e) -> None:
        if self.enabled:
            self._command()

    def set_text(self, text: str) -> None:
        if self.text != text:
            self.text = text
            self._draw()

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.enabled != enabled:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
            self._draw()


class FormatToggle(tk.Canvas):
    """Segmented MP3 | MP4 toggle matching the reference layout."""

    def __init__(
        self,
        master: tk.Misc,
        variable: tk.StringVar,
        command=None,
        width: int = 176,
        height: int = 44,
        parent_bg: str = CARD_BG,
    ):
        super().__init__(
            master,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            takefocus=1,
            cursor="hand2",
        )
        self._var = variable
        self._command = command
        self._tog_w = width
        self._tog_h = height
        self._hovered: str | None = None
        self.enabled = True

        self._trace_id = self._var.trace_add("write", lambda *_args: self._safe_draw())
        self.bind("<Destroy>", self._on_destroy)
        self.bind("<Motion>", self._on_motion)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_click)
        self.bind("<Return>", self._on_key_toggle)
        self.bind("<space>", self._on_key_toggle)
        self.bind("<Left>", lambda _e: self._select("mp3"))
        self.bind("<Right>", lambda _e: self._select("mp4"))
        self.bind("<FocusIn>", lambda _e: self._draw())
        self.bind("<FocusOut>", lambda _e: self._draw())
        self._draw()

    def _on_destroy(self, e) -> None:
        if e.widget is self and self._trace_id:
            try:
                self._var.trace_remove("write", self._trace_id)
            except tk.TclError:
                pass
            self._trace_id = ""

    def _safe_draw(self) -> None:
        if self.winfo_exists():
            self._draw()

    def _draw(self) -> None:
        self.delete("all")
        current = self._var.get().lower()
        outer_border = "#1a1a1a" if (self.focus_get() is self and self.enabled) else "#d4d4d4"
        _rounded_rect(
            self, 1, 1, self._tog_w - 1, self._tog_h - 1, 10, fill="#ffffff", outline=outer_border, width=1
        )
        half = self._tog_w / 2.0
        pad = 4
        for idx, (value, label) in enumerate((("mp3", "MP3"), ("mp4", "MP4"))):
            x1 = pad if idx == 0 else half + pad / 2
            x2 = half - pad / 2 if idx == 0 else self._tog_w - pad
            y1, y2 = pad, self._tog_h - pad
            is_active = current == value
            if is_active:
                pill_fill = DARK_PILL if self.enabled else "#7a7a7a"
                _rounded_rect(self, x1, y1, x2, y2, 7, fill=pill_fill, outline=pill_fill, width=1)
                text_color = "#ffffff"
                font = (UI_FONT, 10, "bold")
            else:
                if self.enabled and self._hovered == value:
                    _rounded_rect(self, x1, y1, x2, y2, 7, fill="#f2f2f2", outline="#f2f2f2", width=1)
                text_color = "#444444" if self.enabled else "#a0a0a0"
                font = (UI_FONT, 10, "normal")
            self.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=label, fill=text_color, font=font)

    def _segment_at(self, x: int) -> str:
        return "mp3" if x < self._tog_w / 2 else "mp4"

    def _on_motion(self, e) -> None:
        seg = self._segment_at(e.x)
        if seg != self._hovered:
            self._hovered = seg
            self._draw()

    def _on_leave(self, _e) -> None:
        if self._hovered is not None:
            self._hovered = None
            self._draw()

    def _select(self, value: str) -> None:
        if not self.enabled:
            return
        if self._var.get() != value:
            self._var.set(value)
            if self._command:
                self._command()

    def _on_click(self, e) -> None:
        if self.enabled and 0 <= e.x <= self._tog_w and 0 <= e.y <= self._tog_h:
            self.focus_set()
            self._select(self._segment_at(e.x))

    def _on_key_toggle(self, _e) -> None:
        self._select("mp4" if self._var.get() == "mp3" else "mp3")

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self.enabled != enabled:
            self.enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
            self._draw()


class ProgressDialog(tk.Toplevel):
    """Modal progress dialog with optional cancel button and determinate/indeterminate bar."""

    def __init__(self, master: tk.Misc, title: str, cancel_event: threading.Event):
        super().__init__(master)
        self.title(title)
        self.resizable(False, False)
        self.transient(master)  # type: ignore[arg-type]
        self.cancel_event = cancel_event
        self.protocol("WM_DELETE_WINDOW", self.cancel)

        self.heading = ttk.Label(self, text="Working…", font=(UI_FONT, 10, "bold"))
        self.heading.pack(padx=24, pady=(18, 4), anchor="w")

        self.detail = ttk.Label(self, text="Starting…", foreground="#555555", width=54)
        self.detail.pack(padx=24, pady=(0, 10), anchor="w")

        self.bar = ttk.Progressbar(self, length=380, mode="indeterminate", maximum=100)
        self.bar.pack(padx=24, pady=(0, 14))
        self.bar_mode = "indeterminate"
        self.bar.start(12)

        btn_row = ttk.Frame(self)
        btn_row.pack(fill="x", padx=24, pady=(0, 18))
        self.cancel_btn = ttk.Button(btn_row, text="Cancel", command=self.cancel)
        self.cancel_btn.pack(side="right")

        self.update_idletasks()
        x = master.winfo_rootx() + max(0, (master.winfo_width() - self.winfo_width()) // 2)
        y = master.winfo_rooty() + max(0, (master.winfo_height() - self.winfo_height()) // 3)
        self.geometry(f"+{x}+{y}")

        def _safe_grab():
            try:
                if self.winfo_exists():
                    self.grab_set()
            except tk.TclError:
                pass

        self.after_idle(_safe_grab)

    def update_state(self, heading: str, detail: str, fraction: float | None) -> None:
        self.heading.configure(text=heading)
        self.detail.configure(text=detail)
        if fraction is None:
            if self.bar_mode != "indeterminate":
                self.bar_mode = "indeterminate"
                self.bar.configure(mode="indeterminate")
                self.bar.start(12)
        else:
            if self.bar_mode != "determinate":
                self.bar.stop()
                self.bar_mode = "determinate"
                self.bar.configure(mode="determinate", maximum=100)
            self.bar.configure(value=min(max(fraction * 100.0, 0.0), 100.0))

    def cancel(self) -> None:
        self.cancel_event.set()
        self.cancel_btn.configure(text="Cancelling…")
        self.cancel_btn.state(["disabled"])

    def close(self) -> None:
        try:
            self.bar.stop()
        except tk.TclError:
            pass
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("YouTube Downloader")
        self.geometry("900x650")
        self.minsize(740, 520)
        self.configure(bg=PAGE_BG)

        self.working = False
        self.videos: list[dl.VideoInfo] = []
        self.selected: list[dl.VideoInfo] = []
        self.thumb_cache: dict[str, tk.PhotoImage | None] = {}
        self.thumb_inflight: set[str] = set()
        self.thumb_results: dict[str, bytes | None] = {}
        self.thumb_lock = threading.Lock()
        self.current_preview_url: str | None = None
        self._placeholder_active = False

        self.url_var = tk.StringVar()
        self.fmt = tk.StringVar(value="mp4")
        self.scope = tk.StringVar(value="all")
        self.save_dir = tk.StringVar(value=default_download_dir())

        main = tk.Frame(self, bg=PAGE_BG, padx=14, pady=14)
        main.pack(fill="both", expand=True)

        # ---- Top input card (modeled on user's reference layout)
        input_outer = tk.Frame(main, bg=CARD_BORDER, padx=1, pady=1)
        input_outer.pack(fill="x", pady=(0, 10))
        input_card = tk.Frame(input_outer, bg=CARD_BG, padx=16, pady=16)
        input_card.pack(fill="x")

        tk.Label(
            input_card,
            text="Paste your YouTube link",
            bg=CARD_BG,
            fg="#1a1a1a",
            font=(UI_FONT, 12, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        url_row = tk.Frame(input_card, bg=CARD_BG)
        url_row.pack(fill="x")

        entry_border = tk.Frame(url_row, bg="#cfcfcf", padx=1, pady=1, height=44)
        entry_border.pack(side="left", fill="x", expand=True)
        entry_border.pack_propagate(False)
        entry_inner = tk.Frame(entry_border, bg=CARD_BG, padx=12)
        entry_inner.pack(fill="both", expand=True)

        self.url_entry = tk.Entry(
            entry_inner,
            textvariable=self.url_var,
            bg=CARD_BG,
            fg="#1a1a1a",
            insertbackground="#1a1a1a",
            font=(UI_FONT, 12),
            relief="flat",
            bd=0,
            highlightthickness=0,
        )
        self.url_entry.pack(fill="both", expand=True)
        self.url_entry.bind("<FocusIn>", self._on_url_focus_in)
        self.url_entry.bind("<FocusOut>", self._on_url_focus_out)
        self.url_entry.bind("<Return>", lambda _e: self.add_url())

        self.paste_btn = ActionButton(
            url_row,
            text="Paste",
            command=self.paste_url,
            width=96,
            height=44,
            bg_color="#f3f4f6",
            hover_color="#e5e7eb",
            fg_color="#1a1a1a",
            border_color="#cccccc",
            disabled_bg="#f5f5f5",
            disabled_fg="#a0a0a0",
            radius=8,
            font=(UI_FONT, 11, "bold"),
            parent_bg=CARD_BG,
        )
        self.paste_btn.pack(side="left", padx=(10, 0))

        action_row = tk.Frame(input_card, bg=CARD_BG)
        action_row.pack(fill="x", pady=(12, 0))

        self.format_toggle = FormatToggle(
            action_row,
            variable=self.fmt,
            command=self.on_format_change,
            width=176,
            height=44,
            parent_bg=CARD_BG,
        )
        self.format_toggle.pack(side="left")

        self.add_btn = ActionButton(
            action_row,
            text="Add / Convert",
            command=self.add_url,
            width=156,
            height=44,
            bg_color=RED_BG,
            hover_color=RED_HOVER,
            fg_color="#ffffff",
            disabled_bg=RED_DISABLED,
            disabled_fg="#ffffff",
            radius=8,
            font=(UI_FONT, 12, "bold"),
            parent_bg=CARD_BG,
        )
        self.add_btn.pack(side="right")

        # ---- Queue toolbar
        bar = tk.Frame(main, bg=PAGE_BG)
        bar.pack(fill="x", pady=(0, 6))
        self.remove_btn = ttk.Button(bar, text="Remove", command=self.remove_selected)
        self.remove_btn.pack(side="left")
        self.clear_btn = ttk.Button(bar, text="Clear", command=self.clear_queue)
        self.clear_btn.pack(side="left", padx=(6, 0))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        self.open_btn = ttk.Button(bar, text="Open on YouTube", command=self.open_selected_url)
        self.open_btn.pack(side="left")
        tk.Label(
            bar,
            text="Double-click an item to open it on YouTube",
            bg=PAGE_BG,
            fg="#7a7a7a",
            font=(UI_FONT, 9),
        ).pack(side="right")

        # ---- Queue table
        body = tk.Frame(main, bg=PAGE_BG)
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        cols = ("n", "title", "duration", "best", "channel")
        self.tree = t = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        for col, text, width, stretch, anchor in (
            ("n", "#", 40, False, "w"),
            ("title", "Title", 350, True, "w"),
            ("duration", "Duration", 80, False, "center"),
            ("best", "Best Quality", 150, False, "w"),
            ("channel", "Channel", 170, True, "w"),
        ):
            t.heading(col, text=text, anchor=anchor)
            t.column(col, width=width, stretch=stretch, anchor=anchor)

        self.scroll = ttk.Scrollbar(body, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=self.scroll.set)
        t.grid(row=0, column=0, sticky="nsew")
        self.scroll.grid(row=0, column=1, sticky="ns")

        self.empty = tk.Label(
            body,
            text="Paste a YouTube video or playlist link above and click “Add / Convert”",
            bg="white",
            fg="#8a8a8a",
            font=(UI_FONT, 11),
        )

        t.bind("<<TreeviewSelect>>", lambda _e: self.on_select())
        t.bind("<Delete>", lambda _e: self.remove_selected())
        t.bind("<BackSpace>", lambda _e: self.remove_selected())
        t.bind("<Double-1>", lambda _e: self.open_selected_url())
        t.bind(f"<{SHORTCUT}-a>", self.select_all)
        self.bind(f"<{SHORTCUT}-l>", self.focus_url_entry)

        # ---- Selected video preview card (shown only once videos are loaded)
        self.preview_outer = tk.Frame(main, bg=CARD_BORDER, padx=1, pady=1)
        preview = tk.Frame(self.preview_outer, bg=CARD_BG, height=THUMB_H + 16)
        preview.pack(fill="x")
        preview.pack_propagate(False)

        self.thumb_label = tk.Label(
            preview,
            bg="#f0f0f0",
            fg="#999999",
            text="No preview",
            font=(UI_FONT, 8),
        )
        self.thumb_label.place(x=8, y=8, width=THUMB_W, height=THUMB_H)

        info_frame = tk.Frame(preview, bg=CARD_BG)
        info_frame.place(x=THUMB_W + 20, y=14, relwidth=1.0, width=-(THUMB_W + 30), height=THUMB_H)
        self.preview_title = tk.Label(
            info_frame,
            text="",
            bg=CARD_BG,
            fg="#1a1a1a",
            font=(UI_FONT, 10, "bold"),
            anchor="w",
        )
        self.preview_title.pack(fill="x", anchor="w")
        self.preview_meta = tk.Label(
            info_frame,
            text="",
            bg=CARD_BG,
            fg="#555555",
            font=(UI_FONT, 9),
            anchor="w",
        )
        self.preview_meta.pack(fill="x", anchor="w", pady=(5, 0))

        # ---- Bottom download card (auto-highest quality shown after load; no quality dropdown)
        self.bottom_outer = tk.Frame(main, bg=CARD_BORDER, padx=1, pady=1)
        self.bottom_outer.pack(fill="x", pady=(10, 0))
        bottom = tk.Frame(self.bottom_outer, bg=CARD_BG, padx=14, pady=14)
        bottom.pack(fill="x")
        bottom.columnconfigure(0, weight=1)

        left_col = tk.Frame(bottom, bg=CARD_BG)
        left_col.grid(row=0, column=0, sticky="ew", padx=(0, 16))

        # Quality info row — ONLY shown when at least one video is loaded
        self.quality_info_row = tk.Frame(left_col, bg=CARD_BG)
        self.quality_info_label = tk.Label(
            self.quality_info_row,
            text="",
            bg=CARD_BG,
            fg="#1a1a1a",
            font=(UI_FONT, 10, "bold"),
            anchor="w",
        )
        self.quality_info_label.pack(side="left", fill="x")

        # Include scope row — ONLY shown when >1 video is in queue
        self.scope_row = tk.Frame(left_col, bg=CARD_BG)
        tk.Label(self.scope_row, text="Include:", bg=CARD_BG, fg="#333333", font=(UI_FONT, 9)).pack(
            side="left", padx=(0, 10)
        )
        for text, value in (("All videos", "all"), ("Selected only", "selected")):
            tk.Radiobutton(
                self.scope_row,
                text=text,
                value=value,
                variable=self.scope,
                command=self.update_ui,
                bg=CARD_BG,
                activebackground=CARD_BG,
                fg="#222222",
                font=(UI_FONT, 9),
                highlightthickness=0,
            ).pack(side="left", padx=(0, 14))

        # Save to row — always visible
        self.save_row = tk.Frame(left_col, bg=CARD_BG)
        self.save_row.pack(fill="x", pady=(2, 0))
        tk.Label(self.save_row, text="Save to:", bg=CARD_BG, fg="#333333", font=(UI_FONT, 9)).pack(
            side="left", padx=(0, 8)
        )
        self.save_entry = ttk.Entry(self.save_row, textvariable=self.save_dir, state="readonly")
        self.save_entry.pack(side="left", fill="x", expand=True)
        self.browse_btn = ttk.Button(self.save_row, text="Browse…", command=self.browse_folder)
        self.browse_btn.pack(side="left", padx=(6, 0))

        self.status = tk.Label(
            left_col,
            text="",
            bg=CARD_BG,
            fg="#777777",
            font=(UI_FONT, 9),
            anchor="w",
        )
        self.status.pack(fill="x", pady=(6, 0))

        self.go = ActionButton(
            bottom,
            text="Download MP4",
            command=self.download,
            width=196,
            height=48,
            bg_color=RED_BG,
            hover_color=RED_HOVER,
            fg_color="#ffffff",
            disabled_bg=RED_DISABLED,
            disabled_fg="#ffffff",
            radius=8,
            font=(UI_FONT, 12, "bold"),
            parent_bg=CARD_BG,
        )
        self.go.grid(row=0, column=1, sticky="e")

        self._show_placeholder()
        self.refresh_table()
        self.update_preview()
        self.update_ui()

    # ---- placeholder helpers

    def _show_placeholder(self) -> None:
        self._placeholder_active = True
        self.url_var.set(PLACEHOLDER_TEXT)
        self.url_entry.configure(fg="#9a9a9a")

    def _clear_placeholder(self) -> None:
        if self._placeholder_active:
            self._placeholder_active = False
            self.url_var.set("")
            self.url_entry.configure(fg="#1a1a1a")

    def _on_url_focus_in(self, _e=None) -> None:
        self._clear_placeholder()

    def _on_url_focus_out(self, _e=None) -> None:
        if not self.url_var.get().strip():
            self._show_placeholder()

    def get_url_text(self) -> str:
        if self._placeholder_active:
            return ""
        return self.url_var.get().strip()

    def set_url_text(self, text: str) -> None:
        self._placeholder_active = False
        self.url_entry.configure(fg="#1a1a1a")
        self.url_var.set(text)

    # ---- actions & helpers

    def focus_url_entry(self, _e=None):
        self._clear_placeholder()
        self.url_entry.focus_set()
        self.url_entry.selection_range(0, "end")
        return "break"

    def select_all(self, _e=None):
        if self.videos:
            self.tree.selection_set([str(i) for i in range(len(self.videos))])
            self.on_select()
        return "break"

    def paste_url(self) -> None:
        if self.working:
            return
        try:
            text = self.clipboard_get().strip()
        except tk.TclError:
            return
        if text:
            self.set_url_text(text)
            self.url_entry.focus_set()
            self.url_entry.icursor("end")

    def browse_folder(self) -> None:
        if self.working:
            return
        current = self.save_dir.get()
        start = current if os.path.isdir(current) else default_download_dir()
        folder = filedialog.askdirectory(parent=self, title="Choose a folder for downloads", initialdir=start)
        if folder:
            self.save_dir.set(os.path.normpath(folder))

    def targets(self) -> list[dl.VideoInfo]:
        if len(self.videos) > 1 and self.scope.get() == "selected":
            return list(self.selected)
        return list(self.videos)

    def _quality_summary(self, active: list[dl.VideoInfo]) -> str:
        if self.fmt.get() == "mp3":
            if len(active) == 1 and active[0].best_audio_kbps:
                return f"Quality: Highest available — 320 kbps MP3 (source {active[0].best_audio_kbps} kbps)"
            return "Quality: Highest available — 320 kbps MP3"
        if len(active) == 1:
            if active[0].video_qualities:
                return f"Quality: Highest available — {active[0].video_qualities[0].label}"
            return "Quality: Highest available (MP4)"
        return "Quality: Highest available MP4 for each video"

    def refresh_table(self) -> None:
        keep_ids = {v.url for v in self.selected}
        self.tree.delete(*self.tree.get_children())
        for i, v in enumerate(self.videos):
            self.tree.insert(
                "",
                "end",
                iid=str(i),
                values=(i + 1, v.title, format_duration(v.duration), v.best_quality_label, v.channel or "—"),
            )
        sel_iids = [str(i) for i, v in enumerate(self.videos) if v.url in keep_ids]
        if sel_iids:
            self.tree.selection_set(sel_iids)
        self.selected = [self.videos[int(i)] for i in sel_iids]
        if self.videos:
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
            self.empty.lift()

    def on_select(self) -> None:
        iids = self.tree.selection()
        self.selected = [self.videos[int(i)] for i in iids if int(i) < len(self.videos)]
        self.update_preview()
        self.update_ui()

    def on_format_change(self) -> None:
        self.update_ui()

    def update_preview(self) -> None:
        if not self.videos:
            self.current_preview_url = None
            self.thumb_label.configure(image="", text="No preview")
            self.thumb_label.image = None  # type: ignore[attr-defined]
            self.preview_outer.pack_forget()
            return

        if not self.preview_outer.winfo_manager():
            self.preview_outer.pack(fill="x", pady=(8, 0), before=self.bottom_outer)

        video = self.selected[0] if len(self.selected) == 1 else (
            self.videos[0] if len(self.videos) == 1 else None
        )
        if not video:
            self.current_preview_url = None
            self.thumb_label.configure(image="", text="Playlist")
            self.thumb_label.image = None  # type: ignore[attr-defined]
            count = len(self.selected) if len(self.selected) > 1 else len(self.videos)
            self.preview_title.configure(text=f"{plural(count, 'video')} in queue")
            self.preview_meta.configure(text="Click Download to save each video in its highest available quality.")
            return

        self.current_preview_url = video.thumbnail_url
        self.preview_title.configure(text=short(video.title, 82))
        meta_parts = [
            p for p in (video.channel, format_duration(video.duration), video.best_quality_label) if p and p != "—"
        ]
        self.preview_meta.configure(text=" · ".join(meta_parts))

        if not video.thumbnail_url:
            self.thumb_label.configure(image="", text="No preview")
            self.thumb_label.image = None  # type: ignore[attr-defined]
            return

        if video.thumbnail_url in self.thumb_cache:
            photo = self.thumb_cache[video.thumbnail_url]
            if photo:
                self.thumb_label.configure(image=photo, text="")
                self.thumb_label.image = photo  # type: ignore[attr-defined]
            else:
                self.thumb_label.configure(image="", text="No preview")
                self.thumb_label.image = None  # type: ignore[attr-defined]
            return

        self.thumb_label.configure(image="", text="Loading…")
        self.thumb_label.image = None  # type: ignore[attr-defined]
        self._request_thumbnail(video.thumbnail_url)

    def _request_thumbnail(self, thumb_url: str) -> None:
        if thumb_url in self.thumb_inflight:
            return
        self.thumb_inflight.add(thumb_url)

        def worker():
            data = dl.fetch_thumbnail_bytes(thumb_url, size=(THUMB_W, THUMB_H))
            with self.thumb_lock:
                self.thumb_results[thumb_url] = data

        threading.Thread(target=worker, daemon=True).start()
        self.after(80, self._poll_thumbnails)

    def _poll_thumbnails(self) -> None:
        if not self.winfo_exists():
            return
        with self.thumb_lock:
            done = dict(self.thumb_results)
            self.thumb_results.clear()
        for url, data in done.items():
            self.thumb_inflight.discard(url)
            try:
                self.thumb_cache[url] = to_photo(data) if data else None
            except tk.TclError:
                self.thumb_cache[url] = None
            if url == self.current_preview_url:
                photo = self.thumb_cache[url]
                if photo:
                    self.thumb_label.configure(image=photo, text="")
                    self.thumb_label.image = photo  # type: ignore[attr-defined]
                else:
                    self.thumb_label.configure(image="", text="No preview")
                    self.thumb_label.image = None  # type: ignore[attr-defined]
        if self.thumb_inflight:
            self.after(80, self._poll_thumbnails)

    def update_ui(self) -> None:
        n_total = len(self.videos)
        n_sel = len(self.selected)

        # Show quality summary ONLY after a video is loaded
        if n_total > 0:
            active = self.targets() or self.selected or self.videos
            self.quality_info_label.configure(text=self._quality_summary(active))
            if not self.quality_info_row.winfo_manager():
                self.quality_info_row.pack(fill="x", pady=(0, 6), before=self.save_row)
            self.status.configure(
                text=f"{plural(n_total, 'video')} ready — Automatically downloads the highest quality. "
                "Existing files are never overwritten."
            )
        else:
            self.quality_info_row.pack_forget()
            self.status.configure(text="Paste a YouTube link above and click Add / Convert.")

        # Show Include scope row ONLY when more than one video is queued
        if n_total > 1:
            if not self.scope_row.winfo_manager():
                self.scope_row.pack(fill="x", pady=(0, 6), before=self.save_row)
        else:
            self.scope_row.pack_forget()
            if self.scope.get() != "all":
                self.scope.set("all")

        n_targets = len(self.targets())
        ext = self.fmt.get().upper()
        if n_targets:
            self.go.set_text(f"Download {ext}" if n_targets == 1 else f"Download {n_targets} {ext}s")
            self.go.set_enabled(not self.working)
        else:
            self.go.set_text(f"Download {ext}")
            self.go.set_enabled(False)

        self.add_btn.set_enabled(not self.working)
        self.paste_btn.set_enabled(not self.working)
        self.format_toggle.set_enabled(not self.working)
        busy_state = ["disabled"] if self.working else ["!disabled"]
        self.browse_btn.state(busy_state)
        self.remove_btn.state(["!disabled"] if (n_sel and not self.working) else ["disabled"])
        self.clear_btn.state(["!disabled"] if (n_total and not self.working) else ["disabled"])
        self.open_btn.state(["!disabled"] if (n_sel == 1 and not self.working) else ["disabled"])

    def remove_selected(self) -> None:
        if self.working or not self.selected:
            return
        sel_urls = {v.url for v in self.selected}
        first_idx = next((i for i, v in enumerate(self.videos) if v.url in sel_urls), 0)
        self.videos = [v for v in self.videos if v.url not in sel_urls]
        self.selected = self.videos[first_idx:first_idx + 1]
        self.refresh_table()
        self.update_preview()
        self.update_ui()

    def clear_queue(self) -> None:
        if self.working:
            return
        self.videos.clear()
        self.selected.clear()
        self.refresh_table()
        self.update_preview()
        self.update_ui()

    def open_selected_url(self) -> None:
        if not self.selected:
            return
        try:
            url = dl.normalize_url(self.selected[0].url)
            webbrowser.open(url)
        except Exception as ex:
            messagebox.showerror("Cannot open link", str(ex), parent=self)

    # ---- background tasks

    def add_url(self) -> None:
        if self.working:
            return
        raw = self.get_url_text()
        try:
            url = dl.normalize_url(raw)
        except ValueError as ex:
            messagebox.showwarning("Invalid URL", str(ex), parent=self)
            self._clear_placeholder()
            self.url_entry.focus_set()
            return

        self.working = True
        self.config(cursor="watch")
        self.update_ui()

        cancel_event = threading.Event()
        dialog = ProgressDialog(self, "Fetching video info…", cancel_event)
        state = {
            "heading": "Fetching video info…",
            "detail": "Contacting YouTube…",
            "fraction": None,
            "done": False,
            "result": None,
            "error": None,
            "cancelled": False,
        }
        lock = threading.Lock()

        def on_progress(i: int, total: int, title: str) -> None:
            with lock:
                if total > 1:
                    state["heading"] = f"Fetching playlist ({i} of {total})…"
                    state["detail"] = short(title, 60)
                    state["fraction"] = (i - 1) / total
                else:
                    state["heading"] = "Fetching video info…"
                    state["detail"] = title
                    state["fraction"] = None

        def worker():
            try:
                res = dl.fetch_url(url, progress=on_progress, cancel_event=cancel_event)
                with lock:
                    state["result"] = res
            except dl.DownloadCancelled:
                with lock:
                    state["cancelled"] = True
            except Exception as ex:
                with lock:
                    state["error"] = ex
            finally:
                with lock:
                    state["done"] = True

        threading.Thread(target=worker, daemon=True).start()
        self.after(60, lambda: self._poll_fetch(state, lock, dialog))

    def _poll_fetch(self, state: dict, lock: threading.Lock, dialog: ProgressDialog) -> None:
        if not self.winfo_exists():
            return
        with lock:
            done = state["done"]
            heading = state["heading"]
            detail = state["detail"]
            fraction = state["fraction"]
            result = state["result"]
            error = state["error"]
            cancelled = state["cancelled"]

        if not done:
            if dialog.winfo_exists():
                dialog.update_state(heading, detail, fraction)
            self.after(60, lambda: self._poll_fetch(state, lock, dialog))
            return

        dialog.close()
        self.config(cursor="")
        self.working = False

        if cancelled:
            self.update_ui()
            return
        if error:
            self.update_ui()
            messagebox.showerror("Could not fetch video", str(error), parent=self)
            return

        existing_urls = {v.url for v in self.videos}
        added = [v for v in (result or []) if v.url not in existing_urls]
        if not added:
            self.update_ui()
            messagebox.showinfo("Already added", "That video is already in your queue.", parent=self)
            return

        self.videos.extend(added)
        if self.focus_get() is self.url_entry:
            self.set_url_text("")
        else:
            self._show_placeholder()
        self.selected = [added[0]] if len(added) == 1 else []
        self.refresh_table()
        if self.videos:
            self.tree.see(str(len(self.videos) - 1))
        self.update_preview()
        self.update_ui()

    def download(self) -> None:
        if self.working:
            return
        items = self.targets()
        if not items:
            return

        folder = os.path.normpath(self.save_dir.get().strip() or default_download_dir())
        if not os.path.isdir(folder):
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as ex:
                messagebox.showerror("Invalid folder", f"Could not create save folder:\n{ex}", parent=self)
                return

        fmt = self.fmt.get()
        quality_spec = {"mode": "mp3", "kbps": 320} if fmt == "mp3" else {"mode": "best"}

        self.working = True
        self.config(cursor="watch")
        self.update_ui()

        cancel_event = threading.Event()
        dialog = ProgressDialog(self, "Downloading…", cancel_event)
        state = {
            "heading": f"Downloading 1 of {len(items)}…",
            "detail": "Preparing…",
            "fraction": None,
            "done": False,
            "result": None,
            "error": None,
            "cancelled": False,
        }
        lock = threading.Lock()

        def on_progress(idx: int, total: int, title: str, frac: float | None, detail: str) -> None:
            with lock:
                if idx == 0:
                    state["heading"] = title
                elif total > 1:
                    state["heading"] = f"Downloading {idx} of {total}: {short(title, 38)}"
                else:
                    state["heading"] = f"Downloading: {short(title, 44)}"
                state["detail"] = detail
                state["fraction"] = frac

        def worker():
            try:
                saved = dl.download_batch(
                    videos=items,
                    folder=folder,
                    fmt=fmt,
                    quality_spec=quality_spec,
                    progress_cb=on_progress,
                    cancel_event=cancel_event,
                )
                with lock:
                    state["result"] = saved
            except dl.DownloadCancelled:
                with lock:
                    state["cancelled"] = True
            except Exception as ex:
                with lock:
                    state["error"] = ex
            finally:
                with lock:
                    state["done"] = True

        threading.Thread(target=worker, daemon=True).start()
        self.after(60, lambda: self._poll_download(state, lock, dialog, folder, fmt))

    def _poll_download(
        self,
        state: dict,
        lock: threading.Lock,
        dialog: ProgressDialog,
        folder: str,
        fmt: str,
    ) -> None:
        if not self.winfo_exists():
            return
        with lock:
            done = state["done"]
            heading = state["heading"]
            detail = state["detail"]
            fraction = state["fraction"]
            result = state["result"]
            error = state["error"]
            cancelled = state["cancelled"]

        if not done:
            if dialog.winfo_exists():
                dialog.update_state(heading, detail, fraction)
            self.after(60, lambda: self._poll_download(state, lock, dialog, folder, fmt))
            return

        dialog.close()
        self.config(cursor="")
        self.working = False
        self.update_ui()

        if cancelled:
            messagebox.showinfo("Cancelled", "Download cancelled.", parent=self)
            return
        if error:
            messagebox.showerror("Download failed", str(error), parent=self)
            return

        saved = result or []
        if len(saved) == 1:
            target = saved[0]
            what = f"the {fmt.upper()} file"
            allowed = (f".{fmt.lower()}",)
            expect_dir = False
        else:
            target = folder
            what = "the folder"
            allowed = None
            expect_dir = True

        if messagebox.askyesno(
            "Done",
            f"Saved {plural(len(saved), 'file')} to:\n{target}\n\nOpen {what} now?",
            parent=self,
        ):
            try:
                open_path(target, expect_dir=expect_dir, allowed_exts=allowed)
            except Exception as ex:
                messagebox.showerror("Cannot open output", str(ex), parent=self)


def main() -> None:
    App().mainloop()


if __name__ == "__main__":
    main()
