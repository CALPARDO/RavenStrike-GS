"""Qt widget styling shared by the console and its dialogs."""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPalette

ASSETS = Path(__file__).resolve().parent / "assets"


def icon(name):
    return QIcon(str(ASSETS / "icons" / f"{name}.svg"))


def zoom_controls(layout, change, subject):
    from PySide6.QtWidgets import QPushButton

    for text, title, step in (("−", "Zoom out", -1), ("+", "Zoom in", 1)):
        button = QPushButton(text)
        button.setObjectName("zoom")
        button.setAutoDefault(False)
        button.setAccessibleName(f"{subject} · {title}")
        button.setToolTip(title)
        button.clicked.connect(lambda checked=False, step=step: change(step))
        layout.addWidget(button)


def macos_icon():
    """Lay out the existing logo inside the macOS Dock icon canvas."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    logo = QSvgRenderer(str(ASSETS / "ravenstrike.svg"))
    if not logo.isValid():
        raise ValueError("Cannot load RavenStrike logo")
    canvas = QImage(1024, 1024, QImage.Format.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.GlobalColor.transparent)
    with QPainter(canvas) as painter:
        logo.render(painter, QRectF(100, 100, 824, 824))
    return canvas


def field_theme(app):
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    palette = app.style().standardPalette()
    for role, color in {
        "Window": "#eef2f6",
        "WindowText": "#152a40",
        "Text": "#152a40",
        "Base": "#ffffff",
        "Button": "#ffffff",
        "ButtonText": "#152a40",
        "Highlight": "#085427",
        "HighlightedText": "#ffffff",
        "PlaceholderText": "#586d74",
        "ToolTipBase": "#ffffff",
        "ToolTipText": "#152a40",
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    for role in ("Text", "WindowText", "ButtonText"):
        palette.setColor(
            QPalette.ColorGroup.Disabled, getattr(QPalette.ColorRole, role), QColor("#858e93")
        )
    app.setPalette(palette)
    app.setStyleSheet("""
        QWidget { color: #152a40; }
        QListWidget#hardwareNav { background: #eef2f6; border: none; padding: 6px; border-radius: 8px; }
        QListWidget#hardwareNav::item { padding: 9px 12px; border-radius: 5px; color: #243b50; }
        QListWidget#hardwareNav::item:hover { background: #dfebe4; }
        QListWidget#hardwareNav::item:selected { color: white; background: #085427; }
        QMainWindow, QScrollArea, QWidget#workspace { background: #eef2f6; }
        QFrame#header, QFrame#card, QFrame#footer, QTabWidget::pane { background: white; }
        QFrame#header { background: #10243b; border-bottom: 2px solid #3ac644; }
        QWidget#workspaceSwitch { background: #07192d; border-radius: 6px; }
        QPushButton#workspaceButton { background: transparent; color: #c1d0e1; border: 1px solid transparent; padding: 6px 17px; border-radius: 5px; }
        QPushButton#workspaceButton:checked { background: #085427; color: white; }
        QPushButton#workspaceButton:disabled { color: #8e9fa6; }
        QLabel#headerText { color: #d4e8e7; font-weight: 550; }
        QLabel#meter, QLabel#clock { font-family: monospace; font-weight: 650; }
        QLabel#phase { color: #085427; font-size: 15px; font-weight: 650; padding-bottom: 4px; }
        QLabel#reviewHeading { color: #193640; font-size: 24px; font-weight: 700; }
        QLabel#reviewSubtitle { color: #445c65; font-size: 15px; }
        QFrame#scrim { background: rgba(21, 40, 49, 76); }
        QDialog { background: #fcfdfd; }
        QLabel#reviewNotice { background: #f8f3e7; color: #675022; padding: 15px; border-radius: 6px; }
        QPushButton#reviewAction { background: #fff3d7; color: #70490c; border: 1px solid #d0ac64; padding: 9px; }
        QPushButton#reviewAction:hover { background: #f8e6bb; }
        QWidget[pending="true"] { background-color: #fff3da; }
        QSplitter::handle { background: transparent; }
        QSplitter::handle:hover { background: #9bcacb; }
        QMenuBar { background: white; padding: 2px 7px; }
        QMenuBar::item { padding: 3px 8px; border-radius: 4px; }
        QMenuBar::item:selected { background: #e4eff4; }
        QMenu { background: white; border: 1px solid #c6d3df; padding: 4px; }
        QMenu::item { padding: 6px 24px; border-radius: 4px; }
        QMenu::separator { height: 1px; background: #dfe7ed; margin: 4px 8px; }
        QToolTip { background: #10243b; color: white; padding: 5px; border: 0; }
        QMenu::item:disabled, QMenu::item:disabled:selected, QMenuBar::item:disabled { color: #858e93; background: transparent; }
        QMenu::item:enabled:selected { background-color: #e0f2e6; color: #085427; }
        QFrame#footer { border-top: 1px solid #d3dee8; }
        QFrame#footer QToolButton { background: transparent; border: 1px solid transparent;
            border-left-color: #d9e3ea; color: #26445e; font-size: 12px; font-weight: 600;
            padding: 3px 7px; }
        QFrame#footer QToolButton#latestEvent { color: #51657b; border-left-color: transparent; font-weight: 450; }
        QFrame#footer QToolButton#traffic { color: #085427; }
        QFrame#footer QToolButton#clock, QFrame#footer QToolButton#elapsed { font-family: monospace; }
        QFrame#footer QToolButton:hover { background: #e4eff4; border-radius: 4px; }
        QFrame#footer QToolButton:focus { border: 1px solid #21813e; }
        QFrame#card, QTabWidget::pane { border: 1px solid #d3dee8; border-radius: 7px; }
        QLabel#brand { font-size: 21px; font-weight: 700; color: #f3fbfb; }
        QLabel#planKey, QLabel#trackKey { font-weight: 650; padding: 2px 6px; }
        QLabel#planKey { color: #344fa9; } QLabel#trackKey { color: #085427; }
        QLabel#obstacleKey { color: #895510; font-weight: 650; padding: 2px 6px; }
        QWidget#layerSwitch { background: #edf2f7; border: 1px solid #d8e1eb; border-radius: 6px; }
        QPushButton#layerButton { background: transparent; color: #49616a; border: none; padding: 4px 10px; border-radius: 4px; }
        QPushButton#layerButton:checked { background: #204665; color: white; }
        QPushButton#layerButton:focus { border: 1px solid #549e97; }
        QPushButton#mapTool { background: transparent; border: 1px solid transparent; color: #355565; padding: 4px 7px; }
        QPushButton#mapTool:hover { background: #e4edee; color: #173f49; }
        QPushButton#mapTool:disabled { color: #869699; }
        QPushButton#targetAction { border-color: #085427; color: #085427; background: #edf7f4; }
        QPushButton#targetAction:disabled { color: #778789; background: #f2f4f4; border-color: #d6dfe0; }
        QLabel#section { color: #34506a; font-weight: 700; padding-top: 8px; margin-top: 4px; border-top: 1px solid #dfe7ef; }
        QLabel#summary { background: #eff5fa; color: #304d68; border-radius: 6px; padding: 8px; }
        QLabel#angle { color: #38516a; background: #eff5fa; padding: 4px 8px; border-radius: 4px; font-weight: 600; }
        QFrame#empty { background: #f7fafc; border: 1px dashed #c7d6e3; border-radius: 7px; }
        QPushButton#zoom { padding: 1px 7px; font-size: 16px; }
        QPushButton#testAction { margin: 3px 6px; padding: 3px 10px; color: #085427; border-color: #bed8d6; }
        QPushButton#testAction:disabled { color: #7a8996; border-color: #d9e1e9; }
        QLabel#closed { background: #e4eceb; color: #445f5d; border-radius: 9px; padding: 3px 9px; }
        QToolButton#healthToggle { background: white; color: #1d3854; border: 1px solid #b6c6d6; border-radius: 5px; padding: 4px 8px; }
        QToolButton#healthToggle:checked { background: #e0f2e6; border-color: #41847d; }
        QWidget#modemForm { background: white; }
        QWidget#modemForm QSpinBox { background: white; border: 1px solid #b6c6d6; border-radius: 4px; padding: 4px; }
        QWidget#modemForm QSpinBox:focus { border-color: #085427; }
        QFrame#telemetry { background: #fff; border: 1px solid #d3dfe0; border-radius: 5px; }
        QPlainTextEdit#timeline { background: #f7f9fa; border: 0; border-left: 2px solid #b6cbce; border-radius: 0; padding-left: 7px; }
        QFrame#rule { color: #c6d2d4; max-height: 16px; }
        QLabel#heading { font-size: 18px; font-weight: 700; }
        QLabel#muted, QLabel#field { color: #51657b; }
        QLabel#field { font-weight: 600; }
        QPushButton#link { border-radius: 6px; border: 1px solid transparent; padding: 7px 12px; font-weight: 600; }
        QLabel#evidence { background: #eef2f6; border: 1px solid #dce5e6; border-radius: 4px; color: #50686e; }
        QLineEdit, QComboBox, QPlainTextEdit { background: white; border: 1px solid #b6c6d6; border-radius: 4px; padding: 5px; }
        QPushButton { background: white; color: #1d3854; border: 1px solid #b6c6d6; border-radius: 5px; padding: 6px 10px; font-weight: 600; }
        QPushButton:hover { background: #eaf6ed; border-color: #79ac85; }
        QPushButton:pressed { background: #d3ebda; }
        QPushButton#workspaceButton:hover:!checked { background: #203e5b; color: white; }
        QPushButton#targetAction:hover:enabled { background: #d6efdc; }
        QPushButton#layerButton:hover:!checked { background: #dce6ee; }
        QPushButton#workspaceButton:focus, QPushButton#mapTool:focus, QPushButton#testAction:focus, QToolButton:focus { border: 1px solid #21813e; }
        QPushButton#primary { background: #085427; color: white; border-color: #085427; }
        QPushButton#primary:hover { background: #063d1d; }
        QToolButton#stopMenu { border-radius: 5px; padding: 5px 8px; background: #a2312c; color: white; border: 1px solid #bd5149; padding-right: 22px; }
        QPushButton#stopSimulation { background: #a2312c; color: white; border-color: #bd5149; }
        QPushButton#stopSimulation:hover { background: #8c2623; }
        QPushButton#stopSimulation:disabled { background: #efe9e8; color: #786c6b; border-color: #d4c8c8; }
        QToolButton#stopMenu:hover { background: #8c2623; }
        QToolButton#stopMenu:disabled { background: #46585e; color: #c6d0d3; border-color: #647378; }
        QPushButton#abort { color: #9a332c; background: #fff6f3; border-color: #d6a198; }
        QPushButton:disabled, QPushButton#primary:disabled, QPushButton#abort:disabled { background: #f3f5f5; color: #738489; border-color: #dce3e4; }
        QLineEdit:focus, QComboBox:focus, QPushButton:focus, QTableWidget:focus { border: 1px solid #085427; }
        QTabBar::tab:hover { background: #e1eaf1; }
        QTabBar::tab { padding: 9px 15px; font-weight: 600; color: #425a71; border-bottom: 3px solid transparent; }
        QTabBar::tab:selected { background: white; border-top-left-radius: 7px; border-top-right-radius: 7px; color: #085427; border-bottom-color: #085427; font-weight: 650; }
        QTreeWidget, QTableWidget { selection-background-color: #d6efdc; selection-color: #123842; background: white; alternate-background-color: #f5f8fb; border: 0; }
        QToolButton#subsystemGroup { border: 0; background: transparent; color: #23454e; font-weight: 600; }
        QToolButton#subsystemGroup:hover, QToolButton#subsystemGroup:focus { background: #e4efec; }
        QGraphicsView { border: 1px solid #d3dee8; background: #fafcfe; }
        QSlider::groove:horizontal { height: 6px; background: #dbe4ed; border-radius: 3px; }
        QSlider::sub-page:horizontal { background: #085427; border-radius: 3px; }
        QSlider::handle:horizontal { width: 14px; margin: -5px 0; background: #085427; border: 1px solid white; border-radius: 8px; }
        QSlider::handle:horizontal:focus { border-color: #10243b; }
        QTreeWidget::item { min-height: 31px; }
        QHeaderView::section { background: #eef2f6; padding: 6px; color: #495f65; border: 0; font-weight: 600; }
    """)
    if sys.platform == "darwin":
        from PySide6.QtGui import QPixmap

        app.setWindowIcon(QIcon(QPixmap.fromImage(macos_icon())))
    else:
        app.setWindowIcon(QIcon(str(ASSETS / "ravenstrike.svg")))
