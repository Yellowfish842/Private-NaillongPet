"""课表模块使用的 PyQt5 控件统一导出。"""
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
QFileDialog = QtWidgets.QFileDialog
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

DIALOG_ACCEPTED = 1     # QDialog::Accepted，两个绑定都是这个值


# ----------------------------------------------------------------------
# 高分屏：Windows 125% / 150% 缩放时不要"放大一倍的位图"
# ----------------------------------------------------------------------
def enable_high_dpi() -> str:
    """在 **QApplication 之前**调用：让 Qt 按真实缩放比渲染，而不是先画 100% 再被系统拉伸。

    Windows 设成 125% 时，Qt 默认的取整策略会把比例四舍五入成 1.0，
    窗口按 100% 画完交给 DWM 放大 1.25 倍——整屏文字都会糊。
    PassThrough 保留 1.25，字体按真实像素渲染，边缘才干净。

    返回实际生效的策略名（给日志/自检看）。
    """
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


# ----------------------------------------------------------------------
# 界面字体：默认字体是 SimSun（宋体）时，小字号在屏幕上又细又糊
# ----------------------------------------------------------------------
# 优先级从高到低：Windows 的 UI 变体（有 ClearType 微调）→ 普通雅黑 → macOS → Linux
UI_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Micro Hei",
)


def pick_ui_family() -> str:
    """挑一个本机确实装了的界面字体；都没有就返回空串（用系统默认）。"""
    try:
        families = set(QFontDatabase().families())
    except Exception:                    # noqa: BLE001 - 没有字体库就退回默认
        return ""
    for name in UI_FONT_CANDIDATES:
        if name in families:
            return name
    return ""


def ui_font(pixel_size: int = 14, bold: bool = False) -> QFont:
    """按**整数像素**造界面字体：整数尺寸 + 全像素 hinting，比 9pt 宋体清楚得多。"""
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
    """面板可能在别的槽里被销毁，访问前先确认对象还活着。"""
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
    "QFileDialog",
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
