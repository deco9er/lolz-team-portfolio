from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
)


def button(title, action, primary=False):
    widget = QPushButton(title)
    widget.clicked.connect(action)
    if primary:
        widget.setProperty("primary", True)
    return widget


def table(labels):
    widget = QTableWidget(0, len(labels))
    widget.setHorizontalHeaderLabels(labels)
    widget.verticalHeader().hide()
    widget.setAlternatingRowColors(True)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return widget


def put(widget, index, values):
    if index == widget.rowCount():
        widget.insertRow(index)
    for col, value in enumerate(values):
        item = QTableWidgetItem(str(value) if value is not None else "")
        item.setToolTip(item.text())
        widget.setItem(index, col, item)


def apply_theme(app):
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyle("Fusion")
    palette = QPalette()
    role = QPalette.ColorRole
    colors = {
        role.Window: "#151d26",
        role.WindowText: "#e6edf3",
        role.Base: "#101820",
        role.AlternateBase: "#192531",
        role.Text: "#e6edf3",
        role.PlaceholderText: "#a6b5c3",
        role.Button: "#263543",
        role.ButtonText: "#e6edf3",
        role.Highlight: "#275a67",
        role.HighlightedText: "#ffffff",
        role.ToolTipBase: "#263543",
        role.ToolTipText: "#ffffff",
        role.Link: "#7dddc9",
        role.Accent: "#76d9c4",
        role.Light: "#596b7a",
        role.Midlight: "#3d5061",
        role.Mid: "#334352",
        role.Dark: "#18212b",
        role.Shadow: "#0c1118",
    }
    for color_role, color in colors.items():
        palette.setColor(color_role, QColor(color))
    for color_role in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, color_role, QColor("#94a3b0"))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


STYLE = """
QWidget {font: 10pt 'Segoe UI';}
QLabel#title {font: 600 20pt 'Segoe UI'; color: #a0e8d9;}
QPushButton {background: #263543; border: 1px solid #465968; padding: 6px 12px; border-radius: 5px;}
QPushButton:hover, QTabBar::tab:hover {background: #334858;}
QPushButton[primary=true], QTabBar::tab:selected {background: #76d9c4; color: #102721;}
QPushButton[primary=true]:hover {background: #9cebd9;}
QPushButton:pressed {background: #385868;}
QPushButton:disabled {background: #202b36; color: #94a3b0; border-color: #344351;}
QLineEdit, QTextEdit, QComboBox {background: #101820; border: 1px solid #465968; padding: 5px; border-radius: 4px;}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QPushButton:focus {border: 1px solid #76d9c4;}
QTableWidget {gridline-color: #2c3946; border: 1px solid #394b59;}
QHeaderView::section {background: #263543; color: #d7e5ed; border: none; padding: 6px; font-weight: 600;}
QTabWidget::pane {border: 1px solid #394b59;}
QTabBar::tab {background: #253441; padding: 7px 16px;}
QToolTip {background: #263543; color: #ffffff; border: 1px solid #586b79;}
"""
