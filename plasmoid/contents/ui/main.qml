import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents3
import org.kde.plasma.plasma5support as Plasma5Support
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root

    readonly property string sensorCmd: "/usr/bin/python3 /home/moonlight/Projects/suhu-monitor/sensor_reader.py --json"
    readonly property string launchAppCmd: "/usr/bin/python3 /home/moonlight/Projects/suhu-monitor/suhu_app.py >/dev/null 2>&1 &"

    property real cpuTemp: 0.0
    property real gpuTemp: 0.0
    property real cpuUtil: 0.0
    property real gpuUtil: 0.0
    property real displayWatts: 0.0
    property real ramUsedGb: 0.0
    property real ramTotalGb: 0.0
    property real ramPercent: 0.0
    property real vramUsedGb: 0.0
    property real vramTotalGb: 0.0
    property real swapUsedGb: 0.0
    property real swapTotalGb: 0.0
    property real zramUsedGb: 0.0
    property real zramTotalGb: 0.0
    property real zramPhysGb: 0.0
    property string overallStatus: "normal"
    property string lastUpdated: "--:--:--"
    property var sensorList: []

    switchWidth: Kirigami.Units.gridUnit * 12
    switchHeight: Kirigami.Units.gridUnit * 10

    Plasmoid.backgroundHints: PlasmaCore.Types.DefaultBackground | PlasmaCore.Types.ConfigurableBackground
    Plasmoid.icon: "ksysguardd"

    toolTipMainText: "Pemantau Sistem, Suhu & Memori"
    toolTipSubText: {
        if (sensorList.length === 0) {
            return "Membaca sensor..."
        }
        return "CPU " + cpuUtil.toFixed(0) + "% (" + cpuTemp.toFixed(1) + "°C)  |  " +
               "GPU " + gpuUtil.toFixed(0) + "% (" + gpuTemp.toFixed(1) + "°C)  |  " +
               "Daya " + displayWatts.toFixed(1) + " W  |  " +
               "RAM " + ramUsedGb.toFixed(1) + "/" + ramTotalGb.toFixed(1) + " GB"
    }

    function statusColor(status) {
        if (status === "hot") return "#ef4444"
        if (status === "warm") return "#f59e0b"
        return "#10b981"
    }

    function parseSensorJson(raw) {
        try {
            var obj = JSON.parse(raw)
            root.cpuTemp = obj.cpu_temp !== null ? Number(obj.cpu_temp) : 0.0
            root.gpuTemp = obj.gpu_temp !== null ? Number(obj.gpu_temp) : 0.0
            root.overallStatus = obj.overall_status || "normal"
            root.lastUpdated = obj.time_str || "--:--:--"
            root.sensorList = obj.sensors || []
            if (obj.cpu) {
                root.cpuUtil = Number(obj.cpu.percent || 0)
            }
            if (obj.gpu) {
                root.gpuUtil = Number(obj.gpu.busy_percent || 0)
                root.vramUsedGb = Number(obj.gpu.vram_used_gb || 0)
                root.vramTotalGb = Number(obj.gpu.vram_total_gb || 0)
            }
            if (obj.power) {
                root.displayWatts = Number(obj.power.display_watts || 0)
            }
            if (obj.memory) {
                root.ramUsedGb = Number(obj.memory.used_gb || 0)
                root.ramTotalGb = Number(obj.memory.total_gb || 0)
                root.ramPercent = Number(obj.memory.percent || 0)
                root.swapUsedGb = Number(obj.memory.swapfile_used_gb || 0)
                root.swapTotalGb = Number(obj.memory.swapfile_total_gb || 0)
                root.zramUsedGb = Number(obj.memory.zram_used_gb || 0)
                root.zramTotalGb = Number(obj.memory.zram_total_gb || 0)
                root.zramPhysGb = Number(obj.memory.zram_phys_ram_gb || 0)
            }
        } catch (e) {
            console.warn("Gagal membaca JSON sistem:", e)
        }
    }

    Plasma5Support.DataSource {
        id: execSource
        engine: "executable"
        connectedSources: []

        onNewData: function(sourceName, data) {
            var stdout = data["stdout"] || ""
            disconnectSource(sourceName)
            if (sourceName === root.sensorCmd && stdout.trim().length > 0) {
                root.parseSensorJson(stdout)
            }
        }

        function run(cmd) {
            connectSource(cmd)
        }
    }

    Timer {
        id: pollTimer
        interval: 2000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: execSource.run(root.sensorCmd)
    }

    compactRepresentation: MouseArea {
        id: compactRoot
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton

        readonly property bool verticalPanel: Plasmoid.formFactor === PlasmaCore.Types.Vertical

        Layout.minimumWidth: verticalPanel ? Kirigami.Units.gridUnit * 2 : compactRow.implicitWidth + Kirigami.Units.smallSpacing * 4
        Layout.preferredWidth: Layout.minimumWidth
        Layout.minimumHeight: Kirigami.Units.gridUnit * 1.4

        onClicked: root.expanded = !root.expanded

        RowLayout {
            id: compactRow
            anchors.centerIn: parent
            spacing: Kirigami.Units.smallSpacing * 1.5

            Rectangle {
                width: 9
                height: 9
                radius: 5
                color: root.statusColor(root.overallStatus)
                Layout.alignment: Qt.AlignVCenter
            }

            PlasmaComponents3.Label {
                text: compactRoot.verticalPanel
                    ? Math.round(root.cpuTemp) + "°"
                    : "CPU " + root.cpuTemp.toFixed(0) + "°C · GPU " + root.gpuTemp.toFixed(0) + "°C · " + root.displayWatts.toFixed(0) + "W"
                font.bold: true
                font.pixelSize: compactRoot.verticalPanel ? 11 : 13
                Layout.alignment: Qt.AlignVCenter
            }
        }
    }

    fullRepresentation: Item {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 22
        Layout.preferredWidth: Kirigami.Units.gridUnit * 24
        Layout.minimumHeight: Kirigami.Units.gridUnit * 25
        Layout.preferredHeight: Kirigami.Units.gridUnit * 27

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: Kirigami.Units.largeSpacing
            spacing: Kirigami.Units.smallSpacing * 1.5

            RowLayout {
                Layout.fillWidth: true
                spacing: Kirigami.Units.smallSpacing

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2

                    Kirigami.Heading {
                        level: 3
                        text: "Sistem & Suhu"
                    }

                    PlasmaComponents3.Label {
                        text: "Diperbarui " + root.lastUpdated
                        opacity: 0.72
                        font.pixelSize: 11
                    }
                }

                PlasmaComponents3.Button {
                    icon.name: "utilities-system-monitor"
                    text: "Buka Aplikasi Lengkap"
                    onClicked: {
                        execSource.run(root.launchAppCmd)
                        root.expanded = false
                    }
                }
            }

            // Ringkasan Utilitas, Daya & Memori di atas daftar Suhu
            GridLayout {
                Layout.fillWidth: true
                columns: 2
                rowSpacing: 6
                columnSpacing: 6

                Repeater {
                    model: [
                        { label: "CPU / GPU", val: root.cpuUtil.toFixed(0) + "%  ·  " + root.gpuUtil.toFixed(0) + "%" },
                        { label: "Daya", val: root.displayWatts.toFixed(1) + " W" },
                        { label: "RAM / VRAM", val: root.ramUsedGb.toFixed(1) + "G · " + root.vramUsedGb.toFixed(1) + "/" + root.vramTotalGb.toFixed(0) + "G" },
                        { label: "Swap / ZRAM", val: root.swapUsedGb.toFixed(1) + "G · " + root.zramUsedGb.toFixed(1) + "G (" + root.zramPhysGb.toFixed(1) + "G)" }
                    ]

                    delegate: Rectangle {
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: 40
                        radius: 6
                        color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.06)
                        border.width: 1
                        border.color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.b, Kirigami.Theme.textColor.b, 0.10)

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 5
                            spacing: 1

                            PlasmaComponents3.Label {
                                text: modelData.label
                                opacity: 0.7
                                font.pixelSize: 10
                            }

                            PlasmaComponents3.Label {
                                text: modelData.val
                                font.bold: true
                                font.pixelSize: 12
                            }
                        }
                    }
                }
            }

            Rectangle {
                Layout.fillWidth: true
                height: 1
                color: Kirigami.Theme.textColor
                opacity: 0.15
            }

            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: Kirigami.Units.smallSpacing * 1.2

                Repeater {
                    model: root.sensorList

                    delegate: Rectangle {
                        required property var modelData

                        Layout.fillWidth: true
                        implicitHeight: cardCol.implicitHeight + Kirigami.Units.smallSpacing * 2.5
                        radius: 8
                        color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.06)
                        border.width: 1
                        border.color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.10)

                        ColumnLayout {
                            id: cardCol
                            anchors.fill: parent
                            anchors.margins: Kirigami.Units.smallSpacing * 1.3
                            spacing: 3

                            RowLayout {
                                Layout.fillWidth: true

                                PlasmaComponents3.Label {
                                    text: modelData.name
                                    font.bold: true
                                    Layout.fillWidth: true
                                    elide: Text.ElideRight
                                }

                                PlasmaComponents3.Label {
                                    text: Number(modelData.temp_c).toFixed(1) + "°C"
                                    font.bold: true
                                    font.pixelSize: 14
                                    color: root.statusColor(modelData.status)
                                }
                            }

                            PlasmaComponents3.Label {
                                text: modelData.subtitle || ""
                                opacity: 0.72
                                font.pixelSize: 10
                                Layout.fillWidth: true
                                elide: Text.ElideRight
                            }

                            Rectangle {
                                Layout.fillWidth: true
                                height: 4
                                radius: 2
                                color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.14)

                                Rectangle {
                                    width: {
                                        var ratio = Math.max(0.05, Math.min(1.0, Number(modelData.temp_c) / 100.0))
                                        return parent.width * ratio
                                    }
                                    height: parent.height
                                    radius: 2
                                    color: root.statusColor(modelData.status)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
