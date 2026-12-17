# Omarchy Meeting HUD

[![CI](https://github.com/sumoward/omarchy-meeting-hud/actions/workflows/ci.yml/badge.svg)](https://github.com/sumoward/omarchy-meeting-hud/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-1f7a4c.svg)](LICENSE)
[![Omarchy](https://img.shields.io/badge/Omarchy-Quattro%204.5%2B-2b6777.svg)](https://omarchy.org)
[![Hyprland + PipeWire](https://img.shields.io/badge/Hyprland%20%2B-PipeWire-3b82f6.svg)](https://hyprland.org)

A cross-app Meeting HUD shell plugin for **Omarchy Quattro (4.5 / 4.6+)** that brings a unified call bar, microphone/camera guard, automatic Do Not Disturb, and optional local transcription across **Google Meet**, **Zoom**, **Slack Huddles**, and **Microsoft Teams** (plus Webex, Jitsi Meet, and Discord voice).

![Omarchy Meeting HUD bar pill and expandable panel preview](docs/images/hud-preview.svg)

## Supported Apps

| App | Browser tab / PWA | Native desktop app |
| --- | --- | --- |
| **Google Meet** | Yes | Yes (Chromium PWA) |
| **Zoom** | Yes | Yes (ignores idle launcher) |
| **Slack Huddles** | Yes | Yes (ignores regular chat) |
| **Microsoft Teams** | Yes | Yes |
| **Webex / Jitsi / Discord Voice** | Yes | Yes |

## Architecture

```mermaid
flowchart LR
    Sources[Hyprland · PipeWire · V4L2] -->|scripts/meeting-probe.py| Service[Service.qml Singleton]
    Service --> Bar[BarWidget.qml<br/>Top/Side Bar Pill + HUD Panel]
    Service --> DND[Omarchy Auto-DND<br/>Restores prior state on call end]
    Service -->|scripts/meeting-transcribe.py| Notes[Local Whisper + Markdown Notes<br/>~/Documents/Meeting Notes/]
```

## Features

- **Cross-app active call detection** across browser tabs/PWAs and native desktop apps on Hyprland + PipeWire (`hyprctl clients -j`, `pw-dump`, `wpctl`, and user-owned V4L2 `/dev/video*` handles).
- **Unified Omarchy shell HUD** (`service` + `bar-widget`):
  - Single headless `Service.qml` singleton (no duplicate polling across monitors) driven by Hyprland and PipeWire events.
  - Compact top/side bar pill (supports horizontal, vertical, and Omarchy 4.6 transparent bars) with live status dot, app badge, elapsed call timer, and mic/cam indicators.
  - Expandable `KeyboardPanel` HUD with one-click jump-to-meeting-window, mic/cam status cards, DND toggle, and local transcription controls.
- **Mic & Camera Guard**:
  - Live microphone (muted / ready / LIVE) and camera (ON / Off) indicators.
  - One-click (right-click bar pill, panel button, or `[m]` key) global PipeWire source mute toggle.
  - Visual warnings when your mic is live outside a detected meeting (`MIC LIVE`), your camera is active outside a meeting (`CAM ON`), or your mic is unmuted while the meeting window is unfocused.
- **Auto-DND**:
  - Automatically enables Omarchy Do Not Disturb (`omarchy-shell notifications setDnd true`) when a call starts and restores it when the call ends (after a configurable grace period).
  - Never turns off DND if you had manually enabled it before the call.
- **Local Transcription & Meeting Notes**:
  - One-click local audio capture (`pw-record` / `parec` / `ffmpeg`) and local-only transcription via `whisper.cpp`, `faster-whisper`, or `openai-whisper`.
  - Saves clean timestamped Markdown notes with YAML frontmatter to `~/Documents/Meeting Notes/` (configurable).
  - Degrades gracefully when no transcription binary is installed: still lets you create timestamped Markdown meeting notes immediately.

## Installation

Install directly from GitHub via Omarchy's plugin CLI:

```bash
omarchy plugin add https://github.com/sumoward/omarchy-meeting-hud.git --enable
```

Or install manually into `~/.config/omarchy/plugins/`:

```bash
git clone https://github.com/sumoward/omarchy-meeting-hud.git ~/.config/omarchy/plugins/io.github.sumoward.meeting-hud
omarchy-shell shell rescanPlugins
omarchy plugin enable io.github.sumoward.meeting-hud
```

Validate locally before enabling:

```bash
omarchy plugin validate ~/.config/omarchy/plugins/io.github.sumoward.meeting-hud
qmllint -I "$OMARCHY_PATH/shell" ~/.config/omarchy/plugins/io.github.sumoward.meeting-hud/*.qml
```

## Removal

```bash
omarchy plugin remove io.github.sumoward.meeting-hud
```

## Controls & Hotkeys

### Bar Pill
- **Left-click**: Open / close the Meeting HUD panel
- **Right-click**: Toggle global microphone mute
- **Middle-click**: Focus the active meeting window

### Inside the HUD Panel
- `Esc`: Close panel
- `m`: Toggle microphone mute
- `d`: Toggle Do Not Disturb
- `t`: Start / stop local transcription
- `f`: Focus active meeting window
- `r`: Refresh probe

### Optional Hyprland Keybindings

Add any of these to `~/.config/hypr/bindings.conf`:

```ini
bind = SUPER SHIFT, M, exec, omarchy-shell io.github.sumoward.meeting-hud toggleMute
bind = SUPER SHIFT, H, exec, omarchy-shell io.github.sumoward.meeting-hud togglePanel
bind = SUPER SHIFT, T, exec, omarchy-shell io.github.sumoward.meeting-hud toggleTranscription
```

## Configuration

Customize widget settings under `bar.layout` in `~/.config/omarchy/shell.json`:

```json
{
  "id": "io.github.sumoward.meeting-hud",
  "autoDnd": true,
  "showWhenIdle": false,
  "micGuardEnabled": true,
  "camGuardEnabled": true,
  "warnHotMicOutsideMeeting": true,
  "callEndGraceMs": 4000,
  "pollIntervalMs": 5000,
  "transcriptBackend": "auto",
  "transcriptDir": "",
  "whisperModel": "base.en",
  "whisperModelPath": ""
}
```

## External Dependencies

### Required (pre-installed on Omarchy / Arch + Hyprland)
- `omarchy-shell` (Omarchy Quattro 4.5 / 4.6+ Quickshell host)
- `hyprctl` (Hyprland)
- `pw-dump` and `wpctl` (PipeWire + WirePlumber)
- `python3` (standard library only; no pip packages required)

### Optional (for Local Transcription)
- Audio capture: `pw-record` (PipeWire, usually pre-installed), `parec`, or `ffmpeg`
- Local transcription engine (any one of):
  - `whisper.cpp` (`pacman -S whisper.cpp` + a GGML model in `~/.local/share/whisper.cpp/models/ggml-base.en.bin`)
  - `faster-whisper` with a pre-downloaded or converted local CTranslate2 model directory containing `model.bin`, `config.json`, and `tokenizer.json` in `~/.local/share/faster-whisper/models/<model>` (or set `whisperModelPath`). Recording verifies the local model and tokenizer files up front and loads strictly offline (`local_files_only=True`) so stopping a recording never triggers network downloads.
  - `openai-whisper` (`whisper` CLI)

If none of these are installed, the HUD works normally and provides a **Quick Note** button for timestamped Markdown meeting notes.

## Development & Tests

Run the automated test suite (Node.js + Python 3, zero external test dependencies):

```bash
node --test tests/test_meeting_logic.mjs
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).

## Documentation

- **[GitHub Wiki](https://github.com/sumoward/omarchy-meeting-hud/wiki)** — Setup guide, architecture overview, usage FAQ, and AI lessons learned
- **[Contributing](CONTRIBUTING.md)** — How to report issues and submit changes
- **[Security Policy](SECURITY.md)** — How to report a vulnerability
- **[Code of Conduct](CODE_OF_CONDUCT.md)** — Community standards for contributors

## Styling

Financial Times look and feel: salmon paper (`#fff1e5`), dark ink (`#33302e`), claret (`#990f3d`) and teal (`#0d7680`) accents, clean rules and serif display headings. Status colours for warnings/errors are retained. Preview images may need recapture on Omarchy to reflect the current styling.
