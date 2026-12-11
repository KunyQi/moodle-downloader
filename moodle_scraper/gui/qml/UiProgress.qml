import QtQuick

Rectangle {
    id: bar
    property real progress: 0
    property bool running: false
    property bool indeterminate: false
    height: Theme.tactile ? 6 : 4
    radius: height / 2
    color: Theme.disabled
    border.width: Theme.tactile ? 1 : 0
    border.color: Theme.border
    clip: true
    Rectangle {
        visible: !bar.indeterminate
        height: parent.height
        width: Math.max(0, Math.min(1, bar.progress)) * parent.width
        radius: bar.radius
        color: Theme.accentInk
        gradient: Theme.tactile ? progressLight : null
        Gradient {
            id: progressLight
            GradientStop { position: 0; color: Qt.lighter(Theme.accentInk, 1.3) }
            GradientStop { position: 1; color: Theme.accentInk }
        }
        Behavior on width { NumberAnimation { duration: Theme.motion } }
    }
    Rectangle {
        id: movingSegment
        visible: bar.indeterminate
        width: parent.width * 0.28; height: parent.height; radius: bar.radius
        color: Theme.accentInk
        NumberAnimation on x { running: bar.running && bar.indeterminate; loops: Animation.Infinite; from: -movingSegment.width; to: bar.width; duration: 1100 }
    }
}
