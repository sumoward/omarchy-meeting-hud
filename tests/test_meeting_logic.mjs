import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const logicPath = path.resolve(__dirname, "..", "MeetingLogic.js");
const rawSource = fs.readFileSync(logicPath, "utf8").replace(/^\s*\.pragma\s+library\s*\r?\n/, "");

const ctx = vm.createContext({});
vm.runInContext(rawSource, ctx, { filename: "MeetingLogic.js" });

test("Google Meet: detects active browser call and ignores idle landing page", () => {
    const active = ctx.detectMeetings({
        clients: [
            {
                address: "0x100",
                class: "chromium",
                title: "Meet - abc-defg-hij - Google Chrome",
                pid: 1001,
                workspace: { id: 2 },
                focusHistoryID: 0
            }
        ],
        mic: {
            muted: false,
            volume: 0.9,
            captureStreams: [{ id: 1, appName: "Chromium", pid: 1001, state: "running" }]
        },
        camera: { active: true, captureStreams: [{ appName: "Chromium", pid: 1001 }] }
    });

    assert.equal(active.inMeeting, true);
    assert.equal(active.primary.appId, "google-meet");
    assert.equal(active.primary.appName, "Google Meet");
    assert.equal(active.primary.title, "abc-defg-hij");
    assert.equal(active.micLive, true);
    assert.equal(active.camLive, true);

    const idleLobby = ctx.detectMeetings({
        clients: [
            {
                address: "0x101",
                class: "chromium",
                title: "Google Meet - Chromium",
                pid: 1001,
                workspace: { id: 2 },
                focusHistoryID: 0
            }
        ],
        mic: { muted: false, volume: 0.9, captureStreams: [] },
        camera: { active: false, captureStreams: [] }
    });

    assert.equal(idleLobby.inMeeting, false);
});

test("Google Meet PWA: detects Chromium PWA class", () => {
    const res = ctx.detectMeetings({
        clients: [
            {
                address: "0x102",
                class: "chrome-meet.google.com__abc-defg-hij",
                title: "Meet - Weekly Standup",
                pid: 2002,
                workspace: { id: 3 },
                focusHistoryID: 1
            }
        ],
        mic: { muted: true, volume: 1.0, captureStreams: [] },
        camera: { active: false, captureStreams: [] }
    });

    assert.equal(res.inMeeting, true);
    assert.equal(res.primary.appId, "google-meet");
    assert.equal(res.primary.title, "Weekly Standup");
    assert.equal(res.micMuted, true);
    assert.equal(res.micLive, false);
});

test("Zoom: detects active Zoom Meeting and ignores idle Zoom Workplace launcher", () => {
    const idleZoom = ctx.detectMeetings({
        clients: [
            { address: "0x200", class: "zoom", title: "Zoom Workplace", pid: 3001, focusHistoryID: 0 }
        ],
        mic: { muted: false, captureStreams: [] },
        camera: { active: false, captureStreams: [] }
    });
    assert.equal(idleZoom.inMeeting, false);

    const activeZoom = ctx.detectMeetings({
        clients: [
            { address: "0x201", class: "zoom", title: "Zoom Meeting", pid: 3001, focusHistoryID: 0 }
        ],
        mic: {
            muted: false,
            captureStreams: [{ id: 10, appName: "ZOOM VoiceEngine", pid: 3001, state: "running" }]
        },
        camera: { active: false, captureStreams: [] }
    });
    assert.equal(activeZoom.inMeeting, true);
    assert.equal(activeZoom.primary.appId, "zoom");
    assert.equal(activeZoom.primary.hasAudioStream, true);
});

test("Slack Huddle: detects Huddle title and ignores regular Slack chat", () => {
    const regularSlack = ctx.detectMeetings({
        clients: [
            { address: "0x300", class: "Slack", title: "#general - Acme - Slack", pid: 4001, focusHistoryID: 0 }
        ],
        mic: { muted: false, captureStreams: [] },
        camera: { active: false, captureStreams: [] }
    });
    assert.equal(regularSlack.inMeeting, false);

    const huddle = ctx.detectMeetings({
        clients: [
            { address: "0x301", class: "Slack", title: "Huddle - #engineering - Slack", pid: 4001, focusHistoryID: 1 }
        ],
        mic: {
            muted: false,
            captureStreams: [{ id: 12, appName: "Slack", pid: 4001, state: "running" }]
        },
        camera: { active: false, captureStreams: [] }
    });
    assert.equal(huddle.inMeeting, true);
    assert.equal(huddle.primary.appId, "slack");
    assert.equal(huddle.primary.appName, "Slack Huddle");
    assert.equal(huddle.primary.title, "Huddle - #engineering");
});

test("Microsoft Teams: detects native/web call and ignores idle Teams window", () => {
    const idleTeams = ctx.detectMeetings({
        clients: [
            { address: "0x400", class: "teams-for-linux", title: "Chat | Microsoft Teams", pid: 5001, focusHistoryID: 0 }
        ],
        mic: { muted: false, captureStreams: [] },
        camera: { active: false, captureStreams: [] }
    });
    assert.equal(idleTeams.inMeeting, false);

    const activeTeams = ctx.detectMeetings({
        clients: [
            {
                address: "0x401",
                class: "teams-for-linux",
                title: "Architecture Review | Meeting | Microsoft Teams",
                pid: 5001,
                focusHistoryID: 0
            }
        ],
        mic: {
            muted: false,
            captureStreams: [{ id: 15, appName: "teams-for-linux", pid: 5001, state: "running" }]
        },
        camera: { active: false, captureStreams: [] }
    });
    assert.equal(activeTeams.inMeeting, true);
    assert.equal(activeTeams.primary.appId, "teams");
    assert.equal(activeTeams.primary.appName, "Microsoft Teams");
});

test("Guard evaluation: hot-mic outside meeting, hot-mic unfocused, and safe muted state", () => {
    const outsideDet = ctx.detectMeetings({
        clients: [{ address: "0x500", class: "chromium", title: "GitHub - Chromium", pid: 6001, focusHistoryID: 0 }],
        mic: {
            muted: false,
            captureStreams: [{ id: 20, appName: "Chromium", pid: 6001, state: "running" }]
        },
        camera: { active: false, captureStreams: [] }
    });
    const g1 = ctx.evaluateGuard(outsideDet, {});
    assert.equal(g1.level, "urgent");
    assert.equal(g1.code, "hot-mic-outside");

    const unfocusedDet = ctx.detectMeetings({
        clients: [
            { address: "0x501", class: "zoom", title: "Zoom Meeting", pid: 6002, focusHistoryID: 3 }
        ],
        mic: {
            muted: false,
            captureStreams: [{ id: 21, appName: "zoom", pid: 6002, state: "running" }]
        },
        camera: { active: false, captureStreams: [] }
    });
    const g2 = ctx.evaluateGuard(unfocusedDet, {});
    assert.equal(g2.level, "warning");
    assert.equal(g2.code, "hot-mic-unfocused");

    const mutedDet = ctx.detectMeetings({
        clients: [
            { address: "0x502", class: "zoom", title: "Zoom Meeting", pid: 6002, focusHistoryID: 3 }
        ],
        mic: {
            muted: true,
            captureStreams: [{ id: 21, appName: "zoom", pid: 6002, state: "running" }]
        },
        camera: { active: false, captureStreams: [] }
    });
    const g3 = ctx.evaluateGuard(mutedDet, {});
    assert.equal(g3.level, "none");
});

test("Call state machine: grace period prevents flicker and restores auto-DND on end", () => {
    const activeDet = { inMeeting: true, primary: { appId: "zoom", appName: "Zoom", title: "Sync" } };
    const idleDet = { inMeeting: false, primary: null };

    const t1 = ctx.nextCallState(null, activeDet, 1000, { callEndGraceMs: 4000, autoDnd: true });
    assert.equal(t1.event, "call-started");
    assert.equal(t1.dndAction, "enable");
    assert.equal(t1.state.active, true);
    assert.equal(t1.state.startedAtMs, 1000);

    // Simulate service marking DND as managed by HUD
    const managedState = Object.assign({}, t1.state, { dndManaged: true });

    // Brief 2s drop stays in grace period
    const t2 = ctx.nextCallState(managedState, idleDet, 3000, { callEndGraceMs: 4000, autoDnd: true });
    assert.equal(t2.event, "call-grace");
    assert.equal(t2.dndAction, "none");
    assert.equal(t2.state.active, true);

    // Past 4s grace period ends call and requests DND restore
    const t3 = ctx.nextCallState(t2.state, idleDet, 5500, { callEndGraceMs: 4000, autoDnd: true });
    assert.equal(t3.event, "call-ended");
    assert.equal(t3.dndAction, "restore");
    assert.equal(t3.state.active, false);
});

test("Duration and bar pill label formatting", () => {
    assert.equal(ctx.formatDuration(0), "00:00");
    assert.equal(ctx.formatDuration(65000), "01:05");
    assert.equal(ctx.formatDuration(3661000), "1:01:01");

    const state = { active: true, meeting: { appId: "google-meet" } };
    assert.equal(ctx.formatBarLabel(state, { code: "none" }, 125000, false, false), "Meet 02:05");
    assert.equal(ctx.formatBarLabel(state, { code: "none" }, 125000, true, false), "Meet 02:05 REC");
    assert.equal(ctx.formatBarLabel(state, { code: "none" }, 125000, false, true), "");
    assert.equal(ctx.formatBarLabel({ active: false }, { code: "hot-mic-outside" }, 0, false, false), "MIC LIVE");
});
