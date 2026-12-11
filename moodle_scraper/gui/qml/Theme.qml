pragma Singleton
import QtQuick

QtObject {
    property string appearance: "flat"
    readonly property bool tactile: appearance === "tactile"
    readonly property color background: tactile ? "#F2EDE1" : "#FAF9F5"
    readonly property color surface: tactile ? "#FBF8F0" : "#FFFFFF"
    readonly property color panel: tactile ? "#F8F4E9" : "#FFFFFF"
    readonly property color panelBorder: tactile ? "#D4C6A5" : "#E3DCCB"
    readonly property color toolbar: tactile ? "#F5EFDF" : "#FDFCF9"
    readonly property color toolbarTop: tactile ? "#FEFCF6" : toolbar
    readonly property color toolbarBottom: tactile ? "#EDE3CA" : toolbar
    readonly property color sidebar: tactile ? "#F2E6C7" : "#F7EED7"
    readonly property color sidebarTop: tactile ? "#FFF9E8" : "#FFFCF3"
    readonly property color sidebarBottom: tactile ? "#E3D09D" : "#EBDDB7"
    readonly property color text: "#302D25"
    readonly property color secondary: "#6B6354"
    readonly property color border: tactile ? "#D4C6A5" : "#DBD2BE"
    readonly property color borderHover: "#B69D5F"
    readonly property color strongBorder: "#BDA774"
    readonly property color hover: tactile ? "#F3E8CB" : "#F8F0D9"
    readonly property color pressed: tactile ? "#EAD9A9" : "#EEDFAE"
    readonly property color accent: tactile ? "#E4C778" : "#E7CE85"
    readonly property color accentHover: "#E0C16B"
    readonly property color accentPressed: "#D3B15B"
    readonly property color accentTop: tactile ? "#FFF2C6" : "#FAEDC6"
    readonly property color accentMiddle: tactile ? "#EED28C" : "#EED79F"
    readonly property color accentBottom: tactile ? "#D7B15D" : "#DEC079"
    readonly property color accentHoverTop: "#FFF5D4"
    readonly property color accentHoverMiddle: "#F3DDA4"
    readonly property color accentHoverBottom: "#E5C679"
    readonly property color accentPressedTop: "#CFAC56"
    readonly property color accentPressedMiddle: "#DDC077"
    readonly property color accentPressedBottom: "#E8D293"
    readonly property color accentInk: "#7A5D1B"
    readonly property color selection: "#F3E6BD"
    readonly property color selectionStart: "#EEDBA4"
    readonly property color selectionEnd: "#FCF8EC"
    readonly property color success: "#437456"
    readonly property color error: "#AD4B46"
    readonly property color disabled: tactile ? "#E7DFCF" : "#EAE5D8"
    readonly property color disabledText: "#9A9282"
    readonly property color accentText: "#302719"
    readonly property color dangerText: "#FFFFFF"
    readonly property color shadow: "#4E422B"
    readonly property color shadowSoft: tactile ? "#184E422B" : "#0C4E422B"
    readonly property color recessedEdge: "#134E422B"
    readonly property color recessedShade: "#184E422B"
    readonly property color lightEdge: tactile ? "#D9FFFFFF" : "#00FFFFFF"
    readonly property color focusHalo: "#387A5D1B"
    readonly property int sizeTitle: 20
    readonly property int body: 14
    readonly property int secondarySize: 13
    readonly property int caption: 12
    readonly property int space4: 4
    readonly property int space8: 8
    readonly property int space12: 12
    readonly property int space16: 16
    readonly property int space20: 20
    readonly property int space24: 24
    readonly property int radius: tactile ? 8 : 6
    readonly property int panelRadius: tactile ? 10 : 8
    readonly property int rowHeight: 38
    readonly property int controlHeight: 36
    readonly property int motion: 130
}
