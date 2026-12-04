"""奶龙头顶的「讲解按钮」——划词讲解的桌面入口（2026-12-03 用户拍板）。

交互：奶龙头顶右侧悬浮一枚小圆按钮，按下时——
    有选中文字 → 头顶钉出一只背景透明的讲解气泡，流式讲解（再按收起）；
    没有选中   → 摸头动画（素材未就绪，暂以说话气泡占位，见 TODO）。

与聊天窗里的「讲解划词」按钮共享全部底层：
    selection_reader（AX 选区 + 剪贴板准选区）、SelectionSampler
    （后台采样缓存——点按钮时前台已是奶龙，只能靠提前缓存）、
    EXPLAIN_PROMPT（讲解规则）。差异只在呈现：不弹居中窗口，而是
    贴着奶龙头顶、背景透明，讲解时奶龙还露在外面。

两个采样器（聊天窗 + 头顶）各自持有独立的剪贴板 tracker dict：
changeCount 差分是「谁先看谁吃掉」，共享一份状态会让另一边永远
接不到用户的 ⌘C。
"""
import logging

from PyQt5.QtCore import Qt, QObject, QEvent, QPointF, pyqtSignal
from PyQt5.QtGui import (QColor, QPainter, QPen, QBrush, QPainterPath)
from PyQt5.QtWidgets import (QApplication, QLabel, QPushButton, QTextBrowser,
                             QVBoxLayout, QWidget)

try:
    from ..dialogue import selection_reader, ai_config
    from ..dialogue.ai_client import ChatClient
    from ..dialogue.chat_parts.explain_mixin import (
        SelectionSampler, EXPLAIN_PROMPT, MIN_SELECTION_CHARS,
        MAX_SELECTION_CHARS)
except ImportError:                      # 顶层脚本模式（desktop/ 直跑）
    import selection_reader
    import ai_config
    from ai_client import ChatClient
    from explain_mixin import (SelectionSampler, EXPLAIN_PROMPT,
                               MIN_SELECTION_CHARS, MAX_SELECTION_CHARS)

BUTTON_SIZE = 36             # 头顶按钮直径
BUBBLE_W, BUBBLE_H = 360, 250
BUBBLE_SHIFT = 110           # 气泡相对宠物中线左移，给右侧按钮腾位
M_L, M_T, M_R, M_B = 14, 8, 14, 26   # 气泡四周透明边距（投影+尾巴）
TAIL_W, TAIL_H, RADIUS = 18, 12, 14
CARD_FILL = QColor(255, 253, 246, 235)    # 奶白微透明——「背景透明」
CARD_LINE = QColor("#ecd9a0")


class HeadButton(QPushButton):
    """钉在奶龙头顶右侧的圆形讲解按钮（独立置顶小窗，透明背景）。"""

    def __init__(self, parent=None):
        super().__init__("🔍", parent)
        # 同 BubbleWindow：不加 Qt.Tool（macOS NSPanel 失活自动隐藏）
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(
            "讲解你选中的文字：先在别处用鼠标选中（或 ⌘C 复制），再按我。\n"
            "没有选中时按我 = 摸摸头。")
        self.setStyleSheet(
            "QPushButton{background:#fff6d8;border:2px solid #e8b62a;"
            "border-radius:%dpx;font-size:16px;}"
            "QPushButton:hover{background:#ffe9a8;}"
            "QPushButton:pressed{background:#f7c948;}"
            % (BUTTON_SIZE // 2))

    def follow(self, pet_rect):
        """贴在宠物头顶右角（压一点头沿，像贴纸）。"""
        x = pet_rect.right() - BUTTON_SIZE + 12
        y = pet_rect.top() - BUTTON_SIZE + 14
        screen = (QApplication.screenAt(pet_rect.center())
                  or QApplication.primaryScreen())
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - BUTTON_SIZE + 1))
            y = max(area.top(), min(y, area.bottom() - BUTTON_SIZE + 1))
        self.move(x, y)


class ExplainBubble(QWidget):
    """钉在奶龙头顶的透明背景讲解气泡：自绘卡片+尾巴，流式正文。

    画法照搬 BubbleWindow（多层半透明圆角矩形近似投影），差别：
      - 卡片填充半透明（235/255），窗外全透明——用户点名「背景透明」；
      - 尾巴水平可偏移（气泡为避开右侧按钮整体左移，尾巴仍指回头顶）。
    """

    sig_closed = pyqtSignal()     # 用户点 ✕ / 关闭时通知服务清请求

    def __init__(self, parent=None):
        super().__init__(parent,
                         Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self._text = ""
        self._tail_dx = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(M_L + 6, M_T + 4, M_R + 6, M_B + 2)
        lay.setSpacing(4)
        head = QWidget()
        from PyQt5.QtWidgets import QHBoxLayout
        head_lay = QHBoxLayout(head)
        head_lay.setContentsMargins(2, 0, 0, 0)
        head_lay.setSpacing(4)
        self._src = QLabel("🔍 奶龙讲解")
        self._src.setStyleSheet(
            "font-size:12px; font-weight:700; color:#8a6d1f;"
            "background:transparent;")
        head_lay.addWidget(self._src, 1)
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(22, 22)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet(
            "QPushButton{border:none; background:transparent;"
            "color:#b8a06a; font-size:13px;}"
            "QPushButton:hover{color:#e8862e;}")
        btn_close.clicked.connect(self.close)
        head_lay.addWidget(btn_close)
        lay.addWidget(head)
        self._body = QTextBrowser()
        self._body.setOpenExternalLinks(True)
        self._body.setStyleSheet(
            "QTextBrowser{border:none; background:transparent;"
            "font-size:13px; color:#3d3421;}")
        lay.addWidget(self._body, 1)
        self.setFixedSize(BUBBLE_W, BUBBLE_H)

    # ---- 内容 --------------------------------------------------------
    def text(self):
        return self._text

    def set_source(self, source):
        quote = source[:34] + ("…" if len(source) > 34 else "")
        self._src.setText("🔍 讲解「%s」" % quote)
        self._src.setToolTip(source)

    def append(self, piece):
        self._text += piece
        self._body.setPlainText(self._text)
        sb = self._body.verticalScrollBar()
        sb.setValue(sb.maximum())

    def set_done(self, full=""):
        if full and len(full) > len(self._text):
            self._text = full
            self._body.setPlainText(self._text)

    def set_failed(self, msg):
        if not self._text:
            self._text = "讲解失败：" + msg
            self._body.setPlainText(self._text)

    # ---- 自绘：投影 + 半透明卡片 + 尾巴 -------------------------------
    def _card_rect(self):
        return self.rect().adjusted(M_L, M_T, -M_R, -M_B)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        card = self._card_rect()
        for i in range(7, 0, -1):
            alpha = 4 + (7 - i) * 2
            grow = i + 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(120, 85, 10, alpha))
            p.drawRoundedRect(
                card.adjusted(-grow, -grow + 3, grow, grow + 5),
                RADIUS, RADIUS)
        p.setPen(QPen(CARD_LINE, 1))
        p.setBrush(QBrush(CARD_FILL))
        p.drawRoundedRect(card, RADIUS, RADIUS)
        # 尾巴：卡片底边中点 + 偏移（指回被左移前的奶龙头顶）
        half = max(1.0, card.width() / 2.0 - TAIL_W)
        cx = card.center().x() + max(-half, min(half, self._tail_dx))
        tx0, ty0 = cx - TAIL_W / 2, card.bottom() - 1
        path = QPainterPath()
        path.moveTo(tx0, ty0)
        path.lineTo(cx, ty0 + TAIL_H)
        path.lineTo(tx0 + TAIL_W, ty0)
        path.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(CARD_FILL))
        p.drawPath(path)
        pen = QPen(CARD_LINE, 1.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolyline([QPointF(tx0, ty0), QPointF(cx, ty0 + TAIL_H),
                        QPointF(tx0 + TAIL_W, ty0)])

    # ---- 定位：贴在头顶 ----------------------------------------------
    def follow(self, pet_rect):
        screen = (QApplication.screenAt(pet_rect.center())
                  or QApplication.primaryScreen())
        x = pet_rect.center().x() - self.width() // 2 - BUBBLE_SHIFT
        y = pet_rect.top() - self.height() + 20
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width() + 1))
            y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        # 尾巴要指回宠物头顶：记下「宠物中线相对窗口中心」的偏差
        self._tail_dx = pet_rect.center().x() - (x + self.width() // 2)
        self.move(x, y)
        self.update()

    def closeEvent(self, e):
        self.sig_closed.emit()
        return super().closeEvent(e)


class HeadExplainService(QObject):
    """把按钮、采样器、气泡钉到 PetWindow 上（对宠物只暴露构造/收摊）。"""

    def __init__(self, pet, parent=None):
        super().__init__(parent)
        self._pet = pet
        self._last = ""               # 最近一次采到的选区缓存
        self._bubble = None
        self._client = None
        self._down = False
        self._cb_state = {"count": None}   # 私有剪贴板 tracker（见模块头）
        self.button = HeadButton()
        self.button.clicked.connect(self.toggle)
        self.button.show()
        self._sampler = SelectionSampler(clipboard_state=self._cb_state,
                                         parent=self)
        self._sampler.sig_selection.connect(self._on_selection)
        pet.installEventFilter(self)  # 拖拽/行走都会 move()，捕 Move 跟随
        self.button.follow(pet.frameGeometry())

    # ---- 跟随（宠物任何 move 都会同步按钮与气泡） --------------------
    def eventFilter(self, obj, e):
        if obj is self._pet and e.type() == QEvent.Move:
            rect = self._pet.frameGeometry()
            self.button.follow(rect)
            if self._bubble is not None and self._bubble.isVisible():
                self._bubble.follow(rect)
        return super().eventFilter(obj, e)

    # ---- 选区缓存 -----------------------------------------------------
    def _on_selection(self, text):
        text = (text or "").strip()
        if len(text) < MIN_SELECTION_CHARS:
            return                    # 空白/单字符不覆盖已有缓存
        self._last = text

    def current_text(self):
        """三级优先：采样缓存 → 现场 AX 补读 → 剪贴板准选区。"""
        text = (self._last or "").strip()
        if text:
            return text
        text = (selection_reader.get_selected_text() or "").strip()
        if not text:
            text = (selection_reader.clipboard_new_text(
                self._cb_state) or "").strip()
        return text

    # ---- 按钮按下 -----------------------------------------------------
    def toggle(self):
        mark = getattr(self._pet, "_mark_active", None)
        if mark is not None:
            mark()
        if self._bubble is not None and self._bubble.isVisible():
            self._close_bubble()      # 气泡开着：再按 = 收起
            return
        text = self.current_text()
        if not text:
            if not selection_reader.is_trusted():
                self._pet.show_bubble(
                    "我还没有「辅助功能」权限，读不到你选的字…", 2600)
            else:
                self._pet.show_bubble(
                    "没读到你选中的文字～先选中（或 ⌘C）再按我", 2200)
            # TODO(pet-head): 无选中时触发摸头动画（素材未就绪）
            return
        self._start(text)

    def _start(self, text):
        if len(text) > MAX_SELECTION_CHARS:
            text = text[:MAX_SELECTION_CHARS] + "…（选区过长已截断）"
        cfg = ai_config.load_config()
        if not ai_config.is_logged_in(cfg):
            self._pet.show_bubble("还没接入 API，右键我 →「对话」里登录～",
                                  2400)
            return
        self._close_bubble()          # 上一个讲解先停干净（连点不叠）
        bubble = ExplainBubble()
        bubble.set_source(text)
        bubble.sig_closed.connect(self._on_bubble_closed)
        bubble.follow(self._pet.frameGeometry())
        bubble.show()
        self._bubble = bubble
        client = ChatClient(cfg, [], EXPLAIN_PROMPT + text, parent=self)
        client.sig_delta.connect(bubble.append)
        client.sig_done.connect(bubble.set_done)
        client.sig_failed.connect(bubble.set_failed)
        self._client = client
        client.start()

    def _on_bubble_closed(self):
        if self._bubble is not None:  # 用户点 ✕：把请求也收掉
            self._close_bubble()

    def _close_bubble(self):
        client = self._client
        self._client = None
        if client is not None:
            try:
                client.cancel()
                client.wait(1500)
            except (RuntimeError, AttributeError):
                pass
        bubble = self._bubble
        self._bubble = None           # 先摘引用再 close，防 slot 回环
        if bubble is not None:
            try:
                bubble.close()
            except RuntimeError:
                pass

    # ---- 收摊 ---------------------------------------------------------
    def shutdown(self):
        if self._down:
            return
        self._down = True
        try:
            self._pet.removeEventFilter(self)
        except (RuntimeError, AttributeError):
            pass
        self._close_bubble()
        self._sampler.stop()
        self._sampler.wait(2000)
        try:
            self.button.close()
        except RuntimeError:
            pass
        logging.getLogger(__name__).info("head explain service shutdown")
