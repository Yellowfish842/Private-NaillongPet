"""面板自检：在真实 Qt 里画一遍，然后把"该有的颜色"逐个像素核对。

用法（在 NailongPet_Timetable 目录下）::

    python tools/gui_check.py
    python tools/gui_check.py --data data          # 指定数据目录
    python tools/gui_check.py --keep               # 保留截图
    python tools/gui_check.py --headless           # 用 offscreen 平台（文字可能缺字体）

退出码 0 = 全部通过。它不是视觉回归测试，只回答一个很土但有效的问题：
"这一周该出现的 17 个色块，是不是真的画在了正确的格子里。"
"""
from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from PyQt5.QtCore import QPoint  # noqa: E402
from PyQt5.QtWidgets import QApplication  # noqa: E402

from timetable import grid as grid_module  # noqa: E402
from timetable.model import palette_entry  # noqa: E402
from timetable.panel import TimetablePanel  # noqa: E402
from timetable.service import TimetableService  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ✓ " if condition else "  ✗ ") + message)
    if not condition:
        FAILURES.append(message)


def majority_color(image, rect) -> int:
    counter: Counter = Counter()
    x0 = max(0, int(rect.x()) + 8)
    y0 = max(0, int(rect.y()) + 8)
    x1 = min(image.width(), int(rect.x() + rect.width()) - 8)
    y1 = min(image.height(), int(rect.y() + rect.height()) - 8)
    for y in range(y0, y1, 2):
        for x in range(x0, x1, 2):
            counter[image.pixel(x, y) & 0xFFFFFF] += 1
    if not counter:
        return -1
    return counter.most_common(1)[0][0]


def pixel(image, point) -> int:
    return image.pixel(point.x(), point.y()) & 0xFFFFFF


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="课表面板像素自检")
    parser.add_argument("--data", default=str(HERE / "data"))
    parser.add_argument("--keep", action="store_true", help="保留截图")
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args(argv)

    if args.headless:
        import os

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    app = QApplication([sys.argv[0]])
    # 增删改都在临时目录里做，绝不碰用户真正的课表
    work = Path(tempfile.mkdtemp(prefix="timetable-check-"))
    service = TimetableService(data_dir=work)
    panel = TimetablePanel(service)
    panel.resize(1180, 780)
    panel.show()
    for _ in range(5):
        app.processEvents()

    board = panel._board
    week = panel._week
    origin = panel.grid.mapTo(panel, QPoint(0, 0))
    image = panel.grab().toImage()
    shot = HERE / "data" / "panel_gui_check.png"
    shot.parent.mkdir(parents=True, exist_ok=True)
    if panel.grab().save(str(shot)):
        print("截图:", shot)
    print("临时数据目录:", work)

    print("\n[1] 布局")
    check(panel.grid.width() > 400 and panel.grid.height() > 300,
          "周视图占到了可用空间（{0}x{1}）".format(panel.grid.width(), panel.grid.height()))
    check(origin.x() > 0 and origin.y() > 0,
          "周视图在面板里的偏移正常（{0},{1}）".format(origin.x(), origin.y()))
    buttons = [panel.prev_btn, panel.next_btn, panel.today_btn, panel.week_combo,
               panel.weekend_check, panel.new_session_btn, panel.new_course_btn,
               panel.import_btn, panel.term_btn, panel.export_btn, panel.refresh_btn]
    overflow = [widget for widget in buttons
                if widget.geometry().right() > panel.width() or not widget.isVisible()]
    check(not overflow,
          "工具栏 {0} 个控件都在窗口里、都可见（越界 {1} 个）".format(len(buttons), len(overflow)))

    print("\n[1b] 时间栏：字放得下、没被裁")
    from PyQt5.QtGui import QFont, QFontMetrics

    grid = panel.grid
    # 用和 grid 完全相同的字体量（整数像素 + 全 hinting）。
    # 别再用 pt 换算：系统 DPI 是 120 时 9pt 会变成 15px，比 12px 宽 20%，会误报"放不下"。
    small = grid_module.crisp_font(grid.font(), grid_module.TIME_FONT_PX)
    bold = grid_module.crisp_font(grid.font(), grid_module.PERIOD_FONT_PX, bold=True)
    need_time = QFontMetrics(small).horizontalAdvance("00:00-00:00")
    need_period = QFontMetrics(bold).horizontalAdvance("第 00 节")
    usable = grid.time_w - 4 - 8
    check(grid.time_w >= 68,
          "时间栏宽 {0}px（老版本写死 68px，会从左边缘裁字）".format(grid.time_w))
    check(need_time <= usable and need_period <= usable,
          "「00:00-00:00」需 {0}px、「第 00 节」需 {1}px，可用 {2}px".format(
              need_time, need_period, usable))

    def _ink(x0, x1, y0, y1) -> int:
        total = 0
        for yy in range(int(y0), int(y1)):
            for xx in range(int(x0), int(x1)):
                if xx < 0 or yy < 0 or xx >= image.width() or yy >= image.height():
                    continue
                if sum(image.pixelColor(xx, yy).getRgb()[:3]) < 480:
                    total += 1
        return total

    top = origin.y() + grid_module.HEADER_H
    bottom = min(origin.y() + grid.height(), image.height())
    check(_ink(origin.x(), origin.x() + 4, top, bottom) == 0,
          "左边缘 4px 内没有墨（说明没有文字从左边溢出）")
    check(_ink(origin.x() + 4, origin.x() + grid.time_w - 8, top, bottom) > 50,
          "时间栏里确实画出了第 N 节和起止时间")
    check(_ink(origin.x() + grid.time_w - 8, origin.x() + grid.time_w, top, bottom) == 0,
          "文字没有越过时间栏右边界")

    print("\n[2] 色块：数量与位置")
    expected = board.sessions_of_week(week)
    check(len(panel.grid._blocks) == len(expected),
          "本周应画 {0} 个块，实际 {1} 个".format(len(expected), len(panel.grid._blocks)))

    metrics = panel.grid._metrics()
    col_w, row_h = metrics["col_w"], metrics["row_h"]
    misplaced = 0
    for rect, session in panel.grid._blocks:
        want_x = panel.grid.time_w + (session.weekday - 1) * col_w
        want_y = grid_module.HEADER_H + (session.start_period - 1) * row_h
        if abs(rect.x() - want_x) > col_w * 0.6 or abs(rect.y() - want_y) > row_h * 0.4:
            misplaced += 1
    check(misplaced == 0, "每个色块的左上角都落在「星期 × 节次」对应的格子里")

    print("\n[3] 色块：颜色")
    wrong_fill = 0
    wrong_bar = 0
    for rect, session in panel.grid._blocks:
        course = board.course_of(session)
        _name, accent, tint = palette_entry(course.color if course else None)
        local = rect.translated(origin.x(), origin.y())
        fill = majority_color(image, local)
        if fill != int(tint[1:], 16):
            wrong_fill += 1
            print("    · {0} 底色 {1:#08x}，应为 {2}".format(
                board.course_name(session), fill, tint))
        bar_point = QPoint(origin.x() + int(rect.x() + 3),
                           origin.y() + int(rect.y() + rect.height() / 2))
        if pixel(image, bar_point) != int(accent[1:], 16):
            wrong_bar += 1
    check(wrong_fill == 0, "所有色块底色 = 课程配色（{0} 个不对）".format(wrong_fill))
    check(wrong_bar == 0, "所有色块左侧色条 = 课程主色（{0} 个不对）".format(wrong_bar))

    print("\n[4] 今天 / 当前周标记")
    today = date.today()
    current_week = board.current_week(today)
    if week == current_week and today.isoweekday() <= 7:
        index = today.isoweekday() - 1
        pill = QPoint(origin.x() + int(panel.grid.time_w + index * col_w + col_w / 2),
                      origin.y() + 18)
        check(pixel(image, pill) == int(grid_module.TODAY_ACCENT[1:], 16),
              "今天那一列的表头有高亮药丸")
        empty_row = None
        for period in range(1, panel.grid._rows() + 1):
            if not any(s.weekday == today.isoweekday() and s.start_period <= period <= s.end_period
                       for s in expected):
                empty_row = period
                break
        if empty_row is not None:
            point = QPoint(origin.x() + int(panel.grid.time_w + index * col_w + col_w / 2),
                           origin.y() + int(grid_module.HEADER_H + (empty_row - 1) * row_h + row_h / 2))
            check(pixel(image, point) == int(grid_module.TODAY_BG[1:], 16),
                  "今天的空档用了今日底色")
    else:
        print("  · 当前显示的不是本周，跳过今日高亮检查")

    print("\n[5] 侧边栏文案")
    check("节课" in panel.week_stat_label.text(), "本周统计有内容：" + panel.week_stat_label.text())
    check(panel.next_name_label.text() != "", "下一节课有内容：" + panel.next_name_label.text())
    check("第" in panel.today_label.text(), "今天卡片有日期：" + panel.today_label.text())
    check("门课" in panel.count_label.text(), "底栏有课程计数：" + panel.count_label.text())
    check("本地数据库" in panel.interface_label.text(), "接口列表列出了本地数据库")

    print("\n[6] 选中 → 详情 → 编辑入口")
    session = expected[0]
    panel._select(session)
    check(board.course_name(session) in panel.detail_label.text(), "详情显示课程名")
    check(panel.edit_btn.isEnabled() and panel.delete_btn.isEnabled(), "编辑/删除按钮可用")

    panel.resize(920, 620)          # 最小尺寸：侧栏应该滚动，而不是把按钮切掉
    for _ in range(3):
        app.processEvents()
    panel._select(session)
    deadline = time.time() + 0.6
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)
    bar = panel.sidebar_scroll.verticalScrollBar()
    check(bar.maximum() > 0, "窗口拉矮后侧栏出现滚动条")
    top = panel.edit_btn.mapTo(
        panel.sidebar_scroll.viewport(), panel.edit_btn.rect().topLeft()).y()
    check(0 <= top and top + panel.edit_btn.height() <= panel.sidebar_scroll.viewport().height(),
          "选中后「编辑/删除」被自动滚进视野（按钮顶 y={0}）".format(top))
    panel.resize(1180, 780)
    for _ in range(3):
        app.processEvents()

    print("\n[7] 周切换")
    panel.set_week(1)
    check(panel._week == 1 and panel.grid.week == 1, "跳到第 1 周")
    check(len(panel.grid._blocks) == len(board.sessions_of_week(1)),
          "第 1 周的色块数量对得上")
    check(not panel.prev_btn.isEnabled(), "第 1 周时「上一周」禁用")
    panel._go_today()
    check(panel._week == current_week, "「本周」回到当前周")

    print("\n[8] 增删改（走 service，再看面板是否刷新）")
    before = len(service.board(refresh=True).sessions)
    course_id = service.add_course(name="自检课程", code="QA000", teacher="检查员", color="天空")
    session_id = service.add_session(
        course_id=course_id, weekday=3, start_period=11, end_period=12,
        weeks="1-16", location="自检楼", teacher="检查员",
    )
    panel._load(refresh=True, select=session_id)
    after = len(panel._board.sessions)
    check(after == before + 1, "新增课节后面板里的课节数 +1（{0} → {1}）".format(before, after))
    check(panel._selected is not None and panel._selected.id == session_id, "新增后自动选中它")
    panel._load(refresh=True)
    panel._select(next((s for s in panel._board.sessions if s.id == session_id), None))
    service.delete_session(session_id)
    service.delete_course(course_id)
    panel._load(refresh=True)
    check(len(panel._board.sessions) == before, "删掉后回到原来的课节数")

    print("\n[9] 导出 / 再导入")
    export_path = work / "selfcheck-export.json"
    service.export_json(export_path)
    result = service.import_json(export_path)
    check(result.ok, "导出再导入成功：" + result.summary())
    panel._load(refresh=True)

    print("\n[10] 学期设置")
    from timetable.dialogs import TermDialog
    from timetable.model import Term

    dialog = TermDialog(Term("旧学期", date(2026, 9, 7), 18), parent=panel)
    dialog.setStyleSheet(panel.styleSheet())
    dialog.name_edit.setText("2026 秋季学期")
    dialog.weeks_spin.setValue(16)
    dialog.no_date_check.setChecked(True)
    check(dialog.payload() is None, "还没点保存时没有结果")
    check("未设日期" in dialog._preview_label.text(), "预览说明了「未设日期」")
    dialog._accept()
    payload = dialog.payload() or {}
    check(payload.get("name") == "2026 秋季学期" and payload.get("weeks") == 16
          and payload.get("start") is None, "保存时带回名称 / 周数 / 空开学日期")

    service.set_term(Term("2026 秋季学期", date(2026, 9, 7), 16))
    panel._load(refresh=True, reset_week=True)
    check("2026 秋季学期" in panel.subtitle_label.text(),
          "面板标题显示学期名：" + panel.subtitle_label.text())
    check(panel.week_combo.count() == 16, "周次下拉框跟着变成 16 周")
    check(panel.week_range_label.text().startswith("第"), "周范围标签正常")

    print("\n[11] 导入提示不会被随后的刷新吃掉")
    ics_path = work / "check.ics"
    ics_path.write_text(
        "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:a\nSUMMARY:自检课\n"
        "DTSTART:20260907T080000\nDTEND:20260907T094000\nEND:VEVENT\n"
        "BEGIN:VEVENT\nUID:b\nSUMMARY:国庆假期\nDTSTART;VALUE=DATE:20261001\n"
        "END:VEVENT\nEND:VCALENDAR\n",
        encoding="utf-8",
    )
    panel._import_path(ics_path)
    app.processEvents()
    check(panel.warn_btn.isVisible() and "提示" in panel.warn_btn.text(),
          "导入后底栏出现提示按钮：" + panel.warn_btn.text())
    check(any("全天" in item for item in panel._warnings),
          "提示里保留了「跳过全天事件」：" + "；".join(panel._warnings))
    check(len(panel._board.sessions) == 1, "导入的自检课进了课表")

    panel.source_combo.setCurrentIndex(panel.source_combo.findData("local"))
    app.processEvents()
    check(panel._import_warnings == [], "换数据源后旧的导入提示被清掉")

    print("\n[11b] 预览框里的作息：字放得下、勾选框不挤")
    from timetable import aiimport
    from timetable.dialogs import AIPreviewDialog

    sample_periods = [["08:20", "09:05"], ["09:15", "10:00"], ["10:20", "11:05"],
                      ["11:15", "12:00"], ["14:00", "14:45"], ["14:55", "15:40"],
                      ["16:00", "16:45"], ["16:55", "17:40"], ["19:00", "19:45"],
                      ["19:55", "20:40"], ["20:50", "21:35"], ["21:45", "22:30"]]
    fake = aiimport.Recognized()
    fake.ok = True
    fake.payload = {
        "term": {"name": "2026 秋季学期", "start": "2026-09-07", "weeks": 18},
        "periods": sample_periods,
        "courses": [
            {"name": "高等数学", "teacher": "王建国", "code": "MATH101"},
            {"name": "大学英语", "teacher": "李梅", "code": "ENG102"},
            {"name": "数据结构", "teacher": "陈静", "code": "CS201"},
            {"name": "大学物理", "teacher": "刘洋", "code": "PHY101"},
            {"name": "体育", "teacher": "赵强", "code": "PE101"},
        ],
        "sessions": [
            {"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 2},
            {"course": "高等数学", "weekday": 3, "start_period": 1, "end_period": 2},
            {"course": "大学英语", "weekday": 2, "start_period": 1, "end_period": 2},
            {"course": "大学英语", "weekday": 4, "start_period": 5, "end_period": 6},
            {"course": "数据结构", "weekday": 3, "start_period": 3, "end_period": 4},
            {"course": "大学物理", "weekday": 1, "start_period": 5, "end_period": 6},
            {"course": "体育", "weekday": 5, "start_period": 3, "end_period": 4},
        ],
    }
    current = [("08:00", "08:45"), ("08:55", "09:40"), ("10:00", "10:45"), ("10:55", "11:40")]
    dialog = AIPreviewDialog(fake, panel, current_periods=current)
    dialog.show()
    for _ in range(4):
        app.processEvents()
    box = dialog.periods_check
    check(box is not None, "预览里有作息勾选框")
    if box is not None:
        need = box.fontMetrics().boundingRect(box.text()).width()
        check(need <= box.width() - 24,
              "勾选框文字放得下（要 {0}px，有 {1}px）".format(need, box.width()))
    check(dialog.sizeHint().height() <= dialog.height(),
          "窗口高度够放（要 {0}px，有 {1}px）".format(
              dialog.sizeHint().height(), dialog.height()))
    check(dialog.summary_view.height() >= 120,
          "正文区域没被挤扁：" + str(dialog.summary_view.height()) + "px")
    body = dialog.summary_view.toHtml()
    check("08:20" in body and "22:30" in body, "正文里能看到作息起止时间")
    shot = HERE / "data" / "ai_preview_periods.png"
    if dialog.grab().save(str(shot)):
        print("  截图：" + str(shot))
    dialog.close()

    print("\n[12] 关窗会发 closed 信号")
    closed: list[bool] = []
    panel.closed.connect(lambda: closed.append(True))
    panel.close()
    for _ in range(4):
        app.processEvents()
    check(closed == [True], "closed 信号发了一次")

    print("\n[13] 导入换了作息以后，左侧时间是新的、行数跟着变")
    demo_dir = work / "periods_demo"
    demo = TimetableService(data_dir=demo_dir)
    applied = demo.apply_recognized({
        "term": {"name": "2026 秋季学期", "start": "2026-09-07", "weeks": 18},
        "periods": sample_periods,
        "courses": [{"name": "高等数学", "teacher": "王建国", "code": "MATH101", "color": "奶黄"},
                    {"name": "大学英语", "teacher": "李梅", "code": "ENG102", "color": "薄荷"}],
        "sessions": [
            {"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 2, "weeks": "1-16"},
            {"course": "高等数学", "weekday": 3, "start_period": 1, "end_period": 2, "weeks": "1-16"},
            {"course": "大学英语", "weekday": 2, "start_period": 3, "end_period": 4, "weeks": "1-16"},
            {"course": "大学英语", "weekday": 4, "start_period": 5, "end_period": 6, "weeks": "1-16"},
        ],
    })
    check(applied.ok and applied.periods == 12, "导入时作息一起换了：" + applied.summary())
    fresh = TimetablePanel(TimetableService(data_dir=demo_dir))
    fresh.resize(1180, 780)
    fresh.show()
    for _ in range(4):
        app.processEvents()
    board = fresh.grid.board
    check(board.period_start(1) == "08:20", "左侧第 1 节是 08:20：" + board.period_start(1))
    check(board.period_end(12) == "22:30", "最后一节到 22:30：" + board.period_end(12))
    check(fresh.grid._rows() == 12, "网格行数跟着作息走：" + str(fresh.grid._rows()))
    check(fresh.grid.time_w >= 84, "时间栏宽度还是按字体量的：" + str(fresh.grid.time_w) + "px")
    shot2 = HERE / "data" / "panel_periods_demo.png"
    if fresh.grab().save(str(shot2)):
        print("  截图：" + str(shot2))
    fresh.close()
    for _ in range(2):
        app.processEvents()

    print("\n[14] 从 i西湖抓课表：五种来源的字段、预览、能不能导入")
    from timetable.dialogs import CampusDialog
    campus_dialog = CampusDialog(None, parent=None, data_dir=work / "campus_dialog")
    campus_dialog.show()
    for _ in range(3):
        app.processEvents()
    expected = {
        "survival": ["command_edit"],
        "ics": ["ics_edit", "ics_file_edit", "cookie_edit"],
        "web": ["login_edit", "schedule_edit", "user_edit", "pass_edit", "cookie_edit"],
        "html": ["html_edit"],
    }
    for key, fields in expected.items():
        campus_dialog.source_combo.setCurrentIndex(
            campus_dialog.source_combo.findData(key))
        for _ in range(2):
            app.processEvents()
        shown = [name for name in
                 ("command_edit", "ics_edit", "ics_file_edit", "login_edit", "schedule_edit",
                  "user_edit", "pass_edit", "cookie_edit", "html_edit")
                 if not getattr(campus_dialog, name).isHidden()]
        check(sorted(shown) == sorted(fields),
              "来源 {0} 只显示该填的字段：{1}".format(key, shown))

    campus_dialog.source_combo.setCurrentIndex(
        campus_dialog.source_combo.findData("html"))
    campus_dialog.html_edit.setText(str(HERE / "data" / "samples" / "campus" / "grid.html"))
    campus_dialog.start_fetch()

    def _campus_ready() -> bool:
        worker = campus_dialog._worker
        return worker is not None and not worker.isRunning()

    for _ in range(120):
        app.processEvents()
        if _campus_ready() and campus_dialog.fetched is not None:
            break
        time.sleep(0.05)
    for _ in range(3):
        app.processEvents()
    fetched = campus_dialog.fetched
    check(fetched is not None and fetched.ok,
          "抓到了课表：" + (fetched.summary() if fetched else "（没有结果）"))
    check(len((fetched.payload or {}).get("sessions") or []) == 12, "解析出 12 条课节")
    check("高等数学" in campus_dialog.preview.toPlainText(), "预览里有课程名")
    check(campus_dialog.box.button(campus_dialog.box.Ok).isEnabled(),
          "抓成功后「导入到课表」按钮才可用")
    shot3 = HERE / "data" / "campus_dialog.png"
    if campus_dialog.grab().save(str(shot3)):
        print("  截图：" + str(shot3))
    campus_dialog.reject()
    for _ in range(2):
        app.processEvents()

    print("\n[15] 「同步 i 西湖课程」按钮 + 本地登录网页")
    panel_btn = panel.campus_btn
    check(panel_btn.isEnabled(), "按钮在工具栏里且可点：" + panel_btn.text())
    check("i 西湖" in panel_btn.text(), "按钮文字写着「同步 i 西湖课程」")
    from timetable import campus as campus_module
    from timetable.campus_web import CampusLoginServer

    def _fake_sync(sid, password, remember=False, use_saved=False):
        return campus_module.CampusResult(source="自检", payload={
            "courses": [{"name": "高等数学"}, {"name": "大学英语"}],
            "sessions": [
                {"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 2},
                {"course": "大学英语", "weekday": 3, "start_period": 3, "end_period": 4},
            ],
            "warnings": [],
        }, notes=["自检"])

    server = CampusLoginServer(prefill="2026001", has_saved=True, worker=_fake_sync)
    server.start()
    try:
        import urllib.parse
        import urllib.request

        with urllib.request.urlopen(server.url, timeout=10) as response:
            page_html = response.read().decode("utf-8")
        check("2026001" in page_html, "登录页把学号预填好了")
        check('type="password"' in page_html, "登录页有密码框（密码不在 Qt 里收）")
        check(server.url.startswith("http://127.0.0.1:"), "只绑回环地址：" + server.url)

        from timetable.dialogs import CampusSyncDialog

        dialog = CampusSyncDialog(server, panel, opened=False)
        dialog.show()

        def _post() -> None:
            time.sleep(0.4)
            body = urllib.parse.urlencode({"sid": "2026001", "password": "pw"}).encode()
            try:
                urllib.request.urlopen(server.url + "login", data=body, timeout=20).read()
            except Exception:                    # noqa: BLE001
                pass

        threading.Thread(target=_post, daemon=True).start()
        for _ in range(60):
            app.processEvents()
            if dialog.fetched is not None:
                break
            time.sleep(0.05)
        check(dialog.fetched is not None, "网页一提交，对话框就拿到了结果")
        check(getattr(dialog.fetched, "sessions", 0) == 2,
              "网页登录抓到的课节数：" + str(getattr(dialog.fetched, "sessions", 0)))
        shot4 = HERE / "data" / "campus_sync_dialog.png"
        dialog.show()
        for _ in range(3):
            app.processEvents()
        if dialog.grab().save(str(shot4)):
            print("  截图：" + str(shot4))
        dialog.reject()
        for _ in range(2):
            app.processEvents()
    finally:
        server.stop()

    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)

    print("\n" + ("全部通过 ✓" if not FAILURES else "有 {0} 项不通过".format(len(FAILURES))))
    for item in FAILURES:
        print("  -", item)
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    sys.exit(main())
