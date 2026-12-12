"""Light and dark themes for the whole app, remembered between runs."""
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

DARK = {
    QPalette.Window: "#262626", QPalette.WindowText: "#e6e6e6",
    QPalette.Base: "#191919", QPalette.AlternateBase: "#262626",
    QPalette.Text: "#e6e6e6", QPalette.Button: "#333333",
    QPalette.ButtonText: "#e6e6e6", QPalette.BrightText: "#ffffff",
    QPalette.Highlight: "#257de0", QPalette.HighlightedText: "#ffffff",
    QPalette.ToolTipBase: "#333333", QPalette.ToolTipText: "#e6e6e6",
    QPalette.PlaceholderText: "#8a8a8a", QPalette.Mid: "#474747",
    QPalette.Midlight: "#3a3a3a", QPalette.Dark: "#151515",
    QPalette.Light: "#4a4a4a", QPalette.Link: "#5aa0f0",
}

# White-dominant, like macOS light appearance: white surfaces, hairline gray
# borders, near-black text, blue accent.
LIGHT = {
    QPalette.Window: "#ffffff", QPalette.WindowText: "#1d1d1f",
    QPalette.Base: "#ffffff", QPalette.AlternateBase: "#f5f5f7",
    QPalette.Text: "#1d1d1f", QPalette.Button: "#ffffff",
    QPalette.ButtonText: "#1d1d1f", QPalette.BrightText: "#000000",
    QPalette.Highlight: "#257de0", QPalette.HighlightedText: "#ffffff",
    QPalette.ToolTipBase: "#ffffff", QPalette.ToolTipText: "#1d1d1f",
    QPalette.PlaceholderText: "#a1a1a6", QPalette.Mid: "#d2d2d7",
    QPalette.Midlight: "#e8e8ed", QPalette.Dark: "#c7c7cc",
    QPalette.Light: "#ffffff", QPalette.Shadow: "#d2d2d7", QPalette.Link: "#0066cc",
}


def settings():
    return QSettings("TrafficCounter", "TrafficCounter")


def saved_is_dark():
    return settings().value("theme", "light") == "dark"


def is_dark():
    return QApplication.instance().property("dark_theme") is True


def apply(dark, remember=True):
    app = QApplication.instance()
    app.setStyle("Fusion")  # same look on every OS, and it follows the palette fully
    palette = app.style().standardPalette()
    for role, color in (DARK if dark else LIGHT).items():
        palette.setColor(role, QColor(color))
    disabled = "#6e6e6e" if dark else "#b0b0b5"
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        palette.setColor(QPalette.Disabled, role, QColor(disabled))
    app.setPalette(palette)
    # Style sheets resolve palette(...) colors once; set them again to pick up the new palette.
    for widget in app.allWidgets():
        if widget.styleSheet():
            widget.setStyleSheet(widget.styleSheet())
    app.setProperty("dark_theme", dark)
    if remember:
        settings().setValue("theme", "dark" if dark else "light")
