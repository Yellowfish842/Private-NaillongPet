from __future__ import annotations

from datetime import date, datetime, time

from . import weeks as wk
from .model import Board, Session, parse_hhmm
from PyQt5.QtCore import pyqtSignal as Signal, QPoint, QRect, QRectF, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPalette, QPen
from PyQt5.QtWidgets import QSizePolicy, QToolTip, QWidget

TIME_W = 84
TIME_PAD = 16

TIME_FONT_PX = 12
PERIOD_FONT_PX = 13
HEADER_FONT_PX = 14
HEADER_SMALL_PX = 12
EMPTY_FONT_PX = 15
CARD_TITLE_PX = 14
CARD_SMALL_PX = 12


def _sharpen(font):
    try:
        font.setHintingPreference(QFont.PreferFullHinting)
    except Exception:                    # noqa: BLE001 - 老 Qt 没有这个枚举
        pass
    try:
        font.setStyleStrategy(QFont.PreferAntialias)
    except Exception:                    # noqa: BLE001
        pass
    return font


def _int_rect(x, y, width, height) -> QRect:
    return QRect(int(round(x)), int(round(y)), max(1, int(round(width))),
                 max(1, int(round(height))))


def crisp_font(base, pixel_size, bold=False):
    font = QFont(base)
    font.setPixelSize(max(6, int(pixel_size)))
    font.setBold(bool(bold))
    return _sharpen(font)
HEADER_H = 48
MIN_ROW_H = 44
MIN_COL_W = 80
BLOCK_GAP = 3
BLOCK_RADIUS = 8


class WeekGrid(QWidget):
    sessionClicked = Signal(object)
    sessionActivated = Signal(object)
    slotActivated = Signal(int, int)
    contextMenuRequested = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.board: Board | None = None
        self.week = 1
        self.show_weekend = True
        self.selected_id: int | None = None
        self.time_w = self._measure_time_gutter()
        self._blocks: list[tuple[QRectF, Session]] = []
        self._hover_id: int | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(HEADER_H + 12 * MIN_ROW_H)

    def _measure_time_gutter(self) -> int:
        small = crisp_font(self.font(), TIME_FONT_PX)
        bold = crisp_font(self.font(), PERIOD_FONT_PX, bold=True)
        widest = max(
            QFontMetrics(small).horizontalAdvance("00:00-00:00"),
            QFontMetrics(bold).horizontalAdvance("第 00 节"),
        )
        return max(TIME_W, int(widest) + TIME_PAD)

    def set_board(self, board: Board | None, week: int | None = None) -> None:
        self.board = board
        if week is not None:
            self.week = int(week)
        rows = board.period_count() if board else 12
        self.setMinimumHeight(HEADER_H + rows * MIN_ROW_H)
        self.updateGeometry()
        self.update()

    def set_show_weekend(self, show: bool) -> None:
        self.show_weekend = bool(show)
        self.updateGeometry()
        self.update()

    def set_selected(self, session_id: int | None) -> None:
        self.selected_id = session_id
        self.update()

    def sizeHint(self) -> QSize:
        days = 7 if self.show_weekend else 5
        rows = self.board.period_count() if self.board else 12
        return QSize(self.time_w + days * 120, HEADER_H + rows * 54)

    def minimumSizeHint(self) -> QSize:
        days = 7 if self.show_weekend else 5
        rows = self.board.period_count() if self.board else 12
        return QSize(self.time_w + days * MIN_COL_W, HEADER_H + rows * MIN_ROW_H)

    def _days(self) -> list[date]:
        if self.board is None:
            return []
        count = 7 if self.show_weekend else 5
        return self.board.week_dates(self.week)[:count]

    def _rows(self) -> int:
        return self.board.period_count() if self.board else 12

    def _metrics(self) -> dict:
        days = 7 if self.show_weekend else 5
        rows = self._rows()
        col_w = max(1.0, (self.width() - self.time_w) / float(days))
        row_h = max(float(MIN_ROW_H), (self.height() - HEADER_H) / float(rows))
        return {"days": days, "rows": rows, "col_w": col_w, "row_h": row_h}

    def _color(self, role: QPalette.ColorRole) -> QColor:
        return self.palette().color(role)

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt 命名
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.fillRect(self.rect(), self._color(QPalette.Window))

        if self.board is None:
            self._draw_empty(painter)
            return

        metrics = self._metrics()
        days = self._days()
        rows = self._rows()
        col_w = metrics["col_w"]
        row_h = metrics["row_h"]
        today = date.today()
        current_week = self.board.current_week(today)

        for index, day in enumerate(days):
            rect = QRectF(self.time_w + index * col_w, HEADER_H, col_w, rows * row_h)
            if day == today and self.week == current_week:
                today_bg = QColor(self._color(QPalette.Highlight))
                today_bg.setAlpha(36)
                painter.fillRect(rect, today_bg)
            elif day.isoweekday() >= 6:
                painter.fillRect(rect, self._color(QPalette.AlternateBase))

        painter.fillRect(QRectF(0, 0, self.width(), HEADER_H),
                         self._color(QPalette.AlternateBase))
        painter.setPen(QPen(self._color(QPalette.Mid), 1))
        painter.drawLine(0, HEADER_H, self.width(), HEADER_H)
        self._draw_header(painter, days, col_w, today, current_week)

        for row in range(1, rows + 1):
            top = HEADER_H + (row - 1) * row_h
            if row > 1:
                painter.setPen(QPen(self._color(QPalette.Midlight), 1))
                painter.drawLine(0, int(top), self.width(), int(top))
            self._draw_period_label(painter, row, top, row_h)

        for index in range(1, metrics["days"]):
            x = self.time_w + index * col_w
            painter.setPen(QPen(self._color(QPalette.Midlight), 1))
            painter.drawLine(int(x), HEADER_H, int(x), int(HEADER_H + rows * row_h))
        painter.setPen(QPen(self._color(QPalette.Mid), 1))
        painter.drawLine(self.time_w, 0, self.time_w, int(HEADER_H + rows * row_h))

        if not self.board.sessions:
            self._draw_empty(painter)
            return

        self._blocks = []
        in_progress_id = self._in_progress_id(today, current_week)
        for weekday, sessions in self.board.day_map(self.week).items():
            if weekday > len(days):
                continue
            for rect, session in self._day_blocks(weekday, sessions, col_w, row_h):
                self._blocks.append((rect, session))
                self._draw_block(
                    painter,
                    rect,
                    session,
                    selected=session.id is not None and session.id == self.selected_id,
                    hovered=session.id is not None and session.id == self._hover_id,
                    in_progress=session.id is not None and session.id == in_progress_id,
                )

        self._draw_now_line(painter, days, col_w, row_h, today, current_week)

    def _draw_empty(self, painter: QPainter) -> None:
        painter.setPen(self._color(QPalette.Mid))
        painter.setFont(crisp_font(self.font(), EMPTY_FONT_PX))
        painter.drawText(
            self.rect(),
            int(Qt.AlignCenter),
            "这一周还没有课\n双击空白格可以添加",
        )

    def _draw_header(self, painter: QPainter, days: list[date], col_w: float,
                     today: date, current_week: int) -> None:
        bold = crisp_font(self.font(), HEADER_FONT_PX, bold=True)
        small = crisp_font(self.font(), HEADER_SMALL_PX)

        for index, day in enumerate(days):
            x = self.time_w + index * col_w
            is_today = day == today and self.week == current_week
            center = QRectF(x, 0, col_w, HEADER_H)

            if is_today:
                pill = QRectF(x + col_w / 2 - 34, 9, 68, 21)
                painter.setPen(Qt.NoPen)
                painter.setBrush(self._color(QPalette.Highlight))
                painter.drawRoundedRect(pill, 10, 10)
                painter.setBrush(Qt.NoBrush)
                painter.setPen(self._color(QPalette.HighlightedText))
            else:
                painter.setPen(self._color(QPalette.WindowText))

            painter.setFont(bold)
            painter.drawText(
                _int_rect(center.left(), 8, center.width(), 22),
                int(Qt.AlignHCenter | Qt.AlignVCenter),
                wk.weekday_name(day.isoweekday()),
            )
            painter.setPen(self._color(QPalette.Highlight) if is_today
                           else self._color(QPalette.Mid))
            painter.setFont(small)
            painter.drawText(
                _int_rect(center.left(), 30, center.width(), 16),
                int(Qt.AlignHCenter | Qt.AlignVCenter),
                f"{day.month:02d}-{day.day:02d}",
            )

    def _draw_period_label(self, painter: QPainter, row: int, top: float, row_h: float) -> None:
        assert self.board is not None
        start, end = self.board.periods[row - 1]
        bold = crisp_font(self.font(), PERIOD_FONT_PX, bold=True)
        small = crisp_font(self.font(), TIME_FONT_PX)

        left = 4.0
        width = max(20.0, self.time_w - left - 8.0)
        align = int(Qt.AlignRight | Qt.AlignVCenter)

        painter.setFont(bold)
        painter.setPen(self._color(QPalette.WindowText))
        painter.drawText(
            _int_rect(left, top + 3, width, 16),
            align,
            QFontMetrics(bold).elidedText(
                f"第 {row} 节", Qt.ElideRight, int(width)),
        )
        painter.setFont(small)
        painter.setPen(self._color(QPalette.Mid))
        if row_h >= 50:
            painter.drawText(_int_rect(left, top + 19, width, 15), align, start)
            painter.drawText(_int_rect(left, top + 33, width, 15), align, end)
        else:
            painter.drawText(
                _int_rect(left, top + 18, width, 15),
                align,
                QFontMetrics(small).elidedText(
                    f"{start}-{end}", Qt.ElideLeft, int(width)),
            )

    def _day_blocks(self, weekday: int, sessions: list[Session],
                    col_w: float, row_h: float) -> list[tuple[QRectF, Session]]:
        if not sessions:
            return []
        ordered = sorted(sessions, key=lambda s: (s.start_period, s.end_period))
        lanes: list[int] = []
        assigned: list[tuple[Session, int]] = []
        for session in ordered:
            placed = False
            for lane_index, busy_until in enumerate(lanes):
                if session.start_period > busy_until:
                    lanes[lane_index] = session.end_period
                    assigned.append((session, lane_index))
                    placed = True
                    break
            if not placed:
                lanes.append(session.end_period)
                assigned.append((session, len(lanes) - 1))

        lane_count = max(1, len(lanes))
        blocks: list[tuple[QRectF, Session]] = []
        for session, lane in assigned:
            x = self.time_w + (weekday - 1) * col_w + BLOCK_GAP + lane * (col_w - 2 * BLOCK_GAP) / lane_count
            width = (col_w - 2 * BLOCK_GAP) / lane_count - (1 if lane_count > 1 else 0)
            y = HEADER_H + (session.start_period - 1) * row_h + BLOCK_GAP
            height = (session.end_period - session.start_period + 1) * row_h - 2 * BLOCK_GAP
            blocks.append((QRectF(x, y, max(20.0, width), max(18.0, height)), session))
        return blocks

    def _draw_block(self, painter: QPainter, rect: QRectF, session: Session,
                    *, selected: bool, hovered: bool, in_progress: bool) -> None:
        assert self.board is not None
        _name, accent_hex, tint_hex = self.board.colors_of(session)
        accent = QColor(accent_hex)
        tint = QColor(tint_hex)

        path = QPainterPath()
        path.addRoundedRect(rect, BLOCK_RADIUS, BLOCK_RADIUS)
        painter.fillPath(path, tint)

        if selected:
            painter.setPen(QPen(accent, 2.0))
        elif hovered:
            edge = QColor(accent)
            edge.setAlpha(170)
            painter.setPen(QPen(edge, 1.4))
        else:
            edge = QColor(accent)
            edge.setAlpha(70)
            painter.setPen(QPen(edge, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        bar = QRectF(rect.left() + 1, rect.top() + 6, 4.0, max(6.0, rect.height() - 12))
        painter.setPen(Qt.NoPen)
        painter.fillRect(bar, accent)

        inner_left = rect.left() + 10
        inner_width = max(10.0, rect.width() - 16)
        title_font = crisp_font(self.font(), CARD_TITLE_PX, bold=True)
        small_font = crisp_font(self.font(), CARD_SMALL_PX)

        metrics = QFontMetrics(title_font)
        title = metrics.elidedText(self.board.course_name(session), Qt.ElideRight, int(inner_width))

        painter.save()
        painter.setClipRect(rect.adjusted(1, 1, -1, -1))
        painter.setFont(title_font)
        painter.setPen(self._color(QPalette.WindowText))
        painter.drawText(
            _int_rect(inner_left, rect.top() + 4, inner_width, 19),
            int(Qt.AlignLeft | Qt.AlignVCenter),
            title,
        )

        y = rect.top() + 22
        if rect.height() >= 44:
            room = (session.location or "").strip()
            if room:
                painter.setFont(small_font)
                painter.setPen(self._color(QPalette.Mid))
                room_metrics = QFontMetrics(small_font)
                painter.drawText(
                    _int_rect(inner_left, y, inner_width, 16),
                    int(Qt.AlignLeft | Qt.AlignVCenter),
                    room_metrics.elidedText(room, Qt.ElideRight, int(inner_width)),
                )
            y += 15
        if rect.height() >= 62:
            painter.setFont(small_font)
            painter.setPen(QColor(accent))
            painter.drawText(
                _int_rect(inner_left, y, inner_width, 16),
                int(Qt.AlignLeft | Qt.AlignVCenter),
                self.board.period_text(session),
            )

        if in_progress and rect.height() >= 58 and rect.width() >= 96:
            painter.setFont(small_font)
            painter.setPen(self._color(QPalette.HighlightedText))
            painter.setBrush(self._color(QPalette.Highlight))
            chip = _int_rect(rect.right() - 54, rect.bottom() - 21, 48, 17)
            painter.drawRoundedRect(chip, 8, 8)
            painter.drawText(chip, int(Qt.AlignCenter), "进行中")
        painter.restore()

    def _in_progress_id(self, today: date, current_week: int) -> int | None:
        if self.board is None or self.week != current_week:
            return None
        now = datetime.now()
        for session in self.board.sessions_of_day(today):
            start = parse_hhmm(self.board.period_start(session.start_period), time(8, 0))
            end = parse_hhmm(self.board.period_end(session.end_period), time(9, 40))
            if start <= now.time() <= end:
                return session.id
        return None

    def _y_for_time(self, moment: time, row_h: float) -> float:
        assert self.board is not None
        rows = self._rows()
        periods = self.board.periods
        for index, (start_text, end_text) in enumerate(periods, start=1):
            start = parse_hhmm(start_text, time(8, 0))
            end = parse_hhmm(end_text, time(8, 45))
            if start <= moment <= end:
                span = max(1.0, (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute))
                passed = (moment.hour * 60 + moment.minute) - (start.hour * 60 + start.minute)
                return HEADER_H + (index - 1) * row_h + max(0.0, min(1.0, passed / span)) * row_h
        if periods:
            first_start = parse_hhmm(periods[0][0], time(8, 0))
            last_end = parse_hhmm(periods[-1][1], time(22, 25))
            if moment < first_start:
                return HEADER_H
            if moment > last_end:
                return HEADER_H + rows * row_h
        return HEADER_H

    def _draw_now_line(self, painter: QPainter, days: list[date], col_w: float,
                       row_h: float, today: date, current_week: int) -> None:
        if self.board is None or self.week != current_week or today not in days:
            return
        index = days.index(today)
        y = self._y_for_time(datetime.now().time(), row_h)
        x0 = self.time_w + index * col_w + 2
        x1 = self.time_w + (index + 1) * col_w - 2
        now_line = self._color(QPalette.Dark)
        pen = QPen(now_line, 1.4)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.drawLine(int(x0), int(y), int(x1), int(y))
        painter.setPen(Qt.NoPen)
        painter.setBrush(now_line)
        painter.drawEllipse(QRectF(x0 - 2, y - 3, 7, 7))
        painter.setBrush(Qt.NoBrush)

    def _hit(self, point: QPoint) -> Session | None:
        for rect, session in reversed(self._blocks):
            if rect.contains(point.x(), point.y()):
                return session
        return None

    def _slot_at(self, point: QPoint) -> tuple[int, int] | None:
        metrics = self._metrics()
        if point.y() < HEADER_H or point.x() < self.time_w:
            return None
        weekday = int((point.x() - self.time_w) // metrics["col_w"]) + 1
        period = int((point.y() - HEADER_H) // metrics["row_h"]) + 1
        days = 7 if self.show_weekend else 5
        if not (1 <= weekday <= days and 1 <= period <= self._rows()):
            return None
        return weekday, period

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            session = self._hit(event.pos())
            self.selected_id = session.id if session else None
            self.update()
            if session is not None:
                self.sessionClicked.emit(session)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            session = self._hit(event.pos())
            if session is not None:
                self.selected_id = session.id
                self.sessionActivated.emit(session)
            else:
                slot = self._slot_at(event.pos())
                if slot is not None:
                    self.slotActivated.emit(slot[0], slot[1])
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        session = self._hit(event.pos())
        if session is not None:
            self.selected_id = session.id
            self.update()
        self.contextMenuRequested.emit(session, event.globalPos())
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        session = self._hit(event.pos())
        hover_id = session.id if session else None
        if hover_id != self._hover_id:
            self._hover_id = hover_id
            self.update()
        if session is not None and self.board is not None:
            assert self.board is not None
            room = " · " + session.location if session.location else ""
            weeks = self.board.weeks_text(session)
            QToolTip.showText(
                event.globalPos(),
                f"{self.board.course_name(session)}\n{wk.weekday_name(session.weekday)} {self.board.period_label(session)}{room}\n{weeks}",
                self,
            )
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_id is not None:
            self._hover_id = None
            self.update()
        super().leaveEvent(event)
