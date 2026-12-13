from pathlib import Path

from ...colors import PALETTE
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


class WindowChromeMixin:

    def _build_view(self):
        self._view = QTextBrowser()
        self._view.setFrameShape(QFrame.NoFrame)
        self._view.setOpenLinks(False)
        self._view.setOpenExternalLinks(False)
        self._view.document().setUndoRedoEnabled(False)
        self._view.setAcceptDrops(False)
        self._view.viewport().setAcceptDrops(False)
        if _classic(self):
            self._view.setStyleSheet(
                "QTextBrowser{background:transparent; border:none;}")
        else:
            self._view.setStyleSheet("")
        self._body_lay.addWidget(self._view, 1)
        self._view.anchorClicked.connect(self._on_anchor_clicked)
        self._view.highlighted.connect(self._on_link_hovered)
        self._view.viewport().installEventFilter(self)
        self._view.setContextMenuPolicy(Qt.CustomContextMenu)
        self._view.customContextMenuRequested.connect(
            self._on_view_context_menu)
        self._ensure_avatar_resource()

    def _view_message_at(self, pos):
        pos_in_doc = self._view.cursorForPosition(pos).position()
        for start, end, msg in getattr(self, "_view_regions", []):
            if start <= pos_in_doc <= end:
                return msg
        return None

    def _on_view_context_menu(self, pos):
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
        try:
            doc = self._view.document()
        except RuntimeError:
            return
        url = QUrl("nailong-avatar")
        existing = doc.resource(QTextDocument.ImageResource, url)
        if existing is None or existing.isNull():
            doc.addResource(QTextDocument.ImageResource, url,
                            avatar_mod.load_avatar(56))
        doc.addResource(QTextDocument.ImageResource, QUrl("user-avatar"),
                        avatar_mod.load_user_avatar(56))

    def _on_user_avatar_changed(self):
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
        if url.scheme() == "attach":
            return
        if url.scheme() == "think":
            self._toggle_thinking(
                url.toString()[len("think:"):].split("#")[0])
        elif url.scheme() == "copy":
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
            self._delete_reply_pair(
                url.toString()[len("delmsg:"):].split("#")[0])
        elif url.scheme() == "cont":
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

    @staticmethod
    def _image_chip_parts(scheme, href):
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
        if remote:
            self._open_remote_image_or_browser(remote)
        elif local and Path(local).is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(local))

    def _download_image_to_downloads(self, local, remote):
        try:
            from ..ai_parts.imgfetch import (cached_image_path,
                                             full_for_preview)
        except Exception:
            return
        orig = full_for_preview(remote) if remote else ""
        target = orig or remote
        src = ""
        if not orig and local and Path(local).is_file():
            src = local
        if not src and target:
            src = cached_image_path(target) or ""
        if not src:
            target = target or local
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
            name = stem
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
            return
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
                QDesktopServices.openUrl(QUrl(target))

        worker.sig_one.connect(_ready)
        worker.sig_done_all.connect(_done)
        self._img_workers = getattr(self, "_img_workers", [])
        self._img_workers.append(worker)
        worker.finished.connect(
            lambda w=worker: self._img_workers.remove(w)
            if w in self._img_workers else None)
        worker.start()

    @staticmethod
    def _href_str(link):
        if link is None:
            return ""
        if hasattr(link, "toString"):
            try:
                return str(link.toString())
            except Exception:
                return ""
        return str(link)

    def _on_link_hovered(self, link):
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
        p = Path(path)
        if self._hover_preview is None:
            if _classic(self):
                lbl = QLabel("", self, Qt.Tool | Qt.FramelessWindowHint
                             | Qt.WindowStaysOnTopHint)
                lbl.setStyleSheet(
                    "QLabel{background:#fffdf5; border:1px solid #f0dca6;"
                    " border-radius:8px; padding:8px; color:%s;}" % PALETTE["ink"])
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
        self._set_status(text)
        try:
            QToolTip.showText(QCursor.pos(), text, self)
        except RuntimeError:
            pass

    def _build_model_switcher(self):
        from PyQt5.QtWidgets import QToolButton, QMenu
        btn = QToolButton()
        btn.setPopupMode(QToolButton.InstantPopup)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(
            "切换当前对话用的模型/接口账号（账号是文件夹，悬停展开）。\n"
            "只影响这个对话；想新增或编辑账号，去「设置」的接口账号库。")
        btn.setMenu(QMenu(btn))
        btn.setMaximumWidth(190)
        self._cmb_model = btn
        self._refresh_model_switcher()
        return btn

    @staticmethod
    def _elide(text, limit=18):
        t = (text or "").strip()
        return t if len(t) <= limit else t[:limit - 1] + "…"

    def _refresh_model_switcher(self):
        btn = getattr(self, "_cmb_model", None)
        if btn is None:
            return
        cfg = ai_config.load_config()
        accounts = ai_config.get_accounts(cfg)
        brain = (self._session or {}).get("brain") or {}
        cur_acc = str(brain.get("account_id") or "").strip()
        cur_model = str(brain.get("model") or "").strip()
        if not cur_acc:
            act = ai_config.active_account(cfg)
            cur_acc = act["id"] if act else ""
        if not cur_model:
            cur_model = str(cfg.get("model") or "").strip()
        menu = btn.menu()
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
        btn.setText(self._elide(cur_model or cur_acc_name or "选择模型"))
        btn.setToolTip(
            "当前：%s · %s\n账号是文件夹，悬停展开模型清单（可滚动）；"
            "只影响这个对话。\n想新增或编辑账号，去「设置」的接口账号库。"
            % (self._elide(cur_acc_name or "默认账号", 20),
               cur_model or "默认模型"))

    def _fill_account_folder(self, sub, acc, models, cur_model):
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
            lw.addItem(it)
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
        model = item.data(Qt.UserRole) if item is not None else None
        if not model:
            return
        try:
            sub.closeAll()
        except Exception:
            pass
        self._apply_model_choice(acc_id, model)

    def _apply_model_choice(self, acc_id, model):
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

    def _drag_chat_window(self, x, y):
        bounds = self.screen().availableGeometry() if self.screen() else None
        if bounds is None:
            self.move(x, y)
            return
        max_x = bounds.right() - self.width() + 1
        max_y = bounds.bottom() - self.height() + 1
        clamped_x = max(bounds.left(), min(int(x), max_x))
        clamped_y = max(bounds.top(), min(int(y), max_y))
        self.move(clamped_x, clamped_y)

    def _show_caps_notice(self, msg):
        self._set_status(msg)

        def _clear():
            try:
                self._set_status("")
            except RuntimeError:
                pass
        from PyQt5.QtCore import QTimer
        QTimer.singleShot(4000, _clear)

    def show_chat(self):
        was_logged = bool(self._cfg.get("api_key"))
        self._cfg = self._effective_cfg()
        self._ensure_user_profile_once()
        if ai_config.is_logged_in(self._cfg):
            if not was_logged and not self._history:
                self.show_bubble("咔嚓——大脑通电成功！快问我点什么～")
            self._set_status("")
        else:
            self._set_status("未登录：点「设置」填接口密钥就能聊啦")
        try:
            from ..capslock_fallback import set_notice_callback
            set_notice_callback(self._show_caps_notice)
        except Exception:
            pass
        present(self, self._input)

    def _ensure_user_profile_once(self):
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
        self._append_bubble("assistant", text, ghost=True)

    def eventFilter(self, obj, event):
        from PyQt5.QtCore import QEvent
        if (self._view_is_built()
                and obj is self._view.viewport()
                and event.type() == QEvent.Wheel):
            self._on_view_wheel()
            return super().eventFilter(obj, event)
        if obj is self._input and event.type() == QEvent.KeyPress:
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
        flush = getattr(self, "_sessions_flush_now", None)
        if callable(flush):
            flush()
        if self._stream_start is not None:
            if self._client is not None:
                self._client.cancel()
            self._finish_terminated()
        self._reset_stream_pending()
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
