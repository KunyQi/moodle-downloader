import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    id: window
    objectName: "mainWindow"
    visible: true
    width: 1180
    height: 780
    minimumWidth: 960
    minimumHeight: 660
    color: Theme.background
    title: "downloader"
    font.family: i18n.language === "zh" ? "Microsoft YaHei UI" : "Segoe UI"
    font.pixelSize: Theme.body
    palette.highlight: Theme.selection
    palette.highlightedText: Theme.text
    palette.accent: Theme.accentInk
    property bool allowClose: false
    property string workflowView: "courses"
    property var detailItem: null
    property string detailType: ""
    property string selectedMaterialPath: ""
    property var loginBrowserOptions: ["", "edge", "chrome", "firefox"]
    property bool isMainPage: controller.connected && controller.page === "courses" && !controller.welcome
    property bool focusedCourses: isMainPage && !preview()
    property bool authenticationActive: controller.busy && ["checking", "connecting"].indexOf(controller.connectionState) >= 0
    property bool overlayOpen: agentDialog.visible || detailDialog.visible || addCourseDialog.visible || loginExplanationDialog.visible || closeDialog.visible || errorDialog.visible
    property bool showSearch: controller.connected && !controller.welcome && ((controller.page === "courses" && !preview()) || controller.page === "library")
    property bool settingsAdvancedOpen: false
    property string effectiveKeywords: keywordFilter.checked ? keywordField.text : ""
    property bool validKeywordFilter: !keywordFilter.checked || keywordField.text.split(/[,，]/).some(function(value) { return value.trim().length > 0 })
    property var formatGroups: [
        {key: "pdf", label: "PDF", values: [".pdf"]},
        {key: "powerpoint", label: "PowerPoint", values: [".ppt", ".pptx"]},
        {key: "word", label: "Word", values: [".doc", ".docx"]}
    ]
    property bool settingsDirty: saveDirectory.text !== controller.settings.save_dir
        || workerCount.value !== controller.settings.max_workers
        || window.loginBrowserOptions[browserChoice.currentIndex] !== controller.settings.browser
        || window.effectiveKeywords !== controller.settings.file_keywords
        || extensionsField.text !== controller.settings.file_extensions

    function selectStartupDirectory() {
        let draft = {workers: workerCount.value, browser: browserChoice.currentIndex,
                     filter: keywordFilter.checked, keywords: keywordField.text, extensions: extensionsField.text}
        if (!controller.chooseStartupDirectory()) return
        saveDirectory.text = Qt.binding(function() { return controller.settings.save_dir })
        workerCount.value = draft.workers
        browserChoice.currentIndex = draft.browser
        keywordFilter.checked = draft.filter
        keywordField.text = draft.keywords
        extensionsField.text = draft.extensions
    }

    function resetSettingsDraft() {
        saveDirectory.text = Qt.binding(function() { return controller.settings.save_dir })
        workerCount.value = Qt.binding(function() { return controller.settings.max_workers })
        browserChoice.currentIndex = Qt.binding(function() { return Math.max(0, window.loginBrowserOptions.indexOf(controller.settings.browser)) })
        keywordFilter.checked = Qt.binding(function() { return controller.settings.file_keywords.trim().length > 0 })
        keywordField.text = Qt.binding(function() { return controller.settings.file_keywords })
        extensionsField.text = Qt.binding(function() { return controller.settings.file_extensions })
    }


    Binding { target: Theme; property: "appearance"; value: controller.appearance }

    function tr(key, params) { let revision = i18n.revision; return i18n.text(key, params || {}) }
    function stateLabel(state) { return tr("gui.state_" + (state || "unscanned")) }
    function stateColor(state) {
        return ["failed", "partial_failed", "error", "expired"].indexOf(state) >= 0 ? Theme.error
             : ["completed", "ready", "connected"].indexOf(state) >= 0 ? Theme.success : Theme.secondary
    }
    function bytes(size) {
        if (size < 1024) return size + " B"
        if (size < 1048576) return (size / 1024).toFixed(1) + " KB"
        return (size / 1048576).toFixed(1) + " MB"
    }
    function modified(value) { return value ? Qt.formatDateTime(new Date(value * 1000), i18n.language === "zh" ? "yyyy-MM-dd HH:mm" : "dd MMM yyyy, HH:mm") : "—" }
    function openAgentSetup() { agentDialog.open() }
    function closeOverlays() { agentDialog.close(); detailDialog.close(); addCourseDialog.close(); loginExplanationDialog.close() }
    function courseParts(name) {
        let value = String(name || "")
        let match = value.match(/^([A-Z]{4}[0-9]{4})[ ]*[·:—–_-]?[ ]*(.*)$/)
        return match ? {code: match[1], title: match[2]} : {code: "", title: value}
    }
    function courseStatesVisible() {
        return preview() || controller.courses.some(function(row) { return ["unscanned", "not_scanned"].indexOf(row.scanState) < 0 })
    }
    function preview() { return workflowView === "preview" }
    function back() {
        if (!controller.connected) { controller.setPage("home"); return }
        if (controller.page === "courses") workflowView = "courses"
        else controller.setPage("courses")
    }
    function inspect(item, type) { if (!controller.connected) return; detailItem = item; detailType = type; detailDialog.open() }
    function updateDetail(type, rows) {
        if (!detailItem || detailType !== type) return
        let key = type === "material" ? "path" : "id"
        let match = rows.find(function(row) { return row[key] === detailItem[key] })
        if (match) detailItem = match
    }
    function selectionState(rows, resources) {
        let available = rows.filter(function(row) { return !resources || !row.exists })
        let selected = available.filter(function(row) { return row.selected }).length
        return selected === 0 ? Qt.Unchecked : selected === available.length ? Qt.Checked : Qt.PartiallyChecked
    }
    function weekOptions() {
        let weeks = [""]
        for (let week = 1; week <= 60; ++week) weeks.push(String(week))
        weeks.push("unknown")
        return weeks
    }
    function previewRows() {
        let rows = controller.resources.slice()
        for (let i = 0; i < controller.scanFailures.length; ++i) {
            let course = controller.scanFailures[i]
            rows.push({id: course.id, courseId: course.id, courseName: course.name,
                name: course.name, scanFailure: true, exists: false, selected: false,
                state: course.scanState, error: course.error, directory: course.directory,
                failures: course.failures || []})
        }
        return rows
    }
    function resourceHeight() {
        let rows = previewRows(), height = 0, last = ""
        for (let i = 0; i < rows.length; ++i) {
            height += Theme.rowHeight
            if (i === 0 || rows[i].courseId !== last) height += 28
            last = rows[i].courseId
        }
        return height
    }
    function noticeVisible(scope) {
        if (!controller.noticeKey.length) return false
        if ((scope === "courses" || scope === "settings") && controller.noticeKey === "gui.runtime.connected") return false
        return controller.noticeScope === scope || controller.noticeScope === "global"
            || (["home", "courses", "settings"].indexOf(scope) >= 0 && controller.noticeScope === "connection")
    }
    function pageTitle() {
        if (controller.welcome) return tr("gui.welcome_heading")
        if (controller.page === "courses") return tr(preview() ? "gui.preview_title" : "gui.courses_title")
        return tr("gui." + controller.page + "_title")
    }
    function extensionValues() {
        let values = extensionsField.text.split(/[,，]/).map(function(value) { value = value.trim().toLowerCase(); return value.length && value[0] !== "." ? "." + value : value }).filter(function(value) { return value.length > 0 })
        return values.filter(function(value, index) { return values.indexOf(value) === index })
    }
    function formatState(values) {
        let selected = extensionValues()
        let count = values.filter(function(value) { return selected.indexOf(value) >= 0 }).length
        return count === values.length ? Qt.Checked : count ? Qt.PartiallyChecked : Qt.Unchecked
    }
    function toggleFormat(values) {
        let selected = extensionValues()
        if (formatState(values) === Qt.Checked) selected = selected.filter(function(value) { return values.indexOf(value) < 0 })
        else values.forEach(function(value) { if (selected.indexOf(value) < 0) selected.push(value) })
        extensionsField.text = selected.join(", ")
    }
    function otherFormats() {
        return extensionValues().filter(function(value) { return [".pdf", ".ppt", ".pptx", ".doc", ".docx"].indexOf(value) < 0 }).join(", ")
    }
    function validExtensions(value) {
        let extensions = value.split(/[,，]/).map(function(item) { return item.trim() })
        return extensions.length > 0 && extensions.every(function(item) { return /^\.?[a-zA-Z0-9]+$/.test(item) })
    }

    onClosing: function(event) {
        if (controller.hasActiveTasks && !allowClose) { event.accepted = false; closeDialog.open() }
        else closeOverlays()
    }
    Connections {
        target: controller
        function onReadyToClose() { window.allowClose = true; window.close() }
        function onStateChanged() {
            if (!controller.connected) {
                detailDialog.close()
                addCourseDialog.close()
                window.detailItem = null
            }
        }
        function onPhaseChanged() {
            if (controller.phase === 2) window.workflowView = "preview"
            else if (controller.phase === 0 || controller.phase === 1) window.workflowView = "courses"
        }
        function onCoursesChanged() { window.updateDetail("course", controller.courses) }
        function onResourcesChanged() { window.updateDetail("resource", controller.resources) }
        function onTasksChanged() { window.updateDetail("task", controller.tasks) }
        function onLibraryChanged() { window.updateDetail("material", controller.materials) }
    }
    Shortcut {
        sequence: "Ctrl+K"
        enabled: controller.connected && !window.overlayOpen
        onActivated: {
            if (!window.showSearch) { controller.setPage("courses"); window.workflowView = "courses" }
            globalSearch.forceActiveFocus(); globalSearch.selectAll()
        }
    }

    component ScanStatus: UiPanel {
        objectName: "scanProgressPanel"
        visible: controller.scanProgress.active
        Layout.fillWidth: true; Layout.preferredHeight: 98
        ColumnLayout {
            anchors.fill: parent; anchors.margins: Theme.space12; spacing: Theme.space8
            RowLayout {
                Layout.fillWidth: true
                Caption { Layout.fillWidth: true; text: window.tr("gui.scan_course_progress", {current: controller.scanProgress.courseIndex, total: controller.scanProgress.courseTotal, course: controller.scanProgress.courseName}); elide: Text.ElideRight }
                TextAction { text: window.tr("gui.cancel_task"); enabled: controller.busy; onClicked: controller.cancelAll() }
            }
            RowLayout {
                Layout.fillWidth: true
                UiText { text: window.tr("gui.scan_stage_" + controller.scanProgress.stage); font.pixelSize: Theme.secondarySize }
                Caption { Layout.fillWidth: true; text: controller.scanProgress.fileName; elide: Text.ElideMiddle }
                Caption { text: controller.scanProgress.indeterminate ? window.tr("gui.scan_waiting") : controller.scanProgress.completed + " / " + controller.scanProgress.total }
            }
            UiProgress { objectName: "scanProgressBar"; Layout.fillWidth: true; running: controller.scanProgress.active; indeterminate: controller.scanProgress.indeterminate; progress: controller.scanProgress.total > 0 ? controller.scanProgress.completed / controller.scanProgress.total : 0 }
        }
    }

    component UiText: Text {
        color: Theme.text
        font.family: window.font.family
        font.pixelSize: Theme.body
        textFormat: Text.PlainText
    }
    component Caption: UiText { color: Theme.secondary; font.pixelSize: Theme.caption; elide: Text.ElideRight }
    component ThinLine: Rectangle { color: Theme.border; implicitHeight: 1; Layout.fillWidth: true }
    component TextAction: UiButton { quiet: true; implicitHeight: 32; leftPadding: Theme.space8; rightPadding: Theme.space8; font.pixelSize: Theme.secondarySize }
    component EmptyView: Item {
        property string heading: ""
        property string explanation: ""
        implicitHeight: 104
        ColumnLayout {
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.margins: Theme.space20
            width: Math.min(parent.width - Theme.space24 * 2, 560)
            spacing: Theme.space8
            UiText { Layout.fillWidth: true; text: heading; font.weight: Font.Medium; wrapMode: Text.WordWrap }
            Caption { Layout.fillWidth: true; text: explanation; wrapMode: Text.WordWrap; elide: Text.ElideNone }
        }
    }
    component Feedback: Item {
        property string scope: controller.page
        property bool messageVisible: window.noticeVisible(scope)
        implicitHeight: 40
        RowLayout {
            anchors.fill: parent
            spacing: Theme.space4
            UiText {
                objectName: parent.parent.objectName === "feedbackSlot" ? "inlineFeedback" : ""
                Layout.maximumWidth: Math.max(120, parent.width - 150)
                visible: parent.parent.messageVisible
                text: window.tr(controller.noticeKey, controller.noticeParams)
                color: controller.noticeLevel === "error" ? Theme.error : controller.noticeLevel === "success" ? Theme.success : Theme.secondary
                font.pixelSize: Theme.secondarySize
                horizontalAlignment: Text.AlignLeft
                wrapMode: Text.WordWrap
                maximumLineCount: 2
                elide: Text.ElideRight
            }
            TextAction {
                visible: parent.parent.messageVisible && controller.noticeDetail.length > 0
                text: window.tr("gui.details")
                onClicked: errorDialog.open()
            }
            Item { Layout.fillWidth: true }
            UiIconButton {
                objectName: "dismissNoticeButton_" + parent.parent.scope
                visible: parent.parent.messageVisible
                iconName: "close"; hint: window.tr("gui.dismiss_notice")
                onClicked: controller.dismissNotice()
            }
        }
    }

    UiPanel {
        id: courseFocusPanel
        objectName: "courseFocusPanel"
        visible: window.focusedCourses
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: Theme.space24
        height: Math.max(0, Math.min(bottomDock.y - Theme.space16 - y, frame.y + pageArea.y + coursesPage.y + courseTable.y + courseTable.height - y + Theme.space24 + (window.noticeVisible("courses") ? 52 : 0)))
        color: Theme.surface
        borderColor: Theme.panelBorder
        radius: Theme.panelRadius + 2
        raised: true
    }

    AppDock {
        id: bottomDock
        anchors.left: parent.left
        anchors.bottom: parent.bottom
        anchors.leftMargin: Theme.space24
        anchors.bottomMargin: Theme.space12
        availableWidth: parent.width - Theme.space24 * 2
        connected: controller.connected
        currentPage: controller.page
        onNavigateRequested: function(page) { controller.setPage(page) }
    }

    ColumnLayout {
        id: frame
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.bottom: bottomDock.top
        anchors.margins: Theme.space24
        anchors.leftMargin: window.focusedCourses ? Theme.space24 * 2 : Theme.space24
        anchors.rightMargin: window.focusedCourses ? Theme.space24 * 2 : Theme.space24
        anchors.topMargin: window.focusedCourses ? Theme.space24 * 2 : Theme.space24
        anchors.bottomMargin: Theme.space16
        spacing: Theme.space16

        RowLayout {
            Layout.fillWidth: true
            Layout.preferredHeight: 42
            spacing: Theme.space12
            UiText { visible: controller.welcome; text: "downloader"; font.pixelSize: 16; color: Theme.secondary }
            Rectangle { visible: controller.welcome; Layout.preferredWidth: 1; Layout.preferredHeight: 20; color: Theme.border }
            UiText {
                objectName: "pageHeading"
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                text: window.pageTitle()
                font.pixelSize: 26
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            TextAction {
                id: secondaryBack
                objectName: "secondaryBack"
                visible: window.isMainPage && window.preview()
                text: window.tr("gui.back_courses")
                onClicked: window.back()
            }
            UiIconButton {
                objectName: "connectionStatus"
                iconName: "link"
                glyphColor: window.stateColor(controller.connectionState)
                hint: window.tr("gui.connection_" + controller.connectionState)
                onClicked: controller.setPage(controller.connected ? "settings" : "home")
            }
            Caption { visible: controller.demo; text: window.tr("gui.demo") }
            RowLayout {
                spacing: Theme.space4
                Repeater {
                    model: ["zh", "en"]
                    delegate: AbstractButton {
                        required property string modelData
                        objectName: "language_" + modelData
                        implicitWidth: 40
                        implicitHeight: 30
                        hoverEnabled: true
                        focusPolicy: Qt.TabFocus
                        background: UiSurface { radius: Theme.radius; fill: i18n.language === modelData ? Theme.selection : parent.hovered ? Theme.hover : Theme.background; hovered: parent.hovered; pressed: parent.down; focused: parent.activeFocus; quiet: i18n.language !== modelData; showBorder: i18n.language === modelData && Theme.tactile }
                        contentItem: UiText { text: modelData === "zh" ? "中文" : "EN"; font.pixelSize: Theme.secondarySize; color: i18n.language === modelData ? Theme.accentInk : Theme.secondary; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        onClicked: i18n.setLanguage(modelData)
                    }
                }
            }
        }


        RowLayout {
            id: searchTools
            Layout.fillWidth: true
            visible: window.showSearch
            spacing: Theme.space8
            UiField {
                id: globalSearch
                objectName: "globalSearch"
                Layout.fillWidth: true
                text: controller.search
                placeholderText: window.tr(controller.page === "library" ? "gui.search_materials" : "gui.search_courses")
                Accessible.name: placeholderText
                leftPadding: 36
                rightPadding: text.length ? 40 : 12
                onTextEdited: controller.setSearch(text)
                Keys.onEscapePressed: function(event) {
                    if (text.length) { controller.setSearch(""); event.accepted = true }
                    else event.accepted = false
                }
                UiIcon { anchors.left: parent.left; anchors.leftMargin: 12; anchors.verticalCenter: parent.verticalCenter; width: 16; height: 16; name: "search"; color: Theme.secondary }
                UiIconButton {
                    objectName: "clearSearchButton"
                    anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter
                    visible: globalSearch.text.length > 0
                    iconName: "close"; hint: window.tr("gui.clear_search")
                    onClicked: { controller.setSearch(""); globalSearch.forceActiveFocus() }
                }
            }
            UiIconButton { objectName: "refreshCoursesButton"; visible: controller.page === "courses"; iconName: "refresh"; hint: window.tr("gui.refresh_courses"); enabled: !controller.busy && controller.connected; onClicked: controller.refreshCourses() }
            UiIconButton { objectName: "addCourseButton"; visible: controller.page === "courses"; iconName: "plus"; hint: window.tr("gui.add_course"); enabled: !controller.busy; onClicked: { courseIdField.clear(); addCourseDialog.open() } }
            UiButton { objectName: "libraryFolderSettingsButton"; visible: controller.page === "library"; text: window.tr("gui.folder_settings"); onClicked: controller.setPage("settings") }
        }

        Item {
            id: pageArea
            Layout.fillWidth: true
            Layout.fillHeight: true

            ColumnLayout {
                id: welcomePage
                visible: controller.welcome
                anchors.left: parent.left
                anchors.top: parent.top
                anchors.topMargin: Theme.space24
                width: Math.min(parent.width, 640)
                spacing: Theme.space16
                RowLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space24
                    Image { source: "../assets/unsw-logo.png"; Layout.preferredWidth: 176; Layout.preferredHeight: 72; fillMode: Image.PreserveAspectFit; horizontalAlignment: Image.AlignLeft; smooth: true }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Theme.space8
                        UiText { text: "AU #1 Uni"; font.weight: Font.Medium }
                        UiText { Layout.fillWidth: true; text: "Scientia Corde Manu et Mente"; color: Theme.secondary; font.family: "Georgia"; font.italic: true; font.pixelSize: 18; wrapMode: Text.WordWrap }
                        Caption { Layout.fillWidth: true; text: window.tr("gui.motto_translation"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                    }
                }
                ThinLine { Layout.topMargin: Theme.space8; Layout.bottomMargin: Theme.space8 }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: Theme.space8
                    UiText { text: window.tr("gui.home_download_folder"); font.weight: Font.Medium }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: Theme.space8
                        UiField { objectName: "homeSaveDirectory"; Layout.fillWidth: true; readOnly: true; text: controller.settings.save_dir; Accessible.name: window.tr("gui.home_download_folder") }
                        UiButton { objectName: "homeChooseDirectoryButton"; text: window.tr("gui.choose_download_folder"); enabled: !controller.busy; onClicked: { window.selectStartupDirectory() } }
                    }
                }
                UiText { Layout.fillWidth: true; text: window.tr("gui.connection_" + controller.connectionState); color: window.stateColor(controller.connectionState) }
                Caption { objectName: "homeConnectionHint"; Layout.fillWidth: true; text: window.tr(controller.connected ? "gui.home_connected_note" : "gui.home_connection_note"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                RowLayout { spacing: Theme.space8
                    UiButton { objectName: "connectButton"; text: window.tr(controller.connected ? "gui.open_courses" : controller.busy ? "gui.connecting" : "gui.connect_moodle"); primary: true; enabled: controller.connected || !controller.busy; onClicked: { if (controller.connected) controller.setPage("courses"); else controller.connectMoodle() } }
                    UiButton { objectName: "homeSettingsButton"; text: window.tr("gui.open_settings"); onClicked: controller.setPage("settings") }
                    TextAction { objectName: "connectionCancelButton"; visible: window.authenticationActive; text: window.tr("gui.cancel_connection"); onClicked: controller.cancelAuthentication() }
                }
                RowLayout {
                    spacing: Theme.space12
                    TextAction { objectName: "loginHelpButton"; text: window.tr("gui.login_explanation_title"); onClicked: loginExplanationDialog.open() }
                }
                Feedback { Layout.fillWidth: true; scope: "connection" }
            }

            ColumnLayout {
                id: coursesPage
                visible: window.isMainPage
                anchors.top: parent.top
                width: parent.width
                spacing: Theme.space12

                ScanStatus { }

                UiPanel {
                    id: courseTable
                    objectName: "courseListViewport"
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(Math.max(96, pageArea.height - (controller.scanProgress.active ? 110 : 0) - (window.preview() ? 200 : controller.resources.length > 0 ? 96 : 52)), 38 + (window.preview() ? (window.previewRows().length ? window.resourceHeight() : 104) : (controller.courses.length ? controller.courses.length * 48 : 104)))
                    raised: !window.focusedCourses
                    color: Theme.surface
                    borderColor: window.focusedCourses ? "transparent" : Theme.panelBorder
                    radius: window.focusedCourses ? 0 : Theme.panelRadius
                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 1
                        spacing: 0
                        Item {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 36
                            RowLayout {
                                anchors.fill: parent
                                anchors.leftMargin: Theme.space12
                                anchors.rightMargin: Theme.space12
                                spacing: Theme.space8
                                UiCheck {
                                    objectName: "selectAllCourses"
                                    Accessible.name: window.tr("gui.select_all_short")
                                    tristate: true
                                    checkState: window.selectionState(window.preview() ? controller.resources : controller.courses, window.preview())
                                    nextCheckState: function() { return checkState === Qt.Checked ? Qt.Unchecked : Qt.Checked }
                                    enabled: !controller.busy
                                    onClicked: { if (window.preview()) controller.selectAllResources(checkState === Qt.Checked); else controller.selectAllCourses(checkState === Qt.Checked) }
                                }
                                Caption { Layout.fillWidth: true; text: window.tr(window.preview() ? "gui.file_column" : "gui.select_all_short") }
                                Caption { visible: window.courseStatesVisible(); Layout.preferredWidth: 150; text: window.tr("gui.status_column") }
                                Item { Layout.preferredWidth: 32 }
                            }
                            Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Theme.border }
                        }
                        ListView {
                            id: courseList
                            objectName: "courseList"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            visible: !window.preview()
                            model: controller.courses
                            clip: true
                            ScrollBar.vertical: ScrollBar { }
                            delegate: Rectangle {
                                id: courseRow
                                required property var modelData
                                readonly property var titleParts: window.courseParts(modelData.name)
                                width: courseList.width
                                height: 48
                                color: modelData.selected ? Theme.selectionEnd : courseMouse.containsMouse ? Theme.hover : Theme.surface
                                Rectangle { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 2; color: Theme.accentInk; visible: courseRow.modelData.selected }
                                Behavior on color { ColorAnimation { duration: Theme.motion } }
                                MouseArea { id: courseMouse; anchors.fill: parent; hoverEnabled: true; onClicked: controller.toggleCourse(courseRow.modelData.id, !courseRow.modelData.selected); onDoubleClicked: window.inspect(courseRow.modelData, "course"); enabled: !controller.busy }
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: Theme.space12
                                    anchors.rightMargin: Theme.space12
                                    spacing: Theme.space8
                                    UiCheck { objectName: "courseSelect_" + courseRow.modelData.id; Accessible.name: courseRow.modelData.name; checked: courseRow.modelData.selected; enabled: !controller.busy; onClicked: controller.toggleCourse(courseRow.modelData.id, checked) }
                                    UiText { visible: courseRow.titleParts.code.length > 0; Layout.preferredWidth: 94; text: courseRow.titleParts.code; font.weight: Font.DemiBold; font.pixelSize: 15 }
                                    UiText { Layout.fillWidth: true; Layout.minimumWidth: 0; text: courseRow.titleParts.title; color: courseRow.titleParts.code.length ? Theme.secondary : Theme.text; elide: Text.ElideRight; ToolTip.visible: courseMouse.containsMouse && truncated; ToolTip.text: courseRow.modelData.name; ToolTip.delay: 500 }
                                    UiText { visible: window.courseStatesVisible(); Layout.preferredWidth: 150; font.pixelSize: Theme.caption; text: courseRow.modelData.error ? window.tr("gui.state_failed") : courseRow.modelData.scanState === "ready" ? window.tr("gui.course_file_counts", {pending: courseRow.modelData.pending, existing: courseRow.modelData.existing}) : window.stateLabel(courseRow.modelData.scanState); color: window.stateColor(courseRow.modelData.error ? "failed" : courseRow.modelData.scanState); elide: Text.ElideRight }
                                    UiIconButton { objectName: "courseDetails_" + courseRow.modelData.id; iconName: "chevron-right"; hint: window.tr("gui.row_details"); Accessible.name: window.tr("gui.row_details") + " · " + courseRow.modelData.name; opacity: courseMouse.containsMouse || hovered || activeFocus ? 1 : 0.35; onClicked: window.inspect(courseRow.modelData, "course") }
                                }
                            }
                            EmptyView { anchors.fill: parent; visible: courseList.count === 0; heading: window.tr(controller.search.length ? "gui.no_matches" : "gui.no_courses"); explanation: window.tr(controller.search.length ? "gui.try_search" : "gui.courses_empty_detail") }
                        }
                        ListView {
                            id: resourceList
                            objectName: "resourceList"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            visible: window.preview()
                            model: window.previewRows()
                            clip: true
                            ScrollBar.vertical: ScrollBar { }
                            delegate: Item {
                                id: resourceRow
                                required property var modelData
                                required property int index
                                property bool startsGroup: index === 0 || resourceList.model[index - 1].courseId !== modelData.courseId
                                width: resourceList.width
                                height: Theme.rowHeight + (startsGroup ? 28 : 0)
                                Rectangle {
                                    width: parent.width; height: 28
                                    visible: resourceRow.startsGroup
                                    color: Theme.background
                                    Caption { anchors.fill: parent; anchors.leftMargin: Theme.space12; anchors.rightMargin: Theme.space12; text: resourceRow.modelData.courseName; verticalAlignment: Text.AlignVCenter; font.weight: Font.Medium }
                                }
                                Rectangle {
                                    anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
                                    height: Theme.rowHeight
                                    color: resourceRow.modelData.selected && !resourceRow.modelData.exists ? Theme.selectionEnd : resourceMouse.containsMouse ? Theme.hover : Theme.surface
                                    Rectangle { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; width: 2; color: Theme.accentInk; visible: resourceRow.modelData.selected && !resourceRow.modelData.exists }
                                    MouseArea { id: resourceMouse; anchors.fill: parent; hoverEnabled: true; onClicked: { if (resourceRow.modelData.scanFailure) window.inspect(resourceRow.modelData, "course"); else if (!controller.busy && !resourceRow.modelData.exists) controller.toggleResource(resourceRow.modelData.id, !resourceRow.modelData.selected) } }
                                    RowLayout {
                                        anchors.fill: parent; anchors.leftMargin: Theme.space12; anchors.rightMargin: Theme.space12; spacing: Theme.space8
                                        UiCheck { objectName: "resourceSelect_" + resourceRow.modelData.id; Accessible.name: resourceRow.modelData.name; checked: resourceRow.modelData.selected && !resourceRow.modelData.exists; enabled: !resourceRow.modelData.exists && !resourceRow.modelData.scanFailure && !controller.busy; onClicked: controller.toggleResource(resourceRow.modelData.id, checked) }
                                        UiText { Layout.fillWidth: true; text: resourceRow.modelData.scanFailure ? window.tr(resourceRow.modelData.state === "partial_failed" ? "scanner.incomplete" : "gui.scan_failed_hint") : resourceRow.modelData.name; color: resourceRow.modelData.scanFailure ? Theme.error : resourceRow.modelData.exists ? Theme.secondary : Theme.text; elide: Text.ElideRight; ToolTip.visible: resourceMouse.containsMouse && truncated; ToolTip.text: text; ToolTip.delay: 500 }
                                        Caption { Layout.preferredWidth: 150; text: window.stateLabel(resourceRow.modelData.exists ? "existing" : resourceRow.modelData.state === "ready" ? "pending" : resourceRow.modelData.state); color: resourceRow.modelData.error ? Theme.error : Theme.secondary }
                                        UiIconButton { objectName: "resourceDetails_" + resourceRow.modelData.id; iconName: "chevron-right"; hint: window.tr("gui.row_details"); Accessible.name: window.tr("gui.row_details") + " · " + resourceRow.modelData.name; onClicked: window.inspect(resourceRow.modelData, resourceRow.modelData.scanFailure ? "course" : "resource") }
                                    }
                                }
                            }
                            EmptyView { anchors.fill: parent; visible: resourceList.count === 0; heading: window.tr("gui.no_resources"); explanation: window.tr("gui.no_resources_detail") }
                        }
                    }
                }
                RowLayout {
                    id: courseFooter
                    visible: window.preview() || controller.resources.length > 0
                    Layout.fillWidth: true
                    spacing: Theme.space12
                    Caption { visible: window.preview(); text: window.tr(window.preview() ? "gui.files_selected" : "gui.courses_selected", {count: window.preview() ? controller.selectedFiles : controller.selectedCourses}) }
                    Item { Layout.fillWidth: true }
                    TextAction { visible: !window.preview() && controller.resources.length > 0; text: window.tr("gui.view_preview"); onClicked: window.workflowView = "preview" }
                    Caption { visible: window.preview(); Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.maximumWidth: coursesPage.width * 0.45; text: controller.settings.save_dir; ToolTip.visible: savePathMouse.containsMouse; ToolTip.text: text; MouseArea { id: savePathMouse; anchors.fill: parent; hoverEnabled: true } }
                    TextAction { visible: window.preview(); text: window.tr("gui.change_folder"); enabled: !controller.busy; onClicked: controller.setPage("settings") }
                }
                Caption { visible: window.preview() && controller.resources.some(function(row) { return row.exists }); Layout.fillWidth: true; text: window.tr("gui.existing_note"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                TextAction { visible: window.preview() && controller.scanFailures.length > 0; text: window.tr("gui.rescan_selected"); enabled: !controller.busy && controller.connected; onClicked: controller.scanSelected() }
                UiButton {
                    objectName: "coursePrimaryAction"
                    parent: window.preview() ? courseFooter : searchTools
                    visible: window.isMainPage
                    Layout.alignment: Qt.AlignRight
                    Layout.minimumWidth: Math.max(148, implicitWidth)
                    implicitHeight: 40
                    primary: true
                    emphasis: true
                    text: window.tr(controller.busy || controller.scanProgress.active ? (controller.activeOperation.length ? "gui.operation_" + controller.activeOperation : controller.scanProgress.active ? "gui.operation_scan" : "gui.working") : window.preview() ? "gui.download_count" : "gui.scan_count", {count: window.preview() ? controller.selectedFiles : controller.selectedCourses})
                    enabled: !controller.busy && !controller.scanProgress.active && controller.connected && (window.preview() ? controller.phase === 2 && controller.resources.length > 0 && controller.selectedFiles > 0 : controller.selectedCourses > 0)
                    onClicked: { if (window.preview()) controller.startDownloads(); else controller.scanSelected() }
                }
                Feedback { objectName: "feedbackSlot"; Layout.fillWidth: true; Layout.preferredHeight: 40; scope: "courses" }
            }

            ColumnLayout {
                id: tasksPage
                visible: controller.connected && !controller.welcome && controller.page === "tasks"
                anchors.fill: parent
                spacing: Theme.space12
                ListView {
                    id: taskList
                    objectName: "taskList"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    model: controller.tasks
                    clip: true
                    spacing: Theme.space8
                    ScrollBar.vertical: ScrollBar { }
                    delegate: UiPanel {
                        id: taskRow
                        required property var modelData
                        width: taskList.width
                        height: taskRow.modelData.currentFile && taskRow.modelData.state !== "completed" ? 140 : 112
                        color: Theme.surface
                        hoverable: true
                        borderColor: Theme.panelBorder
                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: Theme.space12; spacing: Theme.space8
                            RowLayout {
                                Layout.fillWidth: true; spacing: Theme.space8
                                UiText { Layout.fillWidth: true; Layout.minimumWidth: 0; text: taskRow.modelData.courseName; font.weight: Font.Medium; elide: Text.ElideRight }
                                Caption { visible: !!taskRow.modelData.createdAt; text: window.modified(taskRow.modelData.createdAt) }
                                Caption { text: window.stateLabel(taskRow.modelData.state); color: window.stateColor(taskRow.modelData.state) }
                                TextAction { visible: ["failed", "partial_failed", "cancelled", "interrupted"].indexOf(taskRow.modelData.state) >= 0; text: window.tr("gui.retry_failed"); enabled: !controller.busy; onClicked: controller.retryTask(taskRow.modelData.id) }
                                TextAction { visible: ["queued", "scanning", "downloading", "cancelling", "authenticating"].indexOf(taskRow.modelData.state) >= 0; text: window.tr("gui.cancel_task"); enabled: controller.busy && taskRow.modelData.state !== "cancelling"; onClicked: controller.cancelTask(taskRow.modelData.id) }
                                TextAction { text: window.tr("gui.open_folder"); enabled: !!taskRow.modelData.directory; onClicked: controller.openDirectory(taskRow.modelData.directory) }
                                TextAction { text: window.tr("gui.details"); onClicked: window.inspect(taskRow.modelData, "task") }
                            }
                            UiProgress { Layout.fillWidth: true; progress: taskRow.modelData.state === "completed" ? 1 : taskRow.modelData.total > 0 ? taskRow.modelData.completed / taskRow.modelData.total : 0 }
                            RowLayout {
                                Layout.fillWidth: true; spacing: Theme.space8
                                Caption { Layout.fillWidth: true; Layout.minimumWidth: 0; text: taskRow.modelData.error ? window.tr("gui.task_error_hint") : window.tr("gui.task_counts", {completed: taskRow.modelData.completed, total: taskRow.modelData.total, added: taskRow.modelData.new, skipped: taskRow.modelData.skipped, failed: (taskRow.modelData.failed || []).length}); color: taskRow.modelData.error ? Theme.error : Theme.secondary }
                                TextAction { visible: taskRow.modelData.new > 0 && ["completed", "partial_failed", "cancelled"].indexOf(taskRow.modelData.state) >= 0; text: window.tr("gui.view_materials"); onClicked: controller.viewTaskMaterials(taskRow.modelData.id) }
                            }
                            Caption { Layout.fillWidth: true; visible: !!taskRow.modelData.currentFile && taskRow.modelData.state !== "completed"; text: window.tr("gui.file_" + (taskRow.modelData.fileState || "downloading"), {name: taskRow.modelData.currentFile || "", attempt: taskRow.modelData.attempt || 1, limit: taskRow.modelData.maxAttempts || 3}); color: taskRow.modelData.fileState === "failed" ? Theme.error : Theme.secondary; elide: Text.ElideRight }
                        }
                    }
                    EmptyView { anchors.top: parent.top; width: parent.width; visible: taskList.count === 0; heading: window.tr("gui.no_tasks"); explanation: window.tr("gui.no_tasks_detail") }
                }
                UiButton { objectName: "cancelAllDownloadsButton"; Layout.alignment: Qt.AlignRight; visible: controller.hasActiveDownloads; text: window.tr("gui.cancel_all"); enabled: controller.hasActiveDownloads; onClicked: controller.cancelAll() }
                Feedback { Layout.fillWidth: true; scope: "tasks" }
                Caption { Layout.fillWidth: true; text: window.tr("gui.queue_note"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
            }

            ColumnLayout {
                id: libraryPage
                visible: controller.connected && !controller.welcome && controller.page === "library"
                anchors.fill: parent
                spacing: Theme.space12
                RowLayout {
                    Layout.fillWidth: true; spacing: Theme.space8
                    UiCombo { id: libraryCourse; objectName: "libraryCourseFilter"; Accessible.name: window.tr("gui.course_column"); Layout.fillWidth: true; model: [""].concat(controller.libraryCourses); currentIndex: Math.max(0, model.indexOf(controller.libraryCourse)); labelFunction: function(v) { return v.length ? v : window.tr("gui.all_courses") }; onActivated: controller.setLibraryCourse(currentText) }
                    UiCombo { id: libraryKind; objectName: "libraryKindFilter"; Accessible.name: window.tr("gui.type_column"); Layout.fillWidth: true; model: ["", "lecture", "tutorial", "lab", "workshop", "notes", "assignment", "exam", "other"]; currentIndex: Math.max(0, model.indexOf(controller.libraryKind)); labelFunction: function(v) { return window.tr("gui.kind_" + (v || "all")) }; onActivated: controller.setLibraryKind(currentText) }
                    UiCombo { id: libraryWeek; objectName: "libraryWeekFilter"; Accessible.name: window.tr("gui.all_weeks"); Layout.fillWidth: true; model: window.weekOptions(); currentIndex: Math.max(0, model.indexOf(controller.libraryWeek)); labelFunction: function(v) { return !v ? window.tr("gui.all_weeks") : v === "unknown" ? window.tr("gui.week_unknown") : window.tr("gui.week_number", {week: v}) }; onActivated: controller.setLibraryWeek(currentText) }
                    TextAction { objectName: "clearLibraryFiltersButton"; visible: controller.hasActiveLibraryFilters; text: window.tr("gui.clear_filters"); onClicked: controller.clearLibraryFilters() }
                }
                Caption { Layout.fillWidth: true; text: controller.settings.library_root || window.tr("gui.no_library_root"); elide: Text.ElideMiddle }
                UiPanel {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(Math.max(104, pageArea.height - 214), Math.max(104, controller.materials.length * Theme.rowHeight + 30))
                    color: Theme.surface; borderColor: Theme.panelBorder; radius: Theme.panelRadius
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 1; spacing: 0
                        Item {
                            Layout.fillWidth: true; Layout.preferredHeight: 30
                            RowLayout { anchors.fill: parent; anchors.leftMargin: Theme.space12; anchors.rightMargin: Theme.space12; spacing: Theme.space12
                                Caption { Layout.fillWidth: true; text: window.tr("gui.file_column") }
                                Caption { Layout.preferredWidth: 130; text: window.tr("gui.course_column") }
                                Caption { Layout.preferredWidth: 90; text: window.tr("gui.type_column") }
                                Caption { Layout.preferredWidth: 70; text: window.tr("gui.size_column") }
                                Item { Layout.preferredWidth: 76 }
                            }
                            Rectangle { anchors.bottom: parent.bottom; height: 1; width: parent.width; color: Theme.border }
                        }
                        ListView {
                            id: materialList
                            objectName: "materialList"
                            Layout.fillWidth: true; Layout.fillHeight: true; model: controller.materials; clip: true
                            ScrollBar.vertical: ScrollBar { }
                            delegate: Rectangle {
                                id: materialRow
                                required property var modelData
                                objectName: "materialRow_" + modelData.id
                                width: materialList.width; height: Theme.rowHeight
                                color: window.selectedMaterialPath === modelData.path ? Theme.selection : materialMouse.containsMouse ? Theme.hover : Theme.surface
                                gradient: window.selectedMaterialPath === modelData.path ? materialSelection : null
                                Gradient {
                                    id: materialSelection
                                    orientation: Gradient.Horizontal
                                    GradientStop { position: 0; color: Theme.selectionStart }
                                    GradientStop { position: 0.48; color: Theme.selection }
                                    GradientStop { position: 1; color: Theme.selectionEnd }
                                }
                                activeFocusOnTab: true
                                Accessible.role: Accessible.ListItem
                                Accessible.name: modelData.name + " · " + modelData.course
                                Accessible.selected: window.selectedMaterialPath === modelData.path
                                Accessible.onPressAction: controller.openFile(modelData.path)
                                Rectangle {
                                    objectName: "materialFocus_" + materialRow.modelData.id
                                    anchors.fill: parent; anchors.margins: 1
                                    color: "transparent"; border.width: 1; border.color: Theme.accentInk
                                    radius: 2; z: 1; visible: materialRow.activeFocus
                                }
                                Keys.onSpacePressed: function(event) { window.selectedMaterialPath = modelData.path; event.accepted = true }
                                Keys.onReturnPressed: controller.openFile(modelData.path)
                                Keys.onEnterPressed: controller.openFile(modelData.path)
                                MouseArea { id: materialMouse; anchors.fill: parent; hoverEnabled: true; onClicked: { window.selectedMaterialPath = materialRow.modelData.path; materialRow.forceActiveFocus() } onDoubleClicked: controller.openFile(materialRow.modelData.path) }
                                RowLayout { anchors.fill: parent; anchors.leftMargin: Theme.space12; anchors.rightMargin: Theme.space12; spacing: Theme.space12
                                    UiText { Layout.fillWidth: true; text: materialRow.modelData.name; elide: Text.ElideRight; ToolTip.visible: materialMouse.containsMouse && truncated; ToolTip.text: text; ToolTip.delay: 500 }
                                    Caption { Layout.preferredWidth: 130; text: materialRow.modelData.course }
                                    Caption { Layout.preferredWidth: 90; text: window.tr("gui.kind_" + materialRow.modelData.kind) }
                                    Caption { Layout.preferredWidth: 70; text: window.bytes(materialRow.modelData.size) }
                                    UiIconButton { objectName: "materialDetails_" + materialRow.modelData.id; iconName: "chevron-right"; hint: window.tr("gui.row_details"); Accessible.name: window.tr("gui.row_details") + " · " + materialRow.modelData.name; onClicked: window.inspect(materialRow.modelData, "material") }
                                }
                            }
                            EmptyView { objectName: "libraryEmptyState"; anchors.fill: parent; visible: materialList.count === 0; heading: window.tr(controller.materialCount > 0 ? "gui.no_matches" : "gui.no_materials"); explanation: window.tr(controller.materialCount > 0 ? "gui.library_filter_empty_detail" : "gui.no_materials_detail") }
                        }
                    }
                }
                RowLayout { Layout.fillWidth: true; Caption { objectName: "libraryResultsCount"; text: controller.hasActiveLibraryFilters ? window.tr("gui.material_results", {shown: controller.shownMaterialCount, total: controller.materialCount}) : window.tr("gui.material_count", {count: controller.materialCount}) } Item { Layout.fillWidth: true } Caption { text: window.tr("gui.library_inference_note") } }
                Caption { Layout.fillWidth: true; visible: controller.libraryStatus.needs_refresh; text: window.tr("gui.library_refresh_pending"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                UiButton { Layout.alignment: Qt.AlignRight; text: window.tr(controller.busy ? "gui.working" : "gui.refresh_index"); enabled: !controller.busy; onClicked: controller.reindexLibrary() }
                Feedback { Layout.fillWidth: true; scope: "library" }
                Item { Layout.fillHeight: true }
            }

            ColumnLayout {
                id: settingsPage
                visible: !controller.welcome && controller.page === "settings"
                anchors.fill: parent
                spacing: Theme.space12
                ScrollView {
                    id: settingsScroll
                    objectName: "settingsScroll"
                    Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true; contentWidth: availableWidth
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded; active: true }
                    ColumnLayout {
                        width: settingsScroll.availableWidth
                        spacing: Theme.space12
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: Theme.space8
                            RowLayout {
                                Layout.fillWidth: true
                                UiText { text: window.tr("gui.save_directory"); font.weight: Font.Medium }
                                Item { Layout.fillWidth: true }
                                Caption { text: window.tr("gui.settings_new_tasks") }
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: Theme.space8
                                UiField { id: saveDirectory; objectName: "saveDirectory"; Accessible.name: window.tr("gui.save_directory"); Layout.fillWidth: true; text: controller.settings.save_dir; invalid: text.trim().length === 0 }
                                UiButton { objectName: "chooseSaveDirectoryButton"; text: window.tr("gui.change_folder"); onClicked: { let path = controller.chooseSaveDirectory(); if (path) saveDirectory.text = path } }
                            }
                            Caption { Layout.fillWidth: true; text: window.tr(saveDirectory.invalid ? "gui.runtime.directory_required" : "gui.settings_folder_help"); color: saveDirectory.invalid ? Theme.error : Theme.secondary; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                        }
                        RowLayout {
                            Layout.fillWidth: true; spacing: Theme.space24
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: Theme.space8
                                UiText { text: window.tr("gui.login_browser"); font.weight: Font.Medium }
                                UiCombo { id: browserChoice; objectName: "browserChoice"; Accessible.name: window.tr("gui.login_browser"); Layout.fillWidth: true; model: window.loginBrowserOptions; labelFunction: function(v) { return v === "edge" ? "Microsoft Edge" : v.length ? v.charAt(0).toUpperCase() + v.slice(1) : window.tr("gui.browser_auto") }; currentIndex: Math.max(0, window.loginBrowserOptions.indexOf(controller.settings.browser)) }
                                Caption { Layout.fillWidth: true; text: window.tr("gui.settings_browser_help"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true; Layout.preferredWidth: 1; spacing: Theme.space8
                                UiText { text: window.tr("gui.workers"); font.weight: Font.Medium }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: Theme.space8
                                    Repeater {
                                        model: [6, 24, 48]
                                        delegate: UiButton {
                                            required property int modelData
                                            objectName: "workerPreset_" + modelData
                                            implicitWidth: 48; Layout.minimumWidth: 48
                                            text: String(modelData); checkable: true; checked: workerCount.value === modelData
                                            quiet: !checked
                                            Accessible.name: window.tr("gui.settings_workers_preset", {count: modelData})
                                            onClicked: workerCount.value = modelData
                                        }
                                    }
                                    Caption { text: window.tr("gui.settings_custom") }
                                    UiSpinBox { id: workerCount; objectName: "workerCount"; Accessible.name: window.tr("gui.workers"); Layout.preferredWidth: 104; from: 1; to: 64; value: controller.settings.max_workers }
                                    Item { Layout.fillWidth: true }
                                }
                                Caption { Layout.fillWidth: true; text: window.tr("gui.settings_workers_help"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                            }
                        }
                        ThinLine { }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: Theme.space8
                            UiText { text: window.tr("gui.settings_file_types"); font.weight: Font.Medium }
                            RowLayout {
                                Layout.fillWidth: true; spacing: Theme.space16
                                Repeater {
                                    model: window.formatGroups
                                    delegate: UiCheck {
                                        required property var modelData
                                        objectName: "format_" + modelData.key
                                        text: modelData.label; Accessible.name: modelData.label
                                        tristate: true; checkState: window.formatState(modelData.values)
                                        nextCheckState: function() { return checkState === Qt.Checked ? Qt.Unchecked : Qt.Checked }
                                        onClicked: window.toggleFormat(modelData.values)
                                    }
                                }
                                Item { Layout.fillWidth: true }
                                TextAction { objectName: "customFormatsButton"; text: window.tr(window.settingsAdvancedOpen ? "gui.settings_hide_custom" : "gui.settings_custom_formats"); iconName: window.settingsAdvancedOpen ? "chevron-down" : "chevron-right"; onClicked: window.settingsAdvancedOpen = !window.settingsAdvancedOpen }
                            }
                            Caption { objectName: "otherFormatsSummary"; visible: window.otherFormats().length > 0; Layout.fillWidth: true; text: window.tr("gui.settings_other_formats", {formats: window.otherFormats()}); wrapMode: Text.WrapAnywhere; elide: Text.ElideNone }
                            Caption { objectName: "fileTypesValidation"; visible: !window.validExtensions(extensionsField.text); Layout.fillWidth: true; text: window.tr("gui.settings_choose_type"); color: Theme.error; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                            ColumnLayout {
                                visible: window.settingsAdvancedOpen; Layout.fillWidth: true; spacing: Theme.space8
                                UiField { id: extensionsField; objectName: "extensionsField"; Accessible.name: window.tr("gui.extensions"); Layout.fillWidth: true; text: controller.settings.file_extensions; placeholderText: ".pdf, .ppt, .pptx"; invalid: !window.validExtensions(text) }
                                Caption { Layout.fillWidth: true; text: window.tr("gui.settings_custom_formats_help"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: Theme.space8
                            RowLayout {
                                Layout.fillWidth: true; spacing: Theme.space12
                                UiCheck { id: keywordFilter; objectName: "keywordFilter"; text: window.tr("gui.settings_keyword_filter"); checked: controller.settings.file_keywords.trim().length > 0 }
                                UiField { id: keywordField; objectName: "keywordField"; Accessible.name: window.tr("gui.keywords"); visible: keywordFilter.checked; Layout.fillWidth: true; text: controller.settings.file_keywords; placeholderText: "lecture, notes"; invalid: !window.validKeywordFilter }
                                Item { Layout.fillWidth: true; visible: !keywordFilter.checked }
                            }
                            Caption { objectName: "keywordHelp"; Layout.fillWidth: true; text: window.tr(!window.validKeywordFilter ? "gui.settings_keyword_required" : keywordFilter.checked ? "gui.settings_keyword_help" : "gui.settings_all_names"); color: !window.validKeywordFilter ? Theme.error : Theme.secondary; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                        }
                    }
                }
                ThinLine { }
                RowLayout {
                    Layout.fillWidth: true; spacing: Theme.space8
                    Caption { text: window.tr("gui.appearance_title") }
                    Repeater {
                        model: ["flat", "tactile"]
                        delegate: UiButton {
                            required property string modelData
                            objectName: "appearance_" + modelData
                            text: window.tr("gui.appearance_" + modelData); quiet: controller.appearance !== modelData
                            font.pixelSize: Theme.caption; onClicked: controller.setAppearance(modelData)
                            ToolTip.visible: hovered; ToolTip.text: window.tr("gui.appearance_" + modelData + "_description")
                        }
                    }
                    Caption { text: window.tr("gui.settings_immediate") }
                    Item { Layout.fillWidth: true }
                    UiButton { objectName: "agentIntegrationButton"; text: window.tr("gui.nav_agent"); onClicked: agentDialog.open() }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: Theme.space8
                    Caption { objectName: "settingsSavedHint"; visible: !window.settingsDirty; text: window.tr("gui.settings_saved") }
                    Caption { objectName: "settingsDirtyHint"; visible: window.settingsDirty; text: window.tr("gui.settings_unsaved") }
                    Item { Layout.fillWidth: true }
                    TextAction { objectName: "revertSettingsButton"; visible: window.settingsDirty; text: window.tr("gui.settings_revert"); onClicked: window.resetSettingsDraft() }
                    UiButton { objectName: "saveSettingsButton"; text: window.tr("gui.save_settings"); primary: true; emphasis: true; enabled: window.settingsDirty && saveDirectory.text.trim().length > 0 && window.validExtensions(extensionsField.text) && window.validKeywordFilter; onClicked: { if (controller.saveSettings(saveDirectory.text, workerCount.value, window.loginBrowserOptions[browserChoice.currentIndex], window.effectiveKeywords, extensionsField.text)) window.resetSettingsDraft() } }
                }
                Feedback { Layout.fillWidth: true; scope: "settings"; visible: window.noticeVisible("settings") }
            }
        }

        RowLayout {
            property string operationPage: controller.activeOperation === "index" ? "library" : controller.activeOperation === "download" ? "tasks" : "courses"
            Layout.alignment: Qt.AlignLeft
            visible: !controller.welcome && controller.hasActiveTasks && (controller.activeOperation !== "download" || controller.page !== "tasks")
            spacing: Theme.space8
            Caption { objectName: "activeOperationLabel"; text: window.tr(window.authenticationActive ? "gui.connection_" + controller.connectionState : controller.activeOperation.length ? "gui.operation_" + controller.activeOperation : "gui.working") }
            TextAction { objectName: "globalCancelAuthButton"; visible: window.authenticationActive; text: window.tr("gui.cancel_connection"); onClicked: controller.cancelAuthentication() }
            TextAction { objectName: "activeOperationLink"; visible: controller.connected && !window.authenticationActive && controller.page !== parent.operationPage; text: window.tr(controller.activeOperation === "index" ? "gui.view_materials_short" : controller.activeOperation === "scan" ? "gui.view_scan" : controller.activeOperation === "download" ? "gui.view_tasks" : "gui.back_courses"); onClicked: controller.setPage(parent.operationPage) }
            TextAction { objectName: "cancelLocalOperationButton"; visible: ["index", "refresh"].indexOf(controller.activeOperation) >= 0; text: window.tr("gui.cancel"); onClicked: controller.cancelAll() }
        }
    }

    component CompactDialog: Dialog {
        id: compactDialog
        anchors.centerIn: parent
        width: Math.min(window.width - Theme.space24 * 2, 520)
        modal: true
        padding: Theme.space20
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
        background: UiPanel { color: Theme.background; borderColor: Theme.panelBorder; radius: Theme.panelRadius }
        header: UiText { text: compactDialog.title; wrapMode: Text.WordWrap; font.pixelSize: Theme.sizeTitle; font.weight: Font.DemiBold; padding: Theme.space20; bottomPadding: Theme.space12 }
    }

    CompactDialog {
        id: agentDialog
        objectName: "agentDialog"
        title: window.tr("gui.agent_integration")
        width: Math.min(window.width - Theme.space24 * 2, 720)
        height: Math.min(window.height - Theme.space24 * 2, 580)
        contentItem: ColumnLayout {
            spacing: Theme.space12
            ScrollView {
                id: agentScroll
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth; clip: true
                ColumnLayout {
                    width: agentScroll.availableWidth; spacing: Theme.space12
                    UiText { Layout.fillWidth: true; text: window.tr("gui.agent_responsibilities"); wrapMode: Text.WordWrap }
                    Caption { Layout.fillWidth: true; text: window.tr("gui.agent_role_note"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                    ThinLine { }
                    UiText { text: window.tr("gui.mcp_materials_root"); font.weight: Font.Medium }
                    Caption { Layout.fillWidth: true; text: controller.mcpStatus.root; wrapMode: Text.WrapAnywhere; elide: Text.ElideNone }
                    Caption { Layout.fillWidth: true; text: window.tr("gui.mcp_shared_library"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                    Caption { Layout.fillWidth: true; text: window.tr("gui.mcp_connect_note"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                    TextArea { objectName: "mcpConfigText"; Layout.fillWidth: true; text: controller.mcpConfig; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.family: "Consolas"; font.pixelSize: Theme.caption; color: Theme.text; padding: Theme.space12; background: Rectangle { color: Theme.surface; border.color: Theme.border; radius: Theme.radius } }
                    UiText { text: window.tr("gui.mcp_tools_title"); font.weight: Font.Medium }
                    Repeater {
                        model: controller.mcpTools
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true; spacing: Theme.space12
                            UiText { Layout.preferredWidth: 170; text: modelData.name; font.family: "Consolas"; font.pixelSize: Theme.caption }
                            Caption { Layout.fillWidth: true; text: window.tr(modelData.key); wrapMode: Text.WordWrap; elide: Text.ElideNone }
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true; spacing: Theme.space8
                UiButton { objectName: "copyMcpCommandButton"; text: window.tr("gui.copy_command"); onClicked: controller.copyMcpCommand() }
                Item { Layout.fillWidth: true }
                UiButton { objectName: "copyMcpConfigButton"; text: window.tr("gui.copy_mcp_config"); primary: true; onClicked: controller.copyMcpConfig() }
                UiButton { text: window.tr("gui.close"); quiet: true; onClicked: agentDialog.close() }
            }
            Feedback { Layout.fillWidth: true; scope: "agent_setup" }
        }
    }

    CompactDialog {
        id: loginExplanationDialog
        objectName: "loginExplanationDialog"
        title: window.tr("gui.login_explanation_title")
        height: Math.min(window.height - Theme.space24 * 2, 380)
        contentItem: ColumnLayout {
            spacing: Theme.space12
            ScrollView {
                id: loginExplanationScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: availableWidth
                clip: true
                UiText { width: loginExplanationScroll.availableWidth; text: window.tr("gui.login_explanation_text"); font.pixelSize: Theme.secondarySize; wrapMode: Text.WordWrap }
            }
            UiButton { objectName: "loginExplanationClose"; Layout.alignment: Qt.AlignRight; text: window.tr("gui.close"); onClicked: loginExplanationDialog.close() }
        }
    }

    CompactDialog {
        id: detailDialog
        objectName: "detailDialog"
        title: window.tr("gui.details")
        width: Math.min(window.width - Theme.space24 * 2, 580)
        height: Math.min(window.height - Theme.space24 * 2, implicitHeight)
        contentItem: ColumnLayout {
            spacing: Theme.space12
            ScrollView {
                id: detailScroll
                objectName: "detailScroll"
                Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 0
                implicitHeight: detailBody.implicitHeight
                contentWidth: availableWidth; contentHeight: detailBody.implicitHeight
                clip: true
                ColumnLayout {
                    id: detailBody
                    objectName: "detailBody"
                    width: detailScroll.availableWidth; height: implicitHeight
                    spacing: Theme.space12
                    UiText { Layout.fillWidth: true; text: window.detailItem ? (window.detailItem.name || window.detailItem.courseName || "") : ""; font.weight: Font.Medium; wrapMode: Text.Wrap }
                    Caption { visible: window.detailType === "course"; text: window.detailItem ? "ID " + (window.detailItem.id || "") : "" }
                    Caption { visible: !!window.detailItem && !!(window.detailItem.path || window.detailItem.directory); text: window.tr("gui.path") }
                    TextArea { Layout.fillWidth: true; visible: !!window.detailItem && !!(window.detailItem.path || window.detailItem.directory); text: window.detailItem ? (window.detailItem.path || window.detailItem.directory || "") : ""; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.family: window.font.family; font.pixelSize: Theme.caption; color: Theme.secondary; padding: 0; background: Item { } Accessible.name: window.tr("gui.path") }
                    Caption { visible: window.detailType === "task" && !!window.detailItem && !!window.detailItem.runId; Layout.fillWidth: true; text: window.detailItem ? "Run " + window.detailItem.runId : ""; elide: Text.ElideMiddle }
                    Caption { visible: window.detailType === "material" && !!window.detailItem && !!window.detailItem.text_state && window.detailItem.text_state !== "available"; Layout.fillWidth: true; text: window.detailItem ? window.tr("gui.text_" + (window.detailItem.text_state || "unavailable")) : ""; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                    RowLayout { Layout.fillWidth: true; visible: window.detailType === "material"; Caption { Layout.fillWidth: true; text: window.detailItem ? window.bytes(window.detailItem.size || 0) : "" } Caption { text: window.detailItem ? window.modified(window.detailItem.modified) : "" } }
                    UiText { Layout.fillWidth: true; visible: !!window.detailItem && !!window.detailItem.error; text: window.detailItem && window.detailItem.error ? window.tr(window.detailItem.error) : ""; color: Theme.error; font.pixelSize: Theme.secondarySize; wrapMode: Text.WrapAnywhere }
                    TextArea { Layout.fillWidth: true; visible: window.detailType === "material" && !!window.detailItem && !!window.detailItem.text; text: window.detailItem ? (window.detailItem.text || "") : ""; readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; font.family: window.font.family; font.pixelSize: Theme.caption; color: Theme.secondary; background: Item { } padding: 0 }
                    TextArea { Layout.fillWidth: true; visible: window.detailType === "task" && !!window.detailItem && window.detailItem.failed && window.detailItem.failed.length > 0 && (!window.detailItem.failures || window.detailItem.failures.length === 0); text: window.detailItem && window.detailItem.failed ? window.detailItem.failed.join("\n") : ""; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.pixelSize: Theme.caption; color: Theme.error; background: Item { } padding: 0 }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: Theme.space8
                        visible: !!window.detailItem && !!window.detailItem.failures && window.detailItem.failures.length > 0
                        Repeater {
                            model: window.detailItem ? (window.detailItem.failures || []) : []
                            delegate: ColumnLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: Theme.space4
                                UiText { Layout.fillWidth: true; text: modelData.name; wrapMode: Text.WordWrap; font.pixelSize: Theme.secondarySize }
                                Caption { Layout.fillWidth: true; text: window.tr(modelData.key); wrapMode: Text.WordWrap; elide: Text.ElideNone; color: Theme.error }
                                Caption { Layout.fillWidth: true; text: modelData.detail; wrapMode: Text.WrapAnywhere; elide: Text.ElideNone }
                            }
                        }
                    }
                }
            }
            RowLayout {
                id: detailActions
                objectName: "detailActions"
                Layout.alignment: Qt.AlignRight; spacing: Theme.space8
                UiButton { visible: window.detailType === "material"; text: window.tr("gui.open_file"); primary: true; onClicked: controller.openFile(window.detailItem.path) }
                UiButton { visible: window.detailType === "task" && !!window.detailItem && ["failed", "partial_failed", "cancelled", "interrupted"].indexOf(window.detailItem.state) >= 0; text: window.tr("gui.retry_failed"); primary: true; enabled: !controller.busy; onClicked: { controller.retryTask(window.detailItem.id); detailDialog.close() } }
                UiButton { visible: window.detailType === "course"; text: window.tr("gui.associate_directory"); enabled: !controller.busy; onClicked: controller.associateDirectory(window.detailItem.id) }
                UiButton { visible: !!window.detailItem && !!(window.detailItem.path || window.detailItem.directory); text: window.tr(window.detailType === "material" || window.detailType === "resource" ? "gui.reveal_file" : "gui.open_folder"); onClicked: { if (window.detailType === "material" || window.detailType === "resource") controller.revealFile(window.detailItem.path); else controller.openDirectory(window.detailItem.directory) } }
                UiButton { id: detailCloseButton; objectName: "detailCloseButton"; text: window.tr("gui.close"); quiet: true; onClicked: detailDialog.close() }
            }
        }
        onOpened: detailCloseButton.forceActiveFocus()
        onClosed: window.detailItem = null
    }
    CompactDialog {
        id: addCourseDialog
        objectName: "addCourseDialog"
        title: window.tr("gui.add_course")
        contentItem: ColumnLayout {
            spacing: Theme.space12
            Caption { Layout.fillWidth: true; text: window.tr("gui.add_course_description"); wrapMode: Text.WordWrap; elide: Text.ElideNone }
            UiField { id: courseIdField; objectName: "courseIdField"; Layout.fillWidth: true; maximumLength: 12; invalid: text.length > 0 && (!acceptableInput || Number(text) <= 0); placeholderText: window.tr("gui.course_id_placeholder"); validator: RegularExpressionValidator { regularExpression: /[0-9]{1,12}/ } onAccepted: { if (acceptableInput && Number(text) > 0 && !controller.busy) { controller.addCourse(text); if (controller.noticeLevel !== "error") addCourseDialog.close() } } }
            Feedback { Layout.fillWidth: true; scope: "add_course" }
            RowLayout { Layout.alignment: Qt.AlignRight; spacing: Theme.space8
                UiButton { text: window.tr("gui.cancel"); quiet: true; onClicked: addCourseDialog.close() }
                UiButton { objectName: "addCourseSubmit"; text: window.tr("gui.add"); primary: true; enabled: courseIdField.acceptableInput && Number(courseIdField.text) > 0 && !controller.busy; onClicked: { controller.addCourse(courseIdField.text); if (controller.noticeLevel !== "error") addCourseDialog.close() } }
            }
        }
        onOpened: courseIdField.forceActiveFocus()
    }

    CompactDialog {
        id: closeDialog
        objectName: "closeDialog"
        title: window.tr("gui.close_running_title")
        contentItem: ColumnLayout {
            spacing: Theme.space20
            UiText { Layout.fillWidth: true; text: window.tr("gui.close_running_description"); font.pixelSize: Theme.secondarySize; color: Theme.secondary; wrapMode: Text.WordWrap }
            RowLayout { Layout.alignment: Qt.AlignRight; spacing: Theme.space8
                UiButton { objectName: "stayButton"; text: window.tr("gui.stay"); onClicked: closeDialog.close() }
                UiButton { objectName: "cancelAndQuitButton"; text: window.tr("gui.cancel_and_quit"); primary: true; onClicked: { controller.shutdown(); closeDialog.close() } }
            }
        }
    }
    CompactDialog {
        id: errorDialog
        objectName: "errorDialog"
        title: window.tr("gui.details")
        contentItem: ColumnLayout {
            spacing: Theme.space12
            ScrollView { Layout.fillWidth: true; Layout.preferredHeight: Math.min(240, window.height - 260); clip: true
                TextArea { text: controller.noticeDetail; readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; font.family: window.font.family; font.pixelSize: Theme.secondarySize; color: Theme.secondary; background: Item { } padding: 0 }
            }
            UiButton { Layout.alignment: Qt.AlignRight; text: window.tr("gui.close"); onClicked: errorDialog.close() }
        }
    }
}
