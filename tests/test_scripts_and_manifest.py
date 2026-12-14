#!/usr/bin/env python3
"""Unit tests for probe/transcription helpers, manifest schema, and QML static checks."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


probe_mod = load_module("meeting_probe", "scripts/meeting-probe.py")
transcribe_mod = load_module("meeting_transcribe", "scripts/meeting-transcribe.py")


class TestMeetingProbe(unittest.TestCase):
    def test_parse_hyprctl_clients(self):
        raw = json.dumps(
            [
                {
                    "address": "0xabc",
                    "class": "chromium",
                    "initialClass": "chromium",
                    "title": "Meet - abc-defg-hij - Chromium",
                    "initialTitle": "Chromium",
                    "pid": 1234,
                    "workspace": {"id": 2, "name": "2"},
                    "focusHistoryID": 0,
                }
            ]
        )
        clients = probe_mod.parse_hyprctl_clients(raw)
        self.assertEqual(len(clients), 1)
        self.assertEqual(clients[0]["class"], "chromium")
        self.assertEqual(clients[0]["workspace"]["id"], 2)
        self.assertEqual(clients[0]["focusHistoryID"], 0)
        self.assertEqual(probe_mod.parse_hyprctl_clients("not-json"), [])

    def test_parse_wpctl_volume(self):
        self.assertEqual(probe_mod.parse_wpctl_volume("Volume: 0.85"), (0.85, False))
        self.assertEqual(probe_mod.parse_wpctl_volume("Volume: 0.50 [MUTED]"), (0.50, True))
        self.assertEqual(probe_mod.parse_wpctl_volume(""), (1.0, False))

    def test_parse_pw_dump(self):
        pw_fixture = json.dumps(
            [
                {
                    "id": 1,
                    "type": "PipeWire:Interface:Metadata",
                    "metadata": [
                        {"key": "default.audio.source", "value": {"name": "alsa_input.usb-mic"}}
                    ],
                },
                {
                    "id": 10,
                    "type": "PipeWire:Interface:Node",
                    "info": {
                        "state": "running",
                        "props": {"media.class": "Audio/Source", "node.name": "alsa_input.usb-mic"},
                        "params": {"Props": [{"mute": True}]},
                    },
                },
                {
                    "id": 20,
                    "type": "PipeWire:Interface:Node",
                    "info": {
                        "state": "running",
                        "props": {
                            "media.class": "Stream/Input/Audio",
                            "application.name": "Chromium",
                            "application.process.id": 4242,
                            "node.name": "chromium-capture",
                        },
                    },
                },
                {
                    "id": 21,
                    "type": "PipeWire:Interface:Node",
                    "info": {
                        "state": "running",
                        "props": {
                            "media.class": "Stream/Input/Audio",
                            "application.name": "omarchy-meeting-hud",
                            "application.process.id": 9999,
                            "node.name": "self-recorder",
                        },
                    },
                },
                {
                    "id": 30,
                    "type": "PipeWire:Interface:Node",
                    "info": {
                        "state": "running",
                        "props": {
                            "media.class": "Stream/Input/Video",
                            "application.name": "Chromium",
                            "application.process.id": 4242,
                            "node.name": "cam-stream",
                        },
                    },
                },
            ]
        )
        parsed = probe_mod.parse_pw_dump(pw_fixture)
        self.assertEqual(parsed["defaultSourceName"], "alsa_input.usb-mic")
        self.assertIs(parsed["defaultSourceMuted"], True)
        self.assertEqual(len(parsed["audioCaptureStreams"]), 1)
        self.assertEqual(parsed["audioCaptureStreams"][0]["appName"], "Chromium")
        self.assertEqual(len(parsed["videoCaptureStreams"]), 1)
        self.assertEqual(parsed["videoCaptureStreams"][0]["source"], "pipewire")

    def test_detect_v4l2_captures_mock_proc(self):
        with tempfile.TemporaryDirectory() as tmp:
            pid_dir = Path(tmp) / "5555"
            fd_dir = pid_dir / "fd"
            fd_dir.mkdir(parents=True)
            (pid_dir / "comm").write_text("zoom\n", encoding="utf-8")
            os.symlink("/dev/video0", fd_dir / "12")

            pw_dir = Path(tmp) / "5556"
            (pw_dir / "fd").mkdir(parents=True)
            (pw_dir / "comm").write_text("pipewire\n", encoding="utf-8")
            os.symlink("/dev/video0", pw_dir / "5")

            captures = probe_mod.detect_v4l2_captures(tmp)
            self.assertEqual(len(captures), 1)
            self.assertEqual(captures[0]["appName"], "zoom")
            self.assertEqual(captures[0]["device"], "/dev/video0")


class TestMeetingTranscribe(unittest.TestCase):
    def test_slugify_and_timestamps(self):
        self.assertEqual(transcribe_mod.slugify("Q4 Planning / Sync!"), "q4-planning-sync")
        self.assertEqual(transcribe_mod.slugify("   "), "meeting")
        self.assertEqual(transcribe_mod.format_timestamp(65), "01:05")
        self.assertEqual(transcribe_mod.format_timestamp(3665), "01:01:05")

    def test_parse_whisper_cpp_json(self):
        raw = json.dumps(
            {
                "transcription": [
                    {"offsets": {"from": 0, "to": 4200}, "text": " Hello everyone."},
                    {"offsets": {"from": 4200, "to": 9800}, "text": " Let's review the roadmap."},
                ]
            }
        )
        segs = transcribe_mod.parse_whisper_cpp_json(raw)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["text"], "Hello everyone.")
        self.assertAlmostEqual(segs[1]["end"], 9.8)

    def test_parse_srt_segments(self):
        srt = (
            "1\n00:00:00,000 --> 00:00:03,500\nWelcome to the standup.\n\n"
            "2\n00:00:04,000 --> 00:00:08,250\nShipping the plugin today.\n"
        )
        segs = transcribe_mod.parse_srt_segments(srt)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[1]["text"], "Shipping the plugin today.")

    def test_render_markdown_note_and_quick_note(self):
        start = dt.datetime(2026, 12, 11, 14, 0, 0)
        end = dt.datetime(2026, 12, 11, 14, 25, 0)
        md = transcribe_mod.render_markdown_note(
            title="Design Review",
            app="Google Meet",
            started_at=start,
            ended_at=end,
            segments=[{"start": 0.0, "end": 5.0, "text": "Kickoff."}],
            backend="whisper-cpp",
            model="base.en",
        )
        self.assertIn('title: "Design Review"', md)
        self.assertIn("`[00:00 - 00:05]` Kickoff.", md)
        self.assertIn("## Action Items", md)

        with tempfile.TemporaryDirectory() as tmp:
            parser = transcribe_mod.build_parser()
            args = parser.parse_args(["note", "--title", "Standup", "--app", "Zoom", "--output-dir", tmp])
            res1 = transcribe_mod.cmd_note(args)
            res2 = transcribe_mod.cmd_note(args)
            self.assertTrue(res1["ok"])
            self.assertTrue(Path(res1["notePath"]).is_file())
            self.assertNotEqual(res1["notePath"], res2["notePath"])

    def _create_faster_whisper_model_dir(self, base: Path, *, include_tokenizer: bool = True) -> Path:
        base.mkdir(parents=True, exist_ok=True)
        (base / "model.bin").write_bytes(b"weights")
        (base / "config.json").write_text("{}", encoding="utf-8")
        if include_tokenizer:
            (base / "tokenizer.json").write_text("{}", encoding="utf-8")
        return base

    def test_find_faster_whisper_model_requires_model_and_tokenizer_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            incomplete = self._create_faster_whisper_model_dir(Path(tmp) / "incomplete", include_tokenizer=False)
            self.assertIsNone(transcribe_mod.find_faster_whisper_model("base.en", str(incomplete)))

            complete = self._create_faster_whisper_model_dir(Path(tmp) / "complete", include_tokenizer=True)
            self.assertEqual(transcribe_mod.find_faster_whisper_model("base.en", str(complete)), str(complete))

    def test_find_faster_whisper_model_from_hf_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            hf_home = Path(tmp) / "hf"
            repo_dir = hf_home / "hub" / "models--Systran--faster-whisper-base.en"
            snap_dir = self._create_faster_whisper_model_dir(repo_dir / "snapshots" / "abc123")
            (repo_dir / "refs").mkdir(parents=True, exist_ok=True)
            (repo_dir / "refs" / "main").write_text("abc123\n", encoding="utf-8")

            with mock.patch.dict(os.environ, {"HF_HOME": str(hf_home)}):
                self.assertEqual(transcribe_mod.find_faster_whisper_model("base.en"), str(snap_dir))

    def test_detect_backends_and_start_require_verified_local_faster_whisper_model(self):
        with (
            mock.patch.object(transcribe_mod, "find_whisper_cpp_binary", return_value=None),
            mock.patch.object(transcribe_mod, "find_whisper_cpp_model", return_value=None),
            mock.patch.object(transcribe_mod, "has_faster_whisper", return_value=True),
            mock.patch.object(transcribe_mod, "find_faster_whisper_model", return_value=None),
            mock.patch.object(transcribe_mod.shutil, "which", side_effect=lambda cmd: "/usr/bin/pw-record" if cmd == "pw-record" else None),
        ):
            info = transcribe_mod.detect_backends("faster-whisper", "base.en", "")
            self.assertEqual(info["available"], [])
            self.assertEqual(info["selected"], "none")
            self.assertFalse(info["canTranscribe"])
            self.assertIn("tokenizer.json", info["hint"])

            with tempfile.TemporaryDirectory() as tmp_state:
                with (
                    mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp_state}),
                    mock.patch.object(transcribe_mod.subprocess, "Popen") as popen_mock,
                ):
                    parser = transcribe_mod.build_parser()
                    args = parser.parse_args(["start", "--backend", "faster-whisper", "--model", "base.en"])
                    res = transcribe_mod.cmd_start(args)
                    self.assertFalse(res["ok"])
                    self.assertFalse(res["recording"])
                    self.assertIn("tokenizer.json", res["error"])
                    popen_mock.assert_not_called()

    def test_run_transcription_faster_whisper_enforces_local_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            model_dir = self._create_faster_whisper_model_dir(Path(tmp) / "fw-base-en")
            wav_path = Path(tmp) / "sample.wav"
            wav_path.write_bytes(b"\x00" * 2048)

            captured_init: list[tuple[tuple, dict]] = []

            class FakeSegment:
                start = 0.0
                end = 2.5
                text = " Offline check passed. "

            class FakeWhisperModel:
                def __init__(self, *args, **kwargs):
                    captured_init.append((args, kwargs))

                def transcribe(self, path):
                    self.transcribed_path = path
                    return [FakeSegment()], None

            fake_module = types.SimpleNamespace(WhisperModel=FakeWhisperModel)

            with (
                mock.patch.dict(sys.modules, {"faster_whisper": fake_module}),
                mock.patch.object(transcribe_mod, "has_faster_whisper", return_value=True),
                mock.patch.object(transcribe_mod, "find_whisper_cpp_binary", return_value=None),
                mock.patch.object(transcribe_mod, "find_whisper_cpp_model", return_value=None),
                mock.patch.object(transcribe_mod.shutil, "which", return_value=None),
            ):
                segments, backend_used, warning = transcribe_mod._run_transcription(
                    wav_path, "faster-whisper", "base.en", str(model_dir)
                )

            self.assertEqual(backend_used, "faster-whisper")
            self.assertEqual(warning, "")
            self.assertEqual(len(segments), 1)
            self.assertEqual(segments[0]["text"], "Offline check passed.")
            self.assertEqual(len(captured_init), 1)
            init_args, init_kwargs = captured_init[0]
            self.assertEqual(init_args[0], str(model_dir))
            self.assertIs(init_kwargs.get("local_files_only"), True)

    def test_detect_backends_and_start_require_verified_local_openai_whisper_checkpoint(self):
        with (
            mock.patch.object(transcribe_mod, "find_whisper_cpp_binary", return_value=None),
            mock.patch.object(transcribe_mod, "find_whisper_cpp_model", return_value=None),
            mock.patch.object(transcribe_mod, "has_faster_whisper", return_value=False),
            mock.patch.object(transcribe_mod, "find_faster_whisper_model", return_value=None),
            mock.patch.object(transcribe_mod, "find_openai_whisper_model", return_value=None),
            mock.patch.object(
                transcribe_mod.shutil,
                "which",
                side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("whisper", "pw-record") else None,
            ),
        ):
            info = transcribe_mod.detect_backends("auto", "base.en", "")
            self.assertEqual(info["available"], [])
            self.assertEqual(info["selected"], "none")
            self.assertFalse(info["canTranscribe"])
            self.assertIn(".pt", info["hint"])

            with tempfile.TemporaryDirectory() as tmp_state:
                with (
                    mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp_state}),
                    mock.patch.object(transcribe_mod.subprocess, "Popen") as popen_mock,
                ):
                    parser = transcribe_mod.build_parser()
                    args = parser.parse_args(["start", "--backend", "whisper", "--model", "base.en"])
                    res = transcribe_mod.cmd_start(args)
                    self.assertFalse(res["ok"])
                    self.assertFalse(res["recording"])
                    self.assertIn(".pt", res["error"])
                    popen_mock.assert_not_called()

    def test_find_and_run_openai_whisper_uses_local_checkpoint_path(self):
        import zipfile

        def _write_pt(path: Path) -> Path:
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("archive/data.pkl", b"weights")
            return path

        with tempfile.TemporaryDirectory() as tmp:
            cache_root = Path(tmp) / "cache"
            whisper_cache = cache_root / "whisper"
            whisper_cache.mkdir(parents=True)
            ckpt = _write_pt(whisper_cache / "base.en.pt")

            # Empty, truncated/partial, or non-.pt files must not be accepted as checkpoints
            non_pt = Path(tmp) / "ggml-base.en.bin"
            non_pt.write_bytes(b"ggml")
            empty_pt = Path(tmp) / "empty.pt"
            empty_pt.write_bytes(b"")
            partial_pt = Path(tmp) / "partial.pt"
            partial_pt.write_bytes(ckpt.read_bytes()[:20])

            with mock.patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache_root)}):
                self.assertEqual(transcribe_mod.find_openai_whisper_model("base.en"), str(ckpt))
                self.assertEqual(transcribe_mod.find_openai_whisper_model("base.en", str(non_pt)), str(ckpt))
                self.assertIsNone(transcribe_mod.find_openai_whisper_model("missing", str(empty_pt)))
                self.assertIsNone(transcribe_mod.find_openai_whisper_model("missing", str(partial_pt)))
                self.assertIsNone(transcribe_mod.find_openai_whisper_model("../base.en"))

                # Canonical filenames for OpenAI Whisper aliases ('turbo' -> large-v3-turbo.pt, 'large' -> large-v3.pt)
                turbo_ckpt = _write_pt(whisper_cache / "large-v3-turbo.pt")
                large_ckpt = _write_pt(whisper_cache / "large-v3.pt")
                self.assertEqual(transcribe_mod.find_openai_whisper_model("turbo"), str(turbo_ckpt))
                self.assertEqual(transcribe_mod.find_openai_whisper_model("large"), str(large_ckpt))

                wav_path = Path(tmp) / "sample.wav"
                wav_path.write_bytes(b"\x00" * 2048)
                captured_argv: list[list[str]] = []

                def fake_run(argv, **_kwargs):
                    captured_argv.append(argv)
                    wav_path.with_suffix(".srt").write_text(
                        "1\n00:00:00,000 --> 00:00:02,000\nLocal checkpoint transcript.\n",
                        encoding="utf-8",
                    )
                    return types.SimpleNamespace(returncode=0, stdout="", stderr="")

                with (
                    mock.patch.object(transcribe_mod, "find_whisper_cpp_binary", return_value=None),
                    mock.patch.object(transcribe_mod, "find_whisper_cpp_model", return_value=None),
                    mock.patch.object(transcribe_mod, "has_faster_whisper", return_value=False),
                    mock.patch.object(transcribe_mod, "find_faster_whisper_model", return_value=None),
                    mock.patch.object(
                        transcribe_mod.shutil,
                        "which",
                        side_effect=lambda cmd: "/usr/bin/whisper" if cmd == "whisper" else None,
                    ),
                    mock.patch.object(transcribe_mod.subprocess, "run", side_effect=fake_run),
                ):
                    segments, backend_used, warning = transcribe_mod._run_transcription(
                        wav_path, "whisper", "base.en", ""
                    )

                self.assertEqual(backend_used, "whisper")
                self.assertEqual(warning, "")
                self.assertEqual(len(segments), 1)
                self.assertEqual(segments[0]["text"], "Local checkpoint transcript.")
                self.assertEqual(len(captured_argv), 1)
                model_idx = captured_argv[0].index("--model") + 1
                self.assertEqual(captured_argv[0][model_idx], str(ckpt))


class TestManifestAndQmlContract(unittest.TestCase):
    def test_manifest_quattro_and_marketplace_schema(self):
        manifest_path = ROOT / "manifest.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(manifest.get("schemaVersion"), 1)
        for field in ("id", "name", "version", "kinds", "entryPoints", "author", "description", "license"):
            self.assertIn(field, manifest)
            self.assertTrue(manifest[field])

        plugin_id = manifest["id"]
        self.assertFalse(plugin_id.startswith("omarchy."))
        self.assertRegex(plugin_id, r"^[a-z0-9]+(\.[a-z0-9-]+)+$")
        self.assertLessEqual(len(manifest["version"]), 64)

        valid_kinds = {"bar-widget", "panel", "overlay", "menu", "service", "bar"}
        for kind in manifest["kinds"]:
            self.assertIn(kind, valid_kinds)

        kind_to_ep_key = {
            "bar-widget": "barWidget",
            "panel": "panel",
            "overlay": "overlay",
            "menu": "menu",
            "service": "service",
            "bar": "bar",
        }
        for kind in manifest["kinds"]:
            ep_key = kind_to_ep_key[kind]
            self.assertIn(ep_key, manifest["entryPoints"])
            rel = manifest["entryPoints"][ep_key]
            self.assertFalse(rel.startswith("/"))
            self.assertNotIn("..", rel)
            self.assertNotIn("\\", rel)
            self.assertTrue((ROOT / rel).is_file(), f"Missing entryPoint: {rel}")

        valid_sections = {"left", "centerBegin", "center", "centerEnd", "tray", "right"}
        self.assertIn(manifest["barWidget"]["defaultSection"], valid_sections)
        self.assertTrue((ROOT / "README.md").is_file())
        self.assertTrue((ROOT / "LICENSE").is_file())

    def test_no_symlinks_in_repo(self):
        for path in ROOT.rglob("*"):
            if ".git" in path.parts:
                continue
            self.assertFalse(path.is_symlink(), f"Symlink forbidden by Omarchy plugin validator: {path}")

    def test_qml_static_checks_and_security_baseline(self):
        def strip_qml_literals_and_comments(src: str) -> str:
            out: list[str] = []
            i, n = 0, len(src)
            while i < n:
                c = src[i]
                if c in ('"', "'"):
                    q = c
                    i += 1
                    while i < n and src[i] != q:
                        if src[i] == "\\":
                            i += 1
                        i += 1
                    i += 1
                elif c == "/" and i + 1 < n and src[i + 1] == "/":
                    while i < n and src[i] != "\n":
                        i += 1
                elif c == "/" and i > 0 and src[i - 1] in "(,=[!&|?:;":
                    i += 1
                    while i < n and src[i] != "/":
                        if src[i] == "\\":
                            i += 1
                        i += 1
                    i += 1
                else:
                    out.append(c)
                    i += 1
            return "".join(out)

        qml_files = [ROOT / "Service.qml", ROOT / "BarWidget.qml"]
        for qml_file in qml_files:
            content = qml_file.read_text(encoding="utf-8")
            self.assertNotIn("ShellRoot", content, f"{qml_file.name} must not declare ShellRoot")
            stripped = strip_qml_literals_and_comments(content)
            self.assertEqual(stripped.count("{"), stripped.count("}"), f"Unbalanced braces in {qml_file.name}")
            self.assertEqual(stripped.count("("), stripped.count(")"), f"Unbalanced parens in {qml_file.name}")

        # BarWidget.qml must use Qt 6.12-safe Commons.Color qualification
        bar_qml = (ROOT / "BarWidget.qml").read_text(encoding="utf-8")
        self.assertIn("import qs.Commons as Commons", bar_qml)
        unqualified_color = re.findall(r"(?<!Commons\.)\bColor\.", bar_qml)
        self.assertEqual(unqualified_color, [], "Found unqualified Color.* reference (breaks on Qt 6.12)")

        # Security baseline: no curl|sh, wget|sh, or /tmp PID files
        for file_path in list(qml_files) + [ROOT / "scripts/meeting-probe.py", ROOT / "scripts/meeting-transcribe.py"]:
            text = file_path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(curl|wget)[^|\n]+\|\s*(ba)?sh")
            self.assertNotIn("/tmp/", text)
    def test_qml_style_font_tokens_exist(self):
        # Mirrors the `font` QtObject in Omarchy's shell/Commons/Style.qml. A
        # token the running shell does not define silently falls back to Qt's
        # default and logs "Unable to assign [undefined] to int", so drift here
        # is only visible in the shell log, never as a load failure.
        known_font_tokens = {
            "family",
            "resolvedFamily",
            "menuFamily",
            "baseSize",
            "caption",
            "bodySmall",
            "body",
            "subtitle",
            "title",
            "heading",
            "display",
            "displayLarge",
            "iconSmall",
            "icon",
            "iconLarge",
        }
        for qml_file in (ROOT / "Service.qml", ROOT / "BarWidget.qml"):
            content = qml_file.read_text(encoding="utf-8")
            used = set(re.findall(r"Style\.font\.([A-Za-z_][A-Za-z0-9_]*)", content))
            unknown = sorted(used - known_font_tokens)
            self.assertEqual(unknown, [], f"{qml_file.name} uses unknown Style.font tokens: {unknown}")

    def test_shell_ipc_uses_unqualified_commons_import(self):
        # ShellIpc is declared by the qs.Commons module, so the unqualified
        # `import qs.Commons` must be present wherever it is instantiated; the
        # `import qs.Commons as Commons` alias alone leaves it undefined and the
        # service fails to load with "ShellIpc is not a type".
        for qml_file in (ROOT / "Service.qml", ROOT / "BarWidget.qml"):
            content = qml_file.read_text(encoding="utf-8")
            if not re.search(r"^\s*ShellIpc\s*\{", content, re.MULTILINE):
                continue
            self.assertRegex(
                content,
                r"(?m)^import qs\.Commons\s*$",
                f"{qml_file.name} uses ShellIpc without a plain 'import qs.Commons'",
            )


if __name__ == "__main__":
    unittest.main()
