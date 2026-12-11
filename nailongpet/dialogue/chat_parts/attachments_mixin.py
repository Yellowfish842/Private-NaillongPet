import base64
from pathlib import Path

from ...colors import PALETTE
from PyQt5.QtCore import Qt, QUrl, QBuffer, QIODevice, QRect, QRectF, \
    QPointF
from PyQt5.QtGui import (QFont, QFontMetrics, QPixmap, QTextDocument,
                         QTextImageFormat, QTextCharFormat, QPainter, QPen,
                         QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent)
from PyQt5.QtWidgets import (QFileDialog, QWidget, QGraphicsBlurEffect,
                             QGraphicsScene)

from ..file_extract import describe_file
from ..media_extract import MEDIA_EXTS
from .common import (MAX_ATTACHMENTS, IMAGE_EXTS, _SUPPORTED_EXTS,
                     _input_capsule_label)


class _DragOverlay(QWidget):

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAcceptDrops(False)
        self._bg = None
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
            if self._bg is not None and not self._bg.isNull():
                p.drawPixmap(self.rect(), self._bg)
            else:
                p.fillRect(self.rect(), QColor(244, 248, 255))
            p.fillRect(self.rect(), QColor(244, 248, 255, 130))
            pen = QPen(QColor(43, 91, 215, 140), 2, Qt.CustomDashLine)
            pen.setDashPattern([6, 4])
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(10.5, 10.5, w - 21, h - 21), 16, 16)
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
            f = QFont(self.font())
            f.setPixelSize(15)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(PALETTE["title"]))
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


class AttachmentsMixin:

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

    def _capsule_pixmap(self, path, is_image, is_media=False):
        label = _input_capsule_label(path, is_image)
        font = QFont(self._input.font())
        font.setPixelSize(10)
        font.setBold(True)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(label)
        icon_w = 12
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
            p.setBrush(QColor(PALETTE["chip_bg"]))
            p.drawRoundedRect(rect, 8, 8)
            p.setPen(QPen(QColor("#e8dcb8"), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect, 8, 8)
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
            p.setPen(QColor(PALETTE["title"]))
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
            fmt.setVerticalAlignment(QTextCharFormat.AlignBottom)
            fmt.setToolTip(str(p))
            cursor.insertImage(fmt)
            cursor.insertText(" ")
        self._input.setTextCursor(cursor)
        self._input.setFocus()

    def _doc_chip_ids(self):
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

    def _blurred_snapshot(self):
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
            return pm

    def _show_drag_overlay(self):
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
        ov = self._drag_overlay
        if ov is not None and ov.isVisibleTo(self):
            ov.hide()

    def _on_native_drag_state(self, state):
        if state == "enter":
            self._show_drag_overlay()
        else:
            self._hide_drag_overlay()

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
            self._show_drag_overlay()
        else:
            e.ignore()

    def dragMoveEvent(self, e: QDragMoveEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._show_drag_overlay()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._hide_drag_overlay()
        super().dragLeaveEvent(e)

    def dropEvent(self, e: QDropEvent):
        paths = [u.toLocalFile() for u in e.mimeData().urls()
                 if u.isLocalFile()]
        self._dnd_log("drop %d 个文件: %s" % (len(paths), paths[:3]))
        self._hide_drag_overlay()
        if paths:
            self._add_attachments(paths)
        e.acceptProposedAction()

    def showEvent(self, e):
        super().showEvent(e)
        if not self.acceptDrops():
            self._dnd_log("show 后 acceptDrops 被重置，重新开启")
            self.setAcceptDrops(True)
        try:
            from .. import dnd_bridge
            dnd_bridge.set_logger(self._dnd_log)
            dnd_bridge.install_for_window(self, self._add_attachments,
                                          self._on_native_drag_state)
        except Exception as exc:
            self._dnd_log("原生桥安装异常: %s" % exc)
