import QtQuick
import QtQuick.Controls

CheckBox {
    id: control
    implicitWidth: text.length ? contentItem.implicitWidth + leftPadding + rightPadding : 22
    implicitHeight: 32
    font.pixelSize: Theme.body
    padding: 2
    hoverEnabled: true
    indicator: Item {
        x: 2
        y: (control.height - height) / 2
        width: 18
        height: 18
        UiSurface {
            anchors.fill: parent
            radius: 4
            fill: !control.enabled ? Theme.disabled : control.checkState !== Qt.Unchecked ? Theme.accent : control.hovered ? Theme.hover : Theme.surface
            line: control.checkState !== Qt.Unchecked ? Theme.accent : control.hovered ? Theme.borderHover : Theme.border
            enabledState: control.enabled
            hovered: control.hovered
            pressed: control.down
            focused: control.activeFocus
            raised: Theme.tactile
            useGradient: Theme.tactile && control.enabled
        }
        UiIcon {
            anchors.centerIn: parent
            width: 16
            height: 16
            name: "check"
            color: control.enabled ? Theme.accentText : Theme.secondary
            transform: Translate { y: control.down ? 1 : 0 }
            visible: control.checkState === Qt.Checked
        }
        UiIcon {
            anchors.centerIn: parent
            width: 16
            height: 16
            name: "minus"
            color: control.enabled ? Theme.accentText : Theme.secondary
            transform: Translate { y: control.down ? 1 : 0 }
            visible: control.checkState === Qt.PartiallyChecked
        }
    }
    contentItem: Text {
        text: control.text
        transform: Translate { y: control.down ? 1 : 0 }
        leftPadding: 28
        verticalAlignment: Text.AlignVCenter
        font: control.font
        color: control.enabled ? Theme.text : Theme.disabledText
        textFormat: Text.PlainText
        elide: Text.ElideRight
    }
}
