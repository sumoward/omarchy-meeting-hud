pragma Singleton
import QtQuick

// Plugin-local fallback registry: serviceFor() can return null permanently
// on Omarchy 4.6.1 (crmne/omastats#55), so Service.qml registers itself here
// and BarWidget.qml falls back to it when serviceFor() never resolves.
QtObject {
    property var service: null
}
