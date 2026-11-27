"""课表服务层：面板、桌宠接入器都只跟这一层打交道。

职责：

* 把 ``settings.json`` + SQLite 组装成一只只读的 ``Board``；
* 增删改课程 / 课节（写库、备份、bump 版本号）；
* 三个导入口：JSON、ICS、Canvas（自动识别到的接口，见 ``sources.py``）；
* 给桌宠准备一句人话（``briefing``）。

三条硬规则，和 Canvas 接口层保持一致：

1. 读路径不抛异常：坏文件、坏库、坏配置都变成 ``Board.warnings`` 里的一行字；
2. 导入前一定备份到 ``data/backup/``，导入是"整套替换"，不是合并；
3. 网络只在 ``sync_canvas()`` 里发生，启动和刷新都不联网。
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import ics, seed, sources, weeks as wk
from .model import COLOR_PALETTE, Board, Course, Session, Term
from .settings import Settings
from .store import Store

MAX_IMPORT_EVENTS = 500
BACKUP_KEEP = 12


@dataclass
class ImportResult:
    ok: bool = False
    source: str = ""
    message: str = ""
    courses: int = 0
    sessions: int = 0
    periods: int = 0               # 这次顺带换掉的作息有几节（0 = 没动作息）
    warnings: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if not self.ok:
            return self.message or "导入失败"
        text = "导入 {0} 门课、{1} 节课".format(self.courses, self.sessions)
        if self.periods:
            text += "，课节时间换成 {0} 节".format(self.periods)
        if self.warnings:
            text += "（{0} 条提示）".format(len(self.warnings))
        return text


def _parse_iso_datetime(text) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def _time_minutes(value) -> int | None:
    """``"08:00"`` → 480；认不出来返回 None。"""
    text = str(value or "").strip()
    try:
        hour, minute = text.split(":")[:2]
        hour, minute = int(hour), int(minute)
    except (ValueError, TypeError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def _period_index_by_time(text: str, periods: list[tuple[str, str]], kind: str = "start") -> int | None:
    """``08:00`` 落在哪一节的开始（``kind="start"``）或结束（``kind="end"``）上。

    判定顺序：先找 ±10 分钟内对得上的那一节，再找把这段时间包住的那一节；
    都对不上就返回 None（调用方会把它计进"时间对不上作息表"）。
    """
    minutes = _time_minutes(text)
    if minutes is None:
        return None

    containing: int | None = None
    for index, (start_text, end_text) in enumerate(periods, start=1):
        start_minutes = _time_minutes(start_text)
        end_minutes = _time_minutes(end_text)
        if start_minutes is None or end_minutes is None:
            continue
        reference = start_minutes if kind == "start" else end_minutes
        if abs(reference - minutes) <= 10:
            return index
        if containing is None and start_minutes <= minutes <= end_minutes:
            containing = index
    return containing


class TimetableService:
    def __init__(
        self,
        data_dir: Path | str | None = None,
        db_path: Path | str | None = None,
        allow_demo: bool = True,
        package_dir: Path | str | None = None,
    ):
        self.package_dir = Path(package_dir) if package_dir else Path(__file__).resolve().parents[1]
        self.data_dir = Path(data_dir) if data_dir else self.package_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "imports").mkdir(exist_ok=True)
        (self.data_dir / "backup").mkdir(exist_ok=True)

        self.db_path = Path(db_path) if db_path else self.data_dir / "timetable.db"
        self.settings_path = self.data_dir / "settings.json"
        self.allow_demo = bool(allow_demo)
        self.store = Store(self.db_path)

        self._settings = Settings.load(self.settings_path)
        self._settings_mtime = self._mtime(self.settings_path)
        self._board: Board | None = None
        self._board_revision = -1
        self._board_request = ""

    # ------------------------------------------------------------------
    # 基础
    # ------------------------------------------------------------------
    @staticmethod
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    def settings(self) -> Settings:
        """每次读都看一眼文件有没有被手改过。"""
        mtime = self._mtime(self.settings_path)
        if mtime != self._settings_mtime:
            self._settings = Settings.load(self.settings_path)
            self._settings_mtime = mtime
        return self._settings

    def save_settings(self, **fields) -> Settings:
        settings = self.settings()
        for key, value in fields.items():
            if hasattr(settings, key):
                setattr(settings, key, value)
        settings.save(self.settings_path)
        self._settings_mtime = self._mtime(self.settings_path)
        self._invalidate()
        return settings

    def set_term(self, term: Term) -> None:
        self.save_settings(
            term_name=term.name,
            term_start=term.start,
            total_weeks=int(term.weeks or 20),
        )

    def revision(self) -> int:
        return self.store.revision()

    def _invalidate(self) -> None:
        self._board = None
        self._board_revision = -1

    # ------------------------------------------------------------------
    # 接口探测
    # ------------------------------------------------------------------
    def detect(self) -> list[sources.SourceStatus]:
        return sources.detect(
            self.package_dir,
            db_path=self.db_path,
            has_local=not self.store.is_empty(),
        )

    def pending_files(self) -> list[Path]:
        """"有文件但还没导进来"的候选，面板上提示用。"""
        return sources.find_json_files(self.package_dir) + sources.find_ics_files(self.package_dir)

    # ------------------------------------------------------------------
    # 读：组装 Board
    # ------------------------------------------------------------------
    def board(self, prefer: str = "auto", refresh: bool = False) -> Board:
        request = (prefer or "auto").strip().lower()
        revision = self.store.revision()
        if (
            not refresh
            and self._board is not None
            and self._board_revision == revision
            and self._board_request == request
        ):
            return self._board

        warnings: list[str] = []
        key = request
        if key == "auto":
            key = sources.pick_auto(self.detect())
        if key == "demo" and not self.allow_demo:
            key = "local"
        if key not in ("local", "demo", "json", "ics", "canvas"):
            key = "auto"

        if key == "json":
            files = sources.find_json_files(self.package_dir)
            if files:
                result = self.import_json(files[0])
                warnings.extend(result.warnings)
                if not result.ok:
                    warnings.append("自动导入 JSON 失败：{0}".format(result.message))
            else:
                warnings.append("没有找到 JSON 课表文件，已回退到本地数据")
        elif key == "ics":
            files = sources.find_ics_files(self.package_dir)
            if files:
                result = self.import_ics(files[0])
                warnings.extend(result.warnings)
                if not result.ok:
                    warnings.append("自动导入 ICS 失败：{0}".format(result.message))
            else:
                warnings.append("没有找到 ICS 文件，已回退到本地数据")
        elif key == "canvas":
            warnings.append("Canvas 数据不会自动联网拉取，请点「同步 Canvas」")
        elif key == "demo":
            self.seed_demo()

        if key != "demo" and self.allow_demo and self.store.is_empty():
            self.seed_demo()
            warnings.append("课表是空的，已铺一份演示数据（右键课程可以改）")

        board = self._local_board(key, warnings)
        self._board = board
        self._board_revision = self.store.revision()
        self._board_request = request
        return board

    def _local_board(self, key: str, warnings: list[str]) -> Board:
        settings = self.settings()
        courses = self.store.courses()
        sessions = self.store.sessions()
        warnings = list(warnings) + list(settings.warnings)

        actual = self.store.get_meta("source", "local") or "local"
        label = self.store.get_meta("source_label", "") or sources.LABELS.get(actual, "本地数据库")
        detail = self.store.get_meta("source_path", "")
        imported_at = self.store.get_meta("imported_at", "")
        if detail:
            detail = "{0} · 导入于 {1}".format(detail, imported_at) if imported_at else detail

        if not sessions:
            warnings.append("课表是空的：右键空白处可以手动加课，或导入 JSON / ICS")

        return Board(
            term=Term(settings.term_name, settings.term_start, settings.total_weeks),
            courses=courses,
            sessions=sessions,
            periods=list(settings.periods),
            source=actual if key in ("local", "auto") else key,
            source_label=label,
            source_detail=detail,
            warnings=warnings,
            demo=actual == "demo",
        )

    def demo_board(self) -> Board:
        """不写库的演示课表（自检 / 预览用）。"""
        board = seed.demo_board()
        settings = self.settings()
        board.periods = list(settings.periods)
        return board

    # ------------------------------------------------------------------
    # 写：演示数据
    # ------------------------------------------------------------------
    def seed_demo(self, backup: bool = True, reset_term: bool | None = None) -> int:
        """把演示课表写进库。

        ``reset_term`` 三态：``None`` = 用户没设过学期才写演示学期（默认，
        这样手改过 ``settings.json`` 的人重新打开面板不会被覆盖）；
        ``True`` = 面板里点了"重置为演示课表"，学期也一起重置；``False`` 不动学期。
        """
        if backup:
            self._backup("seed")
        term = seed.demo_term()
        courses = seed.demo_courses()
        sessions = seed.demo_sessions(courses)
        self.store.replace_all(courses, sessions, "demo")
        settings = self.settings()
        if reset_term is True or (
            reset_term is None and not (settings.term_start or settings.term_name)
        ):
            self.set_term(term)
        self.store.set_meta("source", "demo")
        self.store.set_meta("source_label", "演示数据")
        self.store.set_meta("source_path", "内置示例课表")
        self.store.set_meta("imported_at", datetime.now().isoformat(timespec="seconds"))
        self.store.set_meta("seeded", "1")
        self._invalidate()
        return len(sessions)

    # ------------------------------------------------------------------
    # 写：课程 / 课节
    # ------------------------------------------------------------------
    def add_course(self, **fields) -> int:
        course_id = self.store.add_course(fields)
        self._invalidate()
        return course_id

    def update_course(self, course_id: int, **fields) -> None:
        self.store.update_course(course_id, fields)
        self._invalidate()

    def delete_course(self, course_id: int) -> int:
        removed = self.store.delete_course(course_id)
        self._invalidate()
        return removed

    def add_session(self, **fields) -> int:
        session_id = self.store.add_session(fields)
        self._invalidate()
        return session_id

    def update_session(self, session_id: int, **fields) -> None:
        self.store.update_session(session_id, fields)
        self._invalidate()

    def delete_session(self, session_id: int) -> bool:
        deleted = self.store.delete_session(session_id)
        self._invalidate()
        return deleted

    # ------------------------------------------------------------------
    # 导入 / 导出
    # ------------------------------------------------------------------
    def import_json(self, path: Path | str) -> ImportResult:
        path = Path(path)
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            return ImportResult(message="读不到文件：{0}".format(exc))
        except json.JSONDecodeError as exc:
            return ImportResult(message="JSON 格式不对：{0}".format(exc))
        if not isinstance(raw, dict):
            return ImportResult(message="JSON 顶层应该是对象（含 courses / sessions）")
        return self._apply_payload(raw, source_key="json", label="JSON 课表", origin=path)

    def import_ics(self, path: Path | str) -> ImportResult:
        path = Path(path)
        try:
            events = ics.read(path)
        except Exception as exc:  # noqa: BLE001 - 坏文件不应该炸掉面板
            return ImportResult(message="解析 ICS 失败：{0}".format(exc))
        if not events:
            return ImportResult(message="这个 ICS 里没有读到任何课程事件")
        return self._import_events(events, source_key="ics", label="iCalendar 文件", origin=path)

    def apply_recognized(self, payload: dict, origin: Path | str = "",
                         label: str = "AI 识别") -> ImportResult:
        """把 AI 识别出来的 payload 入库（和 JSON 导入走同一条路：先备份，整套替换）。"""
        if not isinstance(payload, dict):
            return ImportResult(source="ai", message="识别结果不是对象")
        if not payload.get("sessions") and not payload.get("courses"):
            return ImportResult(source="ai", message="识别结果里没有课程")
        path = Path(origin) if origin else (self.data_dir / "ai-import")
        return self._apply_payload(payload, source_key="ai", label=label, origin=path)

    def apply_campus(self, payload: dict, origin: Path | str = "",
                     label: str = "i西湖教务") -> ImportResult:
        """把从教务系统抓到的 payload 入库（先备份，整套替换）。

        和 ``apply_recognized`` 的唯一区别是 ``source`` 记成 ``campus``，
        这样导出 JSON 后还能看出来某门课是从系统同步来的。
        """
        if not isinstance(payload, dict):
            return ImportResult(source="campus", message="抓取结果不是对象")
        if not payload.get("sessions") and not payload.get("courses"):
            return ImportResult(source="campus", message="抓取结果里没有课程")
        path = Path(origin) if origin else (self.data_dir / "campus-import")
        return self._apply_payload(payload, source_key="campus", label=label, origin=path)

    def sync_canvas(self, days_back: int = 21, days_ahead: int = 120) -> ImportResult:
        base, token, origin = sources.canvas_credentials()
        if not base or not token:
            return ImportResult(
                source="canvas",
                message="Canvas 还没配置：运行 python -m nailongpet.canvas.setup_token",
            )
        try:
            client = self._canvas_client()
        except Exception as exc:  # noqa: BLE001
            return ImportResult(source="canvas", message=str(exc))

        try:
            try:
                courses, _meta = client.courses()
            except Exception as exc:  # noqa: BLE001
                return ImportResult(source="canvas", message="取课程失败：{0}".format(exc))

            names: dict[str, str] = {}
            for course in courses or []:
                cid = course.get("id")
                label = course.get("course_code") or course.get("name") or ""
                if cid is not None and label:
                    names["course_" + str(cid)] = str(label)

            start = date.today() - timedelta(days=int(days_back))
            end = date.today() + timedelta(days=int(days_ahead))
            try:
                raw, _meta = client.get(
                    "/api/v1/calendar_events",
                    {
                        "type": "event",
                        "start_date": start.isoformat(),
                        "end_date": end.isoformat(),
                        "per_page": 100,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                return ImportResult(source="canvas", message="取日历事件失败：{0}".format(exc))
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

        events: list[ics.Event] = []
        warnings: list[str] = []
        for item in raw if isinstance(raw, list) else []:
            start_at = _parse_iso_datetime(item.get("start_at"))
            end_at = _parse_iso_datetime(item.get("end_at"))
            if start_at is None:
                continue
            if end_at is None:
                end_at = start_at + timedelta(minutes=45)
            context = str(item.get("context_code") or "")
            course_name = names.get(context)
            title = str(item.get("title") or "").strip()
            if not course_name:
                course_name = title[:20] or "Canvas 日程"
            events.append(
                ics.Event(
                    uid=str(item.get("id") or ""),
                    summary=course_name,
                    location=str(item.get("location_name") or "").strip(),
                    description=title,
                    start=start_at,
                    end=end_at,
                )
            )

        if not events:
            return ImportResult(
                source="canvas",
                message="Canvas 日历里没有带具体时间的事件；课程节次需要老师在日历里建事件",
            )
        result = self._import_events(events, source_key="canvas", label="Canvas LMS", origin=Path(origin))
        result.warnings = warnings + result.warnings
        return result

    def _canvas_client(self):
        """复用项目里已有的 Canvas 客户端；找不到就把仓库根塞进 sys.path 再试。"""
        try:
            from nailongpet.canvas.canvas_client import CanvasClient

            return CanvasClient(cache_path=str(self.data_dir / "canvas_cache.db"))
        except ImportError:
            pass
        # 本模块真实位置 → 仓库根（.../Private-NaillongPet），和注进来的 package_dir 无关
        here = Path(__file__).resolve()
        candidates = [
            self.package_dir.parent.parent,
            self.package_dir.parent,
            here.parents[2],
            here.parents[3],
        ]
        for candidate in candidates:
            if (candidate / "nailongpet" / "canvas").is_dir():
                text = str(candidate)
                if text not in sys.path:
                    sys.path.insert(0, text)
        try:
            from nailongpet.canvas.canvas_client import CanvasClient

            return CanvasClient(cache_path=str(self.data_dir / "canvas_cache.db"))
        except ImportError as exc:
            raise RuntimeError(
                "找不到 nailongpet.canvas 客户端（{0}），Canvas 同步不可用".format(exc)
            )

    def _import_events(self, events: list[ics.Event], source_key: str, label: str, origin: Path) -> ImportResult:
        settings = self.settings()
        periods = list(settings.periods)
        total_weeks = max(1, int(settings.total_weeks or 20))
        warnings: list[str] = []

        usable: list[ics.Event] = []
        skipped_all_day = 0
        skipped_time = 0
        for event in events:
            if event.start is None:
                continue
            if event.all_day:
                skipped_all_day += 1
                continue
            duration = event.duration()
            if duration < timedelta(minutes=10) or duration > timedelta(hours=6):
                skipped_time += 1
                continue
            if not (6 <= event.start.hour <= 22):
                skipped_time += 1
                continue
            usable.append(event)

        if skipped_all_day:
            warnings.append("跳过 {0} 个全天事件（通常不是课）".format(skipped_all_day))
        if skipped_time:
            warnings.append("跳过 {0} 个时间不合理的事件".format(skipped_time))
        if len(usable) > MAX_IMPORT_EVENTS:
            warnings.append("事件超过 {0} 条，只取前 {0} 条".format(MAX_IMPORT_EVENTS))
            usable = usable[:MAX_IMPORT_EVENTS]
        if not usable:
            return ImportResult(
                source=source_key,
                message="没有可用的事件（可能全是全天日程）",
                warnings=warnings,
            )

        first_day = min(event.start for event in usable if event.start).date()
        term_start = settings.term_start
        if term_start is None:
            term_start = wk.monday_of(first_day)
            warnings.append("没有学期开始日期，已按最早的课（{0}）定第 1 周".format(term_start))
        elif first_day < wk.monday_of(term_start):
            term_start = wk.monday_of(first_day)
            warnings.append("数据早于原学期开始日期，第 1 周已调整为 {0}".format(term_start))

        groups: dict[tuple, dict] = {}
        unmapped = 0
        for event in usable:
            start_period = _period_index_by_time(event.start.strftime("%H:%M"), periods, "start")
            if start_period is None:
                unmapped += 1
                continue
            end_period = _period_index_by_time(event.end.strftime("%H:%M"), periods, "end")
            if end_period is None or end_period < start_period:
                end_period = start_period
            week = wk.week_of(term_start, event.start.date())
            if week < 1:
                continue
            if week > total_weeks:
                total_weeks = min(60, week)
            key = (
                event.summary.strip() or "未命名课程",
                event.start.isoweekday(),
                start_period,
                end_period,
                event.location.strip(),
            )
            slot = groups.setdefault(key, {"weeks": set(), "notes": []})
            slot["weeks"].add(week)
            note = (event.description or "").strip()
            if note and note not in slot["notes"]:
                slot["notes"].append(note)

        if unmapped:
            warnings.append(
                "有 {0} 个事件的时间对不上作息表，已跳过（可在 data/settings.json 里改 periods）".format(unmapped)
            )
        if not groups:
            return ImportResult(
                source=source_key,
                message="事件时间和默认作息对不上，一节课都没建成；请先在 settings.json 里配置作息",
                warnings=warnings,
            )

        course_names: list[str] = []
        for (name, *_rest) in groups:
            if name not in course_names:
                course_names.append(name)

        courses: list[Course] = []
        for index, name in enumerate(course_names):
            courses.append(
                Course(
                    id=index + 1,                     # 临时 id，store.replace_all 会重新编号
                    name=name,
                    code="",
                    teacher="",
                    color=COLOR_PALETTE[index % len(COLOR_PALETTE)][0],
                    credit=0.0,
                    note="导入自 " + origin.name,
                    source=source_key,
                )
            )
        id_by_name = {course.name: index + 1 for index, course in enumerate(courses)}

        sessions: list[Session] = []
        for (name, weekday, start_period, end_period, location), slot in groups.items():
            sessions.append(
                Session(
                    course_id=id_by_name.get(name),
                    weekday=weekday,
                    start_period=start_period,
                    end_period=end_period,
                    weeks=wk.format_weeks(slot["weeks"]),
                    location=location,
                    teacher="",
                    note="；".join(slot["notes"][:2]),
                    source=source_key,
                )
            )
        sessions.sort(key=lambda s: (s.weekday, s.start_period))

        result = self._replace_with(
            courses,
            sessions,
            source_key=source_key,
            label=label,
            origin=origin,
            term_start=term_start,
            total_weeks=total_weeks,
            term_name=settings.term_name,
        )
        result.warnings = warnings + result.warnings
        return result

    def _apply_payload(self, raw: dict, source_key: str, label: str, origin: Path) -> ImportResult:
        settings = self.settings()
        warnings: list[str] = []

        term_raw = raw.get("term") or {}
        term_name = str(term_raw.get("name") or settings.term_name or "")
        term_start = settings.term_start
        try:
            if term_raw.get("start"):
                term_start = date.fromisoformat(str(term_raw["start"]))
        except ValueError:
            warnings.append("term.start 不是 YYYY-MM-DD，已忽略")
        try:
            total_weeks = int(term_raw.get("weeks") or settings.total_weeks or 20)
        except (TypeError, ValueError):
            total_weeks = settings.total_weeks
        total_weeks = max(1, min(60, total_weeks))

        periods = list(settings.periods)
        if raw.get("periods"):
            from .settings import normalise_periods

            periods, period_warnings = normalise_periods(raw["periods"])
            warnings.extend(period_warnings)

        courses: list[Course] = []
        by_name: dict[str, Course] = {}
        by_code: dict[str, Course] = {}
        for index, item in enumerate(raw.get("courses") or []):
            if not isinstance(item, dict):
                warnings.append("courses 第 {0} 项不是对象，已跳过".format(index + 1))
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                warnings.append("courses 第 {0} 项没有 name，已跳过".format(index + 1))
                continue
            course = Course(
                name=name,
                code=str(item.get("code") or "").strip(),
                teacher=str(item.get("teacher") or "").strip(),
                color=str(item.get("color") or ""),
                credit=float(item.get("credit") or 0.0),
                note=str(item.get("note") or ""),
                source=source_key,
            )
            courses.append(course)
            by_name[name] = course
            if course.code:
                by_code[course.code] = course

        # 临时 id：replace_all 会按 id 重排成新库里的 id
        for index, course in enumerate(courses, start=1):
            course.id = index

        pairs: list[tuple[Course, Session]] = []
        for index, item in enumerate(raw.get("sessions") or []):
            if not isinstance(item, dict):
                warnings.append("sessions 第 {0} 项不是对象，已跳过".format(index + 1))
                continue
            weekday = wk.parse_weekday(item.get("weekday"))
            if weekday is None:
                warnings.append("sessions 第 {0} 项 weekday 认不出来，已跳过".format(index + 1))
                continue

            start_index = _to_period(item.get("start_period", item.get("start")), periods)
            end_index = _to_end_period(item.get("end_period", item.get("end")), periods, start_index)
            if start_index is None:
                warnings.append("sessions 第 {0} 项节次认不出来，已跳过".format(index + 1))
                continue
            if end_index is None or end_index < start_index:
                end_index = start_index

            name = str(item.get("course") or "").strip()
            course = by_name.get(name) if name else None
            if course is None and item.get("course_code"):
                course = by_code.get(str(item.get("course_code")))
            if course is None and name:
                course = Course(name=name, color="", source=source_key, id=len(courses) + 1)
                courses.append(course)
                by_name[name] = course
            if course is None:
                warnings.append("sessions 第 {0} 项找不到对应课程，已跳过".format(index + 1))
                continue

            weeks_text = item.get("weeks")
            if isinstance(weeks_text, (list, tuple)):
                weeks_text = wk.format_weeks([int(w) for w in weeks_text if str(w).isdigit()])
            pairs.append((
                course,
                Session(
                    course_id=course.id,
                    weekday=weekday,
                    start_period=start_index,
                    end_period=end_index,
                    weeks=str(weeks_text or ""),
                    location=str(item.get("location") or ""),
                    teacher=str(item.get("teacher") or ""),
                    note=str(item.get("note") or ""),
                    source=source_key,
                ),
            ))

        if not pairs:
            return ImportResult(source=source_key, message="没有读到任何课节", warnings=warnings)

        if term_start is None:
            term_start = wk.monday_of(date.today())
            warnings.append("没有学期开始日期，已按本周为第 1 周")

        result = self._replace_with(
            courses,
            [session for _course, session in pairs],
            source_key=source_key,
            label=label,
            origin=origin,
            term_start=term_start,
            total_weeks=total_weeks,
            term_name=term_name,
            # 只有文件里带了作息才覆盖设置；否则沿用原来的，不重复保存
            periods=periods if raw.get("periods") else None,
        )
        result.warnings = warnings + result.warnings
        return result

    def _replace_with(
        self,
        courses: list[Course],
        sessions: list[Session],
        *,
        source_key: str,
        label: str,
        origin: Path,
        term_start: date | None,
        total_weeks: int,
        term_name: str,
        periods: list[tuple[str, str]] | None = None,
    ) -> ImportResult:
        self._backup(source_key)
        written_courses, written_sessions = self.store.replace_all(courses, sessions, source_key)
        if periods:
            self.save_settings(periods=list(periods))
        self.save_settings(
            term_start=term_start,
            total_weeks=int(total_weeks or 20),
            term_name=term_name or "",
        )
        self.store.set_meta("source", source_key)
        self.store.set_meta("source_label", label)
        self.store.set_meta("source_path", str(origin))
        self.store.set_meta("imported_at", datetime.now().isoformat(timespec="seconds"))
        self._invalidate()
        return ImportResult(
            ok=True,
            source=source_key,
            message="已导入",
            courses=written_courses,
            sessions=written_sessions,
            periods=len(periods or []),
        )

    # ------------------------------------------------------------------
    # 导出 / 备份
    # ------------------------------------------------------------------
    def payload(self) -> dict:
        board = self._local_board("local", [])
        courses = {course.id: course for course in board.courses}
        term = board.term
        return {
            "version": 1,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "term": term.as_dict(),
            "periods": [list(p) for p in board.periods],
            "courses": [
                {
                    "name": course.name,
                    "code": course.code,
                    "teacher": course.teacher,
                    "color": course.color,
                    "credit": float(course.credit or 0.0),
                    "note": course.note,
                }
                for course in board.courses
            ],
            "sessions": [
                {
                    "course": (courses.get(session.course_id).name if courses.get(session.course_id) else ""),
                    "weekday": int(session.weekday),
                    "start_period": int(session.start_period),
                    "end_period": int(session.end_period),
                    "weeks": session.weeks,
                    "location": session.location,
                    "teacher": session.teacher,
                    "note": session.note,
                }
                for session in board.sessions
            ],
        }

    def export_json(self, path: Path | str) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.payload(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return target

    def _backup(self, reason: str) -> Path | None:
        if self.store.is_empty():
            return None
        folder = self.data_dir / "backup"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "backup-{0}-{1}.json".format(wk.backup_stamp(), reason)
        try:
            target.write_text(
                json.dumps(self.payload(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        except OSError:
            return None
        files = sorted(folder.glob("backup-*.json"), key=self._mtime, reverse=True)
        for stale in files[BACKUP_KEEP:]:
            try:
                stale.unlink()
            except OSError:
                pass
        return target

    # ------------------------------------------------------------------
    # 给桌宠 / 别处用的一句话
    # ------------------------------------------------------------------
    def briefing(self, now: datetime | None = None) -> str:
        now = now or datetime.now()
        board = self.board()
        today = board.sessions_of_day(now.date())
        if not today:
            return "今天没有课，可以摸鱼～"
        first = today[0]
        text = "今天 {0} 节课，第一节 {1} {2}".format(
            len(today), board.period_start(first.start_period), board.course_name(first)
        )
        upcoming = board.next_class(now)
        if upcoming is not None:
            session, moment = upcoming
            text += "；下一节 {0} {1}".format(moment.strftime("%H:%M"), board.course_name(session))
        else:
            text += "；今天的课都上完了"
        return text

    def week_overview(self, week: int | None = None) -> dict:
        board = self.board()
        week = week if week is not None else board.current_week()
        stats = board.stats(week)
        stats["week"] = week
        stats["label"] = board.week_label(week)
        return stats


def _to_period(value, periods: list[tuple[str, str]], fallback: int | None = None) -> int | None:
    """节次字段：``3`` 直接当节次；``"08:00"`` 按作息表换算。"""
    if value is None or value == "":
        return fallback
    if isinstance(value, (int, float)):
        return max(1, int(value))
    text = str(value).strip()
    if text.isdigit():
        return max(1, int(text))
    return _period_index_by_time(text, periods, "start") or fallback


def _to_end_period(value, periods: list[tuple[str, str]], start: int | None) -> int | None:
    """结束节次：``"09:40"`` 要对上第 2 节的结束时间，不能退化成第 1 节。"""
    if value is None or value == "":
        return start
    if isinstance(value, (int, float)):
        return max(int(start or 1), int(value))
    text = str(value).strip()
    if text.isdigit():
        return max(int(start or 1), int(text))
    index = _period_index_by_time(text, periods, "end")
    if index is None:
        return start
    return max(int(start or 1), index)
