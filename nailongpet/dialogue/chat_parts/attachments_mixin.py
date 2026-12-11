"""附件 mixin：文件选择、输入框胶囊、拖放、缩略图与悬停预览。"""

import base64
from pathlib import Path

from PyQt5.QtCore import Qt, QUrl, QBuffer, QIODevice, QRect, QRectF, \
    QPointF
from PyQt5.QtGui import (QFont, QFontMetrics, QPixmap, QTextDocument,
                         QTextImageFormat, QTextCharFormat, QPainter, QPen,
                         QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent)
from PyQt5.QtWidgets import (QFileDialog, QWidget, QGraphicsBlurEffect,
                             QGraphicsScene)

from ..file_extract import describe_file
from .common import (MAX_ATTACHMENTS, IMAGE_EXTS, _SUPPORTED_EXTS,
                     MEDIA_EXTS, _input_capsule_label)


class _DragOverlay(QWidget):
    """拖放悬停遮罩：模糊窗口快照 + 冷色薄雾 + 虚线投放框 + 大号「+」。

    文件拖到聊天窗上时盖满整窗（含标题栏），松开/拖离即收起。
    WA_TransparentForMouseEvents + setAcceptDrops(False)：遮罩绝不
    截胡鼠标与拖放事件链（Qt 路径继续上抛窗口，原生桥路径照常 drop）。
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAcceptDrops(False)
        self._bg = None    # 模糊后的窗口快照（QPixmap，可为 None）
        self.hide()

    def set_background(self, pixmap):
        self._bg = pixmap
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            w, h = float(self.width()), float(self.height())
            # 底：模糊快照（毛玻璃），截不到就铺冷色底
            if self._bg is not None and not self._bg.isNull():
                p.drawPixmap(self.rect(), self._bg)
            else:
                p.fillRect(self.rect(), QColor(244, 248, 255))
            # 冷色薄雾再盖一层，让投放提示更突出
            p.fillRect(self.rect(), QColor(244, 248, 255, 130))
            # 内缩虚线框 = 可投放区域
            pen = QPen(QColor(43, 91, 215, 140), 2, Qt.CustomDashLine)
            pen.setDashPattern([6, 4])
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(10.5, 10.5, w - 21, h - 21), 16, 16)
            # 中央白圆 + 蓝色大「+」
            cx, cy, r = w / 2.0, h / 2.0 - 14.0, 46.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawEllipse(QPointF(cx, cy), r, r)
            p.setPen(QPen(QColor(224, 169, 47, 110), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), r, r)
            p.setPen(QPen(QColor("#e0a92f"), 8, Qt.SolidLine, Qt.RoundCap))
            arm = 19.0
            p.drawLine(QPointF(cx - arm, cy), QPointF(cx + arm, cy))
            p.drawLine(QPointF(cx, cy - arm), QPointF(cx, cy + arm))
            # 提示文案
            f = QFont(self.font())
            f.setPixelSize(15)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor("#8a5a12"))
            p.drawText(QRectF(0, cy + r + 12, w, 22),
                       Qt.AlignHCenter | Qt.AlignTop, "松开添加到对话")
            f2 = QFont(self.font())
            f2.setPixelSize(12)
            p.setFont(f2)
            p.setPen(QColor("#b09a70"))
            p.drawText(QRectF(0, cy + r + 36, w, 18),
                       Qt.AlignHCenter | Qt.AlignTop,
                       "图片、视频、文档、代码、文件夹都能识别")
        finally:
            p.end()


class AttachmentsMixin(object):
    # ================= 附件输入（图片 + 文件） =================
    def _pick_files(self):
        if self._attachment_count() >= MAX_ATTACHMENTS:
            self._set_status("一次最多带 %d 个附件哦" % MAX_ATTACHMENTS)
            return
        room = MAX_ATTACHMENTS - self._attachment_count()
        paths, _f = QFileDialog.getOpenFileNames(
            self, "选择图片或文件（可多选）", "",
            "常用文件 (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.heic *.heif "
            "*.md *.markdown *.txt *.log *.csv *.json *.xml *.yml *.yaml "
            "*.py *.js *.ts *.jsx *.tsx *.java *.c *.h *.cpp *.hpp *.cs "
            "*.go *.rs *.rb *.php *.sh *.sql *.html *.css *.ipynb "
            "*.docx *.pptx *.xlsx *.pdf *.rtf *.doc *.odt *.pages *.ppt *.xls);;"
            "视频/音频 (*.mp4 *.mov *.avi *.mkv *.webm *.flv *.wmv *.m4v "
            "*.mpg *.mpeg *.3gp *.mp3 *.wav *.m4a *.aac *.flac *.ogg "
            "*.opus *.wma *.amr *.aiff);;"
            "所有文件 (*)")
        self._add_attachments(paths[:room])

    def _attachment_count(self):
        return (len(self._pending_images) + len(self._pending_files)
                + len(self._pending_dirs) + len(self._pending_media))

    def _add_attachments(self, paths):
        """把拖入/选择的文件分流：图片进 _pending_images、文档进
        _pending_files、文件夹进 _pending_dirs（发送时转目录树清单）；
        新增的以胶囊图片字符嵌入输入框光标处。"""
        added_paths = []
        unsupported = []
        for p in paths:
            if not p:
                continue
            if self._attachment_count() >= MAX_ATTACHMENTS:
                self._set_status("一次最多带 %d 个附件哦" % MAX_ATTACHMENTS)
                break
            path = Path(p)
            suffix = path.suffix.lower()
            if path.is_dir():
                pending, dup = self._pending_dirs, (p in self._pending_dirs)
            elif not path.is_file():
                continue
            elif suffix in IMAGE_EXTS:
                pending, dup = self._pending_images, (p in self._pending_images)
            elif suffix in MEDIA_EXTS:
                pending, dup = self._pending_media, (p in self._pending_media)
            elif suffix in _SUPPORTED_EXTS:
                pending, dup = self._pending_files, (p in self._pending_files)
            else:
                unsupported.append(path.name)
                continue
            if dup:
                continue
            pending.append(str(p))
            added_paths.append(str(p))
        if added_paths:
            self._insert_capsules(added_paths)
            if unsupported:
                self._set_status("已添加 %d 个附件；「%s」类型暂不支持"
                                 % (len(added_paths), "、".join(unsupported[:3])))
            else:
                self._set_status("")
        elif unsupported:
            self._set_status("暂不支持「%s」（图片/md/docx/pptx/xlsx/pdf/代码/文件夹等可以）"
                             % "、".join(unsupported[:3]))

    def _file_meta(self, path):
        return describe_file(path)

    # ================= 输入框内嵌附件胶囊 =================
    def _capsule_pixmap(self, path, is_image, is_media=False):
        """渲染输入框内嵌的附件胶囊位图（QPainter 画，视觉与气泡 chip
        同风格：浅灰圆角底 + 图标 + 文件名[类型]）。按 2x 渲染保证
        高分屏清晰，QTextImageFormat 里写逻辑尺寸。"""
        label = _input_capsule_label(path, is_image)
        font = QFont(self._input.font())
        font.setPixelSize(10)
        font.setBold(True)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(label)
        icon_w = 12
        # 胶囊高 20px ≈ 输入框 13px 字号的行高（约 17-18px）略高一点，
        # 配合 QTextImageFormat.AlignBottom 底对齐，与文字视觉居中
        h = 20
        w = 8 + icon_w + 4 + text_w + 8
        dpr = 2.0
        pm = QPixmap(int(w * dpr), int(h * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        try:
            p.setRenderHint(QPainter.Antialiasing, True)
            rect = QRectF(0.5, 0.5, w - 1, h - 1)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#fdf6e3"))
            p.drawRoundedRect(rect, 8, 8)
            p.setPen(QPen(QColor("#e8dcb8"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect, 8, 8)
            # 图标：图片用真实缩略图，文档用 emoji（heic 等 Qt 不认的
            # 格式先读转码产物，转不了退回 emoji 图标）
            if is_image:
                thumb = QPixmap(str(path))
                if thumb.isNull():
                    from ..image_convert import convert_image
                    converted = convert_image(path)
                    if converted:
                        thumb = QPixmap(converted)
                if not thumb.isNull():
                    thumb = thumb.scaled(icon_w, icon_w, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation)
                    p.drawPixmap(8, (h - thumb.height()) // 2, thumb)
                else:
                    self._draw_capsule_icon(p, font, 8, icon_w, h, "🖼")
            elif is_media:
                self._draw_capsule_icon(
                    p, font, 8, icon_w, h,
                    "🎬" if Path(path).suffix.lower() not in (
                        ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg",
                        ".opus", ".wma", ".amr", ".aiff") else "🎵")
            else:
                self._draw_capsule_icon(
                    p, font, 8, icon_w, h, _input_capsule_label(path, False)[0])
            p.setFont(font)
            p.setPen(QColor("#8a5a12"))
            p.drawText(QRect(8 + icon_w + 4, 0, text_w + 2, h),
                       Qt.AlignVCenter | Qt.AlignLeft, label)
        finally:
            p.end()
        return pm

    @staticmethod
    def _draw_capsule_icon(p, font, x, icon_w, h, icon):
        icon_font = QFont(font)
        icon_font.setPixelSize(11)
        icon_font.setBold(False)
        p.setFont(icon_font)
        p.setPen(QColor("#3a3a3c"))
        p.drawText(QRect(x, 0, icon_w, h), Qt.AlignCenter, icon)

    def _insert_capsules(self, paths):
        """把新加入的附件以胶囊形式插入输入框光标处（用户要求：胶囊
        直接嵌入对话文本之中，而不是悬浮在输入框上方）。

        每个胶囊是文档里的一个内联图片字符（QTextImageFormat，资源名
        chip:<id>），跟文字一起换行、删除；退格删掉胶囊字符即移除
        附件——_sync_chips_with_document 在 textChanged 里对账。
        """
        cursor = self._input.textCursor()
        for p in paths:
            is_image = (Path(p).is_file()
                        and Path(p).suffix.lower() in IMAGE_EXTS)
            is_media = (Path(p).is_file()
                        and Path(p).suffix.lower() in MEDIA_EXTS)
            cid = "c%d" % self._chip_seq
            self._chip_seq += 1
            self._file_chips[cid] = str(p)
            pm = self._capsule_pixmap(p, is_image, is_media=is_media)
            name = "chip:%s" % cid
            self._input.document().addResource(
                QTextDocument.ImageResource, QUrl(name), pm)
            fmt = QTextImageFormat()
            fmt.setName(name)
            dpr = pm.devicePixelRatio() or 1.0
            fmt.setWidth(pm.width() / dpr)
            fmt.setHeight(pm.height() / dpr)
            # 底对齐：胶囊底边贴行底（而非默认的坐在基线上），
            # 与 13px 输入文字视觉居中，不再「浮」在文字上方
            fmt.setVerticalAlignment(QTextCharFormat.AlignBottom)
            fmt.setToolTip(str(p))    # 悬停胶囊可看完整路径
            cursor.insertImage(fmt)
            cursor.insertText(" ")
        self._input.setTextCursor(cursor)
        self._input.setFocus()

    def _doc_chip_ids(self):
        """扫描输入文档，返回仍存在的胶囊 id 集合。"""
        found = set()
        block = self._input.document().firstBlock()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fmt = it.fragment().charFormat()
                if fmt.isImageFormat():
                    name = fmt.toImageFormat().name()
                    if name.startswith("chip:"):
                        found.add(name[len("chip:"):])
                it += 1
            block = block.next()
        return found

    def _sync_chips_with_document(self):
        """输入文档变化后对账：胶囊字符被删掉 = 对应附件被移除。

        用户直接在文本里退格删除胶囊（或全选清空），待发附件列表
        跟着更新——胶囊与附件状态永远一致，无需独立的 ✕ 按钮。
        """
        if not self._file_chips:
            return
        present = self._doc_chip_ids()
        for cid, path in list(self._file_chips.items()):
            if cid in present:
                continue
            del self._file_chips[cid]
            if path in self._pending_images:
                self._pending_images.remove(path)
            if path in self._pending_files:
                self._pending_files.remove(path)
            if path in self._pending_dirs:
                self._pending_dirs.remove(path)
            if path in self._pending_media:
                self._pending_media.remove(path)

    def _clear_pending_attachments(self):
        self._pending_images = []
        self._pending_files = []
        self._pending_dirs = []
        self._pending_media = []
        self._file_chips = {}

    def _thumb_data_url(self, path, side=320):
        """聊天页内嵌预览：缩略图转 base64 data URL（按文件缓存）。"""
        path = str(path)
        try:
            st = Path(path).stat()
            key = (str(path), st.st_mtime_ns, st.st_size)
        except OSError:
            return ""
        cached = self._thumb_cache.get(key)
        if cached is not None:
            return cached
        url = ""
        pm = QPixmap(path)
        if pm.isNull():
            from ..image_convert import convert_image
            converted = convert_image(path)
            if converted:
                pm = QPixmap(converted)
        if not pm.isNull():
            scaled = pm.scaled(side, side, Qt.KeepAspectRatio,
                               Qt.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            scaled.save(buf, "PNG")
            url = "data:image/png;base64," + base64.b64encode(
                bytes(buf.data())).decode("ascii")
        self._thumb_cache[key] = url
        return url

    # ---- 拖放悬停遮罩：大「+」+ 模糊页面（用户要求 2026-11-28） ----
    def _blurred_snapshot(self):
        """截当前窗口内容做高斯模糊（毛玻璃底）。截不到返回 None，
        遮罩退化为纯冷色底。"""
        try:
            pm = self.grab()
        except Exception:
            return None
        if pm.isNull():
            return None
        try:
            scene = QGraphicsScene()
            item = scene.addPixmap(pm)
            eff = QGraphicsBlurEffect()
            eff.setBlurRadius(14)
            eff.setBlurHints(QGraphicsBlurEffect.QualityHint)
            item.setGraphicsEffect(eff)
            out = QPixmap(pm.size())
            out.setDevicePixelRatio(pm.devicePixelRatio() or 1.0)
            out.fill(QColor(244, 248, 255))
            p = QPainter(out)
            try:
                p.setRenderHint(QPainter.SmoothPixmapTransform, True)
                scene.render(p, QRectF(0, 0, out.width(), out.height()),
                             QRectF(0, 0, pm.width(), pm.height()))
            finally:
                p.end()
            item.setGraphicsEffect(None)
            return out
        except Exception:
            return pm    # 模糊失败退回原图（仍有薄雾层兜底）

    def _show_drag_overlay(self):
        """进入拖放悬停：整窗盖模糊遮罩 + 大「+」（幂等）。"""
        if self._drag_overlay is None:
            self._drag_overlay = _DragOverlay(self)
        ov = self._drag_overlay
        if ov.isVisible():
            return
        ov.setGeometry(self.rect())
        ov.set_background(self._blurred_snapshot())
        ov.show()
        ov.raise_()

    def _hide_drag_overlay(self):
        # isVisibleTo(父窗)：只看遮罩自身显隐、不受父窗是否已 show 影响
        # （未显示窗口里 isVisible() 恒为 False，会漏掉 hide）
        ov = self._drag_overlay
        if ov is not None and ov.isVisibleTo(self):
            ov.hide()

    def _on_native_drag_state(self, state):
        """macOS 原生拖放桥的状态回调：enter=文件悬停 / leave=离开或
        已放置。原生桥接管了 QNSView 拖放回调后 Qt 的 dragEnter/Leave
        事件不再触发，遮罩全靠这条通知。"""
        if state == "enter":
            self._show_drag_overlay()
        else:
            self._hide_drag_overlay()

    # ---- 拖放观测：真机拖不进时靠 [DND] 日志定位事件是否到达 Qt 层 ----
    @staticmethod
    def _dnd_log(msg):
        try:
            import sys as _sys
            print("[DND] %s" % msg, file=_sys.stderr, flush=True)
        except Exception:
            pass

    def dragEnterEvent(self, e: QDragEnterEvent):
        md = e.mimeData()
        self._dnd_log("dragEnter urls=%s formats=%s"
                      % (md.hasUrls(), [f for f in md.formats()][:5]))
        if md.hasUrls():
            e.acceptProposedAction()
            self._show_drag_overlay()    # 文件进窗：大「+」+ 页面模糊
        else:
            e.ignore()

    def dragMoveEvent(self, e: QDragMoveEvent):
        # 技术栈方案关键坑（macOS/Qt）：dragEnterEvent 与 dragMoveEvent
        # 必须同时放行——拖拽悬停期间 Qt 持续发 QDragMoveEvent，只在
        # enter 里接受的话，macOS 上移动一下鼠标投放就被判定为拒绝，
        # dropEvent 永远不触发（此前拖不进的真因）。
        # 不打日志：悬停期间高频触发，会刷爆日志文件。
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._show_drag_overlay()    # 幂等：已显示则无副作用
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        # 拖离窗口/按 Esc 取消：收起遮罩（原生桥路径由 conclude 通知）
        self._hide_drag_overlay()
        super().dragLeaveEvent(e)

    def dropEvent(self, e: QDropEvent):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        self._dnd_log("drop %d 个文件: %s" % (len(paths), paths[:3]))
        self._hide_drag_overlay()        # 放下即收起，别挡住附件胶囊反馈
        if paths:
            self._add_attachments(paths)
        e.acceptProposedAction()

    def showEvent(self, e):
        super().showEvent(e)
        # macOS/Qt5 保险：个别场景下窗口显示前设置的 acceptDrops 对应的
        # NSView 拖放注册会在显示时被重置——显示后再确认一次（幂等）。
        if not self.acceptDrops():
            self._dnd_log("show 后 acceptDrops 被重置，重新开启")
            self.setAcceptDrops(True)
        # macOS 原生拖放桥（幂等）：Qt 的 pasteboard 转换在新系统上对
        # Finder 拖拽读不到内容（详见 dnd_bridge 模块注释）——桥在
        # ObjC 层直接接管 QNSView 拖放回调并回调 _add_attachments。
        try:
            # dnd_bridge 在 dialogue/ 下（拆分时漏改相对层级，曾导致
            # Finder 拖放桥静默失效退回纯 Qt 路径——见 nailongpet.log）
            from .. import dnd_bridge
            dnd_bridge.set_logger(self._dnd_log)
            dnd_bridge.install_for_window(self, self._add_attachments,
                                          self._on_native_drag_state)
        except Exception as exc:
            self._dnd_log("原生桥安装异常: %s" % exc)
