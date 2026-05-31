# ICAEW Offline

GUI tool to download course videos from FI Learn (First Intuition / H5P CDN) for offline study, with optional AI-generated subtitles.

## Requirements

- Python 3.10+
- ffmpeg (system-level)

### macOS
```bash
brew install ffmpeg
```

### Windows
```bash
winget install ffmpeg
```

## Usage

```bash
python3 download-video.py
```

The script creates its own virtual environment and installs dependencies automatically on first run — no manual setup needed.

### Downloading a video

1. Log into **FI Learn** in Chrome
2. Open DevTools (**F12**) → **Network** tab
3. Play the video you want
4. Filter for `cdn.h5p.com` — right-click the `.mp4` URL → **Copy link address**
5. In the app, click **Paste** (or ⌘V)
6. Choose your output folder (defaults to `downloads/`)
7. Optionally check **Generate subtitles** for AI-generated `.srt` subtitles
8. Click **Download**

After download, a built-in video player opens in your browser with subtitles loaded.

### Transcribing an existing video

Already downloaded an MP4? Click **Transcribe local file…** to generate subtitles from it without re-downloading.

## Features

- **Self-bootstrapping** — handles venv creation and pip install automatically
- **Progress bar** with live log
- **Whisper medium model** — high-quality English subtitles
- **Built-in HTML5 player** — no VLC or external player needed
- **SSL-tolerant** — works on corporate networks with self-signed certificates
- **Cross-platform** — macOS and Windows

## Output

| File | Description |
|---|---|
| `downloads/<name>.mp4` | Downloaded video |
| `downloads/<name>.srt` | AI-generated subtitles (if enabled) |
| `downloads/<name>.html` | Built-in player page |

## Architecture

```
download-video.py    # Single-file app — everything in one place
├── Bootstrap        # Creates .venv, pip installs deps, re-launches inside venv
├── _Worker          # Background thread: download → transcribe → build player
├── _App             # Tkinter GUI (main thread)
├── _Log             # Thread-safe log buffer (worker writes, GUI polls)
└── .fidownload.cfg  # Remembers last output folder (auto-created)
```
