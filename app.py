"""YouTube Downloader: download YouTube videos as MP4 or MP3 in all available qualities."""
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

ACCENT, SEL_BG = "#2f6fdf", "#dce8fb"
THUMB_W, THUMB_H = 144, 81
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


def option_row(parent, row: int, label: str, var, choices, command) -> None:
    ttk.Label(parent, text=label + ":").grid(row=row, column=0, sticky="w", padx=(0, 10), pady=2)
    for col, (text, value) in enumerate(choices, 1):
        ttk.Radiobutton(parent, text=text, value=value, variable=var, command=command).grid(
            row=row, column=col, sticky="w", padx=(0, 14)
        )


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
        self.geometry("940x640")
        self.minsize(760, 520)

        self.working = False
        self.videos: list[dl.VideoInfo] = []
        self.selected: list[dl.VideoInfo] = []
        self.thumb_cache: dict[str, tk.PhotoImage | None] = {}
        self.thumb_inflight: set[str] = set()
        self.thumb_results: dict[str, bytes | None] = {}
        self.thumb_lock = threading.Lock()
        self.quality_map: dict[str, dict] = {}
        self.current_preview_url: str | None = None

        self.url_var = tk.StringVar()
        self.fmt = tk.StringVar(value="mp4")
        self.quality_var = tk.StringVar()
        self.scope = tk.StringVar(value="all")
        self.save_dir = tk.StringVar(value=default_download_dir())

        style = ttk.Style(self)
        if IS_MAC:
            style.configure("Accent.TButton", padding=(18, 10))
        else:
            style.configure("Accent.TButton", font=("Segoe UI", 10, "bold"), padding=(18, 10))

        main = ttk.Frame(self, padding=12)
        main.pack(fill="both", expand=True)

        # ---- Top URL input bar
        url_bar = ttk.Frame(main)
        url_bar.pack(fill="x", pady=(0, 8))
        ttk.Label(url_bar, text="YouTube URL:").pack(side="left", padx=(0, 8))
        self.url_entry = ttk.Entry(url_bar, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _e: self.add_url())
        self.paste_btn = ttk.Button(url_bar, text="Paste", command=self.paste_url)
        self.paste_btn.pack(side="left", padx=(6, 0))
        self.add_btn = ttk.Button(url_bar, text="Add", command=self.add_url)
        self.add_btn.pack(side="left", padx=(6, 0))

        # ---- Queue toolbar
        bar = ttk.Frame(main)
        bar.pack(fill="x", pady=(0, 6))
        self.remove_btn = ttk.Button(bar, text="Remove", command=self.remove_selected)
        self.remove_btn.pack(side="left")
        self.clear_btn = ttk.Button(bar, text="Clear", command=self.clear_queue)
        self.clear_btn.pack(side="left", padx=(6, 0))
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=10)
        self.open_btn = ttk.Button(bar, text="Open on YouTube", command=self.open_selected_url)
        self.open_btn.pack(side="left")
        ttk.Label(
            bar,
            text="Double-click an item to open it on YouTube",
            foreground="#7a7a7a",
        ).pack(side="right")

        # ---- Queue table
        body = ttk.Frame(main)
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        cols = ("n", "title", "duration", "best", "channel")
        self.tree = t = ttk.Treeview(body, columns=cols, show="headings", selectmode="extended")
        for col, text, width, stretch, anchor in (
            ("n", "#", 40, False, "w"),
            ("title", "Title", 360, True, "w"),
            ("duration", "Duration", 80, False, "center"),
            ("best", "Best Quality", 145, False, "w"),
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
            text="Paste a YouTube video or playlist URL above and click “Add”",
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

        # ---- Selected video preview card
        preview_outer = tk.Frame(main, bg="#d8d8d8", padx=1, pady=1)
        preview_outer.pack(fill="x", pady=(8, 0))
        preview = tk.Frame(preview_outer, bg="white", height=THUMB_H + 16)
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

        info_frame = tk.Frame(preview, bg="white")
        info_frame.place(x=THUMB_W + 20, y=10, relwidth=1.0, width=-(THUMB_W + 30), height=THUMB_H)
        self.preview_title = tk.Label(
            info_frame,
            text="No video selected",
            bg="white",
            fg="#222222",
            font=(UI_FONT, 10, "bold"),
            anchor="w",
        )
        self.preview_title.pack(fill="x", anchor="w")
        self.preview_meta = tk.Label(
            info_frame,
            text="Add a video URL above to inspect available qualities.",
            bg="white",
            fg="#555555",
            font=(UI_FONT, 9),
            anchor="w",
        )
        self.preview_meta.pack(fill="x", anchor="w", pady=(3, 0))
        self.preview_qualities = tk.Label(
            info_frame,
            text="",
            bg="white",
            fg="#777777",
            font=(UI_FONT, 9),
            anchor="w",
        )
        self.preview_qualities.pack(fill="x", anchor="w", pady=(3, 0))

        # ---- Bottom options grid (modeled on pdf-converter's PdfTab)
        opts = ttk.Frame(main)
        opts.pack(fill="x", pady=(10, 0))
        option_row(
            opts,
            0,
            "Format",
            self.fmt,
            [("MP4 (video)", "mp4"), ("MP3 (audio)", "mp3")],
            self.on_format_change,
        )

        ttk.Label(opts, text="Quality:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=3)
        self.quality_combo = ttk.Combobox(opts, textvariable=self.quality_var, state="readonly", width=44)
        self.quality_combo.grid(row=1, column=1, columnspan=2, sticky="w", pady=3)

        option_row(
            opts,
            2,
            "Include",
            self.scope,
            [("All videos", "all"), ("Selected only", "selected")],
            self.update_ui,
        )

        ttk.Label(opts, text="Save to:").grid(row=3, column=0, sticky="w", padx=(0, 10), pady=3)
        save_row = ttk.Frame(opts)
        save_row.grid(row=3, column=1, columnspan=3, sticky="ew", padx=(0, 16), pady=3)
        self.save_entry = ttk.Entry(save_row, textvariable=self.save_dir, state="readonly")
        self.save_entry.pack(side="left", fill="x", expand=True)
        self.browse_btn = ttk.Button(save_row, text="Browse…", command=self.browse_folder)
        self.browse_btn.pack(side="left", padx=(6, 0))

        self.status = ttk.Label(opts, foreground="gray")
        self.status.grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))

        self.go = ttk.Button(opts, style="Accent.TButton", command=self.download)
        self.go.grid(row=0, column=4, rowspan=5, sticky="e", padx=(8, 0))
        opts.columnconfigure(3, weight=1)

        self.refresh_table()
        self.refresh_quality_options(reset_to_best=True)
        self.update_ui()
        self.url_entry.focus_set()

    # ---- actions & helpers

    def focus_url_entry(self, _e=None):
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
            self.url_var.set(text)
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
        if self.scope.get() == "selected":
            return list(self.selected)
        return list(self.videos)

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
        self.refresh_quality_options(reset_to_best=True)
        self.update_preview()
        self.update_ui()

    def on_format_change(self) -> None:
        self.refresh_quality_options(reset_to_best=True)
        self.update_ui()

    def refresh_quality_options(self, reset_to_best: bool = False) -> None:
        # Show exact formats for the single target video when applicable.
        active = self.targets()
        if not active and len(self.selected) == 1:
            active = self.selected
        elif not active:
            active = self.videos

        if self.fmt.get() == "mp3":
            pairs = dl.build_mp3_options(active)
        else:
            pairs = dl.build_mp4_options(active)

        self.quality_map = {label: spec for label, spec in pairs}
        labels = [label for label, _spec in pairs]
        self.quality_combo.configure(values=labels)
        if reset_to_best or self.quality_var.get() not in self.quality_map:
            self.quality_var.set(labels[0])

    def update_preview(self) -> None:
        video = self.selected[0] if len(self.selected) == 1 else (
            self.videos[0] if len(self.videos) == 1 and not self.selected else None
        )
        if not video:
            self.current_preview_url = None
            self.thumb_label.configure(image="", text="No preview")
            self.thumb_label.image = None  # type: ignore[attr-defined]
            if len(self.selected) > 1:
                self.preview_title.configure(text=f"{len(self.selected)} videos selected")
                self.preview_meta.configure(text="Choose a format and quality below to batch download.")
                self.preview_qualities.configure(text="")
            else:
                self.preview_title.configure(text="No video selected")
                self.preview_meta.configure(text="Add a video URL above to inspect available qualities.")
                self.preview_qualities.configure(text="")
            return

        self.current_preview_url = video.thumbnail_url
        self.preview_title.configure(text=short(video.title, 82))
        meta_parts = [p for p in (video.channel, format_duration(video.duration), video.best_quality_label) if p and p != "—"]
        self.preview_meta.configure(text=" · ".join(meta_parts))
        if video.video_qualities:
            q_list = ", ".join(dict.fromkeys(q.short_label for q in video.video_qualities))
            self.preview_qualities.configure(text=f"Available: {short(q_list, 92)}")
        else:
            self.preview_qualities.configure(text="")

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
        self.refresh_quality_options(reset_to_best=False)
        n_total = len(self.videos)
        n_sel = len(self.selected)
        self.status["text"] = (
            f"{plural(n_total, 'video')} · {n_sel} selected   —   "
            "Highest quality is selected by default. Existing files are never overwritten."
        )
        n_targets = len(self.targets())
        ext = self.fmt.get().upper()
        if n_targets:
            self.go.configure(text=f"Download {n_targets} {ext}{'' if n_targets == 1 else 's'}")
            self.go.state(["!disabled"] if not self.working else ["disabled"])
        else:
            self.go.configure(text=f"Download {ext}")
            self.go.state(["disabled"])

        busy_state = ["disabled"] if self.working else ["!disabled"]
        self.add_btn.state(busy_state)
        self.paste_btn.state(busy_state)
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
        self.refresh_quality_options(reset_to_best=True)
        self.update_preview()
        self.update_ui()

    def clear_queue(self) -> None:
        if self.working:
            return
        self.videos.clear()
        self.selected.clear()
        self.refresh_table()
        self.refresh_quality_options(reset_to_best=True)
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
        raw = self.url_var.get().strip()
        try:
            url = dl.normalize_url(raw)
        except ValueError as ex:
            messagebox.showwarning("Invalid URL", str(ex), parent=self)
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
        self.url_var.set("")
        # Select the newly added item so its preview and exact qualities appear immediately.
        self.selected = [added[0]] if len(added) == 1 else []
        self.refresh_table()
        if self.videos:
            self.tree.see(str(len(self.videos) - 1))
        self.refresh_quality_options(reset_to_best=True)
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
        quality_label = self.quality_var.get()
        quality_spec = self.quality_map.get(quality_label, {"mode": "best"})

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
