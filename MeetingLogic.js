.pragma library

// Pure JS meeting detection, mic/cam guard, DND state machine, and formatting
// logic shared by Service.qml, BarWidget.qml, and Node unit tests.

var BROWSER_CLASS_RE = /^(chromium|google-chrome|chrome|brave-browser|brave|firefox|firefox-developer-edition|zen|zen-browser|vivaldi|vivaldi-stable|microsoft-edge|edge|opera|helium|thorium|librewolf|floorp|waterfox)$/i;
var BROWSER_PWA_CLASS_RE = /^(chrome|brave|chromium|msedge|vivaldi)-([a-z0-9.-]+)__/i;
var BROWSER_SUFFIX_RE = /\s+(?:[-–—|·]\s+)?(?:Google Chrome|Chromium|Mozilla Firefox|Firefox|Brave|Zen Browser|Vivaldi|Microsoft Edge|Opera|LibreWolf|Floorp)$/i;

var MEET_CODE_RE = /\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b/;
var MEET_TITLE_RE = /^(?:Meet\s*[-–—:]\s*(.+)|Google Meet(?:\s*[-–—:]\s*(.+))?)$/i;
var ZOOM_CLASS_RE = /^(?:zoom|zoom workplace|us\.zoom\.xos)$/i;
var ZOOM_ACTIVE_TITLE_RE = /\b(?:Zoom Meeting|Zoom Webinar|Zoom Workplace Meeting|Zoom Cloud Meetings)\b|^Zoom\s*[-–—]\s*.+/i;
var ZOOM_IDLE_TITLE_RE = /^(?:Zoom Workplace|Zoom|Settings|Sign In)$/i;
var SLACK_CLASS_RE = /^(?:slack|com\.slack\.Slack)$/i;
var SLACK_HUDDLE_TITLE_RE = /\bHuddle\b/i;
var TEAMS_CLASS_RE = /^(?:teams|teams-for-linux|microsoft-teams|ms-teams|com\.microsoft\.Teams)$/i;
var TEAMS_CALL_TITLE_RE = /(?:^Call with\s+.+|\b(?:Meeting|Call)\b.*Microsoft Teams|Microsoft Teams.*\b(?:Meeting|Call)\b)/i;
var DISCORD_CLASS_RE = /^(?:discord|vesktop|armcord|webcord|dorion)$/i;
var JITSI_TITLE_RE = /\bJitsi Meet\b/i;
var WEBEX_CLASS_RE = /^(?:webex|cisco.*webex)$/i;
var WEBEX_TITLE_RE = /\bWebex\b/i;

function normalizeString(value) {
    return typeof value === "string" ? value.trim() : "";
}

function stripBrowserSuffix(title) {
    var clean = normalizeString(title);
    var prev = "";
    while (clean !== prev) {
        prev = clean;
        clean = clean.replace(BROWSER_SUFFIX_RE, "").trim();
    }
    return clean;
}

function isBrowserClass(winClass) {
    var cls = normalizeString(winClass);
    return BROWSER_CLASS_RE.test(cls) || BROWSER_PWA_CLASS_RE.test(cls);
}

function extractPwaHost(winClass) {
    var m = normalizeString(winClass).match(BROWSER_PWA_CLASS_RE);
    return m ? m[2].toLowerCase() : "";
}

function isConferencingAudioApp(appName) {
    var s = normalizeString(appName).toLowerCase();
    if (!s) return false;
    return /(chromium|chrome|brave|firefox|zen|vivaldi|edge|zoom|slack|teams|discord|vesktop|webex|webrtc|electron)/.test(s);
}

function activeStreamPids(streams) {
    var set = Object.create(null);
    if (!Array.isArray(streams)) return set;
    for (var i = 0; i < streams.length; i++) {
        var st = streams[i];
        if (!st) continue;
        var pid = Number(st.pid);
        if (isFinite(pid) && pid > 0) set[String(pid)] = true;
    }
    return set;
}

function hasAnyStreamMatching(streams, pid, appMatcher) {
    if (!Array.isArray(streams) || streams.length === 0) return false;
    var pidNum = Number(pid);
    for (var i = 0; i < streams.length; i++) {
        var st = streams[i];
        if (!st) continue;
        if (isFinite(pidNum) && pidNum > 0 && Number(st.pid) === pidNum) return true;
        if (appMatcher && appMatcher.test(normalizeString(st.appName))) return true;
    }
    return false;
}

function matchClient(client, audioStreams, videoStreams) {
    if (!client) return null;
    var winClass = normalizeString(client["class"] || client.initialClass || "");
    var rawTitle = normalizeString(client.title || client.initialTitle || "");
    var title = stripBrowserSuffix(rawTitle);
    var pwaHost = extractPwaHost(winClass);
    var browser = isBrowserClass(winClass);
    var pid = Number(client.pid || 0);
    var focused = Number(client.focusHistoryID) === 0 || !!client.focused;

    var hasAudio = false;
    var hasVideo = false;
    var appId = "";
    var appName = "";
    var meetingTitle = "";
    var priority = 0;

    // 1. Google Meet (browser tab or PWA)
    if (pwaHost.indexOf("meet.google.com") !== -1 || (browser && MEET_TITLE_RE.test(title))) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, /(chromium|chrome|brave|firefox|zen|vivaldi|edge|webrtc)/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, /(chromium|chrome|brave|firefox|zen|vivaldi|edge|webrtc)/i);
        var meetMatch = title.match(MEET_TITLE_RE);
        var meetSubject = meetMatch ? normalizeString(meetMatch[1] || meetMatch[2] || "") : "";
        var hasMeetCode = MEET_CODE_RE.test(title);
        // Avoid false positive on idle Google Meet landing page with no code & no active streams
        if (hasMeetCode || (meetSubject && meetSubject.toLowerCase() !== "google meet") || hasAudio || hasVideo) {
            appId = "google-meet";
            appName = "Google Meet";
            meetingTitle = meetSubject || (hasMeetCode ? title.match(MEET_CODE_RE)[0] : "Google Meet");
            priority = 90;
        }
    }

    // 2. Zoom (native app or web)
    if (!appId && (ZOOM_CLASS_RE.test(winClass) || pwaHost.indexOf("zoom.us") !== -1 || (browser && ZOOM_ACTIVE_TITLE_RE.test(title)))) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, browser ? /(chromium|chrome|brave|firefox|zen|vivaldi|edge|zoom)/i : /zoom/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, browser ? /(chromium|chrome|brave|firefox|zen|vivaldi|edge|zoom)/i : /zoom/i);
        var isActiveZoomTitle = ZOOM_ACTIVE_TITLE_RE.test(title) && !ZOOM_IDLE_TITLE_RE.test(title);
        if (isActiveZoomTitle || hasAudio || hasVideo) {
            appId = "zoom";
            appName = "Zoom";
            meetingTitle = title.replace(/^Zoom\s*[-–—:]\s*/i, "").trim() || "Zoom Meeting";
            priority = 95;
        }
    }

    // 3. Slack Huddles (native or web)
    if (!appId && (SLACK_CLASS_RE.test(winClass) || pwaHost.indexOf("slack.com") !== -1 || (browser && /\bSlack\b/i.test(title)))) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, browser ? /(chromium|chrome|brave|firefox|zen|vivaldi|edge|slack)/i : /(slack|electron)/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, browser ? /(chromium|chrome|brave|firefox|zen|vivaldi|edge|slack)/i : /(slack|electron)/i);
        if (SLACK_HUDDLE_TITLE_RE.test(title) || hasAudio || hasVideo) {
            appId = "slack";
            appName = "Slack Huddle";
            meetingTitle = title
                .replace(/\s*[-–—|]\s*Slack$/i, "")
                .replace(/^Slack\s*[-–—|]\s*/i, "")
                .trim() || "Slack Huddle";
            priority = 88;
        }
    }

    // 4. Microsoft Teams (native, teams-for-linux, PWA, or web)
    if (!appId && (TEAMS_CLASS_RE.test(winClass) || pwaHost.indexOf("teams.microsoft.com") !== -1 || pwaHost.indexOf("teams.live.com") !== -1 || (browser && /Microsoft Teams/i.test(title)))) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, browser ? /(chromium|chrome|brave|firefox|zen|vivaldi|edge|teams)/i : /(teams|electron)/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, browser ? /(chromium|chrome|brave|firefox|zen|vivaldi|edge|teams)/i : /(teams|electron)/i);
        if (TEAMS_CALL_TITLE_RE.test(title) || hasAudio || hasVideo) {
            appId = "teams";
            appName = "Microsoft Teams";
            meetingTitle = title
                .replace(/\s*[-–—|]\s*Microsoft Teams$/i, "")
                .replace(/^Microsoft Teams\s*[-–—|]\s*/i, "")
                .trim() || "Teams Meeting";
            priority = 92;
        }
    }

    // 5. Webex / Jitsi / Discord voice (secondary conferencing apps)
    if (!appId && (WEBEX_CLASS_RE.test(winClass) || (browser && WEBEX_TITLE_RE.test(title)))) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, /webex|chromium|chrome|firefox/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, /webex|chromium|chrome|firefox/i);
        if (hasAudio || hasVideo || /\bMeeting\b/i.test(title)) {
            appId = "webex";
            appName = "Webex";
            meetingTitle = title || "Webex Meeting";
            priority = 80;
        }
    }

    if (!appId && browser && JITSI_TITLE_RE.test(title)) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, /(chromium|chrome|brave|firefox|zen|vivaldi|edge)/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, /(chromium|chrome|brave|firefox|zen|vivaldi|edge)/i);
        appId = "jitsi";
        appName = "Jitsi Meet";
        meetingTitle = title.replace(/\s*[-–—|]\s*Jitsi Meet$/i, "").trim() || "Jitsi Meet";
        priority = 82;
    }

    if (!appId && DISCORD_CLASS_RE.test(winClass)) {
        hasAudio = hasAnyStreamMatching(audioStreams, pid, /(discord|vesktop|webrtc|chromium)/i);
        hasVideo = hasAnyStreamMatching(videoStreams, pid, /(discord|vesktop|webrtc|chromium)/i);
        if (hasAudio || hasVideo) {
            appId = "discord";
            appName = "Discord";
            meetingTitle = title.replace(/\s*[-–—|]\s*Discord$/i, "").trim() || "Discord Call";
            priority = 75;
        }
    }

    if (!appId) return null;

    var score = priority + (hasAudio ? 30 : 0) + (hasVideo ? 20 : 0) + (focused ? 10 : 0);
    return {
        appId: appId,
        appName: appName,
        title: meetingTitle,
        windowAddress: normalizeString(client.address || ""),
        windowClass: winClass,
        workspaceId: client.workspace && client.workspace.id !== undefined ? Number(client.workspace.id) : -1,
        pid: pid,
        focused: focused,
        hasAudioStream: hasAudio,
        hasVideoStream: hasVideo,
        score: score
    };
}

function detectMeetings(probeData) {
    var data = probeData || {};
    var clients = Array.isArray(data.clients) ? data.clients : [];
    var mic = data.mic || {};
    var camera = data.camera || {};
    var audioStreams = Array.isArray(mic.captureStreams) ? mic.captureStreams : [];
    var videoStreams = Array.isArray(camera.captureStreams) ? camera.captureStreams : [];

    var matches = [];
    for (var i = 0; i < clients.length; i++) {
        var m = matchClient(clients[i], audioStreams, videoStreams);
        if (m) matches.push(m);
    }

    matches.sort(function(a, b) { return b.score - a.score; });

    var primary = matches.length > 0 ? matches[0] : null;
    var micMuted = !!mic.muted;
    var hasAudioCapture = audioStreams.length > 0;
    var micLive = hasAudioCapture && !micMuted;
    var camLive = !!camera.active || videoStreams.length > 0;

    var conferencingCaptureOutside = false;
    if (!primary && hasAudioCapture) {
        for (var j = 0; j < audioStreams.length; j++) {
            if (isConferencingAudioApp(audioStreams[j] && audioStreams[j].appName)) {
                conferencingCaptureOutside = true;
                break;
            }
        }
    }

    return {
        inMeeting: primary !== null,
        primary: primary,
        meetings: matches,
        micMuted: micMuted,
        micVolume: typeof mic.volume === "number" ? mic.volume : 1.0,
        micCaptured: hasAudioCapture,
        micLive: micLive,
        camLive: camLive,
        audioStreams: audioStreams,
        videoStreams: videoStreams,
        conferencingCaptureOutside: conferencingCaptureOutside
    };
}

function evaluateGuard(detection, options) {
    var opts = options || {};
    var micGuard = opts.micGuardEnabled !== false;
    var camGuard = opts.camGuardEnabled !== false;
    var warnOutside = opts.warnHotMicOutsideMeeting !== false;

    if (!detection) {
        return { level: "none", code: "none", message: "" };
    }

    if (!detection.inMeeting) {
        if (warnOutside && micGuard && detection.micLive && detection.conferencingCaptureOutside) {
            return {
                level: "urgent",
                code: "hot-mic-outside",
                message: "Mic is live outside a detected meeting"
            };
        }
        if (warnOutside && camGuard && detection.camLive) {
            return {
                level: "warning",
                code: "cam-outside",
                message: "Camera is active outside a detected meeting"
            };
        }
        return { level: "none", code: "none", message: "" };
    }

    if (micGuard && detection.micLive && detection.primary && !detection.primary.focused) {
        return {
            level: "warning",
            code: "hot-mic-unfocused",
            message: "Mic is live while meeting window is unfocused"
        };
    }

    return { level: "none", code: "none", message: "" };
}

// Pure state transition for call lifecycle + grace period + auto-DND decision.
function nextCallState(prevState, detection, nowMs, config) {
    var prev = prevState || {
        active: false,
        startedAtMs: 0,
        lastSeenActiveMs: 0,
        meeting: null,
        dndManaged: false
    };
    var cfg = config || {};
    var graceMs = typeof cfg.callEndGraceMs === "number" && cfg.callEndGraceMs >= 0 ? cfg.callEndGraceMs : 4000;
    var autoDnd = cfg.autoDnd !== false;
    var now = typeof nowMs === "number" ? nowMs : Date.now();

    if (detection && detection.inMeeting) {
        var isNewCall = !prev.active;
        return {
            state: {
                active: true,
                startedAtMs: isNewCall ? now : (prev.startedAtMs || now),
                lastSeenActiveMs: now,
                meeting: detection.primary,
                dndManaged: prev.dndManaged
            },
            event: isNewCall ? "call-started" : "call-continued",
            dndAction: isNewCall && autoDnd ? "enable" : "none"
        };
    }

    if (prev.active) {
        var elapsedSinceSeen = now - (prev.lastSeenActiveMs || now);
        if (elapsedSinceSeen < graceMs) {
            return {
                state: {
                    active: true,
                    startedAtMs: prev.startedAtMs,
                    lastSeenActiveMs: prev.lastSeenActiveMs,
                    meeting: prev.meeting,
                    dndManaged: prev.dndManaged
                },
                event: "call-grace",
                dndAction: "none"
            };
        }
        return {
            state: {
                active: false,
                startedAtMs: 0,
                lastSeenActiveMs: 0,
                meeting: null,
                dndManaged: false
            },
            event: "call-ended",
            dndAction: prev.dndManaged ? "restore" : "none"
        };
    }

    return {
        state: {
            active: false,
            startedAtMs: 0,
            lastSeenActiveMs: 0,
            meeting: null,
            dndManaged: false
        },
        event: "idle",
        dndAction: "none"
    };
}

function formatDuration(elapsedMs) {
    var totalSeconds = Math.max(0, Math.floor((elapsedMs || 0) / 1000));
    var hours = Math.floor(totalSeconds / 3600);
    var minutes = Math.floor((totalSeconds % 3600) / 60);
    var seconds = totalSeconds % 60;
    var mm = (minutes < 10 ? "0" : "") + minutes;
    var ss = (seconds < 10 ? "0" : "") + seconds;
    if (hours > 0) {
        return hours + ":" + mm + ":" + ss;
    }
    return mm + ":" + ss;
}

function appBadge(appId) {
    switch (appId) {
    case "google-meet": return "Meet";
    case "zoom": return "Zoom";
    case "slack": return "Huddle";
    case "teams": return "Teams";
    case "webex": return "Webex";
    case "jitsi": return "Jitsi";
    case "discord": return "Discord";
    default: return "Call";
    }
}

function truncateText(text, maxLen) {
    var s = normalizeString(text);
    var limit = maxLen || 28;
    if (s.length <= limit) return s;
    return s.slice(0, Math.max(1, limit - 1)).trim() + "\u2026";
}

function formatBarLabel(state, guard, elapsedMs, transcribing, vertical) {
    if (vertical) {
        return "";
    }
    if (!state || !state.active) {
        if (guard && guard.code === "hot-mic-outside") return "MIC LIVE";
        if (guard && guard.code === "cam-outside") return "CAM ON";
        return "";
    }
    var badge = appBadge(state.meeting ? state.meeting.appId : "");
    var timer = formatDuration(elapsedMs);
    var suffix = transcribing ? " REC" : "";
    return badge + " " + timer + suffix;
}
