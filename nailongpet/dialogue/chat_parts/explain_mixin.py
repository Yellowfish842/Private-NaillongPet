"""划词讲解：读系统最近一次鼠标选中的文字，让奶龙讲解到浮动卡片。

交互（用户拍板的形态）：奶龙聊天窗口工具行多一枚「讲解划词」按钮；
在别的 App 里选好文字 → 回聊天窗点按钮 → 鼠标旁弹一张奶黄小卡片，
流式显示讲解。不选就不弹卡片，纯按需、零打扰。

为什么要点按钮而不是「选中即弹」：日常浏览里无意识的选字远多于
真想求教的选字，自动讲解会把奶龙变成话痨；按钮模式把「想问」的
决定权留给用户，同时保留「最近选区」缓存，选中后不用再复制。

时序细节：点按钮时聊天窗已抢走前台，AX 能看到的「前台应用」变成
奶龙自己——所以选区由 SelectionSampler 在后台常态采样缓存，按钮
只取缓存（缓存空时再现场补读一次，覆盖「刚选好就来点」的场景）。
"""
import logging
import threading

from PyQt5.QtCore import QObject, QSize, Qt, pyqtSignal
from PyQt5.QtWidgets import (QApplication, QHBoxLayout, QLabel,
                             QPushButton, QTextBrowser, QVBoxLayout,
                             QWidget)

try:
    from .. import selection_reader
    from ..ai_client import ChatClient
    from .. import icons
except ImportError:                      # 顶层脚本模式（dialogue/ 直跑）
    import selection_reader
    from ai_client import ChatClient
    import icons

POLL_INTERVAL_S = 0.6          # 选区采样间隔（人完成一次划词 ≥1s）
MIN_SELECTION_CHARS = 2        # 单字符/空白不视为「想求教的选区」
MAX_SELECTION_CHARS = 2000     # 讲解请求的选区上限（超出截断）

EXPLAIN_PROMPT = (
    "请用通俗易懂、简洁的话讲解下面的内容。规则：\n"
    "- 是术语/概念：先用一句话说明「它是什么」，再补一两句关键背景或用途\n"
    "- 是句子/段落：先一句话概括它在说什么，再解释其中的关键点\n"
    "- 用与原文相同的语言回答；不要反问，直接开始讲解\n\n"
    "内容：\n")


class SelectionSampler(QObject):
    """后台轮询系统选区。

    AX 是跨进程消息：碰上无响应应用最坏吃满 0.25s 超时，绝不能放
    主线程（QTimer 方案会把聊天窗点一下卡半秒）。无应答应用的拉黑
    逻辑在 selection_reader 内部，这里只管节奏与去重。

    底层用 threading 守护线程而非 QThread：测试里窗口建了不关是
    常态，QThread 在解释器退出时还在跑会「Destroyed while thread
    is still running」甚至崩在退出路径（daemon 线程退出时被直接
    冻结，天然安全）；信号照常跨线程 queued 投递回主线程。
    """

    sig_selection = pyqtSignal(str)     # 非空且与上次不同才发

    def __init__(self, parent=None, clipboard_state=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._last = ""
        # 多个采样器并存（聊天窗 + 头顶按钮）时必须各给一份剪贴板
        # tracker：changeCount 差分「谁先看谁吃掉」，共享会让一边
        # 永远接不到 ⌘C。None = 用 selection_reader 全局那份。
        self._cb_state = clipboard_state
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="nailong-selection-sampler")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def wait(self, ms=0):
        self._thread.join(ms / 1000.0 if ms else None)
        return not self._thread.is_alive()

    def isRunning(self):
        return self._thread.is_alive()

    def _loop(self):
        while not self._stop.is_set():
            try:
                text = self._poll_once()
            except Exception:
                text = None            # 采样永不因异常中断
            if text:
                try:
                    self.sig_selection.emit(text)
                except RuntimeError:
                    # 窗口销毁后 C++ 侧 QObject 已没（测试里常见）：
                    # 采样器安静退场，不让异常炸掉守护线程
                    return
            self._stop.wait(POLL_INTERVAL_S)

    def _poll_once(self):
        """一轮采样：优先鼠标选区，读不到时接住 ⌘C 的新剪贴板。

        剪贴板兜底专治豆包这类不暴露选区的 Electron 应用——实测它
        连补发无障碍开关都拒绝（-25205），用户选中后 ⌘C 一下即可。
        """
        try:
            text = selection_reader.get_selected_text() or ""
        except Exception:
            text = ""
        if not text.strip():
            text = selection_reader.clipboard_new_text(
                self._cb_state) or ""
        text = text.strip()
        if text and text != self._last:
            self._last = text
            return text
        return None


class ExplanationCard(QWidget):
    """无边框奶黄浮动卡片：标题行（来源摘句 + ✕）+ 流式正文。"""

    WIDTH = 380
    HEIGHT = 300

    def __init__(self, source_text, parent=None, title="🔍 奶龙讲解"):
        super().__init__(parent,
                         Qt.Tool | Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self._text = ""
        self.setStyleSheet(
            "QWidget#explainCard{background:#fffdf6;"
            "border:1px solid #f0dfb8; border-radius:14px;}")
        self.setObjectName("explainCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 12)
        lay.setSpacing(6)
        head = QWidget()
        head_lay = QHBoxLayout(head)
        head_lay.setContentsMargins(0, 0, 0, 0)
        title = QLabel(title)
        title.setStyleSheet("font-size:13px; font-weight:700;"
                            "color:#8a6d1f; background:transparent;")
        head_lay.addWidget(title)
        head_lay.addStretch(1)
        btn_close = QPushButton("✕")
        btn_close.setFixedSize(24, 24)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet(
            "QPushButton{border:none; background:transparent;"
            "color:#b8a06a; font-size:14px;}"
            "QPushButton:hover{color:#e8862e;}")
        btn_close.clicked.connect(self.close)
        head_lay.addWidget(btn_close)
        lay.addWidget(head)
        self._src = QLabel(source_text[:60] + ("…" if len(source_text) > 60
                                               else ""))
        self._src.setStyleSheet("font-size:11px; color:#a08a55;"
                                "background:transparent;")
        self._src.setToolTip(source_text)
        lay.addWidget(self._src)
        self._body = QTextBrowser()
        self._body.setOpenExternalLinks(True)
        self._body.setStyleSheet(
            "QTextBrowser{border:none; background:transparent;"
            "font-size:13px; color:#3d3421;}")
        lay.addWidget(self._body, 1)
        self.setFixedSize(self.WIDTH, self.HEIGHT)

    # ---- 流式接口（与 ChatClient 信号对接） --------------------------
    def text(self):
        return self._text

    def set_html(self, html):
        """说明卡（无选区/没权限）用：直接整段 HTML 上屏。"""
        self._text = html
        self._body.setHtml(html)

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


class ExplainMixin:
    """挂到 ChatWindow：「讲解划词」按钮 + 采样线程 + 卡片生命周期。"""

    # ---- 装配（chat_window 构建工具行后调用一次） --------------------
    def _explain_init(self, tools_layout):
        self._explain_last = ""
        self._explain_card = None
        self._explain_client = None
        self._btn_explain = QPushButton("讲解划词")
        self._btn_explain.setProperty("role", "ghost")
        self._btn_explain.setIcon(icons.icon("eye", "#c8860d", 15))
        self._btn_explain.setIconSize(QSize(15, 15))
        self._btn_explain.setFixedHeight(28)
        self._btn_explain.setCursor(Qt.PointingHandCursor)
        self._btn_explain.setToolTip(
            "讲解你刚用鼠标选中的文字：\n"
            "在其他应用里选好文字 → 点我 → 讲解出现在鼠标旁的小卡片里。\n"
            "（首次使用需在 系统设置→隐私与安全性→辅助功能 里允许奶龙）")
        self._btn_explain.clicked.connect(self._explain_clicked)
        # 调用方（chat_window）在工具行末尾还有 addStretch+状态标签，
        # 这里插到状态标签之前：按钮组保持靠左成排。
        idx = tools_layout.count()
        while idx > 0 and not isinstance(
                tools_layout.itemAt(idx - 1).widget(), QPushButton):
            idx -= 1
        tools_layout.insertWidget(max(idx, 0), self._btn_explain)
        self._explain_sampler = SelectionSampler(self)
        self._explain_sampler.sig_selection.connect(
            self._on_sampled_selection)

    # ---- 采样缓存 ----------------------------------------------------
    def _on_sampled_selection(self, text):
        text = (text or "").strip()
        if len(text) < MIN_SELECTION_CHARS:
            return                   # 空白/单字符不覆盖已有缓存
        self._explain_last = text

    # ---- 触发讲解 ----------------------------------------------------
    def _explain_clicked(self):
        text = self._explain_last
        if not text:                 # 缓存空：现场补读一次选区，再兜剪贴板
            text = (selection_reader.get_selected_text()
                    or selection_reader.clipboard_new_text() or "")
        text = text.strip()
        if not text:
            # 只写状态栏太小字（用户反馈「点了没反应」）——直接弹
            # 一张说明卡，把原因和下一步写清楚
            if not selection_reader.is_trusted():
                logging.getLogger(__name__).info(
                    "explain: 无辅助功能权限，读不到选区")
                self._explain_hint(
                    "还差一步系统授权",
                    "我需要「辅助功能」权限才能读到你选中的文字。<br><br>"
                    "打开 <b>系统设置 → 隐私与安全性 → 辅助功能</b>，"
                    "把运行奶龙的程序（终端 / Python）开关打开，"
                    "然后重启奶龙。<br><br>"
                    '<a href="x-apple.systempreferences:com.apple.'
                    'preference.security?Privacy_Accessibility">'
                    '点这里打开系统设置</a>')
                self._set_status("需要辅助功能权限，见弹出说明")
            else:
                logging.getLogger(__name__).info("explain: 当前无选区")
                self._explain_hint(
                    "还没读到你选中的文字",
                    "用法：<b>在其他应用里用鼠标选中一段文字</b>，"
                    "然后回到这里点「讲解划词」。"
                    "<br><br>个别应用（豆包等部分 Electron 软件）不"
                    "对外报告选区——<b>选中后按 ⌘C</b> 复制一下，"
                    "奶龙会直接把复制内容接住。")
                self._set_status("没读到选区，见弹出说明")
            return
        if len(text) > MAX_SELECTION_CHARS:
            text = text[:MAX_SELECTION_CHARS] + "…（选区过长已截断）"
        self._explain_start(text)

    def _explain_place(self, card):
        """屏幕居中弹出——和课表/资料库面板同款定位，用户原话「像
        对话页面一样出现」。跟鼠标弹会被否掉：点按钮时鼠标在窗口
        下沿，卡片常挂出屏幕外，且位置不可预测。"""
        screen = (QApplication.screenAt(self.frameGeometry().center())
                  or QApplication.primaryScreen())
        area = screen.availableGeometry()
        card.move(area.center().x() - card.width() // 2,
                  area.center().y() - card.height() // 2)

    def _explain_hint(self, title, body_html):
        """弹说明卡（复用讲解卡，不启动任何请求）。"""
        if self._explain_card is not None:
            self._explain_card.close()
        card = ExplanationCard("", parent=self,
                               title="🔍 讲解划词 · " + title)
        card.set_html(body_html)
        self._explain_place(card)
        card.show()
        self._explain_card = card

    def _explain_start(self, text):
        # 上一个讲解请求先停干净（连点不叠线程、不叠卡片）
        if self._explain_client is not None:
            try:
                self._explain_client.cancel()
                self._explain_client.wait(1500)
            except (RuntimeError, AttributeError):
                pass
        if self._explain_card is not None:
            self._explain_card.close()
            self._explain_card = None
        card = ExplanationCard(text, parent=self)
        self._explain_place(card)
        card.show()
        self._explain_card = card
        client = ChatClient(self._cfg, [], EXPLAIN_PROMPT + text,
                            parent=self)
        client.sig_delta.connect(card.append)
        client.sig_done.connect(card.set_done)
        client.sig_failed.connect(card.set_failed)
        self._explain_client = client
        client.start()

    # ---- 收摊（closeEvent 链最前段调用） -----------------------------
    def _explain_shutdown(self):
        sampler = getattr(self, "_explain_sampler", None)
        if sampler is not None:
            sampler.stop()
            sampler.wait(2000)
        client = getattr(self, "_explain_client", None)
        if client is not None:
            try:
                client.cancel()
                client.wait(1500)
            except RuntimeError:
                pass
            self._explain_client = None
        card = getattr(self, "_explain_card", None)
        if card is not None:
            card.close()
            self._explain_card = None

    def closeEvent(self, e):
        self._explain_shutdown()
        return super().closeEvent(e)
