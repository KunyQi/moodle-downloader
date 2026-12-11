import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Button {
    id: control
    property bool primary: false
    property bool emphasis: false
    property bool quiet: false
    property bool danger: false
    property string iconName: ""
    implicitHeight: Theme.controlHeight
    implicitWidth: Math.max(76, Math.ceil(label.implicitWidth) + leftPadding + rightPadding + (iconName.length ? 24 : 0))
    Layout.minimumWidth: implicitWidth
    leftPadding: Theme.space12
    rightPadding: Theme.space12
    font.pixelSize: Theme.body
    font.weight: primary ? Font.Medium : Font.Normal
    hoverEnabled: true
    background: UiSurface {
        property bool gold: control.enabled && control.primary && !control.danger && !control.emphasis
        radius: Theme.radius
        fill: !control.enabled ? Theme.disabled : control.emphasis ? (control.down ? Qt.darker(Theme.text, 1.12) : control.hovered ? Qt.lighter(Theme.text, 1.22) : Theme.text) : control.primary ? control.danger ? (control.down ? Qt.darker(Theme.error, 1.18) : control.hovered ? Qt.darker(Theme.error, 1.08) : Theme.error) : (control.down ? Theme.accentPressed : control.hovered ? Theme.accentHover : Theme.accent)
             : control.down ? Theme.pressed : control.hovered ? Theme.hover : control.quiet ? "transparent" : Theme.surface
        line: control.emphasis ? Theme.text : control.primary ? control.danger ? Theme.error : Theme.accent : control.hovered ? Theme.borderHover : Theme.border
        enabledState: control.enabled
        hovered: control.hovered
        pressed: control.down
        focused: control.activeFocus
        quiet: control.quiet && !control.hovered && !control.down
        raised: Theme.tactile && !control.quiet
        showBorder: !control.quiet || control.hovered || control.down
        useGradient: gold || (Theme.tactile && !quiet && control.enabled)
        topFill: gold ? (control.down ? Theme.accentPressedTop : control.hovered ? Theme.accentHoverTop : Theme.accentTop) : Theme.tactile ? Qt.lighter(fill, 1.045) : fill
        middleFill: gold ? (control.down ? Theme.accentPressedMiddle : control.hovered ? Theme.accentHoverMiddle : Theme.accentMiddle) : fill
        bottomFill: gold ? (control.down ? Theme.accentPressedBottom : control.hovered ? Theme.accentHoverBottom : Theme.accentBottom) : Theme.tactile ? Qt.darker(fill, 1.045) : fill
    }
    contentItem: RowLayout {
        spacing: Theme.space8
        transform: Translate { y: control.down ? 1 : 0; Behavior on y { NumberAnimation { duration: Theme.motion / 2 } } }
        UiIcon {
            visible: control.iconName.length > 0
            name: control.iconName
            color: !control.enabled ? Theme.disabledText : control.emphasis ? Theme.surface : control.primary ? (control.danger ? Theme.dangerText : Theme.accentText) : control.danger ? Theme.error : Theme.secondary
            Layout.preferredWidth: 16
            Layout.preferredHeight: 16
        }
        Text {
            id: label
            text: control.text
            font: control.font
            textFormat: Text.PlainText
            color: !control.enabled ? Theme.disabledText : control.emphasis ? Theme.surface : control.primary ? (control.danger ? Theme.dangerText : Theme.accentText) : control.danger ? Theme.error : Theme.text
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            Layout.fillWidth: true
            elide: Text.ElideRight
        }
    }
    ToolTip.text: text
    ToolTip.delay: 500
    ToolTip.visible: (hovered || activeFocus) && text.length > 0 && label.truncated
    Accessible.name: text
}
