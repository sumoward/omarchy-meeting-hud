#!/usr/bin/env python3
"""Local meeting audio capture and transcription runner for Omarchy Meeting HUD.

Supports local-only backends (whisper.cpp, faster-whisper, openai-whisper) with
graceful degradation when no transcription engine is installed. Stores transient
recording state under $XDG_STATE_HOME/omarchy/meeting-hud (0700), never /tmp.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

SRT_BLOCK_RE = re.compile(
    r"\d+\s*\n(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*\n(.*?)(?=\n\n|\Z)",
    re.DOTALL,
)


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(Path.home(), ".local", "state")
    path = Path(base) / "omarchy" / "meeting-hud"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def default_transcript_dir() -> Path:
    return Path.home() / "Documents" / "Meeting Notes"


def resolve_transcript_dir(configured: str) -> Path:
    if configured and configured.strip():
        return Path(os.path.expanduser(configured.strip()))
    return default_transcript_dir()


def slugify(text: str, max_len: int = 48) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "meeting").strip().lower()).strip("-")
    if not clean:
        clean = "meeting"
    return clean[:max_len].rstrip("-") or "meeting"


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_duration_hms(seconds: float) -> str:
    total = max(0, int(seconds))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m}m {s:02d}s"


def find_whisper_cpp_binary() -> str | None:
    for candidate in ("whisper-cli", "whisper-cpp", "whisper.cpp"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


def find_whisper_cpp_model(model_name: str, explicit_path: str = "") -> str | None:
    if explicit_path:
        expanded = os.path.expanduser(explicit_path)
        if os.path.isfile(expanded):
            return expanded
    name = (model_name or "base.en").strip()
    filenames = [f"ggml-{name}.bin", f"{name}.bin", name]
    search_dirs = [
        Path.home() / ".local" / "share" / "whisper.cpp" / "models",
        Path.home() / ".local" / "share" / "whisper",
        Path.home() / ".cache" / "whisper",
        Path("/usr/share/whisper.cpp/models"),
        Path("/usr/share/whisper.cpp"),
    ]
    for directory in search_dirs:
        for fname in filenames:
            candidate = directory / fname
            if candidate.is_file():
                return str(candidate)
    return None


FASTER_WHISPER_REQUIRED_FILES = ("model.bin", "config.json", "tokenizer.json")


def has_faster_whisper() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _is_valid_faster_whisper_model_dir(directory: Path) -> bool:
    return directory.is_dir() and all((directory / fname).is_file() for fname in FASTER_WHISPER_REQUIRED_FILES)


def _hf_hub_cache_dir() -> Path:
    hf_home = os.environ.get("HF_HOME")
    if hf_home and hf_home.strip():
        return Path(os.path.expanduser(hf_home.strip())) / "hub"
    xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
    return Path(os.path.expanduser(xdg_cache)) / "huggingface" / "hub"


def find_faster_whisper_model(model_name: str, explicit_path: str = "") -> str | None:
    if explicit_path and explicit_path.strip():
        expanded = Path(os.path.expanduser(explicit_path.strip()))
        if expanded.is_dir():
            return str(expanded) if _is_valid_faster_whisper_model_dir(expanded) else None

    name = (model_name or "base.en").strip()
    if not name:
        name = "base.en"

    direct = Path(os.path.expanduser(name))
    if direct.is_dir():
        return str(direct) if _is_valid_faster_whisper_model_dir(direct) else None

    if "/" in name or "\\" in name or name in (".", "..") or ".." in name:
        return None

    candidate_dirs = [
        Path.home() / ".local" / "share" / "faster-whisper" / "models" / name,
        Path.home() / ".local" / "share" / "faster-whisper" / "models" / f"faster-whisper-{name}",
        Path.home() / ".local" / "share" / "whisper" / "faster-whisper" / name,
        Path("/usr/share/faster-whisper/models") / name,
    ]
    for candidate in candidate_dirs:
        if _is_valid_faster_whisper_model_dir(candidate):
            return str(candidate)

    hf_repo_dir = _hf_hub_cache_dir() / f"models--Systran--faster-whisper-{name}"
    snapshots_dir = hf_repo_dir / "snapshots"
    if snapshots_dir.is_dir():
        ref_main = hf_repo_dir / "refs" / "main"
        if ref_main.is_file():
            try:
                rev = ref_main.read_text(encoding="utf-8").strip()
            except OSError:
                rev = ""
            if rev and "/" not in rev and "\\" not in rev and ".." not in rev:
                snap = snapshots_dir / rev
                if _is_valid_faster_whisper_model_dir(snap):
                    return str(snap)
        for snap in sorted(snapshots_dir.iterdir()):
            if _is_valid_faster_whisper_model_dir(snap):
                return str(snap)

    return None


def _is_valid_openai_whisper_checkpoint(path: Path) -> bool:
    if not path.is_file() or path.suffix.lower() != ".pt":
        return False
    try:
        if path.stat().st_size <= 0:
            return False
        with zipfile.ZipFile(path, "r") as zf:
            return len(zf.infolist()) > 0
    except (OSError, zipfile.BadZipFile):
        return False


def _openai_whisper_cache_dir() -> Path:
    xdg_cache = os.environ.get("XDG_CACHE_HOME", "").strip()
    if xdg_cache:
        return Path(xdg_cache).expanduser() / "whisper"
    return Path.home() / ".cache" / "whisper"


_OPENAI_WHISPER_ALIASES: dict[str, tuple[str, ...]] = {
    "large": ("large-v3.pt", "large-v2.pt", "large-v1.pt", "large.pt"),
    "turbo": ("large-v3-turbo.pt", "turbo.pt"),
}


def find_openai_whisper_model(model_name: str, explicit_path: str = "") -> str | None:
    if explicit_path:
        candidate = Path(explicit_path).expanduser()
        if _is_valid_openai_whisper_checkpoint(candidate):
            return str(candidate)

    name = (model_name or "base.en").strip() or "base.en"
    direct = Path(name).expanduser()
    if _is_valid_openai_whisper_checkpoint(direct):
        return str(direct)

    if "/" in name or "\\" in name or ".." in name:
        return None

    lower_name = name.lower()
    if lower_name in _OPENAI_WHISPER_ALIASES:
        filenames = _OPENAI_WHISPER_ALIASES[lower_name]
    else:
        filenames = (name if lower_name.endswith(".pt") else f"{name}.pt",)
    search_dirs = [
        _openai_whisper_cache_dir(),
        Path.home() / ".local" / "share" / "whisper",
        Path("/usr/share/whisper"),
    ]
    for directory in search_dirs:
        for filename in filenames:
            candidate = directory / filename
            if _is_valid_openai_whisper_checkpoint(candidate):
                return str(candidate)
    return None


def detect_backends(preferred: str = "auto", model_name: str = "base.en", model_path: str = "") -> dict[str, Any]:
    whisper_cpp_bin = find_whisper_cpp_binary()
    whisper_cpp_model = find_whisper_cpp_model(model_name, model_path)
    faster_whisper_ok = has_faster_whisper()
    faster_whisper_model = find_faster_whisper_model(model_name, model_path)
    openai_whisper_bin = shutil.which("whisper")
    openai_whisper_model = find_openai_whisper_model(model_name, model_path)

    recorders = [cmd for cmd in ("pw-record", "parec", "ffmpeg") if shutil.which(cmd)]

    available: list[str] = []
    if whisper_cpp_bin and whisper_cpp_model:
        available.append("whisper-cpp")
    if faster_whisper_ok and faster_whisper_model:
        available.append("faster-whisper")
    if openai_whisper_bin and openai_whisper_model:
        available.append("whisper")

    selected = "none"
    pref = (preferred or "auto").strip().lower()
    if pref != "auto":
        if pref in available:
            selected = pref
    elif available:
        selected = available[0]

    hint = ""
    if selected == "none":
        if faster_whisper_ok and not faster_whisper_model and pref in ("auto", "faster-whisper"):
            hint = (
                f"faster-whisper is installed, but no local model directory (model.bin, config.json, tokenizer.json) "
                f"was found for '{model_name}'. Pre-download or convert the model into "
                f"~/.local/share/faster-whisper/models/{model_name} or set whisperModelPath."
            )
        elif whisper_cpp_bin and not whisper_cpp_model and pref in ("auto", "whisper-cpp"):
            hint = (
                f"whisper.cpp found ({whisper_cpp_bin}), but no GGML model was found for '{model_name}'. "
                "Place ggml-base.en.bin in ~/.local/share/whisper.cpp/models/ or set whisperModelPath."
            )
        elif openai_whisper_bin and not openai_whisper_model and pref in ("auto", "whisper"):
            hint = (
                f"OpenAI whisper CLI found ({openai_whisper_bin}), but no local .pt checkpoint was found for '{model_name}'. "
                f"Place {model_name}.pt in ~/.cache/whisper/ or set whisperModelPath."
            )
        else:
            hint = (
                "No local transcription backend found. Install whisper.cpp (`pacman -S whisper.cpp`), "
                "faster-whisper with a local model directory, or openai-whisper with a local .pt checkpoint."
            )

    return {
        "available": available,
        "selected": selected,
        "whisperCppBinary": whisper_cpp_bin or "",
        "whisperCppModel": whisper_cpp_model or "",
        "fasterWhisperModel": faster_whisper_model or "",
        "openaiWhisperModel": openai_whisper_model or "",
        "recorders": recorders,
        "selectedRecorder": recorders[0] if recorders else "",
        "canRecord": len(recorders) > 0,
        "canTranscribe": selected != "none",
        "hint": hint,
    }


def _srt_time_to_seconds(ts: str) -> float:
    ts_clean = ts.replace(",", ".")
    parts = ts_clean.split(":")
    if len(parts) != 3:
        return 0.0
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    except ValueError:
        return 0.0


def parse_srt_segments(raw_srt: str) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    for match in SRT_BLOCK_RE.finditer(raw_srt or ""):
        start = _srt_time_to_seconds(match.group(1))
        end = _srt_time_to_seconds(match.group(2))
        text = " ".join(line.strip() for line in match.group(3).splitlines() if line.strip())
        if text:
            segments.append({"start": start, "end": end, "text": text})
    return segments


def parse_whisper_cpp_json(raw_json: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return []
    items = data.get("transcription") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    segments: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        offsets = item.get("offsets") or {}
        start = float(offsets.get("from", 0)) / 1000.0
        end = float(offsets.get("to", 0)) / 1000.0
        text = str(item.get("text") or "").strip()
        if text:
            segments.append({"start": start, "end": end, "text": text})
    return segments


def render_markdown_note(
    *,
    title: str,
    app: str,
    started_at: dt.datetime,
    ended_at: dt.datetime,
    segments: list[dict[str, Any]],
    backend: str,
    model: str,
    audio_path: str = "",
    warning: str = "",
) -> str:
    duration_sec = max(0.0, (ended_at - started_at).total_seconds())
    safe_title = (title or "Untitled Meeting").replace("\n", " ").strip()
    safe_app = (app or "Meeting").replace("\n", " ").strip()

    lines = [
        "---",
        f'title: "{safe_title.replace(chr(34), chr(39))}"',
        f'app: "{safe_app.replace(chr(34), chr(39))}"',
        f"date: {started_at.isoformat(timespec='seconds')}",
        f"ended: {ended_at.isoformat(timespec='seconds')}",
        f'duration: "{format_duration_hms(duration_sec)}"',
        f'transcription_backend: "{backend}"',
        f'model: "{model}"',
        "---",
        "",
        f"# {safe_title}",
        "",
        f"- **App:** {safe_app}",
        f"- **Started:** {started_at.strftime('%Y-%m-%d %H:%M')}",
        f"- **Duration:** {format_duration_hms(duration_sec)}",
        "",
        "## Transcript",
        "",
    ]

    if segments:
        for seg in segments:
            ts_start = format_timestamp(float(seg.get("start", 0.0)))
            ts_end = format_timestamp(float(seg.get("end", 0.0)))
            text = str(seg.get("text") or "").strip()
            if text:
                lines.append(f"- `[{ts_start} - {ts_end}]` {text}")
    else:
        if warning:
            lines.append(f"> {warning}")
            lines.append("")
        if audio_path:
            lines.append(f"_Audio saved at:_ `{audio_path}`")
        else:
            lines.append("_No transcript captured._")

    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- ",
            "",
            "## Action Items",
            "",
            "- [ ] ",
            "",
        ]
    )
    return "\n".join(lines)


def _recording_meta_path() -> Path:
    return state_dir() / "recording.json"


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def cmd_probe(args: argparse.Namespace) -> dict[str, Any]:
    info = detect_backends(args.backend, args.model, args.model_path)
    meta_path = _recording_meta_path()
    recording = False
    recording_meta: dict[str, Any] | None = None
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta, dict) and _pid_is_alive(int(meta.get("pid") or 0)):
                recording = True
                recording_meta = meta
            else:
                meta_path.unlink(missing_ok=True)
        except (OSError, json.JSONDecodeError, ValueError):
            meta_path.unlink(missing_ok=True)
    info["recording"] = recording
    info["recordingMeta"] = recording_meta
    return info


def _build_recorder_argv(recorder: str, wav_path: Path) -> list[str]:
    if recorder == "pw-record":
        return [
            "pw-record",
            "--rate",
            "16000",
            "--channels",
            "1",
            "--format",
            "s16",
            "--properties",
            "application.name=omarchy-meeting-hud",
            str(wav_path),
        ]
    if recorder == "parec":
        return [
            "parec",
            "--rate=16000",
            "--channels=1",
            "--format=s16le",
            "--file-format=wav",
            "--client-name=omarchy-meeting-hud",
            str(wav_path),
        ]
    if recorder == "ffmpeg":
        return [
            "ffmpeg",
            "-y",
            "-f",
            "pulse",
            "-i",
            "default",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(wav_path),
        ]
    return []


def cmd_start(args: argparse.Namespace) -> dict[str, Any]:
    status = cmd_probe(args)
    if status["recording"]:
        return {
            "ok": True,
            "recording": True,
            "alreadyRecording": True,
            "audioPath": (status["recordingMeta"] or {}).get("audioPath", ""),
            "backend": status["selected"],
        }

    if not status["canRecord"]:
        return {
            "ok": False,
            "recording": False,
            "error": "No audio recorder found (install pipewire pw-record, pulseaudio parec, or ffmpeg).",
        }

    if not status["canTranscribe"]:
        return {
            "ok": False,
            "recording": False,
            "error": status["hint"] or "No verified local transcription backend and model found.",
        }

    recordings_dir = state_dir() / "recordings"
    recordings_dir.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    slug = slugify(args.title)
    wav_path = recordings_dir / f"{now.strftime('%Y-%m-%d_%H-%M-%S')}_{slug}.wav"
    recorder = status["selectedRecorder"]
    argv = _build_recorder_argv(recorder, wav_path)

    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        return {"ok": False, "recording": False, "error": f"Failed to start {recorder}: {exc}"}

    meta = {
        "pid": proc.pid,
        "recorder": recorder,
        "audioPath": str(wav_path),
        "title": args.title or "Meeting",
        "app": args.app or "Meeting",
        "startedAt": now.isoformat(timespec="seconds"),
        "outputDir": args.output_dir or "",
        "backend": args.backend or "auto",
        "model": args.model or "base.en",
        "modelPath": args.model_path or "",
    }
    meta_path = _recording_meta_path()
    tmp_path = meta_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    tmp_path.replace(meta_path)

    return {
        "ok": True,
        "recording": True,
        "pid": proc.pid,
        "recorder": recorder,
        "audioPath": str(wav_path),
        "backend": status["selected"],
        "warning": "" if status["canTranscribe"] else status["hint"],
    }


def _run_transcription(
    wav_path: Path, backend: str, model: str, model_path: str
) -> tuple[list[dict[str, Any]], str, str]:
    """Run local transcription backend. Returns (segments, backend_used, warning)."""
    info = detect_backends(backend, model, model_path)
    selected = info["selected"]
    if selected == "none":
        return [], "none", info["hint"]

    if not wav_path.is_file() or wav_path.stat().st_size < 1024:
        return [], selected, "Recorded audio file is empty or too short to transcribe."

    if selected == "whisper-cpp":
        out_prefix = wav_path.with_suffix("")
        argv = [
            info["whisperCppBinary"],
            "-m",
            info["whisperCppModel"],
            "-f",
            str(wav_path),
            "-oj",
            "-of",
            str(out_prefix),
        ]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=600, check=False)
        json_out = Path(f"{out_prefix}.json")
        if proc.returncode == 0 and json_out.is_file():
            segments = parse_whisper_cpp_json(json_out.read_text(encoding="utf-8", errors="replace"))
            json_out.unlink(missing_ok=True)
            return segments, "whisper-cpp", ""
        return [], "whisper-cpp", f"whisper.cpp exited with {proc.returncode}: {proc.stderr.strip()[:200]}"

    if selected == "faster-whisper":
        local_model_dir = info.get("fasterWhisperModel", "")
        if not local_model_dir or not _is_valid_faster_whisper_model_dir(Path(local_model_dir)):
            return (
                [],
                "faster-whisper",
                f"Verified local faster-whisper model directory (model.bin, config.json, tokenizer.json) not found for '{model}'.",
            )
        try:
            from faster_whisper import WhisperModel  # type: ignore

            whisper_model = WhisperModel(
                local_model_dir,
                device="cpu",
                compute_type="int8",
                local_files_only=True,
            )
            raw_segments, _ = whisper_model.transcribe(str(wav_path))
            segments = [
                {"start": float(s.start), "end": float(s.end), "text": str(s.text).strip()}
                for s in raw_segments
                if str(s.text).strip()
            ]
            return segments, "faster-whisper", ""
        except Exception as exc:
            return [], "faster-whisper", f"faster-whisper failed: {exc}"

    if selected == "whisper":
        local_checkpoint = info.get("openaiWhisperModel", "")
        if not local_checkpoint or not _is_valid_openai_whisper_checkpoint(Path(local_checkpoint)):
            return (
                [],
                "whisper",
                f"Verified local OpenAI whisper .pt checkpoint not found for '{model}'.",
            )
        out_dir = wav_path.parent
        argv = [
            "whisper",
            str(wav_path),
            "--model",
            local_checkpoint,
            "--output_format",
            "srt",
            "--output_dir",
            str(out_dir),
        ]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=600, check=False)
        srt_out = wav_path.with_suffix(".srt")
        if proc.returncode == 0 and srt_out.is_file():
            segments = parse_srt_segments(srt_out.read_text(encoding="utf-8", errors="replace"))
            srt_out.unlink(missing_ok=True)
            return segments, "whisper", ""
        return [], "whisper", f"whisper exited with {proc.returncode}: {proc.stderr.strip()[:200]}"

    return [], "none", "Unsupported transcription backend."


def _write_note_file(output_dir: Path, started_at: dt.datetime, title: str, content: str) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(title)
    base_name = f"{started_at.strftime('%Y-%m-%d_%H-%M')}_{slug}"
    candidate = output_dir / f"{base_name}.md"
    counter = 2
    while candidate.exists():
        candidate = output_dir / f"{base_name}-{counter}.md"
        counter += 1
    candidate.write_text(content, encoding="utf-8")
    return candidate


def cmd_stop(_args: argparse.Namespace) -> dict[str, Any]:
    meta_path = _recording_meta_path()
    if not meta_path.is_file():
        return {"ok": False, "recording": False, "error": "No active recording session."}

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        meta_path.unlink(missing_ok=True)
        return {"ok": False, "recording": False, "error": f"Corrupt recording state: {exc}"}

    pid = int(meta.get("pid") or 0)
    if _pid_is_alive(pid):
        try:
            os.kill(pid, signal.SIGINT)
        except OSError:
            pass
        for _ in range(30):
            if not _pid_is_alive(pid):
                break
            time.sleep(0.1)
        if _pid_is_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            time.sleep(0.2)

    meta_path.unlink(missing_ok=True)

    wav_path = Path(str(meta.get("audioPath") or ""))
    try:
        started_at = dt.datetime.fromisoformat(str(meta.get("startedAt") or ""))
    except ValueError:
        started_at = dt.datetime.now()
    ended_at = dt.datetime.now()

    segments, backend_used, warning = _run_transcription(
        wav_path,
        str(meta.get("backend") or "auto"),
        str(meta.get("model") or "base.en"),
        str(meta.get("modelPath") or ""),
    )

    keep_audio_ref = str(wav_path) if (not segments and wav_path.is_file()) else ""
    if segments and wav_path.is_file():
        wav_path.unlink(missing_ok=True)

    markdown = render_markdown_note(
        title=str(meta.get("title") or "Meeting"),
        app=str(meta.get("app") or "Meeting"),
        started_at=started_at,
        ended_at=ended_at,
        segments=segments,
        backend=backend_used,
        model=str(meta.get("model") or "base.en"),
        audio_path=keep_audio_ref,
        warning=warning,
    )
    out_dir = resolve_transcript_dir(str(meta.get("outputDir") or ""))
    note_path = _write_note_file(out_dir, started_at, str(meta.get("title") or "Meeting"), markdown)

    return {
        "ok": True,
        "recording": False,
        "notePath": str(note_path),
        "backendUsed": backend_used,
        "segmentCount": len(segments),
        "warning": warning,
    }


def cmd_note(args: argparse.Namespace) -> dict[str, Any]:
    now = dt.datetime.now()
    markdown = render_markdown_note(
        title=args.title or "Meeting",
        app=args.app or "Meeting",
        started_at=now,
        ended_at=now,
        segments=[],
        backend="manual",
        model="none",
        warning="",
    )
    out_dir = resolve_transcript_dir(args.output_dir or "")
    note_path = _write_note_file(out_dir, now, args.title or "Meeting", markdown)
    return {"ok": True, "notePath": str(note_path)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Omarchy Meeting HUD local transcription runner")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Inspect available local transcription backends and recorders")
    p_probe.add_argument("--backend", default="auto")
    p_probe.add_argument("--model", default="base.en")
    p_probe.add_argument("--model-path", default="")

    p_start = sub.add_parser("start", help="Start local audio capture for transcription")
    p_start.add_argument("--title", default="Meeting")
    p_start.add_argument("--app", default="Meeting")
    p_start.add_argument("--output-dir", default="")
    p_start.add_argument("--backend", default="auto")
    p_start.add_argument("--model", default="base.en")
    p_start.add_argument("--model-path", default="")

    sub.add_parser("stop", help="Stop recording, transcribe locally, and save Markdown note")

    p_note = sub.add_parser("note", help="Create a timestamped Markdown meeting note immediately")
    p_note.add_argument("--title", default="Meeting")
    p_note.add_argument("--app", default="Meeting")
    p_note.add_argument("--output-dir", default="")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "probe":
        res = cmd_probe(args)
    elif args.command == "start":
        res = cmd_start(args)
    elif args.command == "stop":
        res = cmd_stop(args)
    elif args.command == "note":
        res = cmd_note(args)
    else:
        res = {"ok": False, "error": f"Unknown command: {args.command}"}

    sys.stdout.write(json.dumps(res, separators=(",", ":")) + "\n")
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
