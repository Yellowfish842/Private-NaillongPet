"""窗口壳 mixin：消息区视图构建、打开/拖动、附件预览弹窗、事件收尾。"""

from pathlib import Path

from PyQt5.QtCore import Qt, QUrl, QSize
from PyQt5.QtGui import (QPixmap, QCursor, QDesktopServices, QTextDocument)
from PyQt5.QtWidgets import (QLabel, QTextBrowser, QFrame, QApplication,
                             QToolTip)

from .. import ai_config, avatar as avatar_mod
from ...windowops import present
from ..file_extract import describe_file
from ..markdown_render import _esc_html
from .common import IMAGE_EXTS, _flatten_for_model
from .render_mixin import _classic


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
        if _classic(self):
            # 旧版：消息区透出渐变纸面背景
            self._view.setStyleSheet(
                "QTextBrowser{background:transparent; border:none;}")
        else:
            self._view.setStyleSheet("")
        self._body_lay.addWidget(self._view, 1)
        self._view.anchorClicked.connect(self._on_anchor_clicked)
        # 悬停在附件 chip 上弹浮动预览（highlighted：进链接发 href、
        # 离开发空串，正好对应「显示/隐藏预览」两个动作）
        self._view.highlighted.connect(self._on_link_hovered)
        # 滚轮监听：滚动期间暂停流式整泡重画（见 _on_view_wheel）
        self._view.viewport().installEventFilter(self)
        # 右键菜单自定义（默认是 QTextEdit 那套"撤销/粘贴"文本菜单，
        # 对只读消息区毫无意义）：复制选中/复制该条消息/删除该条消息
        self._view.setContextMenuPolicy(Qt.CustomContextMenu)
        self._view.customContextMenuRequested.connect(
            self._on_view_context_menu)
        self._ensure_avatar_resource()

    def _view_message_at(self, pos):
        """右键坐标 → 命中的视图消息 dict（按渲染时登记的区间查找）。"""
        pos_in_doc = self._view.cursorForPosition(pos).position()
        for start, end, msg in getattr(self, "_view_regions", []):
            if start <= pos_in_doc <= end:
                return msg
        return None

    def _on_view_context_menu(self, pos):
        """消息区右键菜单：贴合聊天场景的少而准的操作。"""
        from PyQt5.QtWidgets import QMenu
        menu = QMenu(self._view)
        cursor = self._view.textCursor()
        clip = QApplication.clipboard()
        if cursor.hasSelection():
            menu.addAction("复制选中", lambda: clip.setText(
                cursor.selectedText()))

        msg = self._view_message_at(pos)
        if msg is not None and not msg.get("ghost") \
                and not msg.get("streaming"):
            text = str(msg.get("text") or "")
            if text.strip():
                label = ("复制该条回复" if msg.get("role") == "assistant"
                         else "复制该条提问")
                menu.addAction(label, lambda t=text: clip.setText(t))
            mid = msg.get("id")
            if msg.get("role") == "assistant" and mid:
                menu.addAction("删除该条消息",
                               lambda m=mid: self._delete_reply_pair(m))
        if not menu.actions():
            menu.addAction("复制全部", lambda: clip.setText(
                self._view.toPlainText()))
        menu.exec_(self._view.viewport().mapToGlobal(pos))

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
        elif url.scheme() in ("img", "dl"):
            self._on_image_chip(url.scheme(), url.toString())
        elif url.scheme() in ("http", "https"):
            self._open_remote_image_or_browser(url.toString())

    # ================= 回答图片 chip（🖼 图标 + ⬇ 下载） =================
    @staticmethod
    def _image_chip_parts(scheme, href):
        """img:/dl: 的 href → (本地路径, 直链)。缺失段为空串。

        参数段在渲染侧 base64url 编码（去 = ），两段以 ~ 分隔；
        base64 字母表不含 ~，切分无歧义。"""
        import base64
        body = str(href)[len(scheme) + 1:]
        loc_b, _, rem_b = body.partition("~")

        def _dec(b):
            if not b:
                return ""
            try:
                pad = "=" * (-len(b) % 4)
                return base64.urlsafe_b64decode(b + pad).decode("utf-8")
            except Exception:
                return ""
        return _dec(loc_b), _dec(rem_b)

    def _on_image_chip(self, scheme, href):
        local, remote = self._image_chip_parts(scheme, href)
        if scheme == "dl":
            self._download_image_to_downloads(local, remote)
            return
        # 点 🖼 图标：已缓存 → 本地打开；登记过的缩略图 → 按需下原图
        # 再打开；都没有 → 浏览器（_open_remote_image_or_browser 三态）
        if remote:
            self._open_remote_image_or_browser(remote)
        elif local and Path(local).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(local))

    def _download_image_to_downloads(self, local, remote):
        """点 ⬇：把图存到 ~/Downloads。登记过原图的缩略图存原图
        （没缓存先后台下载，落盘后再存）。"""
        try:
            from ..ai_parts.imgfetch import (cached_image_path,
                                             full_for_preview)
        except Exception:
            return
        orig = full_for_preview(remote) if remote else ""
        target = orig or remote          # 有原图存原图
        src = ""
        if not orig and local and Path(local).is_file():
            src = local                  # 普通图：气泡里嵌的就是本体
        if not src and target:
            src = cached_image_path(target) or ""
        if not src:
            target = target or local     # 本体还没缓存：下载后保存
            if not target:
                return
            worker = getattr(self, "_save_dl_worker", None)
            if worker is not None and worker.isRunning():
                self._flash_feedback("上一张还在下载，稍等一下再点")
                return
            self._set_status("正在下载…")
            from .img_worker import ImageFetchWorker
            worker = ImageFetchWorker([target], self)
            self._save_dl_worker = worker

            def _ready(_url, path):
                self._save_file_to_downloads(Path(path), target)

            def _done(count):
                self._set_status("")
                if not count:
                    self._flash_feedback("下载失败，稍后再试点一次")

            worker.sig_one.connect(_ready)
            worker.sig_done_all.connect(_done)
            self._img_workers = getattr(self, "_img_workers", [])
            self._img_workers.append(worker)
            worker.finished.connect(
                lambda w=worker: self._img_workers.remove(w)
                if w in self._img_workers else None)
            worker.start()
            return
        self._save_file_to_downloads(Path(src), target or remote)

    def _save_file_to_downloads(self, src, url=""):
        """复制图片到 ~/Downloads（重名自动加 (1)(2)…），反馈完整路径。"""
        import shutil
        from urllib.parse import unquote, urlparse
        if not src.is_file():
            self._flash_feedback("文件不在了，保存失败")
            return None
        dl = Path.home() / "Downloads"
        try:
            dl.mkdir(parents=True, exist_ok=True)
        except OSError:
            dl = Path.home()
        stem = ""
        if url:
            try:
                stem = unquote((urlparse(url).path or "").rsplit("/", 1)[-1])
            except Exception:
                stem = ""
        stem = "".join(c for c in stem if c not in '\\/:*?"<>|').strip()
        stem = stem[:60] or src.stem or "图片"
        tail = stem.rsplit(".", 1)
        if len(tail) == 2 and 1 <= len(tail[1]) <= 5 and tail[1].isalnum():
            name = stem                       # 直链名自带扩展名
        else:
            name = stem + (src.suffix.lower() or ".png")
        base, dot, ext = name.rpartition(".")
        if not dot:
            base, ext = name, ""
        dest = dl / name
        n = 1
        while dest.exists():
            dest = dl / (("%s(%d).%s" % (base, n, ext)) if ext
                         else "%s(%d)" % (base, n))
            n += 1
        try:
            shutil.copy2(str(src), str(dest))
        except OSError as e:
            self._flash_feedback("保存失败：%s" % e)
            return None
        self._flash_feedback("已保存到 %s" % dest)
        return dest

    def _open_remote_image_or_browser(self, target):
        """点气泡里的图：已登记的原图先按需下载（落 image_cache）再
        本地打开；已缓存或不是登记过的原图 → 原行为（浏览器打开）。

        壁纸轻量预览链路（2026-12-11）：fetch_image 用缩略图校验并登记
        原图映射，回答嵌缩略图；用户这一刻点图才下载几 MB 的原图。
        """
        try:
            from ..ai_parts.imgfetch import (cached_image_path,
                                             is_registered_original)
        except Exception:
            QDesktopServices.openUrl(QUrl(target))
            return
        local = cached_image_path(target)
        if local:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(local)))
            return
        if not is_registered_original(target):
            QDesktopServices.openUrl(QUrl(target))
            return
        worker = getattr(self, "_orig_fetch_worker", None)
        if worker is not None and worker.isRunning():
            return                      # 同一张原图正在下载，不重复开线程
        self._set_status("正在下载原图…")
        from .img_worker import ImageFetchWorker
        worker = ImageFetchWorker([target], self)
        self._orig_fetch_worker = worker

        def _ready(_url, path):
            self._set_status("")
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            self._flash_feedback("原图已下载并打开")

        def _done(count):
            if not count:
                self._set_status("")
                # 下载失败（图源挂了）：退回浏览器看能不能在线打开
                QDesktopServices.openUrl(QUrl(target))

        worker.sig_one.connect(_ready)
        worker.sig_done_all.connect(_done)
        # 挂进统一收尸列表：关窗口时 stop()+wait()（closeEvent）
        self._img_workers = getattr(self, "_img_workers", [])
        self._img_workers.append(worker)
        worker.finished.connect(
            lambda w=worker: self._img_workers.remove(w)
            if w in self._img_workers else None)
        worker.start()

    # ================= 附件 chip 悬停预览 =================
    @staticmethod
    def _href_str(link):
        """highlighted 信号参数量成 href 字符串：Qt5 的 highlighted
        可能给 QUrl 也可能给 str（PyQt 的 str(QUrl) 是 repr，直接
        str() 会把 'attach:3' 变成 "PyQt5.QtCore.QUrl('attach:3')"，
        必须走 toString()）。"""
        if link is None:
            return ""
        if hasattr(link, "toString"):
            try:
                return str(link.toString())
            except Exception:
                return ""
        return str(link)

    def _on_link_hovered(self, link):
        """鼠标悬停消息区链接：attach: 附件 chip / img: 与 dl: 回答
        图片 chip → 弹浮动预览（dl: 同样出预览，鼠标从图标挪到下载
        钮预览不闪断）；悬停其它链接或移开（发空串）→ 收起预览。"""
        s = self._href_str(link)
        path = None
        if s.startswith("attach:"):
            path = self._attach_hrefs.get(s)
        elif s.startswith(("img:", "dl:")):
            path = self._image_chip_parts(s.split(":", 1)[0], s)[0]
        if path and Path(path).exists():
            self._show_attach_preview(path)
        else:
            self._hide_attach_preview()

    def _show_attach_preview(self, path):
        """在鼠标附近弹出无边框小窗：图片显示大图，文件显示信息卡。"""
        p = Path(path)
        if self._hover_preview is None:
            if _classic(self):
                # 旧版：无边框奶黄小卡（QSS 圆角描边，padding 8px 四周）
                lbl = QLabel("", self, Qt.Tool | Qt.FramelessWindowHint
                             | Qt.WindowStaysOnTopHint)
                lbl.setStyleSheet(
                    "QLabel{background:#fffdf5; border:1px solid #f0dca6;"
                    " border-radius:8px; padding:8px; color:#4a3b22;}")
            else:
                lbl = QLabel("", self, Qt.Tool | Qt.WindowStaysOnTopHint)
                lbl.setWindowTitle("附件预览")
                lbl.setAlignment(Qt.AlignCenter)
                lbl.setMargin(4)
            self._hover_preview = lbl
        lbl = self._hover_preview
        if p.suffix.lower() in IMAGE_EXTS:
            pm = QPixmap(str(p))
            if pm.isNull():
                # heic 等 Qt 不解码的格式：读转码产物再试一次
                from ..image_convert import convert_image
                converted = convert_image(str(p))
                if converted:
                    pm = QPixmap(converted)
            if pm.isNull():
                self._hide_attach_preview()
                return
            pm = pm.scaled(280, 280, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
            lbl.setPixmap(pm)
            lbl.resize(pm.size() + QSize(16, 16) if _classic(self)
                       else pm.size() + QSize(12, 12))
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

    # ================= 模型/账号快速切换（会话级多账号） =================
    def _build_model_switcher(self):
        """工具行的模型切换钮：按钮 + 「文件夹式」层级菜单。

        2026-12-09 改版（用户要求）：一个接口账号 = 一个可收起的子菜单
        （像文件夹），悬停账号名展开它的模型清单、移开自动收起——
        单账号模型再多也不会把下拉撑爆。选某个模型 = 当前对话改用该
        账号的 Key + 该模型（写进会话 brain，只影响这一个对话，实现
        「每个对话独立切模型/换 Key」）。
        """
        from PyQt5.QtWidgets import QToolButton, QMenu
        btn = QToolButton()
        btn.setPopupMode(QToolButton.InstantPopup)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(
            "切换当前对话用的模型/接口账号（账号是文件夹，悬停展开）。\n"
            "只影响这个对话；想新增或编辑账号，去「设置」的接口账号库。")
        btn.setMenu(QMenu(btn))
        btn.setMaximumWidth(190)       # 长模型名省略号显示，不撑爆工具行
        self._cmb_model = btn          # 属性名沿用（多处调用刷新）
        self._refresh_model_switcher()
        return btn

    @staticmethod
    def _elide(text, limit=18):
        t = (text or "").strip()
        return t if len(t) <= limit else t[:limit - 1] + "…"

    def _refresh_model_switcher(self):
        """按账号库 + 当前会话选择重填「账号文件夹」菜单与按钮文本。"""
        btn = getattr(self, "_cmb_model", None)
        if btn is None:
            return
        cfg = ai_config.load_config()
        accounts = ai_config.get_accounts(cfg)
        brain = (self._session or {}).get("brain") or {}
        cur_acc = str(brain.get("account_id") or "").strip()
        cur_model = str(brain.get("model") or "").strip()
        # 会话未显式选过 → 落到全局当前连接（默认账号 + 当前模型）
        if not cur_acc:
            act = ai_config.active_account(cfg)
            cur_acc = act["id"] if act else ""
        if not cur_model:
            cur_model = str(cfg.get("model") or "").strip()
        menu = btn.menu()
        # clear() 只摘除 action、不销毁旧子菜单（Qt 把 ownership 置 0 后旧
        # QMenu 仍挂在 menu 的父子链上）。刷新频繁时会越积越多，还可能干扰
        # findChildren 之类的查找，这里显式销毁上一轮的子菜单。
        for act in menu.actions():
            sm = act.menu()
            if sm is not None:
                sm.setParent(None)
                sm.deleteLater()
        menu.clear()
        if not accounts:
            btn.setText("未登录")
            btn.setEnabled(False)
            act = menu.addAction("未登录 · 去「设置」添加账号")
            act.setEnabled(False)
            return
        btn.setEnabled(True)
        cur_acc_name = ""
        for acc in accounts:
            models = ai_config.account_models(acc)
            # 当前会话模型即使不在账号清单里也要能显示（手动改过的模型）
            if acc["id"] == cur_acc and cur_model and cur_model not in models:
                models = [cur_model] + models
            is_cur = acc["id"] == cur_acc
            if is_cur:
                cur_acc_name = acc.get("name") or ""
            sub = menu.addMenu("%s（%d 个模型）%s" % (
                acc["name"], len(models), " ·当前" if is_cur else ""))
            sub.setToolTip("「%s」的模型文件夹：悬停展开，滚轮翻页"
                           % acc["name"])
            self._fill_account_folder(sub, acc, models,
                                      cur_model if is_cur else "")
        # 按钮显示当前生效选择（过长省略号；账号名放悬停提示里）
        btn.setText(self._elide(cur_model or cur_acc_name or "选择模型"))
        btn.setToolTip(
            "当前：%s · %s\n账号是文件夹，悬停展开模型清单（可滚动）；"
            "只影响这个对话。\n想新增或编辑账号，去「设置」的接口账号库。"
            % (self._elide(cur_acc_name or "默认账号", 20),
               cur_model or "默认模型"))

    def _fill_account_folder(self, sub, acc, models, cur_model):
        """往账号「文件夹」子菜单里塞一个可滚动的模型列表。

        一个接口可能拉回几百个模型：普通 QMenu 会把几百行直接铺满
        屏幕，所以子菜单内容改用内嵌 QListWidget（QWidgetAction）——
        高度封顶约 360px，滚轮/方向键翻页，当前项加粗 + ✓ 置顶区，
        点一下即生效并收起全部菜单。
        """
        from PyQt5.QtWidgets import QWidgetAction, QListWidget, QListWidgetItem
        if not models:
            a0 = sub.addAction("（该账号没有模型清单）")
            a0.setEnabled(False)
            return
        try:
            classic = self._is_classic()
        except Exception:
            classic = False
        hover = "#fff4d6" if classic else "#e8f0fe"
        sel = "#ffedb3" if classic else "#d3e3fd"
        lw = QListWidget()
        lw.setFrameShape(QFrame.NoFrame)
        lw.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lw.setFocusPolicy(Qt.NoFocus)
        row_h = 26
        lw.setFixedHeight(min(360, len(models) * row_h + 8))
        lw.setFixedWidth(240)
        lw.setStyleSheet(
            "QListWidget{background:transparent; border:none; outline:0;}"
            "QListWidget::item{padding:4px 10px; border-radius:6px;}"
            "QListWidget::item:hover{background:%s;}"
            "QListWidget::item:selected{background:%s;}" % (hover, sel))
        for m in models:
            picked = bool(cur_model) and m == cur_model
            it = QListWidgetItem(("✓ " if picked else "") + m)
            it.setData(Qt.UserRole, m)
            it.setToolTip(m)
            lw.addItem(it)   # 必须先入列，setCurrentItem 对未添加的项无效
            if picked:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
                lw.setCurrentItem(it)
                lw.scrollToItem(it)
        lw.itemClicked.connect(
            lambda it, aid=acc["id"], s=sub:
            self._pick_model_from_folder(it, aid, s))
        lw.itemActivated.connect(
            lambda it, aid=acc["id"], s=sub:
            self._pick_model_from_folder(it, aid, s))
        wa = QWidgetAction(sub)
        wa.setDefaultWidget(lw)
        sub.addAction(wa)

    def _pick_model_from_folder(self, item, acc_id, sub):
        """点中文件夹列表里的模型：收起全部菜单并应用选择。"""
        model = item.data(Qt.UserRole) if item is not None else None
        if not model:
            return
        try:
            sub.closeAll()          # 收起整条弹出菜单链
        except Exception:
            pass
        self._apply_model_choice(acc_id, model)

    def _apply_model_choice(self, acc_id, model):
        """在菜单里点中某账号的某模型：写进当前会话 brain 并即时生效。"""
        if self._session is not None:
            brain = self._session_brain_of(self._session)
            brain["account_id"] = acc_id
            brain["model"] = model
            self._session["brain"] = dict(brain)
            self._session_sync()
        else:
            cfg = ai_config.load_config()
            cfg["model"] = model
            ai_config.set_active_account(cfg, acc_id)
            acct = ai_config.get_account(cfg, acc_id)
            if acct is not None:
                ai_config.apply_account(cfg, acct)
            ai_config.save_config(cfg)
        self.refresh_config()
        self._trace_event("model_switch", account=acc_id, model=model)
        acc_name = ""
        acct = ai_config.get_account(ai_config.load_config(), acc_id)
        if acct is not None:
            acc_name = acct.get("name") or ""
        self._flash_feedback("这个对话已切到「%s」用 %s · %s"
                             % ((self._session or {}).get("title")
                                or "当前对话", acc_name or acc_id, model))
        self._refresh_model_switcher()



    # ================= 聊天窗口拖动 =================
    def _drag_chat_window(self, x, y):
        """拖动标题栏；越过边界后立即按阻力返回，不使用慢动画。

        classic 无边框窗的 TitleBar.mouseMoveEvent 依赖本方法
        （minimal 用系统标题栏拖动，不会走到这里）。"""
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
        self._ensure_user_profile_once()
        if ai_config.is_logged_in(self._cfg):
            if not was_logged and not self._history:
                self.show_bubble("咔嚓——大脑通电成功！快问我点什么～")
            self._set_status("")
        else:
            self._set_status("未登录：点「设置」填接口密钥就能聊啦")
        # CapsLock 兜底模块的通知走本窗口状态栏（幂等注册）
        try:
            from ..capslock_fallback import set_notice_callback
            set_notice_callback(self._show_caps_notice)
        except Exception:
            pass
        # 统一走呈现层：macOS 上最小化过的窗口直接 show() 不会离开
        # Dock（2026-12-09 用户反馈「最小化之后页面就无法再次打开」），
        # present() 会先清最小化位再 show/raise/activate。
        present(self, self._input)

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
        from ..user_profile_dialog import ensure_user_profile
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
        # 会话表防抖落盘（_sessions_flush_later）：关窗前把未写的脏数据
        # 强制刷进去，300ms 窗口期内退出也不丢最后一次改动
        flush = getattr(self, "_sessions_flush_now", None)
        if callable(flush):
            flush()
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
