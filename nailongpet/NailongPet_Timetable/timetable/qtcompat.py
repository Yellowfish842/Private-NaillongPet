"""Qt 绑定自动识别：优先 PyQt5，退到 PySide6。

项目主体是 PyQt5，但把面板拷到别的项目（或者哪天整个仓库换绑 PySide6）时，
只需要改这一个文件。面板 / 对话框 / 绘图全部通过这里拿 Qt 的名字。
"""
from __future__ import annotations

try:  # 主路径：项目现有依赖
    from PyQt5 import QtCore, QtGui, QtWidgets
    from PyQt5.QtCore import pyqtSignal as Signal
    from PyQt5.QtCore import pyqtSlot as Slot

    BINDING = "PyQt5"
    IS_PYQT5 = True
except ImportError:  # pragma: no cover - 取决于运行环境
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from PySide6.QtCore import Signal, Slot

        BINDING = "PySide6"
        IS_PYQT5 = False
    except ImportError as exc:  # 两个都没有：给出能照着做的报错
        raise SystemExit(
            "课表面板需要 Qt 绑定：pip install PyQt5==5.15.11（或 PySide6）\n"
            "原始错误：{0}".format(exc)
        ) from exc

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
QPixmap = QtGui.QPixmap
QPainter = QtGui.QPainter
QPainterPath = QtGui.QPainterPath
QLinearGradient = QtGui.QLinearGradient
QFontMetrics = QtGui.QFontMetrics
QIcon = QtGui.QIcon
QDesktopServices = QtGui.QDesktopServices
QKeySequence = QtGui.QKeySequence

QApplication = QtWidgets.QApplication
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

# PyQt5 的 QShortcut 在 QtWidgets；Qt6 系把它挪到了 QtGui。
QShortcut = getattr(QtWidgets, "QShortcut", None) or getattr(QtGui, "QShortcut", None)

DIALOG_ACCEPTED = 1     # QDialog::Accepted，两个绑定都是这个值


def exec_dialog(dialog) -> int:
    """PyQt5 是 ``exec_()``，PySide6 是 ``exec()``。"""
    runner = getattr(dialog, "exec_", None) or getattr(dialog, "exec", None)
    return int(runner())


def exec_app(app) -> int:
    runner = getattr(app, "exec_", None) or getattr(app, "exec", None)
    return int(runner())


def exec_menu(menu, global_pos) -> None:
    """PyQt5 的 ``QMenu.exec_`` / PySide6 的 ``QMenu.exec``。"""
    runner = getattr(menu, "exec_", None) or getattr(menu, "exec", None)
    runner(global_pos)


def is_deleted(widget) -> bool:
    """面板可能在别的槽里被销毁，访问前先确认对象还活着。"""
    if widget is None:
        return True
    if IS_PYQT5:
        try:
            from PyQt5 import sip

            return bool(sip.isdeleted(widget))
        except Exception:  # noqa: BLE001 - 没有 sip 时只能相信引用
            return False
    try:  # pragma: no cover - PySide6 路径
        import shiboken6

        return not shiboken6.isValid(widget)
    except Exception:  # noqa: BLE001
        return False


__all__ = [
    "BINDING",
    "DIALOG_ACCEPTED",
    "IS_PYQT5",
    "QAbstractItemView",
    "QApplication",
    "QBrush",
    "QCheckBox",
    "QColor",
    "QComboBox",
    "QDate",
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
    "QTimer",
    "Signal",
    "Slot",
    "exec_app",
    "exec_dialog",
    "exec_menu",
    "is_deleted",
]
