from __future__ import annotations

from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5 import sip
from PyQt5.QtCore import pyqtSignal as Signal
from PyQt5.QtCore import pyqtSlot as Slot

Qt = QtCore.Qt
QObject = QtCore.QObject
QTimer = QtCore.QTimer
QThread = QtCore.QThread
QPoint = QtCore.QPoint
QPointF = QtCore.QPointF
QRect = QtCore.QRect
QRectF = QtCore.QRectF
QSize = QtCore.QSize
QDate = QtCore.QDate
QUrl = QtCore.QUrl
QDateTime = QtCore.QDateTime

QColor = QtGui.QColor
QBrush = QtGui.QBrush
QPen = QtGui.QPen
QFont = QtGui.QFont
QFontDatabase = QtGui.QFontDatabase
QPixmap = QtGui.QPixmap
QPainter = QtGui.QPainter
QPainterPath = QtGui.QPainterPath
QLinearGradient = QtGui.QLinearGradient
QFontMetrics = QtGui.QFontMetrics
QIcon = QtGui.QIcon
QDesktopServices = QtGui.QDesktopServices
QKeySequence = QtGui.QKeySequence

QApplication = QtWidgets.QApplication
QGuiApplication = QtGui.QGuiApplication
QWidget = QtWidgets.QWidget
QDialog = QtWidgets.QDialog
QFrame = QtWidgets.QFrame
QLabel = QtWidgets.QLabel
QPushButton = QtWidgets.QPushButton
QToolButton = QtWidgets.QToolButton
QComboBox = QtWidgets.QComboBox
QLineEdit = QtWidgets.QLineEdit
QDateEdit = QtWidgets.QDateEdit
QSpinBox = QtWidgets.QSpinBox
QDoubleSpinBox = QtWidgets.QDoubleSpinBox
QCheckBox = QtWidgets.QCheckBox
QPlainTextEdit = QtWidgets.QPlainTextEdit
QTextBrowser = QtWidgets.QTextBrowser
QScrollArea = QtWidgets.QScrollArea
QListWidget = QtWidgets.QListWidget
QListWidgetItem = QtWidgets.QListWidgetItem
QTableWidget = QtWidgets.QTableWidget
QTableWidgetItem = QtWidgets.QTableWidgetItem
QHeaderView = QtWidgets.QHeaderView
QAbstractItemView = QtWidgets.QAbstractItemView
QMessageBox = QtWidgets.QMessageBox
QDialogButtonBox = QtWidgets.QDialogButtonBox
QVBoxLayout = QtWidgets.QVBoxLayout
QHBoxLayout = QtWidgets.QHBoxLayout
QGridLayout = QtWidgets.QGridLayout
QFormLayout = QtWidgets.QFormLayout
QSizePolicy = QtWidgets.QSizePolicy
QMenu = QtWidgets.QMenu
QToolTip = QtWidgets.QToolTip
QStyle = QtWidgets.QStyle
QSplitter = QtWidgets.QSplitter

QShortcut = QtWidgets.QShortcut

DIALOG_ACCEPTED = 1


def enable_high_dpi() -> str:
    try:
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    except Exception:                    # noqa: BLE001
        pass
    policy = "default"
    try:
        rounding = Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(rounding)
        policy = "PassThrough"
    except Exception:                    # noqa: BLE001 - Qt < 5.14 没这个枚举
        policy = "unavailable"
    return policy


UI_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Micro Hei",
)


def pick_ui_family() -> str:
    try:
        families = set(QFontDatabase().families())
    except Exception:                    # noqa: BLE001 - 没有字体库就退回默认
        return ""
    for name in UI_FONT_CANDIDATES:
        if name in families:
            return name
    return ""


def ui_font(pixel_size: int = 14, bold: bool = False) -> QFont:
    family = pick_ui_family()
    font = QFont(family) if family else QFont()
    font.setPixelSize(max(8, int(pixel_size)))
    font.setBold(bool(bold))
    try:
        font.setHintingPreference(QFont.PreferFullHinting)
    except Exception:                    # noqa: BLE001
        pass
    try:
        font.setStyleStrategy(QFont.PreferAntialias)
    except Exception:                    # noqa: BLE001
        pass
    return font


def exec_dialog(dialog) -> int:
    return int(dialog.exec_())


def exec_app(app) -> int:
    return int(app.exec_())


def exec_menu(menu, global_pos) -> None:
    menu.exec_(global_pos)


def is_deleted(widget) -> bool:
    if widget is None:
        return True
    return bool(sip.isdeleted(widget))


__all__ = [
    "DIALOG_ACCEPTED",
    "QAbstractItemView",
    "QApplication",
    "QBrush",
    "QCheckBox",
    "QColor",
    "QComboBox",
    "QDate",
    "QFontDatabase",
    "QGuiApplication",
    "enable_high_dpi",
    "QDesktopServices",
    "QUrl",
    "QDateTime",
    "QDateEdit",
    "QDialog",
    "QDialogButtonBox",
    "QDoubleSpinBox",
    "QFont",
    "QFontMetrics",
    "QFormLayout",
    "QFrame",
    "QGridLayout",
    "QHBoxLayout",
    "QHeaderView",
    "QIcon",
    "QKeySequence",
    "QLabel",
    "QLineEdit",
    "QLinearGradient",
    "QListWidget",
    "QListWidgetItem",
    "QMenu",
    "QMessageBox",
    "QObject",
    "QPainter",
    "QPainterPath",
    "QPen",
    "QPixmap",
    "QPlainTextEdit",
    "QPoint",
    "QPointF",
    "QRect",
    "QRectF",
    "QScrollArea",
    "QShortcut",
    "QSize",
    "QSizePolicy",
    "QSplitter",
    "QSpinBox",
    "QStyle",
    "QTableWidget",
    "QTableWidgetItem",
    "QTextBrowser",
    "QThread",
    "QTimer",
    "QToolButton",
    "QToolTip",
    "QVBoxLayout",
    "QWidget",
    "Qt",
    "Signal",
    "Slot",
    "exec_app",
    "exec_dialog",
    "exec_menu",
    "is_deleted",
]
