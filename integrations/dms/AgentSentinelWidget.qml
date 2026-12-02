import QtQuick
import Quickshell
import Quickshell.Io
import qs.Common
import qs.Widgets
import qs.Modules.Plugins

// Optional lightweight DankMaterialShell indicator for standalone agent-sentinel-ui.
PluginComponent {
    id: root

    readonly property string statusFilePath: {
        var runtimeDir = Quickshell.env("XDG_RUNTIME_DIR");
        if (runtimeDir && runtimeDir.length)
            return runtimeDir + "/agent-sentinel-status.json";

        var uid = Quickshell.env("UID") || "1000";
        return "/tmp/agent-sentinel-" + uid + "/agent-sentinel-status.json";
    }

    property bool connected: false
    property int runningCount: 0
    property int completedCount: 0
    property int waitingCount: 0
    property int totalCount: 0

    function parseStatus(rawText) {
        if (!rawText || !rawText.trim().length)
            return;

        try {
            var data = JSON.parse(rawText);
            root.connected = !!data.connected;
            root.runningCount = Number(data.running) || 0;
            root.completedCount = Number(data.completed) || 0;
            root.waitingCount = Number(data.waiting) || 0;
            root.totalCount = Number(data.sessions) || 0;
        } catch (err) {
        }
    }

    function toggleOverlay() {
        Quickshell.execDetached([
            "sh",
            "-lc",
            "BIN=$(command -v agent-sentinel-ui || echo \"$HOME/.local/bin/agent-sentinel-ui\"); exec \"$BIN\" toggle"
        ]);
    }

    FileView {
        id: statusFile

        path: root.statusFilePath
        watchChanges: true
        onFileChanged: statusFile.reload()
        onLoaded: root.parseStatus(statusFile.text())
    }

    Timer {
        interval: 2000
        repeat: true
        running: true
        triggeredOnStart: true
        onTriggered: statusFile.reload()
    }

    horizontalBarPill: Component {
        Item {
            readonly property color dotColor: !root.connected
                ? Theme.surfaceVariantText
                : (root.waitingCount > 0 ? "#fbbf24" : (root.runningCount > 0 ? "#38bdf8" : (root.completedCount > 0 ? "#34d399" : Theme.primary)))
            readonly property string pillLabel: !root.connected
                ? "Sentinel"
                : (root.waitingCount > 0
                    ? ("待审批 " + root.waitingCount)
                    : (root.runningCount > 0
                        ? ("进行中 " + root.runningCount)
                        : (root.completedCount > 0 ? ("完成 " + root.completedCount) : "AI")))

            implicitWidth: pillRow.implicitWidth
            implicitHeight: Math.max(20, pillRow.implicitHeight)

            Row {
                id: pillRow

                anchors.centerIn: parent
                spacing: Theme.spacingXS

                Rectangle {
                    width: 8
                    height: 8
                    radius: 4
                    anchors.verticalCenter: parent.verticalCenter
                    color: dotColor
                }

                StyledText {
                    anchors.verticalCenter: parent.verticalCenter
                    text: pillLabel
                    font.pixelSize: Theme.fontSizeSmall
                    font.weight: Font.Medium
                    color: Theme.surfaceText
                }
            }

            MouseArea {
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.toggleOverlay()
            }
        }
    }
}
