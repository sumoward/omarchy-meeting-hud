#!/usr/bin/env python3
"""Cross-app meeting system probe for Omarchy Meeting HUD.

Collects Hyprland window metadata, PipeWire audio/video capture streams,
default microphone mute/volume state, and user-owned V4L2 camera handles
in a single lightweight invocation. Zero external dependencies (stdlib only).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Any

WPCTL_VOLUME_RE = re.compile(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)(.*)")
VIDEO_DEV_RE = re.compile(r"^/dev/video\d+$")


def run_cmd(argv: list[str], timeout: float = 2.0) -> tuple[int, str, str]:
    """Run a subprocess safely without shell interpolation."""
    if not argv or not shutil.which(argv[0]):
        return 127, "", f"{argv[0] if argv else ''} not found"
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def parse_hyprctl_clients(raw: str) -> list[dict[str, Any]]:
    """Parse `hyprctl clients -j` JSON into normalized client records."""
    if not raw or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []

    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        workspace = item.get("workspace")
        ws_id = workspace.get("id", -1) if isinstance(workspace, dict) else -1
        out.append(
            {
                "address": str(item.get("address") or ""),
                "class": str(item.get("class") or ""),
                "initialClass": str(item.get("initialClass") or ""),
                "title": str(item.get("title") or ""),
                "initialTitle": str(item.get("initialTitle") or ""),
                "pid": int(item.get("pid") or 0),
                "workspace": {"id": int(ws_id) if isinstance(ws_id, int) else -1},
                "focusHistoryID": int(item.get("focusHistoryID"))
                if isinstance(item.get("focusHistoryID"), int)
                else 999,
            }
        )
    return out


def parse_wpctl_volume(raw: str) -> tuple[float, bool]:
    """Parse `wpctl get-volume @DEFAULT_AUDIO_SOURCE@` output."""
    if not raw:
        return 1.0, False
    match = WPCTL_VOLUME_RE.search(raw)
    if not match:
        return 1.0, "[MUTED]" in raw.upper()
    try:
        volume = float(match.group(1))
    except ValueError:
        volume = 1.0
    muted = "[MUTED]" in match.group(2).upper()
    return volume, muted


def parse_pw_dump(raw: str) -> dict[str, Any]:
    """Extract active audio/video capture streams and default source info from `pw-dump`."""
    result: dict[str, Any] = {
        "audioCaptureStreams": [],
        "videoCaptureStreams": [],
        "defaultSourceName": "",
        "defaultSourceMuted": None,
    }
    if not raw or not raw.strip():
        return result
    try:
        objects = json.loads(raw)
    except json.JSONDecodeError:
        return result
    if not isinstance(objects, list):
        return result

    default_source_name = ""
    nodes_by_id: dict[int, dict[str, Any]] = {}
    active_link_output_ids: set[int] = set()
    active_link_input_ids: set[int] = set()

    for obj in objects:
        if not isinstance(obj, dict):
            continue
        obj_type = obj.get("type")
        if obj_type == "PipeWire:Interface:Metadata":
            metadata = obj.get("metadata") or []
            if isinstance(metadata, list):
                for entry in metadata:
                    if not isinstance(entry, dict):
                        continue
                    if entry.get("key") == "default.audio.source":
                        val = entry.get("value")
                        if isinstance(val, dict) and val.get("name"):
                            default_source_name = str(val["name"])
                        elif isinstance(val, str):
                            try:
                                parsed = json.loads(val)
                                if isinstance(parsed, dict) and parsed.get("name"):
                                    default_source_name = str(parsed["name"])
                            except json.JSONDecodeError:
                                default_source_name = val
        elif obj_type == "PipeWire:Interface:Node":
            obj_id = obj.get("id")
            if isinstance(obj_id, int):
                nodes_by_id[obj_id] = obj
        elif obj_type == "PipeWire:Interface:Link":
            info = obj.get("info") or {}
            if isinstance(info, dict) and str(info.get("state") or "").lower() == "active":
                out_node = info.get("output-node-id")
                in_node = info.get("input-node-id")
                if isinstance(out_node, int):
                    active_link_output_ids.add(out_node)
                if isinstance(in_node, int):
                    active_link_input_ids.add(in_node)

    result["defaultSourceName"] = default_source_name

    for node_id, obj in nodes_by_id.items():
        info = obj.get("info") or {}
        if not isinstance(info, dict):
            continue
        props = info.get("props") or {}
        if not isinstance(props, dict):
            continue
        state = str(info.get("state") or "").lower()
        media_class = str(props.get("media.class") or "")
        node_name = str(props.get("node.name") or "")
        app_name = str(
            props.get("application.name")
            or props.get("node.description")
            or node_name
        )
        raw_pid = props.get("application.process.id")
        try:
            pid = int(raw_pid) if raw_pid is not None else 0
        except (ValueError, TypeError):
            pid = 0

        # Ignore our own recorder or shell monitor nodes
        if app_name.lower() in {"quickshell", "omarchy-meeting-hud", "meeting-hud-recorder"}:
            continue

        # Check default audio source mute state from PipeWire Props if available
        if default_source_name and node_name == default_source_name:
            params = info.get("params") or {}
            prop_list = params.get("Props") if isinstance(params, dict) else None
            if isinstance(prop_list, list):
                for prop_entry in prop_list:
                    if isinstance(prop_entry, dict) and "mute" in prop_entry:
                        result["defaultSourceMuted"] = bool(prop_entry["mute"])
                        break

        # Active audio capture stream (microphone input into an application)
        if media_class == "Stream/Input/Audio":
            is_running = state == "running" or node_id in active_link_input_ids
            if is_running:
                # Skip loopback monitor captures (e.g. recording desktop output)
                stream_monitor = str(props.get("stream.capture.sink") or "").lower() == "true"
                if not stream_monitor:
                    result["audioCaptureStreams"].append(
                        {
                            "id": node_id,
                            "appName": app_name,
                            "nodeName": node_name,
                            "pid": pid,
                            "state": state or "running",
                        }
                    )

        # Active camera capture stream via PipeWire (Stream/Input/Video or active Video/Source)
        elif media_class == "Stream/Input/Video":
            if state == "running" or node_id in active_link_input_ids:
                result["videoCaptureStreams"].append(
                    {
                        "id": node_id,
                        "appName": app_name,
                        "nodeName": node_name,
                        "pid": pid,
                        "source": "pipewire",
                    }
                )
        elif media_class == "Video/Source":
            if state == "running" or node_id in active_link_output_ids:
                result["videoCaptureStreams"].append(
                    {
                        "id": node_id,
                        "appName": app_name,
                        "nodeName": node_name,
                        "pid": pid,
                        "source": "pipewire-source",
                    }
                )

    return result


def detect_v4l2_captures(proc_root: str = "/proc") -> list[dict[str, Any]]:
    """Scan current user's /proc/<pid>/fd for open /dev/video* handles (no sudo)."""
    captures: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    my_uid = os.getuid()

    try:
        entries = os.listdir(proc_root)
    except OSError:
        return captures

    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        pid_dir = os.path.join(proc_root, entry)
        try:
            if os.stat(pid_dir).st_uid != my_uid:
                continue
            fd_dir = os.path.join(pid_dir, "fd")
            fds = os.listdir(fd_dir)
        except OSError:
            continue

        comm = ""
        for fd in fds:
            try:
                target = os.readlink(os.path.join(fd_dir, fd))
            except OSError:
                continue
            if VIDEO_DEV_RE.match(target):
                key = (pid, target)
                if key in seen:
                    continue
                seen.add(key)
                if not comm:
                    try:
                        with open(os.path.join(pid_dir, "comm"), "r", encoding="utf-8") as f:
                            comm = f.read().strip()
                    except OSError:
                        comm = f"pid-{pid}"
                # Ignore PipeWire/WirePlumber daemon probing device capabilities
                if comm.lower() in {"pipewire", "wireplumber", "xdg-desktop-por"}:
                    continue
                captures.append(
                    {
                        "appName": comm,
                        "pid": pid,
                        "device": target,
                        "source": "v4l2",
                    }
                )
    return captures


def collect_probe() -> dict[str, Any]:
    """Run all system probes and return a unified JSON-serializable snapshot."""
    errors: list[str] = []

    rc_hypr, out_hypr, err_hypr = run_cmd(["hyprctl", "clients", "-j"])
    clients = parse_hyprctl_clients(out_hypr) if rc_hypr == 0 else []
    if rc_hypr != 0 and err_hypr:
        errors.append(f"hyprctl: {err_hypr.strip()}")

    rc_pw, out_pw, err_pw = run_cmd(["pw-dump"])
    pw_info = parse_pw_dump(out_pw) if rc_pw == 0 else {
        "audioCaptureStreams": [],
        "videoCaptureStreams": [],
        "defaultSourceName": "",
        "defaultSourceMuted": None,
    }
    if rc_pw != 0 and err_pw:
        errors.append(f"pw-dump: {err_pw.strip()}")

    rc_wp, out_wp, err_wp = run_cmd(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"])
    if rc_wp == 0:
        volume, wp_muted = parse_wpctl_volume(out_wp)
    else:
        volume, wp_muted = 1.0, False
        if err_wp:
            errors.append(f"wpctl: {err_wp.strip()}")

    muted = (
        pw_info["defaultSourceMuted"]
        if pw_info["defaultSourceMuted"] is not None
        else wp_muted
    )

    video_streams = list(pw_info["videoCaptureStreams"])
    v4l2_streams = detect_v4l2_captures()
    existing_pids = {int(s.get("pid") or 0) for s in video_streams if s.get("pid")}
    for stream in v4l2_streams:
        if stream["pid"] not in existing_pids:
            video_streams.append(stream)

    return {
        "timestampMs": int(time.time() * 1000),
        "clients": clients,
        "mic": {
            "muted": bool(muted),
            "volume": volume,
            "sourceName": pw_info["defaultSourceName"],
            "captureStreams": pw_info["audioCaptureStreams"],
        },
        "camera": {
            "active": len(video_streams) > 0,
            "captureStreams": video_streams,
        },
        "errors": errors,
    }


def main() -> int:
    snapshot = collect_probe()
    sys.stdout.write(json.dumps(snapshot, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
