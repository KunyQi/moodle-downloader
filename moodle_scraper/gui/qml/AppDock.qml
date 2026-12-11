import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

UiSurface {
    id: dock
    objectName: "bottomDock"
    property bool connected: false
    property string currentPage: "home"
    property real availableWidth: 912
    property real expansion: connected ? 1 : 0
    property bool ready: false
    readonly property bool transitioning: expandMotion.running
    readonly property real cellWidth: (width - 16 - 8 * (1 + 2 * expansion)) / (2 + 2 * expansion)
    signal navigateRequested(string page)

    function tr(key) { let revision = i18n.revision; return i18n.text(key, {}) }
    function reveal(start) {
        let value = Math.max(0, Math.min(1, (expansion - start) / (1 - start)))
        return value * value * (3 - 2 * value)
    }
    width: Math.min(availableWidth, 344) + (availableWidth - Math.min(availableWidth, 344)) * expansion
    height: 76
    fill: Theme.toolbar
    topFill: Theme.toolbarTop
    bottomFill: Theme.toolbarBottom
    useGradient: true
    radius: Theme.panelRadius + 4
    raised: false
    line: Theme.panelBorder
    Component.onCompleted: ready = true
    Behavior on expansion {
        enabled: dock.ready
        NumberAnimation { id: expandMotion; duration: 420; easing.type: Easing.InOutCubic }
    }

    Repeater {
        model: ["entry", "tasks", "library", "settings"]
        delegate: AbstractButton {
            id: dockButton
            required property string modelData
            readonly property bool first: modelData === "entry"
            readonly property string route: first ? (dock.connected ? "courses" : "home") : modelData
            readonly property string labelKey: first ? (dock.connected ? "gui.nav_courses" : "gui.nav_connect") : "gui.nav_" + modelData
            readonly property string glyph: first ? (dock.connected ? "courses" : "link") : modelData === "tasks" ? "tasks" : modelData === "library" ? "library" : "settings"
            readonly property real appearance: first || modelData === "settings" ? 1 : dock.reveal(modelData === "tasks" ? 0.16 : 0.34)
            objectName: "nav_" + route
            x: first ? 8 : modelData === "settings" ? dock.width - 8 - width : 8 + (width + 8) * (modelData === "tasks" ? 1 : 2)
            y: 8 + (1 - appearance) * 7
            width: dock.cellWidth
            height: 60
            visible: first || modelData === "settings" || dock.expansion > 0.001
            opacity: appearance
            scale: 0.96 + 0.04 * appearance
            enabled: first || modelData === "settings" || (dock.connected && dock.expansion > 0.96)
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            Accessible.name: dock.tr(labelKey)
            Accessible.role: Accessible.Button
            background: UiSurface {
                readonly property bool selected: dock.currentPage === dockButton.route
                radius: Theme.panelRadius
                fill: selected ? Qt.rgba(Theme.accent.r, Theme.accent.g, Theme.accent.b, 0.08) : dockButton.down ? Theme.pressed : dockButton.hovered ? Theme.hover : "transparent"
                quiet: !selected && !dockButton.hovered && !dockButton.down
                hovered: dockButton.hovered
                pressed: dockButton.down
                focused: dockButton.activeFocus
                showBorder: dockButton.activeFocus || (selected && Theme.tactile)
                line: Theme.border
                topFill: fill
                middleFill: fill
                bottomFill: fill
                useGradient: Theme.tactile && !quiet && !selected
                Rectangle { anchors.top: parent.top; anchors.horizontalCenter: parent.horizontalCenter; width: 20; height: 2; radius: 1; color: Theme.accentInk; opacity: parent.selected ? 1 : 0; Behavior on opacity { NumberAnimation { duration: 140 } } }
            }
            contentItem: Item {
                ColumnLayout {
                    anchors.fill: parent; spacing: 4
                    opacity: dockButton.first ? 1 - dock.expansion : 1
                    visible: !dockButton.first || opacity > 0
                    UiIcon { name: dockButton.first ? "link" : dockButton.glyph; Layout.alignment: Qt.AlignHCenter; Layout.preferredWidth: 20; Layout.preferredHeight: 20; color: dock.currentPage === dockButton.route ? Theme.text : dockButton.hovered ? Theme.text : Theme.secondary }
                    Text { Layout.fillWidth: true; text: dock.tr(dockButton.first ? "gui.nav_connect" : dockButton.labelKey); color: dock.currentPage === dockButton.route ? Theme.accentInk : Theme.secondary; font.family: i18n.language === "zh" ? "Microsoft YaHei UI" : "Segoe UI"; font.pixelSize: Theme.secondarySize; font.weight: dock.currentPage === dockButton.route ? Font.DemiBold : Font.Normal; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight }
                }
                ColumnLayout {
                    anchors.fill: parent; spacing: 4
                    visible: dockButton.first && dock.expansion > 0
                    opacity: dock.expansion
                    UiIcon { name: "courses"; Layout.alignment: Qt.AlignHCenter; Layout.preferredWidth: 20; Layout.preferredHeight: 20; color: dock.currentPage === "courses" ? Theme.text : dockButton.hovered ? Theme.text : Theme.secondary }
                    Text { Layout.fillWidth: true; text: dock.tr("gui.nav_courses"); color: dock.currentPage === "courses" ? Theme.accentInk : Theme.secondary; font.family: i18n.language === "zh" ? "Microsoft YaHei UI" : "Segoe UI"; font.pixelSize: Theme.secondarySize; font.weight: dock.currentPage === "courses" ? Font.DemiBold : Font.Normal; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight }
                }
            }
            onClicked: dock.navigateRequested(route)
            ToolTip.visible: hovered
            ToolTip.text: dock.tr(labelKey)
        }
    }
}
