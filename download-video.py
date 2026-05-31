#!/usr/bin/env python3
"""
ICAEW Offline — Video Downloader

Paste the MP4 URL from Chrome DevTools, pick an output folder,
optionally generate .srt subtitles with Whisper.

Just run it — the script handles venv + pip install automatically:

    python3 download-video.py

System requirement (not pip-installable):
    macOS:   brew install ffmpeg
    Windows: winget install ffmpeg   (or download from ffmpeg.org)
"""

import os
import subprocess
import sys
import venv
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
VENV_DIR = SCRIPT_DIR / ".venv"
VENV_PYTHON = (
    VENV_DIR / "Scripts" / "python.exe"   # Windows
    if sys.platform == "win32"
    else VENV_DIR / "bin" / "python3"
)

# ═══════════════════════════════════════════════════════════════════════════════
#  Bootstrap: ensure venv exists, install deps, re-launch inside venv
# ═══════════════════════════════════════════════════════════════════════════════

_DEPS = [
    "openai-whisper",
    "requests",
]


def _in_venv() -> bool:
    return sys.executable == str(VENV_PYTHON)


def _bootstrap() -> None:
    if _in_venv():
        return  # already inside venv, proceed to GUI

    if not VENV_DIR.exists():
        print("→ Creating .venv …", end=" ", flush=True)
        venv.create(VENV_DIR, with_pip=True)
        print("ok")

    print("→ Installing packages …", end=" ", flush=True)
    subprocess.run(
        [str(VENV_PYTHON), "-m", "pip", "install", "-q"] + _DEPS,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    print("ok")

    print("→ Launching app …\n")
    os.execv(str(VENV_PYTHON), [str(VENV_PYTHON), __file__])


# ═══════════════════════════════════════════════════════════════════════════════
#  GUI (only reached after bootstrap re-launch)
# ═══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    _bootstrap()

# ── Below: imports that don't exist outside the venv ─────────────────────────

import threading
import urllib.parse
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import requests
import whisper

# ── macOS Dock visibility ────────────────────────────────────────────────────
try:
    from Foundation import NSBundle
    bundle = NSBundle.mainBundle()
    if bundle:
        info = bundle.localizedInfoDictionary() or bundle.infoDictionary()
        if info:
            info["LSBackgroundOnly"] = "0"
except Exception:
    pass


# ── Preferences (remember last output folder) ────────────────────────────────
def _cfg_dir() -> Path:
    """OS-standard config directory — no clutter in the project root."""
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    p = base / "icaew-offline"
    p.mkdir(parents=True, exist_ok=True)
    return p


CFG_FILE = _cfg_dir() / "output-folder.txt"


def _load_outdir() -> Path:
    if CFG_FILE.exists():
        p = Path(CFG_FILE.read_text().strip())
        if p.exists():
            return p
    return SCRIPT_DIR / "downloads"


def _save_outdir(p: Path) -> None:
    CFG_FILE.write_text(str(p))


# ── Thread-safe log (worker writes, GUI polls) ───────────────────────────────
class _Log:
    def __init__(self, widget: tk.Text):
        self._widget = widget
        self._lines: list[str] = []
        self._lock = threading.Lock()

    def write(self, msg: str) -> None:
        with self._lock:
            self._lines.append(msg)

    def flush(self) -> None:
        with self._lock:
            while self._lines:
                self._widget.insert(tk.END, self._lines.pop(0) + "\n")
            self._widget.see(tk.END)
        self._widget.after(150, self.flush)


# ── Timestamp helpers ────────────────────────────────────────────────────────
def _fmt_ts(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ── Background worker ────────────────────────────────────────────────────────
class _Worker:
    def __init__(
        self,
        url: str,
        out: Path,
        want_subtitles: bool,
        log: _Log,
        on_progress: callable,
        on_done: callable,
    ):
        self._url = url
        self._out = out
        self._want_subtitles = want_subtitles
        self._log = log
        self._cb_progress = on_progress
        self._cb_done = on_done

    def run(self) -> None:
        try:
            video = self._download()
            srt = None
            if self._want_subtitles:
                srt = self._transcribe(video)  # whisper handles video directly
            self._cb_done(True, video, srt)
        except Exception as e:
            self._log.write(f"[ERROR] {e}")
            self._cb_done(False, None, None)

    def _download(self) -> Path:
        parsed = urllib.parse.urlparse(self._url)
        name = os.path.basename(parsed.path)
        if "?" in name:
            name = name.split("?")[0]
        if not name.endswith(".mp4"):
            name = "video.mp4"
        path = self._out / name

        self._log.write(f"Downloading {name} …")
        try:
            resp = requests.get(self._url, stream=True, timeout=120)
            resp.raise_for_status()
        except requests.exceptions.SSLError:
            self._log.write("  (SSL verify failed — retrying without verification)")
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            resp = requests.get(self._url, stream=True, timeout=120, verify=False)
            resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))

        with open(path, "wb") as f:
            dl = 0
            for chunk in resp.iter_content(chunk_size=65536):
                f.write(chunk)
                dl += len(chunk)
                if total:
                    self._cb_progress(int(min(dl / total * 90, 90)))

        mb = path.stat().st_size / 1024 / 1024
        self._log.write(f"  ✓ {mb:.1f} MB")
        return path

    def _transcribe(self, video: Path) -> Path:
        srt = video.with_suffix(".srt")
        self._log.write("Loading Whisper model (small, ~460 MB first run) …")
        self._cb_progress(93)

        # Whisper's model download may also hit SSL issues on corporate networks
        import ssl as _ssl
        _orig_ctx = _ssl._create_default_https_context
        _ssl._create_default_https_context = _ssl._create_unverified_context
        try:
            model = whisper.load_model("small")
        finally:
            _ssl._create_default_https_context = _orig_ctx

        self._log.write("Transcribing — this may take a few minutes …")
        self._cb_progress(95)
        result = model.transcribe(str(video), language="en", task="transcribe", verbose=False)

        with open(srt, "w") as f:
            for i, seg in enumerate(result["segments"], 1):
                f.write(f"{i}\n{_fmt_ts(seg['start'])} --> {_fmt_ts(seg['end'])}\n{seg['text'].strip()}\n\n")

        self._log.write(f"  ✓ {srt.name}")
        return srt

    @staticmethod
    def build_player(video: Path, srt: Path | None) -> Path:
        """Create a self-contained HTML5 player with embedded subtitles.

        Embedding subtitles directly (instead of using <track>) avoids
        CORS restrictions on file:// URLs — works fully offline.
        """
        html = video.with_suffix(".html")

        # Read SRT content for embedding (if present)
        srt_json = "null"
        if srt and srt.exists():
            srt_text = srt.read_text()
            srt_json = srt_text.encode("unicode_escape").decode("ascii")

        html.write_text(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{video.name}</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ background:#000; }}
  #wrap {{ position:relative; margin:0 auto; max-width:100vw; }}
  video {{ display:block; width:100%; max-height:100vh; outline:none; }}
  #subs {{
    position:absolute; bottom:12%; left:5%; right:5%; text-align:center;
    pointer-events:none; z-index:2;
  }}
  .cue {{
    display:inline; padding:4px 12px; border-radius:6px;
    background:rgba(0,0,0,0.75); color:#fff;
    font:18px/1.5 -apple-system, sans-serif;
  }}
</style>
</head>
<body>
<div id="wrap">
  <video id="vid" controls autoplay>
    <source src="{video.name}" type="video/mp4">
  </video>
  <div id="subs"></div>
</div>
<script>
(function() {{
  const SUB_RAW = "{srt_json}";
  if (!SUB_RAW || SUB_RAW === "null") return;

  const video = document.getElementById("vid");
  const subs  = document.getElementById("subs");

  // Parse SRT → array of {{start, end, text}}
  const cues = [];
  SUB_RAW.split("\\n\\n").forEach(function(block) {{
    const lines = block.trim().split("\\n");
    if (lines.length < 3) return;
    const m = lines[1].match(
      /(\\d{{2}}:\\d{{2}}:\\d{{2}}[,.]\\d{{3}})\\s*-->\\s*(\\d{{2}}:\\d{{2}}:\\d{{2}}[,.]\\d{{3}})/
    );
    if (!m) return;
    cues.push({{
      start: toSec(m[1]),
      end:   toSec(m[2]),
      text:  lines.slice(2).join(" ").replace(/\\\\/g, ""),
    }});
  }});

  function toSec(ts) {{
    const parts = ts.split(/:|,/);
    return (+parts[0])*3600 + (+parts[1])*60 + (+parts[2]) + (+parts[3])/1000;
  }}

  // Show matching cue on timeupdate
  video.addEventListener("timeupdate", function() {{
    const t = video.currentTime;
    for (let i = cues.length - 1; i >= 0; i--) {{
      if (t >= cues[i].start && t <= cues[i].end) {{
        subs.innerHTML = '<span class="cue">' + cues[i].text + "</span>";
        return;
      }}
    }}
    subs.innerHTML = "";
  }});
}})();
</script>
</body>
</html>""")
        return html


# ── GUI ──────────────────────────────────────────────────────────────────────
class _App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("ICAEW Offline")
        self.root.geometry("680x460")
        self.root.resizable(True, True)
        self._running = False

        style = ttk.Style()
        style.theme_use("aqua" if sys.platform == "darwin" else "clam")

        main = ttk.Frame(self.root, padding=16)
        main.pack(fill=tk.BOTH, expand=True)

        # URL
        ttk.Label(main, text="Video URL").pack(anchor=tk.W)
        url_frame = ttk.Frame(main)
        url_frame.pack(fill=tk.X, pady=(4, 12))
        self._url_var = tk.StringVar()
        self._url_entry = ttk.Entry(url_frame, textvariable=self._url_var, font=("Menlo", 10))
        self._url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(url_frame, text="Paste", command=self._paste).pack(side=tk.RIGHT, padx=(6, 0))

        # Output
        ttk.Label(main, text="Output folder").pack(anchor=tk.W)
        out_frame = ttk.Frame(main)
        out_frame.pack(fill=tk.X, pady=(4, 12))
        self._out_var = tk.StringVar(value=str(_load_outdir()))
        ttk.Entry(out_frame, textvariable=self._out_var, font=("Menlo", 10)).pack(
            side=tk.LEFT, fill=tk.X, expand=True
        )
        ttk.Button(out_frame, text="Browse…", command=self._browse).pack(side=tk.RIGHT, padx=(6, 0))

        # Subtitles toggle
        self._sub_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            main,
            text="Generate subtitles (.srt) with Whisper",
            variable=self._sub_var,
        ).pack(anchor=tk.W, pady=(0, 12))

        # Progress
        self._bar = ttk.Progressbar(main, mode="determinate", maximum=100)
        self._bar.pack(fill=tk.X, pady=(0, 4))

        # Log
        log_frame = ttk.LabelFrame(main, text="Log", padding=6)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 12))
        self._log_widget = tk.Text(
            log_frame, height=10, wrap=tk.WORD, state=tk.NORMAL,
            font=("Menlo", 10), bg="#1e1e1e", fg="#d4d4d4",
            insertbackground="white", relief=tk.FLAT,
        )
        self._log_widget.pack(fill=tk.BOTH, expand=True)
        scroll = ttk.Scrollbar(log_frame, command=self._log_widget.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._log_widget.configure(yscrollcommand=scroll.set)

        self._log = _Log(self._log_widget)
        self._log.flush()

        # Button row
        btn_frame = ttk.Frame(main)
        btn_frame.pack(anchor=tk.E, fill=tk.X)

        ttk.Button(
            btn_frame, text="Transcribe local file…",
            command=self._on_transcribe_local
        ).pack(side=tk.LEFT)

        self._btn = ttk.Button(
            btn_frame, text="Download", command=self._on_download
        )
        self._btn.pack(side=tk.RIGHT, padx=(12, 0))

        # Shortcuts
        self.root.bind("<Escape>", lambda _: self.root.destroy())
        self.root.bind("<Command-v>", lambda _: self._paste())
        self.root.protocol("WM_DELETE_WINDOW", self.root.destroy)

        self.root.mainloop()

    def _paste(self):
        try:
            txt = self.root.clipboard_get()
            if txt.strip():
                self._url_var.set(txt.strip())
        except Exception:
            pass

    def _browse(self):
        d = filedialog.askdirectory(mustexist=True)
        if d:
            self._out_var.set(d)

    def _on_download(self):
        if self._running:
            return
        url = self._url_var.get().strip()
        if not url:
            messagebox.showwarning("Missing URL", "Paste the MP4 URL first.")
            return
        out = Path(self._out_var.get())
        out.mkdir(parents=True, exist_ok=True)
        _save_outdir(out)

        self._running = True
        self._btn.configure(state=tk.DISABLED)
        self._log_widget.delete("1.0", tk.END)
        self._log_widget.insert(tk.END, f"Output: {out}\n\n")

        def progress(pct):
            self.root.after(0, lambda: self._bar.configure(value=pct))

        def done(ok, video, srt):
            self._running = False
            self.root.after(0, lambda: self._btn.configure(state=tk.NORMAL))
            self.root.after(0, lambda: self._bar.configure(value=(100 if ok else 0)))
            if ok:
                html = _Worker.build_player(video, srt)
                self._log.write("━" * 40)
                self._log.write(f"✓ Video:      {video.name}")
                if srt:
                    self._log.write(f"✓ Subtitles:  {srt.name}")
                self._log.write(f"▶ Player:     {html.name}")
                self._log.write("Done!")
                # Open the player in the default browser
                import webbrowser
                webbrowser.open(str(html))
                self.root.after(0, lambda: messagebox.showinfo(
                    "Done",
                    f"Saved to:\n{video}\n\nPlayer opened in browser."
                ))

        threading.Thread(
            target=_Worker(url, out, self._sub_var.get(), self._log, progress, done).run,
            daemon=True,
        ).start()

    def _on_transcribe_local(self):
        """Transcribe an already-downloaded MP4 file."""
        if self._running:
            return
        path = filedialog.askopenfilename(
            title="Select video to transcribe",
            filetypes=[("MP4 videos", "*.mp4"), ("All files", "*.*")],
        )
        if not path:
            return

        video = Path(path)
        self._running = True
        self._btn.configure(state=tk.DISABLED)
        self._log_widget.delete("1.0", tk.END)
        self._log_widget.insert(tk.END, f"Transcribing: {video.name}\n\n")

        def progress(pct):
            self.root.after(0, lambda: self._bar.configure(value=pct))

        def done(ok, _, srt):
            self._running = False
            self.root.after(0, lambda: self._btn.configure(state=tk.NORMAL))
            self.root.after(0, lambda: self._bar.configure(value=(100 if ok else 0)))
            if ok and srt:
                html = _Worker.build_player(video, srt)
                self._log.write("━" * 40)
                self._log.write(f"✓ Subtitles:  {srt.name}")
                self._log.write(f"▶ Player:     {html.name}")
                self._log.write("Done!")
                import webbrowser
                webbrowser.open(str(html))
                self.root.after(0, lambda: messagebox.showinfo(
                    "Done", f"Subtitles saved to:\n{srt}"
                ))

        # Build a one-shot worker that only transcribes
        class _TranscribeOnly(_Worker):
            def run(self):
                try:
                    s = self._transcribe(video)
                    self._cb_done(True, video, s)
                except Exception as e:
                    self._log.write(f"[ERROR] {e}")
                    self._cb_done(False, None, None)

        worker = _TranscribeOnly(
            url="",  # not used
            out=video.parent,
            want_subtitles=True,
            log=self._log,
            on_progress=progress,
            on_done=done,
        )
        threading.Thread(target=worker.run, daemon=True).start()


if __name__ == "__main__":
    _App()
