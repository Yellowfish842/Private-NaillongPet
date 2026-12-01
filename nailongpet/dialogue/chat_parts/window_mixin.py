"""窗口壳 mixin：消息区视图构建、打开/拖动、附件预览弹窗、事件收尾。"""

from pathlib import Path

from PyQt5.QtCore import Qt, QUrl, QSize
from PyQt5.QtGui import (QPixmap, QCursor, QDesktopServices, QTextDocument)
from PyQt5.QtWidgets import (QLabel, QTextBrowser, QFrame, QApplication,
                             QToolTip)

try:
    from .. import ai_config, avatar as avatar_mod
    from ..file_extract import describe_file
    from ..markdown_render import _esc_html
    from .common import IMAGE_EXTS, _flatten_for_model
except ImportError:
    import ai_config
    import avatar as avatar_mod
    from file_extract import describe_file
    from markdown_render import _esc_html
    from chat_parts.common import IMAGE_EXTS, _flatten_for_model


class WindowChromeMixin(object):
    # ================= 消息区视图 =================
    def _build_view(self):
        """创建消息区视图（QTextBrowser 原生渲染，单一模式）。"""
        self._view = QTextBrowser()
        self._view.setFrameShape(QFrame.NoFrame)
        self._view.setOpenLinks(False)
        self._view.setOpenExternalLinks(False)
        # 消息文档关撤销栈：聊天 UI 没有撤销语义，而流式每帧整泡
        # remove+insert 都往撤销栈压一份整段快照，长对话白白吃掉
        # 等量内存（2026-11-30 流式卡顿/内存治理）
        self._view.document().setUndoRedoEnabled(False)
        # 消息区拒收拖放：QTextBrowser 是 QAbstractScrollArea，真正接收
        # 拖放事件的是 viewport（外壳 setAcceptDrops(False) 管不到它，
        # 真机实测仍拖不进文件）——两层都要关，事件才能上抛到窗口。
        self._view.setAcceptDrops(False)
        self._view.viewport().setAcceptDrops(False)
        self._view.setStyleSheet(
            "QTextBrowser{background:transparent; border:none;}")
        self._body_lay.addWidget(self._view, 1)
        self._view.anchorClicked.connect(self._on_anchor_clicked)
        # 悬停在附件 chip 上弹浮动预览（highlighted：进链接发 href、
        # 离开发空串，正好对应「显示/隐藏预览」两个动作）
        self._view.highlighted.connect(self._on_link_hovered)
        # 滚轮监听：滚动期间暂停流式整泡重画（见 _on_view_wheel）
        self._view.viewport().installEventFilter(self)
        self._ensure_avatar_resource()

    def _ensure_avatar_resource(self):
        """注册气泡发送者行头像（奶龙 + 我），56px 原图按 28px 显示（高分屏更清晰）。

        每次调用都重新注册「我」的头像：换头像后立即生效（旧文档缓存的
        图片资源会被新图覆盖）。奶龙头像不变，仍按需注册一次。
        """
        try:
            doc = self._view.document()
        except RuntimeError:
            return
        # 奶龙：从待机精灵图切的圆角头像
        url = QUrl("nailong-avatar")
        existing = doc.resource(QTextDocument.ImageResource, url)
        if existing is None or existing.isNull():
            doc.addResource(QTextDocument.ImageResource, url,
                            avatar_mod.load_avatar(56))
        # 「我」：用户头像照片（新用户初始化后为所选照片，默认吴彦祖）
        doc.addResource(QTextDocument.ImageResource, QUrl("user-avatar"),
                        avatar_mod.load_user_avatar(56))

    def _on_user_avatar_changed(self):
        """换头像后的联动：侧栏头像刷新 + 气泡头像立即重绘。

        流式生成中同样安全：`_render_history` 会快照并原地续接流式
        区间——生成中的回答不消失、请求不中断（2026-11-30 用户反馈
        「换头像把正在生成的回答弄没了」的修复）。
        """
        try:
            self._sidebar.refresh_user()
        except RuntimeError:
            pass
        if getattr(self, "_view", None) is None:
            return
        self._ensure_avatar_resource()
        self._render_history()
        self._flash_feedback("头像已更新")

    def _view_is_built(self):
        return getattr(self, "_view", None) is not None

    def _on_anchor_clicked(self, url):
        """轻量模式链接：copy: 复制代码块 / copymsg: 复制整条回复 /
        delmsg: 删除回复及提问 / cont: 继续已终止回复 / retry: 重试失败
        回复 / think: 展开或收起思考过程 / file: 打开文件。"""
        if url.scheme() == "attach":
            return          # 附件 chip：悬停即预览，点击不导航
        if url.scheme() == "think":
            # 思考过程标题行：think:stream（生成中）/ think:<消息id>
            self._toggle_thinking(
                url.toString()[len("think:"):].split("#")[0])
        elif url.scheme() == "copy":
            # 复制代码块（copy:<消息id>:<块下标>）
            key, _, idx_s = url.toString()[len("copy:"):].partition(":")
            blocks = self._code_blocks.get(key) or []
            try:
                idx = int(idx_s.split("#")[0])
                code_text = blocks[idx]
            except (ValueError, IndexError):
                return
            QApplication.clipboard().setText(code_text)
            self._flash_feedback("代码已复制")
        elif url.scheme() == "copymsg":
            # 复制整条 AI 回复的原文（Markdown 源文本，非渲染后的 HTML）
            mid = url.toString()[len("copymsg:"):].split("#")[0]
            mapping = self._reply_history_indices.get(mid)
            idx = mapping.get("assistant") if mapping else None
            if not isinstance(idx, int) or not (0 <= idx < len(self._history)):
                return
            content = self._history[idx].get("content")
            if isinstance(content, list):
                content = _flatten_for_model(self._history[idx]).get(
                    "content", "")
            QApplication.clipboard().setText(str(content or ""))
            self._flash_feedback("已复制到剪贴板")
        elif url.scheme() == "delmsg":
            # 删除这条回复 + 它对应的提问（一对）
            self._delete_reply_pair(
                url.toString()[len("delmsg:"):].split("#")[0])
        elif url.scheme() == "cont":
            # 已终止回复的「继续」：从半截回答处接着生成
            self._continue_terminated(
                url.toString()[len("cont:"):].split("#")[0])
        elif url.scheme() == "retry":
            self._retry_failed(
                url.toString()[len("retry:"):].split("#")[0])
        elif url.scheme() == "file":
            path = Path(url.toLocalFile())
            if path.is_file():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        elif url.scheme() in ("http", "https"):
            # 认真模式来源链接：系统浏览器打开
            QDesktopServices.openUrl(url)

    # ================= 附件 chip 悬停预览 =================
    def _on_link_hovered(self, link):
        """鼠标悬停消息区链接：attach: 开头 = 附件 chip → 弹浮动预览；
        悬停其它链接或移开（发空串）→ 收起预览。"""
        s = str(link or "")
        path = self._attach_hrefs.get(s) if s.startswith("attach:") else None
        if path and Path(path).exists():
            self._show_attach_preview(path)
        else:
            self._hide_attach_preview()

    def _show_attach_preview(self, path):
        """在鼠标附近弹出无边框小窗：图片显示大图，文件显示信息卡。"""
        p = Path(path)
        if self._hover_preview is None:
            lbl = QLabel("", self, Qt.Tool | Qt.FramelessWindowHint
                         | Qt.WindowStaysOnTopHint)
            lbl.setStyleSheet(
                "QLabel{background:#fffdf5; border:1px solid #f0dca6;"
                " border-radius:8px; padding:8px; color:#4a3b22;}")
            self._hover_preview = lbl
        lbl = self._hover_preview
        if p.suffix.lower() in IMAGE_EXTS:
            pm = QPixmap(str(p))
            if pm.isNull():
                self._hide_attach_preview()
                return
            pm = pm.scaled(280, 280, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
            lbl.setPixmap(pm)
            lbl.resize(pm.size() + QSize(16, 16))   # QSS padding 8px 四周
        else:
            try:
                meta = describe_file(str(p))
            except Exception:
                meta = {"icon": "📄", "name": p.name, "kind": "",
                        "size": ""}
            size = meta.get("size") or ""
            lbl.setText('<div style="font-size:26px;">%s</div>'
                        '<div style="font-size:14px;"><b>%s</b></div>'
                        '<div style="font-size:12px; color:#888888;">%s%s</div>'
                        % (meta.get("icon", "📄"),
                           _esc_html(meta.get("name") or p.name),
                           _esc_html(str(meta.get("kind") or "").upper()),
                           (" · " + size) if size else ""))
            lbl.adjustSize()
        # 显示在鼠标附近并整体收进屏幕内
        g = QCursor.pos()
        screen = QApplication.screenAt(g) or QApplication.primaryScreen()
        if screen is not None:
            av = screen.availableGeometry()
            x = max(min(g.x() + 18, av.right() - lbl.width() - 4),
                    av.left() + 4)
            y = max(min(g.y() + 18, av.bottom() - lbl.height() - 4),
                    av.top() + 4)
            lbl.move(x, y)
        lbl.show()
        lbl.raise_()

    def _hide_attach_preview(self):
        if self._hover_preview is not None and self._hover_preview.isVisible():
            self._hover_preview.hide()

    def _flash_feedback(self, text):
        """操作反馈：状态栏 + 鼠标附近气泡双保险（状态栏可能被忽略）。"""
        self._set_status(text)
        try:
            QToolTip.showText(QCursor.pos(), text, self)
        except RuntimeError:
            pass

    # ================= 聊天窗口拖动 =================
    def _drag_chat_window(self, x, y):
        """拖动标题栏；越过边界后立即按阻力返回，不使用慢动画。"""
        bounds = self.screen().availableGeometry() if self.screen() else None
        if bounds is None:
            self.move(x, y)
            return
        max_x = bounds.right() - self.width() + 1
        max_y = bounds.bottom() - self.height() + 1
        clamped_x = max(bounds.left(), min(int(x), max_x))
        clamped_y = max(bounds.top(), min(int(y), max_y))
        # 严格钳制：不会把标题栏拖到屏幕外，也不会产生页面级过冲。
        self.move(clamped_x, clamped_y)


    # ================= 打开 =================
    def _show_caps_notice(self, msg):
        """CapsLock 兜底通知：状态栏显示，4 秒后自动清空。"""
        self._set_status(msg)

        def _clear():
            try:
                self._set_status("")
            except RuntimeError:
                pass   # 窗口已销毁
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(4000, _clear)

    def show_chat(self):
        """打开窗口。配置刚被改过（比如刚登录）时重新加载。"""
        was_logged = bool(self._cfg.get("api_key"))
        self._cfg = self._effective_cfg()
        self._sync_serious_btn()   # 认真模式按钮跟随最新配置
        self._ensure_user_profile_once()
        if ai_config.is_logged_in(self._cfg):
            if not was_logged and not self._history:
                self.show_bubble("咔嚓——大脑通电成功！快问我点什么～")
            self._set_status("")
        else:
            self._set_status("未登录：点「大脑设置」填 API Key 就能聊啦")
        # CapsLock 兜底模块的通知走本窗口状态栏（幂等注册）
        try:
            from ..capslock_fallback import set_notice_callback
            set_notice_callback(self._show_caps_notice)
        except Exception:
            pass
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    def _ensure_user_profile_once(self):
        """新用户初始化：首次打开聊天且未确认过头像时，弹一次选头像。

        「确定」后写配置（不再自动更改）；用户关掉则本次运行不再打扰，
        下次打开再给一次机会（聊天气泡此时回落默认头像吴彦祖）。
        """
        if getattr(self, "_profile_prompted", False):
            return
        self._profile_prompted = True
        if avatar_mod.user_profile_ready():
            return
        try:
            from ..user_profile_dialog import ensure_user_profile
        except ImportError:
            from user_profile_dialog import ensure_user_profile
        if ensure_user_profile(self):
            self._ensure_avatar_resource()
            self._render_history()

    def show_bubble(self, text):
        """兼容外部调用（PetWindow.show_bubble 同名不同义，这里就是聊天气泡）。"""
        self._append_bubble("assistant", text, ghost=True)

    # ================= 事件 =================
    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
        # 消息区滚轮：通知流式重画暂停（QEvent.Wheel 即滚轮；PyQt5 无
        # Qt4 的 QEvent.MouseWheel，误用会每次滚动抛 AttributeError）
        if (self._view_is_built()
                and obj is self._view.viewport()
                and event.type() == QEvent.Wheel):
            self._on_view_wheel()
            return super().eventFilter(obj, event)
        if obj is self._input and event.type() == QEvent.KeyPress:
            # ⌘V（macOS Command = Qt.MetaModifier）兜底入口：剪贴板里是
            # 文件时直接加附件。拖放依赖 macOS 拖拽会话（本应用真机一直
            # 不触发），剪贴板链路完全独立、可靠——Finder 里 ⌘C 复制
            # 文件后到这里 ⌘V 即可。剪贴板没有文件则放行走默认文本粘贴。
            if event.key() == Qt.Key_V and \
                    event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
                try:
                    md = QApplication.clipboard().mimeData()
                    if md.hasUrls():
                        paths = [u.toLocalFile() for u in md.urls()
                                 if u.isLocalFile()]
                        if paths:
                            self._add_attachments(paths)
                            return True
                except Exception:
                    pass
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and \
                    not event.modifiers() & Qt.ShiftModifier:
                self.send()
                return True
        return super().eventFilter(obj, event)

    def closeEvent(self, e):
        self._stream_generation += 1
        if self._stream_start is not None:
            if self._client is not None:
                self._client.cancel()
            # 关窗同样按「已终止」收尾：半截回答保留 + 可继续，
            # 不再伪装成完整回复（与点「■ 停止」一致，2026-11-30）
            self._finish_terminated()
        self._reset_stream_pending()
        # 图片下载线程：窗口销毁前停干净（QThread 对象被销毁时还在跑会崩）
        for w in list(getattr(self, "_img_workers", []) or []):
            try:
                w.stop()
                w.wait(2000)
            except RuntimeError:
                pass
        self._img_workers = []
        if not self._cleanup_client():
            e.ignore()
            self._set_status("上一条请求仍在停止，请稍后关闭")
            return
        super().closeEvent(e)
