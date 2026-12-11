import QtQuick

UiSurface {
    id: panel
    property color color: Theme.panel
    property color borderColor: Theme.panelBorder
    property bool hoverable: false
    fill: color
    line: focused ? Theme.accentInk : hovered ? Theme.borderHover : borderColor
    radius: Theme.panelRadius
    raised: true
    hovered: hoverable && pointer.hovered
    HoverHandler { id: pointer; enabled: panel.hoverable }
}
