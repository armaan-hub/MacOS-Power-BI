pragma Singleton
import QtQuick

// The QML copy of the light theme tokens in analytics_studio/app_theme.py (LIGHT_TOKENS). Keep the values equal:
// tests/test_ux1_theme_contrast.py checks that they match.
QtObject {
    // Type scale for the Report and Model chrome (UX4.5, UI-024): body 12 px like Power BI's Segoe UI panes
    // (from docs, not measured), small and secondary text 11 px, and nothing smaller anywhere in the chrome.
    readonly property int bodySize: 12
    readonly property int smallSize: 11
    // One size for the Filters, Visualizations and Data pane headers (UX2.5, UI-024).
    readonly property int paneHeaderSize: 12
    readonly property color text: "#252423"
    readonly property color textSecondary: "#4f4d4b"
    readonly property color tealText: "#0c5a52"
}
