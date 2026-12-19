import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.Pipewire
import qs.Commons
import qs.Ui
import "MeetingLogic.js" as Logic
import "." as Local

// Headless singleton service for Cross-App Meeting HUD.
// Owns Hyprland/PipeWire event-driven probing, call lifecycle & timer,
// mic/cam guard evaluation, Omarchy auto-DND coordination, local
// transcription lifecycle, and the plugin IPC target.
Item {
    id: service
    visible: false

    // Host-injected plugin properties
    property string omarchyPath: ""
    property var shell: null
    property var manifest: null
    property var pluginRegistry: null

    readonly property string pluginId: manifest && manifest.id ? String(manifest.id) : "io.github.sumoward.meeting-hud"
    readonly property string pluginDir: {
        if (manifest && manifest.__sourceDir) return String(manifest.__sourceDir).replace(/\/$/, "")
        return Qt.resolvedUrl(".").toString().replace(/^file:\/\//, "").replace(/\/$/, "")
    }
    readonly property string probeScript: pluginDir + "/scripts/meeting-probe.py"
    readonly property string transcribeScript: pluginDir + "/scripts/meeting-transcribe.py"

    // User settings (updated by BarWidget.qml from shell.json overrides)
    property bool autoDnd: true
    property bool micGuardEnabled: true
    property bool camGuardEnabled: true
    property bool warnHotMicOutsideMeeting: true
    property int callEndGraceMs: 4000
    property int pollIntervalMs: 5000
    property string transcriptBackend: "auto"
    property string transcriptDir: ""
    property string whisperModel: "base.en"
    property string whisperModelPath: ""

    // Live detection & call state
    property var callState: ({
        active: false,
        startedAtMs: 0,
        lastSeenActiveMs: 0,
        meeting: null,
        dndManaged: false
    })
    property var detection: ({
        inMeeting: false,
        primary: null,
        meetings: [],
        micMuted: false,
        micVolume: 1.0,
        micCaptured: false,
        micLive: false,
        camLive: false,
        audioStreams: [],
        videoStreams: [],
        conferencingCaptureOutside: false
    })
    property var guard: ({
        level: "none",
        code: "none",
        message: ""
    })

    readonly property bool inMeeting: !!(callState && callState.active)
    readonly property var activeMeeting: callState ? callState.meeting : null
    readonly property string appId: activeMeeting ? String(activeMeeting.appId || "") : ""
    readonly property string appName: activeMeeting ? String(activeMeeting.appName || "") : ""
    readonly property string meetingTitle: activeMeeting ? String(activeMeeting.title || "") : ""
    readonly property bool micMuted: !!(detection && detection.micMuted)
    readonly property bool micCaptured: !!(detection && detection.micCaptured)
    readonly property bool micLive: !!(detection && detection.micLive)
    readonly property bool camLive: !!(detection && detection.camLive)
    readonly property string guardLevel: guard ? String(guard.level || "none") : "none"
    readonly property string guardCode: guard ? String(guard.code || "none") : "none"
    readonly property string guardMessage: guard ? String(guard.message || "") : ""

    // Elapsed call timer
    property double elapsedMs: 0
    readonly property string elapsedText: Logic.formatDuration(elapsedMs)

    // Do Not Disturb state
    property bool dndActive: false
    property bool dndManagedByHud: false
    property string _pendingDndOp: ""

    // Local transcription state
    property bool transcribing: false
    property bool transcribingBusy: false
    property bool canRecord: false
    property bool canTranscribe: false
    property string selectedBackend: "none"
    property string transcriptionHint: ""
    property string lastNotePath: ""
    property string lastTranscriptionWarning: ""
    property string lastTranscriptionError: ""

    // Signals for BarWidget peers
    signal panelToggleRequested()

    // -------------------------------------------------------------- settings

    function applySettings(cfg) {
        if (!cfg || typeof cfg !== "object") return
        if (cfg.autoDnd !== undefined) autoDnd = !!cfg.autoDnd
        if (cfg.micGuardEnabled !== undefined) micGuardEnabled = !!cfg.micGuardEnabled
        if (cfg.camGuardEnabled !== undefined) camGuardEnabled = !!cfg.camGuardEnabled
        if (cfg.warnHotMicOutsideMeeting !== undefined) warnHotMicOutsideMeeting = !!cfg.warnHotMicOutsideMeeting
        if (cfg.callEndGraceMs !== undefined && isFinite(Number(cfg.callEndGraceMs)))
            callEndGraceMs = Math.max(0, Math.round(Number(cfg.callEndGraceMs)))
        if (cfg.pollIntervalMs !== undefined && isFinite(Number(cfg.pollIntervalMs)))
            pollIntervalMs = Math.max(2000, Math.round(Number(cfg.pollIntervalMs)))
        if (cfg.transcriptBackend !== undefined) transcriptBackend = String(cfg.transcriptBackend || "auto")
        if (cfg.transcriptDir !== undefined) transcriptDir = String(cfg.transcriptDir || "")
        if (cfg.whisperModel !== undefined) whisperModel = String(cfg.whisperModel || "base.en")
        if (cfg.whisperModelPath !== undefined) whisperModelPath = String(cfg.whisperModelPath || "")
    }

    // -------------------------------------------------------------- probing

    function requestProbe() {
        probeDebounce.restart()
    }

    function runProbeNow() {
        if (probeProcess.running) return
        probeBuffer = ""
        probeProcess.running = true
    }

    property string probeBuffer: ""

    Process {
        id: probeProcess
        command: ["python3", service.probeScript]
        stdout: SplitParser {
            onRead: function(line) {
                service.probeBuffer += line
            }
        }
        onExited: function(exitCode) {
            if (exitCode !== 0 || !service.probeBuffer) return
            try {
                var parsed = JSON.parse(service.probeBuffer)
                service.handleProbeResult(parsed)
            } catch (err) {
                console.warn("MeetingHUD: failed to parse probe output:", err)
            }
        }
    }

    function handleProbeResult(snapshot) {
        var det = Logic.detectMeetings(snapshot)
        detection = det
        guard = Logic.evaluateGuard(det, {
            micGuardEnabled: micGuardEnabled,
            camGuardEnabled: camGuardEnabled,
            warnHotMicOutsideMeeting: warnHotMicOutsideMeeting
        })

        var now = Date.now()
        var transition = Logic.nextCallState(callState, det, now, {
            callEndGraceMs: callEndGraceMs,
            autoDnd: autoDnd
        })
        callState = transition.state
        if (callState.active && callState.startedAtMs > 0) {
            elapsedMs = Math.max(0, now - callState.startedAtMs)
        } else {
            elapsedMs = 0
        }

        if (transition.dndAction === "enable") {
            enableAutoDnd()
        } else if (transition.dndAction === "restore") {
            restoreAutoDnd()
        }
    }

    Timer {
        id: probeDebounce
        interval: 250
        repeat: false
        onTriggered: service.runProbeNow()
    }

    // Fallback poll runs only while a meeting or active mic/cam capture is live.
    Timer {
        id: fallbackPollTimer
        interval: Math.max(2000, service.pollIntervalMs)
        repeat: true
        running: service.inMeeting || service.micCaptured || service.camLive || service.guardLevel !== "none"
        onTriggered: service.runProbeNow()
    }

    // Pure-local 1s elapsed timer while in a call (zero subprocesses).
    Timer {
        id: elapsedTimer
        interval: 1000
        repeat: true
        running: service.inMeeting
        onTriggered: {
            if (service.callState && service.callState.active && service.callState.startedAtMs > 0) {
                service.elapsedMs = Math.max(0, Date.now() - service.callState.startedAtMs)
            }
        }
    }

    // Event-driven triggers from Hyprland window events
    Connections {
        target: Hyprland
        function onRawEvent(event) {
            if (!event || !event.name) return
            var n = String(event.name)
            if (n === "openwindow" || n === "closewindow" || n === "windowtitle"
                || n === "windowtitlev2" || n === "activewindow" || n === "activewindowv2"
                || n === "movewindow" || n === "movewindowv2") {
                service.requestProbe()
            }
        }
    }

    // Event-driven triggers from PipeWire node / default source changes
    Connections {
        target: Pipewire.nodes
        function onValuesChanged() {
            service.requestProbe()
        }
    }

    Connections {
        target: Pipewire.defaultAudioSource && Pipewire.defaultAudioSource.audio
            ? Pipewire.defaultAudioSource.audio : null
        function onMutedChanged() {
            service.requestProbe()
        }
    }

    // -------------------------------------------------------------- mic & window actions

    function toggleMicMute() {
        var src = Pipewire.defaultAudioSource
        if (src && src.audio) {
            src.audio.muted = !src.audio.muted
            requestProbe()
            return
        }
        if (!muteProcess.running) {
            muteProcess.running = true
        }
    }

    Process {
        id: muteProcess
        command: ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle"]
        onExited: service.requestProbe()
    }

    function focusMeetingWindow() {
        if (!activeMeeting || !activeMeeting.windowAddress) return
        Hyprland.dispatch("focuswindow address:" + activeMeeting.windowAddress)
    }

    // -------------------------------------------------------------- auto-DND

    property string dndQueryBuffer: ""

    function queryDndStatus(nextOp) {
        _pendingDndOp = nextOp || ""
        if (dndQueryProcess.running) return
        dndQueryBuffer = ""
        dndQueryProcess.running = true
    }

    function enableAutoDnd() {
        queryDndStatus("enable-if-off")
    }

    function restoreAutoDnd() {
        if (!dndManagedByHud) return
        setDndExplicit(false, false)
    }

    function toggleDndManual() {
        var target = !dndActive
        // Manual override releases auto-restore ownership
        setDndExplicit(target, false)
    }

    function setDndExplicit(enable, managedByHud) {
        if (dndSetProcess.running) return
        dndManagedByHud = !!managedByHud
        if (callState) {
            callState = {
                active: callState.active,
                startedAtMs: callState.startedAtMs,
                lastSeenActiveMs: callState.lastSeenActiveMs,
                meeting: callState.meeting,
                dndManaged: dndManagedByHud
            }
        }
        dndActive = !!enable
        dndSetProcess.command = ["omarchy-shell", "notifications", "setDnd", enable ? "true" : "false"]
        dndSetProcess.running = true
    }

    Process {
        id: dndQueryProcess
        command: ["omarchy-shell", "notifications", "isDnd"]
        stdout: SplitParser {
            onRead: function(line) {
                service.dndQueryBuffer += line
            }
        }
        onExited: function(exitCode) {
            var op = service._pendingDndOp
            service._pendingDndOp = ""
            if (exitCode !== 0) return
            var val = service.dndQueryBuffer.trim().toLowerCase()
            var isOn = (val === "true" || val === "1" || val === "on")
            service.dndActive = isOn
            if (op === "enable-if-off" && !isOn && service.inMeeting && service.autoDnd) {
                service.setDndExplicit(true, true)
            }
        }
    }

    Process {
        id: dndSetProcess
        command: ["omarchy-shell", "notifications", "isDnd"]
        onExited: {
            if (!indicatorRefreshProcess.running) {
                indicatorRefreshProcess.running = true
            }
        }
    }

    Process {
        id: indicatorRefreshProcess
        command: ["omarchy-shell", "-q", "omarchy.indicators", "refresh"]
    }

    // -------------------------------------------------------------- local transcription

    property string transcribeBuffer: ""
    property string _transcribeOp: ""

    function probeTranscription() {
        if (transcribeProcess.running) return
        _transcribeOp = "probe"
        transcribeBuffer = ""
        transcribeProcess.command = [
            "python3", service.transcribeScript, "probe",
            "--backend", service.transcriptBackend,
            "--model", service.whisperModel,
            "--model-path", service.whisperModelPath
        ]
        transcribeProcess.running = true
    }

    function startTranscription() {
        if (transcribeProcess.running || transcribing) return
        _transcribeOp = "start"
        transcribingBusy = true
        lastTranscriptionError = ""
        lastTranscriptionWarning = ""
        transcribeBuffer = ""
        var title = meetingTitle || "Meeting"
        var app = appName || "Meeting"
        transcribeProcess.command = [
            "python3", service.transcribeScript, "start",
            "--title", title,
            "--app", app,
            "--output-dir", service.transcriptDir,
            "--backend", service.transcriptBackend,
            "--model", service.whisperModel,
            "--model-path", service.whisperModelPath
        ]
        transcribeProcess.running = true
    }

    function stopTranscription() {
        if (transcribeProcess.running || !transcribing) return
        _transcribeOp = "stop"
        transcribingBusy = true
        lastTranscriptionError = ""
        transcribeBuffer = ""
        transcribeProcess.command = ["python3", service.transcribeScript, "stop"]
        transcribeProcess.running = true
    }

    function toggleTranscription() {
        if (transcribing) stopTranscription()
        else startTranscription()
    }

    function createQuickNote() {
        if (transcribeProcess.running) return
        _transcribeOp = "note"
        transcribingBusy = true
        lastTranscriptionError = ""
        transcribeBuffer = ""
        transcribeProcess.command = [
            "python3", service.transcribeScript, "note",
            "--title", service.meetingTitle || "Meeting",
            "--app", service.appName || "Meeting",
            "--output-dir", service.transcriptDir
        ]
        transcribeProcess.running = true
    }

    Process {
        id: transcribeProcess
        command: ["python3", service.transcribeScript, "probe"]
        stdout: SplitParser {
            onRead: function(line) {
                service.transcribeBuffer += line
            }
        }
        onExited: function(exitCode) {
            var op = service._transcribeOp
            service._transcribeOp = ""
            service.transcribingBusy = false
            if (!service.transcribeBuffer) return
            try {
                var res = JSON.parse(service.transcribeBuffer)
                if (op === "probe") {
                    service.canRecord = !!res.canRecord
                    service.canTranscribe = !!res.canTranscribe
                    service.selectedBackend = String(res.selected || "none")
                    service.transcriptionHint = String(res.hint || "")
                    service.transcribing = !!res.recording
                } else if (op === "start") {
                    service.transcribing = !!res.recording
                    if (res.warning) service.lastTranscriptionWarning = String(res.warning)
                    if (!res.ok && res.error) service.lastTranscriptionError = String(res.error)
                } else if (op === "stop") {
                    service.transcribing = false
                    if (res.notePath) service.lastNotePath = String(res.notePath)
                    if (res.warning) service.lastTranscriptionWarning = String(res.warning)
                    if (!res.ok && res.error) service.lastTranscriptionError = String(res.error)
                } else if (op === "note") {
                    if (res.notePath) service.lastNotePath = String(res.notePath)
                    if (!res.ok && res.error) service.lastTranscriptionError = String(res.error)
                }
            } catch (err) {
                service.lastTranscriptionError = "Invalid transcription response"
            }
        }
    }

    // -------------------------------------------------------------- IPC

    ShellIpc {
        target: "io.github.sumoward.meeting-hud"

        function toggleMute(): void { service.toggleMicMute() }
        function toggleDnd(): void { service.toggleDndManual() }
        function toggleTranscription(): void { service.toggleTranscription() }
        function createNote(): void { service.createQuickNote() }
        function focusMeeting(): void { service.focusMeetingWindow() }
        function togglePanel(): void { service.panelToggleRequested() }
        function refresh(): void { service.runProbeNow() }
        function status(): string {
            return JSON.stringify({
                inMeeting: service.inMeeting,
                appId: service.appId,
                appName: service.appName,
                meetingTitle: service.meetingTitle,
                elapsedText: service.elapsedText,
                micMuted: service.micMuted,
                micLive: service.micLive,
                camLive: service.camLive,
                guardLevel: service.guardLevel,
                guardCode: service.guardCode,
                dndActive: service.dndActive,
                dndManagedByHud: service.dndManagedByHud,
                transcribing: service.transcribing,
                selectedBackend: service.selectedBackend,
                lastNotePath: service.lastNotePath
            })
        }
    }

    Component.onCompleted: {
        Local.ServiceRegistry.service = service
        runProbeNow()
        queryDndStatus("")
        probeTranscription()
    }

    Component.onDestruction: {
        if (Local.ServiceRegistry.service === service)
            Local.ServiceRegistry.service = null
    }
}
