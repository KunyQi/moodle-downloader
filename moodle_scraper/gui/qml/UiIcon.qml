import QtQuick
import QtQuick.Controls.impl

Item {
    property string name: ""
    property color color: Theme.secondary
    width: 20
    height: 20
    implicitWidth: 20
    implicitHeight: 20
    ColorImage {
        anchors.fill: parent
        color: parent.color
        defaultColor: "#756D5D"
        source: parent.name.length ? "../assets/icons/" + parent.name + ".svg" : ""
        sourceSize.width: Math.ceil(width * Screen.devicePixelRatio)
        sourceSize.height: Math.ceil(height * Screen.devicePixelRatio)
        fillMode: Image.PreserveAspectFit
        smooth: true
        mipmap: false
    }
}
