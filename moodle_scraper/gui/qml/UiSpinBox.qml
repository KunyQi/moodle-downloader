import QtQuick
import QtQuick.Controls

SpinBox {
    id: control
    implicitHeight: Theme.controlHeight
    implicitWidth: 140
    editable: true
    hoverEnabled: true
    font.pixelSize: Theme.body
    leftPadding: 32
    rightPadding: 32
    background: UiSurface {
        fill: control.enabled ? Theme.surface : Theme.disabled
        line: control.hovered ? Theme.borderHover : Theme.border
        radius: Theme.radius
        enabledState: control.enabled
        hovered: control.hovered
        focused: control.activeFocus
        recessed: true
        topFill: Theme.tactile ? Qt.darker(fill, 1.015) : fill
        bottomFill: Theme.tactile ? Qt.lighter(fill, 1.025) : fill
    }
    contentItem: TextInput {
        text: control.textFromValue(control.value, control.locale)
        font: control.font
        color: control.enabled ? Theme.text : Theme.disabledText
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        readOnly: !control.editable
        validator: control.validator
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        selectByMouse: true
        selectionColor: Theme.selection
        selectedTextColor: Theme.text
    }
    up.indicator: UiSurface {
        x: control.width - width
        width: 32
        height: control.height
        radius: Theme.radius - 1
        fill: control.up.pressed ? Theme.pressed : control.up.hovered ? Theme.hover : "transparent"
        line: Theme.borderHover
        enabledState: control.enabled && control.value < control.to
        hovered: control.up.hovered
        pressed: control.up.pressed
        quiet: !control.up.hovered && !control.up.pressed
        showBorder: control.up.hovered || control.up.pressed
        UiIcon { name: "plus"; anchors.centerIn: parent; width: 16; height: 16; color: parent.enabledState ? Theme.text : Theme.disabledText }
    }
    down.indicator: UiSurface {
        width: 32
        height: control.height
        radius: Theme.radius - 1
        fill: control.down.pressed ? Theme.pressed : control.down.hovered ? Theme.hover : "transparent"
        line: Theme.borderHover
        enabledState: control.enabled && control.value > control.from
        hovered: control.down.hovered
        pressed: control.down.pressed
        quiet: !control.down.hovered && !control.down.pressed
        showBorder: control.down.hovered || control.down.pressed
        UiIcon { name: "minus"; anchors.centerIn: parent; width: 16; height: 16; color: parent.enabledState ? Theme.text : Theme.disabledText }
    }
}
