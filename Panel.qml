import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

Panel {
  id: root
  moduleName: "io.github.shubhendu-maharana.realme-buds-control"
  ipcTarget: root.moduleName
  manageIpc: false

  readonly property string pluginDir: decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, "")).replace(/\/$/, "")
  readonly property string helperPath: pluginDir + "/buds_ctl.py"

  readonly property color foreground: Commons.Color.popups.text
  readonly property color panelBackground: Commons.Color.popups.background
  readonly property color dim: Util.mix(foreground, panelBackground, 0.26)
  readonly property color frostAccent: Commons.Color.accent
  readonly property color accentInk: readableInk(frostAccent)
  readonly property color frostEdge: Util.alpha(foreground, 0.16)
  readonly property string fontFamily: Style.font.family
  readonly property bool showPercentage: setting("showPercentage", true) === true
  readonly property real openPanelIndicatorWidth: bar && !bar.vertical && barLabel !== ""
    ? Math.max(0, button.width - Style.space(8))
    : 0

  Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  property var buds: ({
    barVisible: false,
    found: true,
    address: "",
    name: "realme Buds Air 5",
    connected: false,
    rfcommReady: false,
    bluezBattery: null,
    firmware: "",
    codec: "",
    left: { battery: null, charging: false, wear: "unknown" },
    right: { battery: null, charging: false, wear: "unknown" },
    caseInfo: { battery: null, charging: false, lidOpen: false },
    ancMode: "off",
    lastAncSubmode: "anc_deep",
    eqPreset: 0,
    features: {
      wear_detection: false,
      game_mode: false,
      vocal_enhance: false,
      dual_connection: false,
      wind_reduction: false,
      bass_wave: false
    },
    finding: false,
    error: ""
  })

  property bool btBusy: false
  property string focusRow: "connect"
  property int focusOption: 0
  property bool cursorActive: false

  readonly property string barLabel: Model.formatBarLabel(buds, showPercentage)
  readonly property string panelIcon: buds.connected ? "󰥰" : "󰟎"
  readonly property string ancDisplayLabel: {
    var m = buds.ancMode
    if (m === "transparency") return strings.t("panel.anc.transparency")
    if (m === "anc_smart") return strings.t("panel.anc.on") + " · " + strings.t("panel.anc.smart")
    if (m === "anc_deep") return strings.t("panel.anc.on") + " · " + strings.t("panel.anc.deep")
    if (m === "anc_medium") return strings.t("panel.anc.on") + " · " + strings.t("panel.anc.medium")
    if (m === "anc_light") return strings.t("panel.anc.on") + " · " + strings.t("panel.anc.light")
    return strings.t("panel.anc.off")
  }
  readonly property string tooltipText: Model.formatTooltip(
    buds, buds.rfcommReady ? ancDisplayLabel : "", strings.t("panel.left"),
    strings.t("panel.right"), strings.t("panel.case")
  )
  readonly property bool anyInEar: buds.left.wear === "in_ear" || buds.right.wear === "in_ear"

  readonly property var featureItems: [
    { key: "game_mode", label: strings.t("panel.feature.game_mode") },
    { key: "wind_reduction", label: strings.t("panel.feature.wind_reduction") },
    { key: "wear_detection", label: strings.t("panel.feature.wear_detection") },
    { key: "vocal_enhance", label: strings.t("panel.feature.vocal_enhance") },
    { key: "dual_connection", label: strings.t("panel.feature.dual_connection") }
  ]

  function readableInk(fill) {
    var fillLuminance = Util.luminance(fill) + 0.05
    var textLuminance = Util.luminance(foreground) + 0.05
    var backgroundLuminance = Util.luminance(panelBackground) + 0.05
    var textContrast = Math.max(textLuminance / fillLuminance, fillLuminance / textLuminance)
    var backgroundContrast = Math.max(backgroundLuminance / fillLuminance, fillLuminance / backgroundLuminance)
    if (Math.max(textContrast, backgroundContrast) >= 4.5)
      return textContrast >= backgroundContrast ? foreground : Util.alpha(panelBackground, 1)
    return fillLuminance >= Math.sqrt(0.05 * 1.05) ? "#000000" : "#ffffff"
  }

  function sendCmd(args) {
    if (!helperPath || cmdProc.running) {
      if (!helperPath) return
      cmdQueue.push(args)
      return
    }
    cmdProc.command = ["/usr/bin/python3", helperPath, "cmd"].concat(args)
    cmdProc.running = true
  }

  property var cmdQueue: []

  Process {
    id: streamProc
    running: root.helperPath !== ""
    command: ["/usr/bin/python3", root.helperPath, "--stream"]
    stdout: SplitParser {
      onRead: function(line) {
        var parsed = Model.parseStateLine(line)
        if (parsed) {
          root.buds = parsed
          root.btBusy = false
        }
      }
    }
    onExited: streamRestart.restart()
  }

  Timer {
    id: streamRestart
    interval: 2500
    repeat: false
    onTriggered: if (root.helperPath !== "") streamProc.running = true
  }

  Process {
    id: cmdProc
    onExited: {
      if (root.cmdQueue.length > 0) {
        var next = root.cmdQueue.shift()
        cmdProc.command = ["/usr/bin/python3", root.helperPath, "cmd"].concat(next)
        cmdProc.running = true
      }
    }
  }

  Timer {
    id: btBusyTimeout
    interval: 8000
    repeat: false
    onTriggered: root.btBusy = false
  }

  function toggleBt() {
    btBusy = true
    btBusyTimeout.restart()
    sendCmd([buds.connected ? "bt_disconnect" : "bt_connect"])
  }

  function setAncTop(group) {
    if (group === "off") sendCmd(["anc", "off"])
    else if (group === "transparency") sendCmd(["anc", "transparency"])
    else sendCmd(["anc", buds.lastAncSubmode || "anc_deep"])
  }

  function setAncSub(mode) {
    sendCmd(["anc", mode])
  }

  function toggleFeature(name) {
    var cur = !!buds.features[name]
    sendCmd(["feature", name, cur ? "0" : "1"])
  }

  function toggleFind() {
    sendCmd(["find", buds.finding ? "0" : "1"])
  }

  function wearLabel(w) {
    if (w === "in_ear") return strings.t("panel.wear.in_ear")
    if (w === "out_of_ear") return strings.t("panel.wear.out_of_ear")
    if (w === "in_case" || w === "in_case_open") return strings.t("panel.wear.in_case")
    return strings.t("panel.wear.unknown")
  }

  function activateCursor() {
    if (focusRow === "connect") toggleBt()
    else if (focusRow === "find") toggleFind()
    else if (buds.features.hasOwnProperty(focusRow)) toggleFeature(focusRow)
  }

  onOpenedChanged: {
    if (opened) {
      cursorActive = false
      focusRow = "connect"
      sendCmd(["refresh"])
    }
  }

  IpcHandler {
    target: root.ipcTarget
    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.toggle() }
    function cycleAnc(): void { root.sendCmd(["cycle_anc"]) }
  }

  visible: buds.barVisible
  onVisibleChanged: if (!visible && opened) close()
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: !vertical && root.barLabel !== "" ? root.barLabel : strings.t("bar.buds")
    fontSize: Style.bar.iconFont
    textRotation: vertical ? 90 : 0
    fixedHeight: vertical ? Math.ceil(barTextMetrics.advanceWidth + Style.space(12)) : -1
    dimmed: !root.buds.connected
    tooltipText: root.tooltipText
    onPressed: function(b) {
      if (b === Qt.RightButton) {
        if (root.buds.connected && root.buds.rfcommReady) root.sendCmd(["cycle_anc"])
        else root.toggleBt()
      } else if (b === Qt.MiddleButton) {
        root.sendCmd(["refresh"])
      } else {
        root.toggle()
      }
    }
  }

  TextMetrics {
    id: barTextMetrics
    font.family: button.fontFamily
    font.pixelSize: button.fontSize
    text: button.text
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    padding: Style.space(10)
    borderSpec: Border.flat(Commons.Color.popups.border, 1)
    contentWidth: panel.fittedContentWidth(Style.space(400))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight, Style.space(490))

    content: PanelKeyCatcher {
      id: keyCatcher
      property bool keyboardNavigation: false
      implicitHeight: mainColumn.implicitHeight
      anchors.fill: parent

      function hoverRow(row) {
        if (keyboardNavigation) return
        root.cursorActive = true
        root.focusRow = row
      }

      function cursorRows() {
        var rows = [{ key: "connect", item: hero }]
        if (!controls.visible) return rows

        rows.push({ key: "noise_control", item: noiseOptions, optionGroup: true })
        if (ancOptions.visible) rows.push({ key: "anc_mode", item: ancOptions, optionGroup: true })
        rows.push({ key: "equalizer", item: eqOptions, optionGroup: true })
        rows.push({ key: "bass_wave", item: dynamicAudioToggle })
        for (var i = 0; i < featureRows.count; i++) {
          var feature = featureRows.itemAt(i)
          if (feature) rows.push({ key: feature.rowId, item: feature })
        }
        rows.push({ key: "find", item: findRow })
        return rows
      }

      function revealRow(item) {
        panelScroll.cancelFlick()
        var top = item.mapToItem(mainColumn, 0, 0).y
        var bottom = top + item.height
        var margin = Style.space(4)
        var y = Math.min(panelScroll.contentY, top - margin)
        y = Math.max(y, bottom + margin - panelScroll.height)
        panelScroll.contentY = Math.max(0, Math.min(y, panelScroll.contentHeight - panelScroll.height))
      }

      function moveCursor(dx, dy) {
        keyboardNavigation = true
        var rows = cursorRows()
        var index = rows.findIndex(function(row) { return row.key === root.focusRow })
        var nextIndex = Math.max(0, Math.min(rows.length - 1, index + dy))
        var next = rows[nextIndex]
        root.cursorActive = true
        if (next.key !== root.focusRow) {
          root.focusRow = next.key
          root.focusOption = next.optionGroup ? Math.max(0, next.item.selectedOptionIndex()) : 0
        }
        revealRow(next.item)
        if (dx !== 0 && next.optionGroup) {
          root.focusOption = Math.max(0, Math.min(next.item.options.length - 1, root.focusOption + dx))
        }
      }

      onMoveRequested: function(dx, dy) {
        moveCursor(dx, dy)
      }
      onActivateRequested: {
        if (!root.cursorActive) return
        var row = cursorRows().find(function(candidate) { return candidate.key === root.focusRow })
        if (!row) return
        if (row.optionGroup) {
          row.item.changed(row.item.optionValue(row.item.options[root.focusOption]))
        } else {
          root.activateCursor()
        }
      }
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Flickable {
        id: panelScroll
        anchors.fill: parent
        contentWidth: width
        contentHeight: mainColumn.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        flickableDirection: Flickable.VerticalFlick
        interactive: contentHeight > height

        HoverHandler { onPointChanged: keyCatcher.keyboardNavigation = false }
        WheelScroll { flickable: panelScroll; enabled: panelScroll.interactive }
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
      }

      Column {
        id: mainColumn
        parent: panelScroll.contentItem
        width: panelScroll.width - (panelScroll.interactive ? Style.space(10) : 0)
        spacing: Style.space(8)

        FrostedGroup {
          width: parent.width
          PanelHero {
            id: hero
            iconSize: Style.font.display
            iconOpacity: root.buds.connected ? 1.0 : 0.45
            foreground: root.foreground
            fontFamily: root.fontFamily
            title: root.buds.name || strings.t("panel.title")
            detail: root.buds.connected && root.buds.codec !== "" ? root.buds.codec : ""
            meta: {
              if (root.btBusy) return strings.t("panel.connecting")
              if (!root.buds.found) return strings.t("panel.notFound")
              if (!root.buds.connected) return strings.t("panel.disconnected")
              var parts = [strings.t("panel.connected")]
              if (root.buds.firmware !== "") parts.push("FW " + root.buds.firmware)
              return parts.join(" · ")
            }

            iconComponent: Component {
              Rectangle {
                implicitWidth: Style.space(38)
                implicitHeight: implicitWidth
                radius: Style.space(13)
                color: Util.alpha(root.frostAccent, 0.19)

                Text {
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: root.panelIcon
                  color: root.foreground
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.display
                }
              }
            }

            trailingControl: Component {
              ToggleSwitch {
                id: connSwitch
                checked: root.buds.connected
                busy: root.btBusy
                hasCursor: root.cursorActive && root.focusRow === "connect"
                foreground: checked ? root.frostAccent : root.foreground
                accent: root.frostAccent
                rounded: true
                Accessible.role: Accessible.CheckBox
                Accessible.name: checked ? strings.t("panel.disconnectHint") : strings.t("panel.connectHint")
                Accessible.checkable: true
                Accessible.checked: checked
                Accessible.onPressAction: if (!busy) root.toggleBt()
                onHovered: function(on) { if (on) keyCatcher.hoverRow("connect") }
                onToggled: root.toggleBt()

                PanelToolTip {
                  visible: connSwitch.containsMouse
                  text: root.buds.connected ? strings.t("panel.disconnectHint") : strings.t("panel.connectHint")
                  fontFamily: root.fontFamily
                }
              }
            }
          }
        }

        // Inline status / error notice (e.g., buds out of ear for ANC)
        BorderSurface {
          visible: root.buds.error !== ""
          width: parent.width
          implicitHeight: errText.implicitHeight + Style.space(10)
          radius: Style.cornerRadius
          color: Style.hoverFillFor(root.bar ? root.bar.urgent : Commons.Color.urgent, root.bar ? root.bar.urgent : Commons.Color.urgent)
          borderSpec: Border.controlSpec("normal", root.bar ? root.bar.urgent : Commons.Color.urgent, root.bar ? root.bar.urgent : Commons.Color.urgent)

          Text {
            id: errText
            textFormat: Text.PlainText
            anchors.fill: parent
            anchors.margins: Style.space(6)
            text: root.buds.error
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            wrapMode: Text.WordWrap
          }
        }

        FrostedGroup {
          width: parent.width

          RowLayout {
            width: parent.width
            spacing: Style.space(8)

            BatteryCard {
              Layout.fillWidth: true
              title: strings.t("panel.left")
              percent: root.buds.connected ? root.buds.left.battery : null
              charging: root.buds.connected && root.buds.left.charging
              subLabel: root.buds.connected ? root.wearLabel(root.buds.left.wear) : strings.t("panel.disconnected")
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            BatteryCard {
              Layout.fillWidth: true
              title: strings.t("panel.right")
              percent: root.buds.connected ? root.buds.right.battery : null
              charging: root.buds.connected && root.buds.right.charging
              subLabel: root.buds.connected ? root.wearLabel(root.buds.right.wear) : strings.t("panel.disconnected")
              foreground: root.foreground
              fontFamily: root.fontFamily
            }

            BatteryCard {
              Layout.fillWidth: true
              title: strings.t("panel.case")
              percent: root.buds.connected ? root.buds.caseInfo.battery : null
              charging: root.buds.connected && root.buds.caseInfo.charging
              subLabel: {
                if (!root.buds.connected) return strings.t("panel.disconnected")
                if (root.buds.caseInfo.battery !== null) {
                  return root.buds.caseInfo.charging ? strings.t("panel.charging") : "Ready"
                }
                return strings.t("panel.lidClosed")
              }
              foreground: root.foreground
              fontFamily: root.fontFamily
            }
          }

          Text {
            textFormat: Text.PlainText
            width: parent.width
            text: strings.t("panel.healthNote")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }
        }

        // ---------- Controls (shown when connected & RFCOMM ready) ----------
        Column {
          id: controls
          visible: root.buds.connected && root.buds.rfcommReady
          width: parent.width
          spacing: Style.space(8)

          // Noise Control
          FrostedGroup {
            width: parent.width

            FrostedHeading {
              text: strings.t("panel.anc")
            }

            KeyboardOptions {
              id: noiseOptions
              rowId: "noise_control"
              width: parent.width
              value: Model.topAncGroup(root.buds.ancMode)
              options: [
                { value: "off", label: strings.t("panel.anc.off") },
                { value: "anc", label: strings.t("panel.anc.on") },
                { value: "transparency", label: strings.t("panel.anc.transparency") }
              ]
              onChanged: function(v) { root.setAncTop(v) }
            }

            KeyboardOptions {
              id: ancOptions
              rowId: "anc_mode"
              visible: Model.topAncGroup(root.buds.ancMode) === "anc"
              width: parent.width
              value: root.buds.ancMode
              options: [
                { value: "anc_smart", label: strings.t("panel.anc.smart") },
                { value: "anc_deep", label: strings.t("panel.anc.deep") },
                { value: "anc_medium", label: strings.t("panel.anc.medium") },
                { value: "anc_light", label: strings.t("panel.anc.light") }
              ]
              onChanged: function(v) { root.setAncSub(v) }
            }
          }

          // Equalizer and Dynamic audio
          FrostedGroup {
            width: parent.width

            FrostedHeading {
              text: strings.t("panel.eq")
            }

            KeyboardOptions {
              id: eqOptions
              rowId: "equalizer"
              width: parent.width
              value: String(root.buds.eqPreset)
              options: [
                { value: "0", label: strings.t("panel.eq.0") },
                { value: "1", label: strings.t("panel.eq.1") },
                { value: "2", label: strings.t("panel.eq.2") },
                { value: "3", label: strings.t("panel.eq.3") }
              ]
              onChanged: function(v) { root.sendCmd(["eq", String(v)]) }
            }

            FeatureRow {
              id: dynamicAudioToggle
              width: parent.width
              rowId: "bass_wave"
              label: strings.t("panel.dynamicAudio")
              checked: root.buds.features.bass_wave
              hasCursor: root.cursorActive && root.focusRow === "bass_wave"
              foreground: root.foreground
              fontFamily: root.fontFamily
              onHovered: function(on) { if (on) keyCatcher.hoverRow("bass_wave") }
              onClicked: root.toggleFeature("bass_wave")
            }
          }

          // Feature Toggles
          FrostedGroup {
            width: parent.width
            spacing: Style.space(4)

            FrostedHeading {
              text: strings.t("panel.features")
            }

            Repeater {
              id: featureRows
              model: root.featureItems
              FeatureRow {
                required property var modelData
                width: parent.width
                rowId: modelData.key
                label: modelData.label
                checked: !!root.buds.features[modelData.key]
                hasCursor: root.cursorActive && root.focusRow === modelData.key
                foreground: root.foreground
                fontFamily: root.fontFamily
                onHovered: function(on) { if (on) keyCatcher.hoverRow(modelData.key) }
                onClicked: root.toggleFeature(modelData.key)
              }
            }
          }

          // Find My Earbuds
          CursorSurface {
            id: findRow
            width: parent.width
            implicitHeight: Style.space(42)
            hasCursor: root.cursorActive && root.focusRow === "find"
            foreground: root.foreground
            accent: root.frostAccent
            radius: Style.space(12)
            current: true
            Accessible.role: Accessible.Button
            Accessible.name: ringLabel.text
            Accessible.onPressAction: root.toggleFind()

            MouseArea {
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onEntered: keyCatcher.hoverRow("find")
              onClicked: root.toggleFind()
            }

            RowLayout {
              anchors.fill: parent
              anchors.leftMargin: Style.space(8)
              anchors.rightMargin: Style.space(8)
              spacing: Style.space(8)

              Text {
                textFormat: Text.PlainText
                text: root.buds.finding ? "󰂞" : "󰀨"
                color: root.buds.finding ? (root.bar ? root.bar.urgent : Commons.Color.urgent) : root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.icon
              }

              Text {
                textFormat: Text.PlainText
                Layout.fillWidth: true
                text: strings.t("panel.find") + (root.anyInEar ? " · " + strings.t("panel.find.inEarWarn") : "")
                color: root.foreground
                font.family: root.fontFamily
                font.pixelSize: Style.font.body
                elide: Text.ElideRight
              }

              Rectangle {
                implicitWidth: ringLabel.implicitWidth + Style.space(16)
                implicitHeight: ringLabel.implicitHeight + Style.space(10)
                radius: height / 2
                color: root.buds.finding ? Commons.Color.urgent : root.frostAccent

                Text {
                  id: ringLabel
                  anchors.centerIn: parent
                  textFormat: Text.PlainText
                  text: root.buds.finding ? strings.t("panel.find.stop") : strings.t("panel.find.ring")
                  color: root.readableInk(parent.color)
                  font.family: root.fontFamily
                  font.pixelSize: Style.font.caption
                  font.weight: Font.DemiBold
                }
              }
            }
          }
        }
      }
    }
  }

  component FrostedGroup: Rectangle {
    default property alias body: groupContent.data
    property alias spacing: groupContent.spacing
    readonly property int inset: Style.space(10)
    implicitHeight: groupContent.implicitHeight + inset * 2
    radius: Style.space(15)
    border.width: 1
    border.color: root.frostEdge
    gradient: Gradient {
      GradientStop { position: 0; color: Util.alpha(root.frostAccent, 0.22) }
      GradientStop { position: 1; color: Util.alpha(root.foreground, 0.05) }
    }

    Column {
      id: groupContent
      anchors.fill: parent
      anchors.margins: inset
      spacing: Style.space(8)
    }
  }

  component FrostedHeading: Text {
    textFormat: Text.PlainText
    width: parent.width
    color: root.foreground
    font.family: root.fontFamily
    font.pixelSize: Math.max(Style.font.body, Style.space(12))
    font.weight: Font.DemiBold
    elide: Text.ElideRight
  }

  component KeyboardOptions: Rectangle {
    id: group
    property string rowId: ""
    property string value: ""
    property var options: []
    signal changed(string value)

    function optionValue(option) { return option.value }
    function selectedOptionIndex() {
      return options.findIndex(function(option) { return option.value === group.value })
    }

    implicitHeight: Style.space(36)
    radius: Style.space(12)
    color: Util.alpha(root.panelBackground, 0.4)
    border.width: 1
    border.color: root.frostEdge

    RowLayout {
      anchors.fill: parent
      anchors.margins: Style.space(3)
      spacing: Style.space(2)

      Repeater {
        model: group.options

        AbstractButton {
          id: segment
          required property var modelData
          required property int index
          readonly property bool selected: group.value === modelData.value
          readonly property bool cursor: root.cursorActive && root.focusRow === group.rowId && root.focusOption === index
          Layout.fillWidth: true
          Layout.fillHeight: true
          Layout.preferredWidth: 1
          Layout.minimumWidth: 0
          hoverEnabled: true
          activeFocusOnTab: false
          text: modelData.label
          Accessible.role: Accessible.RadioButton
          Accessible.checkable: true
          Accessible.checked: selected
          onClicked: group.changed(modelData.value)

          HoverHandler { cursorShape: Qt.PointingHandCursor; blocking: false }

          background: Rectangle {
            radius: Style.space(9)
            color: segment.selected ? root.frostAccent
              : (segment.hovered || segment.cursor ? Util.alpha(root.frostAccent, 0.19) : "transparent")
            border.width: segment.cursor ? 1 : 0
            border.color: segment.selected ? root.accentInk : root.frostAccent
          }

          contentItem: Text {
            id: segmentLabel
            textFormat: Text.PlainText
            text: segment.text
            color: segment.selected ? root.accentInk : root.foreground
            font.family: root.fontFamily
            font.pixelSize: Math.max(Style.font.caption, Style.space(11))
            font.weight: Font.DemiBold
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
          }
        }
      }
    }
  }

  component BatteryCard: Item {
    id: card
    property string title: ""
    property var percent: null
    property bool charging: false
    property string subLabel: ""
    property color foreground: Commons.Color.foreground
    property string fontFamily: Style.font.family

    readonly property real fraction: percent !== null ? Math.max(0, Math.min(1, Number(percent) / 100)) : 0
    readonly property color barColor: {
      if (percent === null) return Qt.darker(foreground, 2.2)
      if (Number(percent) <= 20 && !charging) return root.bar ? root.bar.urgent : Commons.Color.urgent
      return root.frostAccent
    }

    implicitHeight: cardCol.implicitHeight
    implicitWidth: Style.space(100)

    Column {
      id: cardCol
      anchors.left: parent.left
      anchors.right: parent.right
      anchors.verticalCenter: parent.verticalCenter
      anchors.margins: Style.space(4)
      spacing: Style.space(5)

      RowLayout {
        width: parent.width
        spacing: Style.space(4)

        Text {
          textFormat: Text.PlainText
          Layout.fillWidth: true
          text: card.title
          color: root.dim
          font.family: card.fontFamily
          font.pixelSize: Style.font.caption
          font.bold: true
          elide: Text.ElideRight
        }

        Text {
          textFormat: Text.PlainText
          visible: card.charging
          text: "󱐋"
          color: card.foreground
          font.family: card.fontFamily
          font.pixelSize: Style.font.caption
        }
      }

      Text {
        textFormat: Text.PlainText
        text: card.percent !== null ? (Commons.I18n.formatNumber(card.percent) + "%") : "--"
        color: card.percent !== null ? card.foreground : root.dim
        font.family: card.fontFamily
        font.pixelSize: Style.font.title
        font.bold: true
      }

      Rectangle {
        width: parent.width
        height: Style.space(4)
        radius: height / 2
        color: Qt.rgba(card.foreground.r, card.foreground.g, card.foreground.b, 0.14)

        Rectangle {
          width: parent.width * card.fraction
          height: parent.height
          radius: parent.radius
          color: card.barColor

          Behavior on width {
            NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic }
          }
        }
      }

      Text {
        textFormat: Text.PlainText
        width: parent.width
        text: card.subLabel
        color: root.dim
        font.family: card.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }
  }

  component FeatureRow: CursorSurface {
    id: featRow
    property string rowId: ""
    property string label: ""
    property bool checked: false
    property color foreground: Commons.Color.foreground
    property string fontFamily: Style.font.family

    signal clicked()
    signal hovered(bool isHovered)

    implicitHeight: Style.space(34)
    radius: Style.space(9)
    accent: root.frostAccent
    Accessible.role: Accessible.CheckBox
    Accessible.name: label
    Accessible.checkable: true
    Accessible.checked: checked
    Accessible.onPressAction: clicked()

    MouseArea {
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onEntered: featRow.hovered(true)
      onExited: featRow.hovered(false)
      onClicked: featRow.clicked()
    }

    RowLayout {
      anchors.fill: parent
      anchors.leftMargin: Style.space(8)
      anchors.rightMargin: Style.space(6)
      spacing: Style.space(8)

      Text {
        textFormat: Text.PlainText
        Layout.fillWidth: true
        text: featRow.label
        color: featRow.foreground
        font.family: featRow.fontFamily
        font.pixelSize: Style.font.body
        elide: Text.ElideRight
      }

      ToggleSwitch {
        checked: featRow.checked
        interactive: false
        cursorRing: false
        trackHeight: 18
        foreground: featRow.checked ? root.frostAccent : featRow.foreground
        accent: root.frostAccent
        rounded: true
      }
    }
  }
}
