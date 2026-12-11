"""显示普通文字和可点击列表行的桌宠气泡（双主题，2026-12-07 保留两版）。

主题跟随配置键 chat_theme（与聊天窗同一开关）：
    classic —— 旧版自绘视觉：柔和投影 + 奶白圆角卡 + 金色描边 +
               指向奶龙头顶的尾巴 + PingFang 字体栈；
    minimal —— 课堂展示版：普通矩形白底、系统默认字体。
每次显示前重读主题，聊天窗「换肤」后下一条气泡即生效，无需重启。
对外接口完全不变：

    bub = BubbleWindow()
    bub.show_text("你好", msec=3000)        # 纯文字
    bub.show_lines(头, [(行文本, 数据或None)], msec)  # 可点击行；数据 None 灰显
    bub.line_clicked                        # 点击行时发出(数据)
    bub.follow(pet_rect)                    # 贴到宠物头顶（每次移动后调用）

绘制分层（paintEvent，classic，从下到上）：
    投影（多层半透明圆角矩形近似高斯模糊）→ 卡片 → 尾巴；
    QLabel 透明背景叠在卡片中央，只负责文字、富文本和链接。
"""
import sys
from html import escape

from PyQt5.QtCore import (
    Qt, QTimer, QPropertyAnimation, QEasingCurve, QPointF, pyqtSignal)
from PyQt5.QtGui import (
    QFont, QFontMetrics, QColor, QPainter, QPen, QBrush, QPainterPath)
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

MAX_W = 560

# classic（旧版）自绘参数：四周透明边距（左右给投影，底部给尾巴+投影）
C_M = (14, 8, 14, 26)
TAIL_W, TAIL_H = 18, 12          # 尾巴尺寸
RADIUS = 14                      # 卡片圆角
SHADOW_LAYERS = 7                # 投影用多少层半透明矩形去近似
C_CARD_FILL = QColor("#fffff7")
C_CARD_LINE = QColor("#ecd9a0")

# minimal 普通矩形参数
M_MIN = (4, 4, 4, 4)
M_CARD_FILL = QColor("#ffffff")
M_CARD_LINE = QColor("#808080")


def _theme_is_classic():
    try:
        from ..dialogue import ai_config
        return ai_config.load_config().get("chat_theme") == "classic"
    except Exception:
        return False


def _ui_font(size=12):
    """系统默认界面字体（minimal）。"""
    f = QFont()
    f.setPointSize(size)
    return f


def _ui_font_classic(size=12):
    """跨平台中文字体栈（classic）：macOS 用苹方，其余退回雅黑/思源黑体。
    只列当前系统真实存在的字体，避免 Qt 为缺失字体做别名扫描。"""
    f = QFont()
    f.setPointSize(size)
    if sys.platform == "darwin":
        families = ["PingFang SC", "Hiragino Sans GB"]
    elif sys.platform == "win32":
        families = ["Microsoft YaHei UI", "Microsoft YaHei"]
    else:
        families = ["Noto Sans CJK SC", "WenQuanYi Zen Hei"]
    try:
        f.setFamilies(families)
    except AttributeError:      # Qt < 5.13 没有 setFamilies
        f.setFamily(families[0])
    return f


class BubbleWindow(QWidget):
    line_clicked = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(MAX_W)
        self.label.linkActivated.connect(self._on_link)

        self._box = QVBoxLayout(self)
        self._box.addWidget(self.label)

        self._classic = None
        self._apply_theme()

        self._text = ""
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._anim = None          # 当前淡入/淡出动画

    # ================= 主题（每次显示前重读，换肤即时生效） ==========
    def _apply_theme(self):
        classic = _theme_is_classic()
        if classic == self._classic:
            return
        self._classic = classic
        if classic:
            # 标签只管内容：背景/描边/圆角/投影全部由窗口 paintEvent 自绘
            self._m = C_M
            self.label.setFont(_ui_font_classic(12))
            self.label.setStyleSheet(
                "QLabel{background:transparent;color:#3c321e;"
                "padding:9px 13px;}")
            self.label.setMargin(0)
        else:
            # 气泡卡片固定为白底；文字颜色必须显式指定，不能继承深色主题。
            self._m = M_MIN
            self.label.setFont(_ui_font(12))
            self.label.setStyleSheet(
                "color:#111111; background:transparent;")
            self.label.setMargin(6)
        self._box.setContentsMargins(*self._m)

    # ================= 自绘 =================
    def _card_rect(self):
        """卡片矩形（窗口内容区去掉四周留白）。"""
        return self.rect().adjusted(self._m[0], self._m[1],
                                    -self._m[2], -self._m[3])

    def paintEvent(self, _e):
        p = QPainter(self)
        card = self._card_rect()
        if not self._classic:
            p.setPen(QPen(M_CARD_LINE, 1))
            p.setBrush(QBrush(M_CARD_FILL))
            p.drawRect(card)
            return
        p.setRenderHint(QPainter.Antialiasing, True)

        # 1) 柔和投影：由外向内叠多层半透明圆角矩形，越靠内越实
        for i in range(SHADOW_LAYERS, 0, -1):
            alpha = 4 + (SHADOW_LAYERS - i) * 2          # 4,6,8,…,16
            grow = i + 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(120, 85, 10, alpha))
            # 阴影整体下移 3px，光源感来自上方
            p.drawRoundedRect(
                card.adjusted(-grow, -grow + 3, grow, grow + 5),
                RADIUS, RADIUS)

        # 2) 卡片：奶白底 + 金色细描边
        p.setPen(QPen(C_CARD_LINE, 1))
        p.setBrush(QBrush(C_CARD_FILL))
        p.drawRoundedRect(card, RADIUS, RADIUS)

        # 3) 尾巴：先盖掉身下那段卡片底边线，再描两条斜边
        cx = card.center().x()
        tx0, ty0 = cx - TAIL_W / 2, card.bottom() - 1    # 尾巴顶边（压线 1px）
        tip_y = ty0 + TAIL_H
        path = QPainterPath()
        path.moveTo(tx0, ty0)
        path.lineTo(cx, tip_y)
        path.lineTo(tx0 + TAIL_W, ty0)
        path.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(C_CARD_FILL))
        p.drawPath(path)
        pen = QPen(C_CARD_LINE, 1.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline([QPointF(tx0, ty0), QPointF(cx, tip_y),
                        QPointF(tx0 + TAIL_W, ty0)])

    # ================= 链接 =================
    def _on_link(self, href):
        try:
            index = int(href)
            if 0 <= index < len(self._items) and self._items[index][1] is not None:
                self.line_clicked.emit(self._items[index][1])
        except ValueError:
            pass

    # ================= 内容 =================
    def show_text(self, text, msec=3000):
        self._apply_theme()
        self._text, self._items = text, []
        self.label.setTextFormat(Qt.PlainText)
        self.label.setText(text)
        self._clickable(False)
        self._show(msec)

    def show_lines(self, header, items, msec=12000):
        """显示列表；数据为 None 的行不提供链接。"""
        self._apply_theme()
        self._items = list(items)
        self._text = header + "\n" + "\n".join(text for text, _data in self._items)
        fm = QFontMetrics(self.label.font())
        rows = []
        for i, (text, data) in enumerate(self._items):
            text = escape(fm.elidedText(text, Qt.ElideRight, MAX_W - 40))
            if data is None:
                rows.append('<span style="color:#8a8a8a">%s</span>' % text)
            else:
                rows.append('<a href="%d" style="color:#1c58a8">%s</a>' % (i, text))
        self.label.setTextFormat(Qt.RichText)
        self.label.setText("<b>%s</b><br>%s" % (escape(header), "<br>".join(rows)))
        self._clickable(any(data is not None for _text, data in self._items))
        self._show(msec)

    def _clickable(self, on):
        for widget in (self, self.label):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, not on)
        self.label.setTextInteractionFlags(
            Qt.LinksAccessibleByMouse if on else Qt.NoTextInteraction)
        self.label.setCursor(Qt.PointingHandCursor if on else Qt.ArrowCursor)

    # ================= 显示 / 隐藏（带淡入淡出） =================
    def _show(self, msec):
        self._timer.stop()
        self._stop_anim()
        self.adjustSize()
        if msec:
            self._timer.start(msec)
        # 淡入：首次显示从 0 开始；重复 show 从当前透明度回 1
        if not self.isVisible():
            self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._animate(1.0, 150)

    def _fade_out(self):
        self._animate(0.0, 200, then_hide=True)

    def _stop_anim(self):
        anim = self._anim
        self._anim = None
        if anim is None:
            return
        try:
            anim.stop()
        except RuntimeError:
            # 旧动画自然结束后 C++ 对象已被 deleteLater 回收，包装器悬空
            pass

    def _animate(self, to, msec, then_hide=False):
        self._stop_anim()
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(msec)
        anim.setStartValue(self.windowOpacity())
        anim.setEndValue(to)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        if then_hide:
            anim.finished.connect(self._after_fade_out)
        # 播完（含手动 stop）自动回收 C++ 对象；连接顺序保证先 hide 再回收
        anim.finished.connect(anim.deleteLater)
        self._anim = anim
        anim.start()

    def _after_fade_out(self):
        self.hide()
        self.setWindowOpacity(1.0)   # 复位，下次 show 从淡入开始

    # ================= 跟随宠物 =================
    def follow(self, pet_rect):
        """尾巴尖贴在宠物头顶，并限制在宠物所在屏幕的可用区域内。"""
        # show 后字体度量才最终稳定，宽度可能再变 1~3px；每次跟随前先
        # 同步到最终 sizeHint，否则居中会漂移、尾巴对不准奶龙头顶。
        hint = self.sizeHint()
        if hint.isValid() and self.size() != hint:
            self.resize(hint)
        screen = QApplication.screenAt(pet_rect.center()) or QApplication.primaryScreen()
        # 水平：窗口中心对准宠物中心（左右边距对称，卡片和尾巴自然居中）
        x = pet_rect.center().x() - self.width() // 2
        # 垂直：窗口底部落在宠物顶部下方 14px，尾巴尖刚好碰到脑袋
        y = pet_rect.top() - self.height() + 20
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)
