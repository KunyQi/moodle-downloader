import QtQuick
import QtQuick.Controls

ComboBox {
    id: control
    property var labelFunction: function(value) { return String(value) }
    implicitHeight: Theme.controlHeight
    implicitWidth: 180
    leftPadding: Theme.space12
    rightPadding: 32
    font.pixelSize: Theme.body
    hoverEnabled: true
    contentItem: Text {
        id: currentLabel
        text: control.labelFunction(control.currentText)
        color: control.enabled ? Theme.text : Theme.disabledText
        textFormat: Text.PlainText
        font: control.font
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        transform: Translate { y: control.down ? 1 : 0 }
    }
    indicator: UiIcon {
        name: "chevron-down"
        color: control.enabled ? Theme.secondary : Theme.disabledText
        width: 14
        height: 14
        x: control.width - width - 12
        y: (control.height - height) / 2
        transform: Translate { y: control.down ? 1 : 0 }
    }
    background: UiSurface {
        fill: control.enabled ? Theme.surface : Theme.disabled
        line: control.hovered ? Theme.borderHover : Theme.border
        radius: Theme.radius
        enabledState: control.enabled
        hovered: control.hovered
        pressed: control.down
        focused: control.activeFocus || control.popup.visible
        recessed: true
        topFill: Theme.tactile ? Qt.darker(fill, 1.015) : fill
        bottomFill: Theme.tactile ? Qt.lighter(fill, 1.025) : fill
    }
    delegate: ItemDelegate {
        width: control.popup.availableWidth
        implicitHeight: Theme.rowHeight
        text: control.labelFunction(modelData)
        font.pixelSize: Theme.body
        highlighted: control.highlightedIndex === index
        contentItem: Text {
            text: parent.text
            font: control.font
            color: Theme.text
            textFormat: Text.PlainText
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: UiSurface {
            fill: parent.highlighted ? Theme.selection : parent.hovered ? Theme.hover : Theme.surface
            line: Theme.borderHover
            showBorder: parent.activeFocus || parent.hovered
            focused: parent.activeFocus
            hovered: parent.hovered
            radius: 4
        }
        ToolTip.visible: hovered && contentItem.truncated
        ToolTip.text: text
        ToolTip.delay: 500
    }
    popup: Popup {
        y: control.height + Theme.space4
        width: control.width
        implicitHeight: Math.min(280, contentItem.implicitHeight + Theme.space16)
        padding: Theme.space8
        contentItem: ListView {
            clip: true
            implicitHeight: contentHeight
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            ScrollIndicator.vertical: ScrollIndicator { }
        }
        background: UiPanel { color: Theme.surface; radius: Theme.radius + 2; raised: true }
    }
    ToolTip.visible: hovered && currentLabel.truncated
    ToolTip.text: control.labelFunction(control.currentText)
    ToolTip.delay: 500
}
