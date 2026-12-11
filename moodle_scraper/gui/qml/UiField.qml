import QtQuick
import QtQuick.Controls

TextField {
    id: control
    property bool invalid: false
    implicitHeight: Theme.controlHeight
    font.pixelSize: Theme.body
    color: enabled ? Theme.text : Theme.disabledText
    placeholderTextColor: Theme.disabledText
    hoverEnabled: true
    selectByMouse: true
    selectionColor: Theme.selection
    selectedTextColor: Theme.text
    leftPadding: Theme.space12
    rightPadding: Theme.space12
    background: UiSurface {
        fill: control.enabled ? Theme.surface : Theme.disabled
        radius: Theme.radius
        line: control.invalid ? Theme.error : control.hovered ? Theme.borderHover : Theme.border
        enabledState: control.enabled
        hovered: control.hovered
        focused: control.activeFocus
        recessed: true
        topFill: Theme.tactile ? Qt.darker(fill, 1.015) : fill
        bottomFill: Theme.tactile ? Qt.lighter(fill, 1.025) : fill
    }
}
