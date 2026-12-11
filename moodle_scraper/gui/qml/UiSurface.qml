import QtQuick

Item {
    id: surface
    property color fill: Theme.surface
    property color topFill: Theme.tactile ? Qt.lighter(fill, 1.045) : fill
    property color middleFill: fill
    property color bottomFill: Theme.tactile ? Qt.darker(fill, 1.045) : fill
    property int gradientDirection: Gradient.Vertical
    property color line: Theme.border
    property real radius: Theme.radius
    property bool enabledState: true
    property bool hovered: false
    property bool pressed: false
    property bool focused: false
    property bool raised: false
    property bool recessed: false
    property bool quiet: false
    property bool showBorder: true
    property bool useGradient: Theme.tactile && !quiet
    readonly property bool shadowVisible: enabledState && !pressed && (hovered || raised) && (!recessed || hovered)
    readonly property real depth: hovered ? (Theme.tactile ? 1 : 0.55) : Theme.tactile ? 0.7 : 0.25
    transform: Translate {
        y: surface.pressed ? 1 : 0
        Behavior on y { NumberAnimation { duration: Theme.motion / 2 } }
    }

    Rectangle {
        x: -3; y: Theme.tactile ? 3 : 2
        width: parent.width + 6; height: parent.height + 4
        radius: surface.radius + 3
        color: Theme.shadow
        opacity: surface.shadowVisible ? 0.045 * surface.depth : 0
        Behavior on opacity { NumberAnimation { duration: Theme.motion } }
    }
    Rectangle {
        x: -1; y: Theme.tactile ? 3 : 1
        width: parent.width + 2; height: parent.height + 2
        radius: surface.radius + 1
        color: Theme.shadow
        opacity: surface.shadowVisible ? 0.075 * surface.depth : 0
        Behavior on opacity { NumberAnimation { duration: Theme.motion } }
    }
    Rectangle {
        anchors.fill: parent
        radius: surface.radius
        color: surface.fill
        gradient: surface.useGradient ? lighting : null
        border.width: surface.focused && surface.enabledState ? 2 : surface.showBorder ? 1 : 0
        border.color: surface.focused && surface.enabledState ? Theme.accentInk : surface.line
        Behavior on color { ColorAnimation { duration: Theme.motion } }
        Behavior on border.color { ColorAnimation { duration: Theme.motion } }
        Gradient {
            id: lighting
            orientation: surface.gradientDirection
            GradientStop { position: 0; color: surface.topFill; Behavior on color { ColorAnimation { duration: Theme.motion } } }
            GradientStop { position: 0.48; color: surface.middleFill; Behavior on color { ColorAnimation { duration: Theme.motion } } }
            GradientStop { position: 1; color: surface.bottomFill; Behavior on color { ColorAnimation { duration: Theme.motion } } }
        }
        Rectangle {
            anchors.fill: parent
            anchors.margins: 1
            radius: Math.max(0, surface.radius - 1)
            color: "transparent"
            border.width: 1
            border.color: surface.recessed ? Theme.recessedEdge : Theme.lightEdge
            visible: Theme.tactile && !surface.focused && surface.enabledState && !surface.quiet
        }
        Rectangle {
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            anchors.leftMargin: surface.radius; anchors.rightMargin: surface.radius
            anchors.topMargin: 1
            height: 1
            color: surface.recessed ? Theme.recessedShade : Theme.lightEdge
            visible: Theme.tactile && surface.enabledState && !surface.focused && !surface.quiet
        }
    }
    Rectangle {
        anchors.fill: parent
        anchors.margins: -3
        radius: surface.radius + 3
        color: "transparent"
        border.width: 1
        border.color: Theme.focusHalo
        visible: surface.focused && surface.enabledState
    }
}
