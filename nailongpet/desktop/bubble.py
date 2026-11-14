"""气泡窗口：显示在奶龙头顶的对话气泡。

对外两种用法（调用方不需要知道这个类存在）：

    bubble.show_text("我是奶龙")                      # 纯文本，自动消失，点击穿透
    bubble.show_lines("2 份待交", [(文字, 数据), ...])  # 每行可点，点中发 line_clicked

可点行的表现：鼠标移上去变手型 + 行底色高亮 + 下划线，点一下把该行的
"数据"通过 line_clicked 信号发出去（数据是 None 的行不可点，比如"...还有 3 份"）。
"""
from PyQt5.QtCore import Qt, QPointF, QRectF, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QApplication, QWidget

PAD_X = 16          # 文字左右留白
PAD_Y = 10          # 文字上下留白
TAIL_H = 10         # 小尖角高度
RADIUS = 12
MAX_W = 560         # 气泡最大宽度（作业名较长，给足空间）
LINE_GAP = 2        # 行间距
UNDERLINE_GAP = 3   # 下划线离字底的距离

# 屏幕 1920 宽、125% 缩放下实测字宽：
#   SimSun 13pt（系统默认）"Lab 9 - Classes and OOP (conti.)（过期）" 要 385px，
#   Microsoft YaHei UI 9pt 只要 296px，最长那条作业名也才 468px，
#   所以 560 宽的气泡（可用 528）能把完整名字放下，中文也覆盖。
FONT_FAMILY = "Microsoft YaHei UI"
FONT_POINT = 9

BG_COLOR = QColor(255, 255, 255, 240)
BORDER_COLOR = QColor(230, 180, 40)
TEXT_COLOR = QColor(60, 50, 30)
LINK_COLOR = QColor(28, 88, 168)
HOVER_BG = QColor(255, 233, 168, 160)


class BubbleWindow(QWidget):
    line_clicked = pyqtSignal(object)      # 参数是该行绑定的数据

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)   # 弹出时不抢焦点
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)  # 纯文本气泡不吃鼠标

        self._text = ""
        self._header = ""
        self._items = []       # [(label, payload)]
        self._labels = []      # 实际绘制用的（可能被省略号截断）
        self._rows = []        # 每一行的矩形（窗口坐标），用来做点击命中
        self._line_h = 18
        self._hover = -1

        self._font = QFont(FONT_FAMILY)
        self._font.setPointSize(FONT_POINT)
        self._bold = QFont(self._font)
        self._bold.setBold(True)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

        self.setMouseTracking(True)    # 不按键也要收到 move，才能做悬停效果

    # ---------------- 对外 ----------------
    def show_text(self, text, msec=3000):
        """一行/一段普通文字，几秒后自己消失。"""
        self._text = text or ""
        self._header = ""
        self._items = []
        self._labels = []
        self._rows = []
        self._hover = -1
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._resize_plain()
        self._show(msec)

    def show_lines(self, header, items, msec=12000):
        """小标题 + 若干行；payload 不为 None 的行可点。"""
        self._header = header or ""
        self._items = [(label, payload) for label, payload in (items or [])]
        self._text = ""
        self._hover = -1

        clickable = False
        for _label, payload in self._items:
            if payload is not None:
                clickable = True
                break
        # 只有真的存在可点行时才吃鼠标，否则让点击穿透到桌面
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not clickable)

        self._resize_lines()
        self._show(msec)

    def follow(self, pet_geometry):
        """让气泡贴在宠物头顶正上方；贴边时自动往里收，别跑出屏幕。"""
        x = pet_geometry.center().x() - self.width() // 2
        y = pet_geometry.top() - self.height() + 6
        area = self._screen_area()
        if area is not None:
            x = max(area.left(), min(x, area.right() - self.width()))
            y = max(area.top(), min(y, area.bottom() - self.height()))
        self.move(x, y)

    def _screen_area(self):
        """宠物所在屏幕的可用区域（去掉任务栏）；拿不到就返回 None。"""
        try:
            scr = self.screen() or QApplication.primaryScreen()
            if scr is not None:
                return scr.availableGeometry()
        except Exception:
            pass
        return None

    def hit_index(self, pos):
        """点/悬停到了第几行？没落在可点行上返回 -1（测试也用这个）。"""
        point = QPointF(pos)
        for i, row in enumerate(self._rows):
            if i >= len(self._items):
                break
            if self._items[i][1] is None:
                continue
            if row.contains(point):
                return i
        return -1

    # ---------------- 内部 ----------------
    def _show(self, msec):
        self.show()
        self.raise_()
        if msec and msec > 0:
            self._timer.start(msec)
        else:
            self._timer.stop()

    def _resize_plain(self):
        fm = QFontMetrics(self._font)
        rect = fm.boundingRect(0, 0, MAX_W, 1000, Qt.TextWordWrap, self._text)
        self.resize(rect.width() + PAD_X * 2, rect.height() + PAD_Y * 2 + TAIL_H + 4)
        self.update()

    def _resize_lines(self):
        fm = QFontMetrics(self._font)
        fm_bold = QFontMetrics(self._bold)
        self._line_h = fm.height() + LINE_GAP

        avail = MAX_W - PAD_X * 2
        widest = fm_bold.horizontalAdvance(self._header)
        self._labels = []
        for label, _payload in self._items:
            text = label or ""
            if fm.horizontalAdvance(text) > avail:
                text = fm.elidedText(text, Qt.ElideRight, avail)
            self._labels.append(text)
            widest = max(widest, fm.horizontalAdvance(text))

        width = min(MAX_W, widest + PAD_X * 2)
        rows = len(self._items) + (1 if self._header else 0)
        height = PAD_Y * 2 + self._line_h * rows + TAIL_H + 4

        self._rows = []
        y = PAD_Y
        if self._header:
            y = y + self._line_h
        for _i in range(len(self._items)):
            self._rows.append(QRectF(PAD_X, y, width - PAD_X * 2, self._line_h))
            y = y + self._line_h

        self.resize(width, height)
        self.update()

    # ---------------- 绘制 ----------------
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        body = QRectF(0, 0, self.width() - 1, self.height() - TAIL_H - 1)
        path = QPainterPath()
        path.addRoundedRect(body, RADIUS, RADIUS)
        cx = self.width() / 2
        path.moveTo(cx - 7, body.bottom())
        path.lineTo(cx, body.bottom() + TAIL_H)
        path.lineTo(cx + 7, body.bottom())
        path.closeSubpath()

        p.setBrush(BG_COLOR)
        p.setPen(QPen(BORDER_COLOR, 2))
        p.drawPath(path)

        if not self._items and not self._header:
            p.setPen(TEXT_COLOR)
            p.setFont(self._font)
            p.drawText(
                QRectF(PAD_X, PAD_Y, self.width() - PAD_X * 2,
                       self.height() - PAD_Y * 2 - TAIL_H),
                Qt.TextWordWrap | Qt.AlignCenter,
                self._text,
            )
            return

        fm = QFontMetrics(self._font)
        y = PAD_Y
        if self._header:
            p.setFont(self._bold)
            p.setPen(TEXT_COLOR)
            p.drawText(
                QRectF(PAD_X, y, self.width() - PAD_X * 2, self._line_h),
                Qt.AlignLeft | Qt.AlignVCenter,
                self._header,
            )
            y = y + self._line_h

        p.setFont(self._font)
        for i, (_label, payload) in enumerate(self._items):
            if i >= len(self._rows):
                break
            row = self._rows[i]
            text = self._labels[i] if i < len(self._labels) else ""
            hovered = (i == self._hover and payload is not None)

            if hovered:
                p.setBrush(HOVER_BG)
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(row.adjusted(-6, 0, 6, 0), 6, 6)

            p.setPen(TEXT_COLOR if payload is None else LINK_COLOR)
            p.drawText(row, Qt.AlignLeft | Qt.AlignVCenter, text)

            if hovered:
                # 悬停时加下划线，明确"这一行能点"
                w = fm.horizontalAdvance(text)
                base_y = row.center().y() + fm.descent() + UNDERLINE_GAP
                p.setPen(QPen(LINK_COLOR, 1))
                p.drawLine(QPointF(row.left(), base_y), QPointF(row.left() + w, base_y))

            y = y + self._line_h

    # ---------------- 鼠标 ----------------
    def mouseMoveEvent(self, e):
        idx = self.hit_index(e.pos())
        if idx != self._hover:
            self._hover = idx
            self.setCursor(Qt.PointingHandCursor if idx >= 0 else Qt.ArrowCursor)
            self.update()
        e.accept()

    def leaveEvent(self, e):
        if self._hover != -1:
            self._hover = -1
            self.setCursor(Qt.ArrowCursor)
            self.update()
        QWidget.leaveEvent(self, e)

    def mousePressEvent(self, e):
        idx = self.hit_index(e.pos())
        if e.button() == Qt.LeftButton and idx >= 0:
            payload = self._items[idx][1]
            e.accept()
            self.line_clicked.emit(payload)
            return
        e.ignore()
