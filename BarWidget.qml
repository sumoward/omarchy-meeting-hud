import QtQuick
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "MeetingLogic.js" as Logic
import "." as Local

// Bar widget + expandable Meeting HUD panel for Omarchy Quattro (4.5 / 4.6+).
// Supports horizontal and vertical bars, transparent bar foreground tokens,
// and capability-scoped third-party PluginBarApi facades.
Panel {
    id: root
    // Financial Times look and feel (Brian, 2026-12-17)
    readonly property color ftPaper: "#fff1e5"
    readonly property color ftCard: "#fff7ef"
    readonly property color ftInk: "#33302e"
    readonly property color ftMuted: "#66605c"
    readonly property color ftClaret: "#990f3d"
    readonly property color ftTeal: "#0d7680"
    readonly property color ftRule: "#ccc1b7"
    readonly property string ftSerif: "Georgia"
    moduleName: "io.github.sumoward.meeting-hud"
    ipcTarget: "io.github.sumoward.meeting-hud.panel"
    manageIpc: true

    // Bar-injected layout hints (compatible with BarWidget.qml contract)
    property string fixedEdge: "center"
    property bool inTraySection: false
    property bool underFullscreen: false
    readonly property bool vertical: bar ? bar.vertical : false
    readonly property int barSize: bar ? bar.barSize : Style.bar.sizeHorizontal

    // Own singleton service via capability-scoped PluginBarApi.
    // serviceFor() returns null until the singleton finishes loading and is
    // not a bound property, so poll until it resolves instead of latching
    // null from a one-shot binding (Omarchy 4.5+ lazy service loading).
    property var service: null

    function resolveService() {
        if (root.service) return
        if (bar && bar.shell && typeof bar.shell.serviceFor === "function") {
            var svc = bar.shell.serviceFor("io.github.sumoward.meeting-hud")
            if (svc) { root.service = svc; return }
        }
        // Fallback: serviceFor() can return null permanently on Omarchy 4.6.1
        // (crmne/omastats#55); the service registers itself in a plugin-local
        // singleton so the widget can still find it.
        if (Local.ServiceRegistry.service)
            root.service = Local.ServiceRegistry.service
    }

    Timer {
        interval: 250
        repeat: true
        running: !root.service
        onTriggered: root.resolveService()
    }

    readonly property bool showWhenIdle: !!setting("showWhenIdle", false)
    readonly property bool inMeeting: service ? service.inMeeting : false
    readonly property bool micMuted: service ? service.micMuted : false
    readonly property bool micLive: service ? service.micLive : false
    readonly property bool camLive: service ? service.camLive : false
    readonly property bool dndActive: service ? service.dndActive : false
    readonly property bool dndManagedByHud: service ? service.dndManagedByHud : false
    readonly property bool transcribing: service ? service.transcribing : false
    readonly property string guardLevel: service ? service.guardLevel : "none"
    readonly property string guardMessage: service ? service.guardMessage : ""
    readonly property string barLabel: service
        ? Logic.formatBarLabel(service.callState, service.guard, service.elapsedMs, service.transcribing, root.vertical)
        : ""

    readonly property bool shouldShow: inMeeting || guardLevel !== "none" || showWhenIdle || opened

    readonly property color statusDotColor: {
        if (guardLevel === "urgent") return Commons.Color.urgent
        if (guardLevel === "warning") return Commons.Color.warning
        if (inMeeting) return micLive ? Commons.Color.urgent : root.ftTeal
        return root.ftMuted
    }

    readonly property string tooltipSummary: {
        if (!service) return "Meeting HUD (service unavailable)"
        if (inMeeting) {
            var parts = [
                service.appName + (service.meetingTitle ? ": " + service.meetingTitle : ""),
                "Elapsed: " + service.elapsedText,
                "Mic: " + (micMuted ? "Muted" : (micLive ? "LIVE" : "Idle"))
                    + " | Cam: " + (camLive ? "ON" : "Off"),
                "DND: " + (dndActive ? (dndManagedByHud ? "Auto" : "On") : "Off")
            ]
            if (guardMessage) parts.push("Warning: " + guardMessage)
            return parts.join("\n")
        }
        if (guardMessage) return "Meeting HUD\n" + guardMessage
        return "Meeting HUD — Idle (click to open, right-click to mute mic)"
    }

    function pushSettings() {
        if (service && typeof service.applySettings === "function") {
            service.applySettings(settings)
        }
    }

    onSettingsChanged: pushSettings()
    onServiceChanged: pushSettings()
    Component.onCompleted: { resolveService(); pushSettings() }

    Connections {
        target: root.service
        function onPanelToggleRequested() {
            root.toggle()
        }
    }

    visible: shouldShow
    implicitWidth: shouldShow ? (vertical ? barSize : Math.max(Style.space(28), pillRow.implicitWidth + Style.space(14))) : 0
    implicitHeight: shouldShow ? (vertical ? Math.max(Style.space(28), verticalColumn.implicitHeight + Style.space(10)) : barSize) : 0

    // -------------------------------------------------------------- Bar Pill

    Rectangle {
        id: barPill
        anchors.centerIn: parent
        width: root.vertical ? Math.max(Style.space(22), root.barSize - Style.space(6)) : root.implicitWidth
        height: root.vertical ? root.implicitHeight : Math.max(Style.space(20), root.barSize - Style.space(6))
        radius: Math.min(Style.cornerRadius > 0 ? Style.cornerRadius : Style.space(6), Math.min(width, height) / 2)
        color: {
            if (root.guardLevel === "urgent") return Util.alpha(Commons.Color.urgent, 0.22)
            if (root.guardLevel === "warning") return Util.alpha(Commons.Color.warning, 0.20)
            if (root.opened || pillMouse.containsMouse) return root.ftCardFor(root.barForeground, root.ftTeal, Commons.Color.urgent)
            if (root.inMeeting) return root.ftCard
            return root.ftPaper
        }
        border.width: (root.guardLevel !== "none" || root.opened) ? 1 : 0
        border.color: root.guardLevel === "urgent"
            ? Commons.Color.urgent
            : (root.guardLevel === "warning" ? Commons.Color.warning : Util.alpha(root.barForeground, 0.35))

        // Horizontal layout
        RowLayout {
            id: pillRow
            visible: !root.vertical
            anchors.centerIn: parent
            spacing: Style.space(6)

            Rectangle {
                width: Style.space(7)
                height: Style.space(7)
                radius: width / 2
                color: root.statusDotColor
            }

            Text {
                visible: root.barLabel !== ""
                text: root.barLabel
                textFormat: Text.PlainText
                font.family: root.bar ? root.bar.fontFamily : Style.font.family
                font.pixelSize: Style.font.bodySmall
                font.weight: root.inMeeting || root.guardLevel !== "none" ? Font.Medium : Font.Normal
                color: root.guardLevel === "urgent" ? Commons.Color.urgent : root.ftInk
                renderType: Text.NativeRendering
            }

            // Compact Mic status badge
            Text {
                text: root.micMuted ? "\uf131" : "\uf130"
                textFormat: Text.PlainText
                font.family: root.bar ? root.bar.fontFamily : Style.font.family
                font.pixelSize: Style.font.bodySmall
                color: root.micMuted
                    ? root.ftMuted
                    : (root.micLive ? Commons.Color.urgent : root.barForeground)
                renderType: Text.NativeRendering
            }

            // Compact Camera active indicator
            Text {
                visible: root.camLive
                text: "\uf03d"
                textFormat: Text.PlainText
                font.family: root.bar ? root.bar.fontFamily : Style.font.family
                font.pixelSize: Style.font.bodySmall
                color: root.guardLevel === "warning" ? Commons.Color.warning : root.ftTeal
                renderType: Text.NativeRendering
            }
        }

        // Vertical bar layout
        ColumnLayout {
            id: verticalColumn
            visible: root.vertical
            anchors.centerIn: parent
            spacing: Style.space(4)

            Rectangle {
                Layout.alignment: Qt.AlignHCenter
                width: Style.space(7)
                height: Style.space(7)
                radius: width / 2
                color: root.statusDotColor
            }

            Text {
                Layout.alignment: Qt.AlignHCenter
                text: root.micMuted ? "\uf131" : "\uf130"
                textFormat: Text.PlainText
                font.family: root.bar ? root.bar.fontFamily : Style.font.family
                font.pixelSize: Style.font.bodySmall
                color: root.micMuted
                    ? root.ftMuted
                    : (root.micLive ? Commons.Color.urgent : root.barForeground)
                renderType: Text.NativeRendering
            }

            Text {
                visible: root.camLive
                Layout.alignment: Qt.AlignHCenter
                text: "\uf03d"
                textFormat: Text.PlainText
                font.family: root.bar ? root.bar.fontFamily : Style.font.family
                font.pixelSize: Style.font.bodySmall
                color: root.ftTeal
                renderType: Text.NativeRendering
            }
        }

        MouseArea {
            id: pillMouse
            anchors.fill: parent
            hoverEnabled: true
            acceptedButtons: Qt.LeftButton | Qt.RightButton | Qt.MiddleButton
            cursorShape: Qt.PointingHandCursor
            onEntered: {
                if (root.bar && typeof root.bar.showTooltip === "function") {
                    root.bar.showTooltip(barPill, root.tooltipSummary)
                }
            }
            onExited: {
                if (root.bar && typeof root.bar.hideTooltip === "function") {
                    root.bar.hideTooltip(barPill)
                }
            }
            onClicked: function(mouse) {
                if (root.bar && typeof root.bar.hideTooltip === "function") {
                    root.bar.hideTooltip(barPill)
                }
                if (mouse.button === Qt.RightButton) {
                    if (root.service) root.service.toggleMicMute()
                    else if (root.bar) root.bar.run("omarchy-shell io.github.sumoward.meeting-hud toggleMute")
                } else if (mouse.button === Qt.MiddleButton) {
                    if (root.service) root.service.focusMeetingWindow()
                    else if (root.bar) root.bar.run("omarchy-shell io.github.sumoward.meeting-hud focusMeeting")
                } else {
                    root.toggle()
                }
            }
        }
    }

    // -------------------------------------------------------------- Expandable HUD Panel

    KeyboardPanel {
        id: hudPanel
        anchorItem: barPill
        bar: root.bar
        owner: root
        open: root.opened
        popoutSwitching: root.popoutSwitching
        popoutSwitchClosing: root.popoutSwitchClosing
        contentWidth: Style.space(330)
        contentHeight: loadedContent ? Math.max(Style.space(160), loadedContent.implicitHeight) : Style.space(220)
        focusTarget: loadedContent

        onOpenChanged: {
            if (!open && root.opened) root.close()
        }

        content: PanelKeyCatcher {
            id: panelRoot
            width: hudPanel.contentWidth
            implicitHeight: panelColumn.implicitHeight

            onCloseRequested: root.close()
            onTextKey: function(keyText) {
                var k = String(keyText || "").toLowerCase()
                if (k === "m" && root.service) root.service.toggleMicMute()
                else if (k === "d" && root.service) root.service.toggleDndManual()
                else if (k === "t" && root.service) root.service.toggleTranscription()
                else if (k === "f" && root.service) root.service.focusMeetingWindow()
                else if (k === "r" && root.service) root.service.runProbeNow()
            }

            Rectangle { anchors.fill: parent; color: root.ftPaper; border.color: root.ftRule; border.width: 1; z: -1 }
            ColumnLayout {
                id: panelColumn
                width: parent.width
                spacing: Style.space(10)

                // ---- Header: Active Meeting / Idle
                RowLayout {
                    Layout.fillWidth: true
                    spacing: Style.space(8)

                    Rectangle {
                        width: Style.space(9)
                        height: Style.space(9)
                        radius: width / 2
                        color: root.statusDotColor
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Style.space(2)

                        Text {
                            Layout.fillWidth: true
                            text: root.inMeeting
                                ? Logic.truncateText(root.service.meetingTitle || root.service.appName, 34)
                                : "No Active Meeting"
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.family: root.ftSerif
                            font.pixelSize: Style.font.body
                            font.weight: Font.DemiBold
                            color: root.ftInk
                            renderType: Text.NativeRendering
                        }

                        Text {
                            Layout.fillWidth: true
                            text: root.inMeeting
                                ? (root.service.appName + "  ·  " + root.service.elapsedText)
                                : "Watching Meet, Zoom, Slack & Teams"
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            font.family: Style.font.family
                            font.pixelSize: Style.font.bodySmall
                            color: root.ftMuted
                            renderType: Text.NativeRendering
                        }
                    }

                    // Jump-to-meeting-window button
                    Rectangle {
                        visible: root.inMeeting && !!(root.service && root.service.activeMeeting && root.service.activeMeeting.windowAddress)
                        implicitWidth: focusLabel.implicitWidth + Style.space(14)
                        implicitHeight: Style.space(24)
                        radius: Math.max(Style.space(4), Style.cornerRadius)
                        color: focusMouse.containsMouse ? root.ftCard : root.ftCard
                        border.width: 1
                        border.color: focusMouse.containsMouse ? root.ftTeal : Style.normalBorderFor(root.ftInk, root.ftTeal, Commons.Color.urgent)

                        Text {
                            id: focusLabel
                            anchors.centerIn: parent
                            text: "Focus"
                            textFormat: Text.PlainText
                            font.family: Style.font.family
                            font.pixelSize: Style.font.bodySmall
                            color: root.ftInk
                            renderType: Text.NativeRendering
                        }

                        MouseArea {
                            id: focusMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (root.service) root.service.focusMeetingWindow()
                                root.close()
                            }
                        }
                    }
                }

                // ---- Guard Alert Banner
                Rectangle {
                    visible: root.guardLevel !== "none"
                    Layout.fillWidth: true
                    implicitHeight: guardRow.implicitHeight + Style.space(12)
                    radius: Math.max(Style.space(4), Style.cornerRadius)
                    color: root.guardLevel === "urgent"
                        ? Util.alpha(Commons.Color.urgent, 0.16)
                        : Util.alpha(Commons.Color.warning, 0.16)
                    border.width: 1
                    border.color: root.guardLevel === "urgent" ? Commons.Color.urgent : Commons.Color.warning

                    RowLayout {
                        id: guardRow
                        anchors.fill: parent
                        anchors.margins: Style.space(8)
                        spacing: Style.space(8)

                        Text {
                            Layout.fillWidth: true
                            text: root.guardMessage
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            font.family: Style.font.family
                            font.pixelSize: Style.font.bodySmall
                            color: root.guardLevel === "urgent" ? Commons.Color.urgent : Commons.Color.warning
                            renderType: Text.NativeRendering
                        }

                        Rectangle {
                            visible: root.micLive
                            implicitWidth: quickMuteTxt.implicitWidth + Style.space(12)
                            implicitHeight: Style.space(22)
                            radius: Math.max(Style.space(3), Style.cornerRadius)
                            color: Commons.Color.urgent

                            Text {
                                id: quickMuteTxt
                                anchors.centerIn: parent
                                text: "Mute"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Style.font.bodySmall
                                font.weight: Font.DemiBold
                                color: root.ftPaper
                                renderType: Text.NativeRendering
                            }

                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: if (root.service) root.service.toggleMicMute()
                            }
                        }
                    }
                }

                // ---- Mic & Camera Guard Cards
                RowLayout {
                    Layout.fillWidth: true
                    spacing: Style.space(8)

                    // Mic Guard Card (clickable to toggle global mute)
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: micCardCol.implicitHeight + Style.space(14)
                        radius: Math.max(Style.space(4), Style.cornerRadius)
                        color: micCardMouse.containsMouse ? root.ftCard : root.ftCard
                        border.width: 1
                        border.color: root.micLive
                            ? Commons.Color.urgent
                            : (root.micMuted ? Util.alpha(root.ftMuted, 0.5) : Style.normalBorderFor(root.ftInk, root.ftTeal, Commons.Color.urgent))

                        ColumnLayout {
                            id: micCardCol
                            anchors.fill: parent
                            anchors.margins: Style.space(8)
                            spacing: Style.space(3)

                            Text {
                                text: root.micMuted ? "\uf131  Mic Muted" : (root.micLive ? "\uf130  Mic LIVE" : "\uf130  Mic Ready")
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Style.font.bodySmall
                                font.weight: Font.DemiBold
                                color: root.micLive ? Commons.Color.urgent : (root.micMuted ? root.ftMuted : root.ftInk)
                                renderType: Text.NativeRendering
                            }

                            Text {
                                text: root.micMuted ? "Click or [m] to unmute" : "Click or [m] to mute"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                                color: root.ftMuted
                                renderType: Text.NativeRendering
                            }
                        }

                        MouseArea {
                            id: micCardMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onClicked: if (root.service) root.service.toggleMicMute()
                        }
                    }

                    // Camera Guard Card
                    Rectangle {
                        Layout.fillWidth: true
                        implicitHeight: camCardCol.implicitHeight + Style.space(14)
                        radius: Math.max(Style.space(4), Style.cornerRadius)
                        color: root.ftCard
                        border.width: 1
                        border.color: root.camLive
                            ? Commons.Color.warning
                            : Style.normalBorderFor(root.ftInk, root.ftTeal, Commons.Color.urgent)

                        ColumnLayout {
                            id: camCardCol
                            anchors.fill: parent
                            anchors.margins: Style.space(8)
                            spacing: Style.space(3)

                            Text {
                                text: root.camLive ? "\uf03d  Camera ON" : "\uf03d  Camera Off"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Style.font.bodySmall
                                font.weight: Font.DemiBold
                                color: root.camLive ? Commons.Color.warning : root.ftMuted
                                renderType: Text.NativeRendering
                            }

                            Text {
                                text: root.camLive ? "Video stream active" : "No active capture"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                                color: root.ftMuted
                                renderType: Text.NativeRendering
                            }
                        }
                    }
                }

                // ---- Auto-DND Row
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: dndRow.implicitHeight + Style.space(14)
                    radius: Math.max(Style.space(4), Style.cornerRadius)
                    color: dndMouse.containsMouse ? root.ftCard : root.ftCard
                    border.width: 1
                    border.color: root.dndActive
                        ? root.ftTeal
                        : Style.normalBorderFor(root.ftInk, root.ftTeal, Commons.Color.urgent)

                    RowLayout {
                        id: dndRow
                        anchors.fill: parent
                        anchors.margins: Style.space(8)
                        spacing: Style.space(8)

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: Style.space(2)

                            Text {
                                text: "Do Not Disturb"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Style.font.bodySmall
                                font.weight: Font.DemiBold
                                color: root.ftInk
                                renderType: Text.NativeRendering
                            }

                            Text {
                                text: root.dndActive
                                    ? (root.dndManagedByHud ? "Enabled automatically — restores after call" : "Active (manual)")
                                    : (root.service && root.service.autoDnd ? "Auto-enables when a call starts" : "Auto-DND disabled")
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                                color: root.ftMuted
                                renderType: Text.NativeRendering
                            }
                        }

                        Text {
                            text: root.dndActive ? "ON" : "OFF"
                            textFormat: Text.PlainText
                            font.family: Style.font.family
                            font.pixelSize: Style.font.bodySmall
                            font.weight: Font.DemiBold
                            color: root.dndActive ? root.ftTeal : root.ftMuted
                            renderType: Text.NativeRendering
                        }
                    }

                    MouseArea {
                        id: dndMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: if (root.service) root.service.toggleDndManual()
                    }
                }

                // ---- Local Transcription & Notes
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: txCol.implicitHeight + Style.space(14)
                    radius: Math.max(Style.space(4), Style.cornerRadius)
                    color: root.ftCard
                    border.width: 1
                    border.color: root.transcribing
                        ? Commons.Color.urgent
                        : Style.normalBorderFor(root.ftInk, root.ftTeal, Commons.Color.urgent)

                    ColumnLayout {
                        id: txCol
                        anchors.fill: parent
                        anchors.margins: Style.space(8)
                        spacing: Style.space(6)

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Style.space(6)

                            Text {
                                Layout.fillWidth: true
                                text: "Local Transcription"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Style.font.bodySmall
                                font.weight: Font.DemiBold
                                color: root.ftInk
                                renderType: Text.NativeRendering
                            }

                            Text {
                                text: root.service && root.service.canTranscribe
                                    ? root.service.selectedBackend
                                    : "notes-only"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                                color: root.service && root.service.canTranscribe ? root.ftTeal : root.ftMuted
                                renderType: Text.NativeRendering
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: Style.space(6)

                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: Style.space(26)
                                radius: Math.max(Style.space(4), Style.cornerRadius)
                                opacity: (root.service && !root.service.transcribingBusy && (root.transcribing || (root.service.canRecord && root.service.canTranscribe))) ? 1.0 : 0.55
                                color: root.transcribing
                                    ? Util.alpha(Commons.Color.urgent, 0.22)
                                    : (txBtnMouse.containsMouse ? root.ftCard : Style.selectedFill)
                                border.width: 1
                                border.color: root.transcribing ? Commons.Color.urgent : root.ftTeal

                                Text {
                                    anchors.centerIn: parent
                                    text: root.service && root.service.transcribingBusy
                                        ? "Working…"
                                        : (root.transcribing ? "Stop & Save Note [t]" : "Record Transcript [t]")
                                    textFormat: Text.PlainText
                                    font.family: Style.font.family
                                    font.pixelSize: Style.font.bodySmall
                                    color: root.transcribing ? Commons.Color.urgent : root.ftInk
                                    renderType: Text.NativeRendering
                                }

                                MouseArea {
                                    id: txBtnMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    enabled: !!(root.service && !root.service.transcribingBusy && (root.transcribing || (root.service.canRecord && root.service.canTranscribe)))
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (root.service) root.service.toggleTranscription()
                                }
                            }

                            Rectangle {
                                implicitWidth: noteBtnText.implicitWidth + Style.space(14)
                                implicitHeight: Style.space(26)
                                radius: Math.max(Style.space(4), Style.cornerRadius)
                                color: noteBtnMouse.containsMouse ? root.ftCard : root.ftCard
                                border.width: 1
                                border.color: Style.normalBorderFor(root.ftInk, root.ftTeal, Commons.Color.urgent)

                                Text {
                                    id: noteBtnText
                                    anchors.centerIn: parent
                                    text: "Quick Note"
                                    textFormat: Text.PlainText
                                    font.family: Style.font.family
                                    font.pixelSize: Style.font.bodySmall
                                    color: root.ftInk
                                    renderType: Text.NativeRendering
                                }

                                MouseArea {
                                    id: noteBtnMouse
                                    anchors.fill: parent
                                    hoverEnabled: true
                                    enabled: !!(root.service && !root.service.transcribingBusy)
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: if (root.service) root.service.createQuickNote()
                                }
                            }
                        }

                        Text {
                            visible: !!(root.service && !root.service.canTranscribe && root.service.transcriptionHint)
                            Layout.fillWidth: true
                            text: root.service ? root.service.transcriptionHint : ""
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            font.family: Style.font.family
                            font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                            color: root.ftMuted
                            renderType: Text.NativeRendering
                        }

                        Text {
                            visible: !!(root.service && (root.service.lastTranscriptionError || root.service.lastTranscriptionWarning))
                            Layout.fillWidth: true
                            text: root.service ? (root.service.lastTranscriptionError || root.service.lastTranscriptionWarning) : ""
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            font.family: Style.font.family
                            font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                            color: root.service && root.service.lastTranscriptionError ? Commons.Color.urgent : Commons.Color.warning
                            renderType: Text.NativeRendering
                        }

                        RowLayout {
                            visible: !!(root.service && root.service.lastNotePath)
                            Layout.fillWidth: true
                            spacing: Style.space(6)

                            Text {
                                Layout.fillWidth: true
                                text: root.service ? ("Saved: " + root.service.lastNotePath) : ""
                                textFormat: Text.PlainText
                                elide: Text.ElideMiddle
                                font.family: Style.font.family
                                font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                                color: root.ftTeal
                                renderType: Text.NativeRendering
                            }

                            Text {
                                text: "Open"
                                textFormat: Text.PlainText
                                font.family: Style.font.family
                                font.pixelSize: Math.max(10, Style.font.bodySmall - 1)
                                font.underline: true
                                color: root.ftTeal
                                renderType: Text.NativeRendering

                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (root.bar && root.service && root.service.lastNotePath) {
                                            var escaped = "'" + String(root.service.lastNotePath).replace(/'/g, "'\\''") + "'"
                                            root.bar.run("xdg-open " + escaped)
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
