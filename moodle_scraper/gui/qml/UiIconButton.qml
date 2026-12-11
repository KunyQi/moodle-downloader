import QtQuick
import QtQuick.Controls

AbstractButton {
    id: control
    property string iconName: ""
    property string hint: ""
    property color glyphColor: Theme.secondary
    implicitWidth: 32
    implicitHeight: 32
    hoverEnabled: true
    background: UiSurface {
        radius: Theme.radius
        fill: !control.enabled ? "transparent" : control.down ? Theme.pressed : control.hovered ? Theme.hover : Theme.tactile ? Theme.surface : "transparent"
        line: control.hovered ? Theme.borderHover : Theme.border
        enabledState: control.enabled
        hovered: control.hovered
        pressed: control.down
        focused: control.activeFocus
        quiet: !Theme.tactile && !control.hovered && !control.down
        showBorder: Theme.tactile || control.hovered || control.down
        raised: Theme.tactile
    }
    contentItem: Item {
        transform: Translate { y: control.down ? 1 : 0; Behavior on y { NumberAnimation { duration: Theme.motion / 2 } } }
        UiIcon { anchors.centerIn: parent; name: control.iconName; width: 17; height: 17; color: control.enabled ? control.glyphColor : Theme.disabledText }
    }
    ToolTip.visible: (hovered || activeFocus) && hint.length > 0
    ToolTip.text: hint
    ToolTip.delay: 450
    Accessible.name: hint
}
