"""把教务系统网页里的课表 HTML 解析成课表 payload。

为什么单独一层：西湖的 SIS（PeopleSoft）和 AMS 都是服务端渲染的表格页面，
结构跟"正方 / 强智"那些老教务系统差不多——**一张大表格，行是节次，列是星期，
格子里塞课程**。这层只认表格，不认站点，所以：

* 抓到真页面能解析；
* 你在浏览器里另存一份 .html 也能解析；
* 测试用固定 fixture，不需要联网。

对外只有两个入口：

    extract_tables(html)      -> [[[单元格文本, ...], ...], ...]   # 每张表、每行、每格
    parse_html(html, ...)     -> dict（version/term/periods/courses/sessions）

解析策略是先分"网格表"和"列表表"两类：

* 网格表：表头有 ≥3 个 星期X，且第一列是节次（"1-2节" / "第1节" / "08:00"）；
* 列表表：表头里同时出现 课程名 和 （星期 | 上课时间）两类列。

认不出来就返回空 payload，让上层带着原因提示用户，而不是猜出一堆奇怪的课。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

WEEKDAY_NAMES = ("一", "二", "三", "四", "五", "六", "日")
WEEKDAY_RE = re.compile(r"(?:星期|周)\s*([一二三四五六日天])")
BLOCK_SPLIT_RE = re.compile(rb"\n+")

# 节次单元格："1-2节"、"第1节"、"1、2节"、"1-2"、"08:00-09:40"
PERIOD_LABEL_RE = re.compile(
    r"(?:第\s*)?(\d{1,2})\s*(?:[-~至、]\s*(\d{1,2}))?\s*(?:节|小节)?"
)
TIME_RANGE_RE = re.compile(
    r"(\d{1,2})\s*[:：]\s*(\d{2})\s*(?:[-~—～至到]|到)\s*(\d{1,2})\s*[:：]\s*(\d{2})"
)
# 还留着 HH:MM 就说明这一格是"时间"不是"节次"（教务系统两种写法都有）
CLOCK_RE = re.compile(r"\d{1,2}\s*[:：]\s*\d{2}")
# 格子里的周次："1-16周"、"1-16周(单)"、"第2-16周"、"1-16"、"1,3,5-7周"
WEEKS_RE = re.compile(
    r"(?:第\s*)?(\d{1,2}(?:\s*[-~至]\s*\d{1,2})?(?:\s*[,，、]\s*\d{1,2}(?:\s*[-~至]\s*\d{1,2})?)*)\s*周"
    r"\s*(?:[（(]\s*(单|双)\s*[)）]|\s+(单|双))?"
)
ROOM_RE = re.compile(
    r"(?:[A-Za-z]{1,3}\s*\d{2,4}|[A-Za-z]?\d{1,2}\s*[-－]?\s*\d{2,4}|[^\s，,;；]{0,8}"
    r"(?:楼|室|教室|实验室|报告厅|体育馆|操场|机房|中心|馆)[^\s，,;；]{0,8})"
)
TEACHER_RE = re.compile(r"^[\u4e00-\u9fa5]{2,4}(?:[,，、／/][\u4e00-\u9fa5]{2,4})*$")

# 列表表常见表头
COL_COURSE = ("课程名称", "课程名", "课程", "教学班", "科目")
COL_WEEKDAY = ("星期", "周几", "上课星期", "授课星期")
COL_PERIOD = ("节次", "节", "上课节次", "起始节", "周次节次")
COL_TIME = ("上课时间", "时间", "起止时间", "节次时间")
COL_ROOM = ("教室", "地点", "上课地点", "场地", "上课教室")
COL_TEACHER = ("教师", "老师", "任课教师", "授课教师", "主讲")
COL_WEEKS = ("周次", "上课周次", "起止周", "教学周")
COL_CODE = ("课程号", "课程代码", "课程编号", "教学班号")


@dataclass
class Cell:
    """网格表里一个格子解析出来的结果（一个格子可能有多门课，用 <br> 分开）。"""

    name: str = ""
    teacher: str = ""
    location: str = ""
    weeks: str = ""
    note: str = ""


@dataclass
class Table:
    rows: list[list[str]] = field(default_factory=list)

    def header_cells(self, limit: int = 2) -> list[str]:
        for row in self.rows[:limit]:
            if sum(1 for cell in row if cell.strip()) >= 2:
                return [cell.strip() for cell in row]
        return []


# ----------------------------------------------------------------------
# 极简 DOM：够解析教务系统的表格就行
# ----------------------------------------------------------------------
class _Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str = "", attrs: dict | None = None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list["_Node | str"] = []
        self.parent = parent

    def iter(self, tag: str):
        for child in self.children:
            if isinstance(child, _Node):
                if child.tag == tag:
                    yield child
                yield from child.iter(tag)

    def text(self) -> str:
        chunks: list[str] = []

        def walk(node: "_Node") -> None:
            for child in node.children:
                if isinstance(child, str):
                    chunks.append(child)
                elif child.tag == "br":
                    chunks.append("\n")
                elif child.tag in ("p", "div", "tr", "li"):
                    chunks.append("\n")
                    walk(child)
                    chunks.append("\n")
                else:
                    walk(child)

        walk(self)
        raw = "".join(chunks).replace("\xa0", " ")
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n")]
        return "\n".join(line for line in lines if line)


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root")
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        if tag in ("br", "img", "hr", "input", "meta", "link"):
            self.stack[-1].children.append(_Node(tag, dict(attrs), self.stack[-1]))
            return
        node = _Node(tag, dict(attrs), self.stack[-1])
        self.stack[-1].children.append(node)
        self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(_Node(tag, dict(attrs), self.stack[-1]))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def _parse_dom(html: str) -> _Node:
    builder = _Builder()
    try:
        builder.feed(html)
        builder.close()
    except Exception:                     # noqa: BLE001 - 烂 HTML 也尽量读
        pass
    return builder.root


def _grid_of(table_node: _Node) -> list[list[str]]:
    """把 <table> 摊成二维文本，按 rowspan/colspan 占位（合并格只填左上角）。"""
    rows: list[list[str]] = []
    occupied: dict[tuple[int, int], str] = {}
    for row_index, tr in enumerate(table_node.iter("tr")):
        row: list[str] = []
        col = 0
        cells = [child for child in tr.children
                 if isinstance(child, _Node) and child.tag in ("td", "th")]
        for cell in cells:
            while (row_index, col) in occupied:
                row.append(occupied[(row_index, col)])
                col += 1
            text = cell.text()
            try:
                colspan = max(1, int(cell.attrs.get("colspan") or 1))
                rowspan = max(1, int(cell.attrs.get("rowspan") or 1))
            except (TypeError, ValueError):
                colspan = rowspan = 1
            colspan = min(colspan, 12)
            rowspan = min(rowspan, 30)
            row.append(text)
            for extra in range(1, colspan):
                row.append(text)
            for r in range(1, rowspan):
                for c in range(colspan):
                    occupied[(row_index + r, col + c)] = text
            col += colspan
        while (row_index, col) in occupied:
            row.append(occupied[(row_index, col)])
            col += 1
        rows.append(row)
    return rows


def extract_tables(html: str) -> list[Table]:
    """页面上所有表格，按出现顺序。"""
    root = _parse_dom(html)
    tables: list[Table] = []
    for node in root.iter("table"):
        rows = _grid_of(node)
        if rows and any(any(cell.strip() for cell in row) for row in rows):
            tables.append(Table(rows))
    return tables


# ----------------------------------------------------------------------
# 文本小工具
# ----------------------------------------------------------------------
def _weekday_of(text: str) -> int | None:
    match = WEEKDAY_RE.search(text or "")
    if not match:
        return None
    name = match.group(1).replace("天", "日")
    try:
        return WEEKDAY_NAMES.index(name) + 1
    except ValueError:
        return None


def _times_of(text: str) -> tuple[str, str] | None:
    match = TIME_RANGE_RE.search(text or "")
    if not match:
        return None
    h1, m1, h2, m2 = match.groups()
    return "{0:02d}:{1}".format(int(h1), m1), "{0:02d}:{1}".format(int(h2), m2)


def _periods_of(text: str) -> tuple[int, int] | None:
    """从"1-2节" / "第3节" 里取节次；带时间区间时优先用节次。"""
    body = TIME_RANGE_RE.sub(" ", text or "")
    if CLOCK_RE.search(body):
        # "星期三 18:30 到 20:05" 这种只剩钟点：不是节次，别把 18 当成第 18 节
        return None
    match = PERIOD_LABEL_RE.search(body)
    if not match:
        return None
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if not (1 <= start <= 30 and 1 <= end <= 30) or end < start:
        return None
    return start, end


def _weeks_of(text: str) -> str:
    """把格子里的周次整理成课表用的写法：``1-16`` / ``1-8,10-16`` / ``1-16周(单)``。"""
    match = WEEKS_RE.search(text or "")
    if not match:
        return ""
    body = re.sub(r"\s+", "", match.group(1)).replace("~", "-").replace("至", "-")
    body = body.replace("，", ",").replace("、", ",")
    odd_even = match.group(2) or match.group(3) or ""
    return body + ("周(单)" if odd_even == "单" else "周(双)" if odd_even == "双" else "")


def _clean_line(line: str) -> str:
    line = WEEKDAY_RE.sub("", line)
    line = WEEKS_RE.sub(" ", line)
    line = TIME_RANGE_RE.sub(" ", line)
    line = re.sub(r"第?\s*\d{1,2}\s*(?:[-~至]\s*\d{1,2})?\s*节", " ", line)
    line = re.sub(r"[（(]\s*[单双]?\s*[)）]", " ", line)      # 残留的"（双）"
    line = re.sub(r"\s[单双]\s*$", " ", line)                # 残留的尾随"双"
    return re.sub(r"\s{2,}", " ", line).strip(" \t,，;；|/-")


def split_cell(text: str) -> list[str]:
    lines = []
    for line in re.split(r"\n+", text or ""):
        line = line.strip()
        if line:
            lines.append(line)
    return lines


def parse_cell(text: str) -> list[Cell]:
    """一格 → 若干门课。支持"一门课多行"和"一门课一行"两种常见排法。"""
    lines = split_cell(text)
    if not lines:
        return []

    weeks = _weeks_of(text)
    cleaned = [_clean_line(line) for line in lines]
    cleaned = [line for line in cleaned if line]
    if not cleaned:
        # 整格只有"1-16周"这种，说明这格是空的
        return []

    # 先看是不是"每门课一行"（一行里既有中文课名又有教室）
    one_per_line = [line for line in cleaned if re.search(r"[\u4e00-\u9fa5]{2,}", line)]
    if len(one_per_line) >= 2 and all(_looks_like_single_course(line) for line in one_per_line):
        return [_parse_single_line(line, weeks) for line in one_per_line]

    # 否则当成"同一门课的多行"：课名 / 教师 / 地点 / 周次
    name = cleaned[0]
    teacher = ""
    location = ""
    for line in cleaned[1:]:
        room = _find_room(line)
        if room and not location:
            location = room
            rest = line.replace(room, "").strip(" ,，;；/|")
            if rest and TEACHER_RE.match(rest) and not teacher:
                teacher = rest
            continue
        if TEACHER_RE.match(line) and not teacher:
            teacher = line
            continue
        if not location:
            location = line
    return [Cell(name=name, teacher=teacher, location=location, weeks=weeks)]


def _looks_like_single_course(line: str) -> bool:
    return bool(_find_room(line)) or len(line) > 8


def _find_room(text: str) -> str:
    match = ROOM_RE.search(text or "")
    return match.group(0).strip() if match else ""


def _parse_single_line(line: str, weeks: str) -> Cell:
    room = _find_room(line)
    body = line.replace(room, " ").strip(" ,，;；/|") if room else line
    parts = [part for part in re.split(r"[\s/|,，;；]+", body) if part]
    name = parts[0] if parts else body
    teacher = ""
    for part in parts[1:]:
        if TEACHER_RE.match(part):
            teacher = part
            break
    return Cell(name=name, teacher=teacher, location=room, weeks=weeks)


# ----------------------------------------------------------------------
# 网格表 → payload
# ----------------------------------------------------------------------
def _looks_like_grid(table: Table) -> bool:
    header = table.header_cells(limit=3)
    if not header:
        return False
    weekdays = sum(1 for cell in header if _weekday_of(cell))
    if weekdays >= 3:
        return True
    # 有些系统把星期写在第一列以外的行里
    first = table.rows[0][0] if table.rows and table.rows[0] else ""
    return bool(re.search(r"节次|时间|星期", first)) and weekdays >= 2


def _parse_grid(table: Table) -> tuple[list[dict], list[list[str]], list[str]]:
    """返回 (sessions, periods, warnings)。

    节次列写着"1-2节"就用节次编号，**不动你的作息**；
    只有整列都是时间（"08:20-10:00"）时，才把这几种时间当成作息推出来——
    因为课程行的时间是"连堂"的时间，硬拆成单节反而错。
    """
    warnings: list[str] = []
    rows = table.rows
    header_index = -1
    column_weekday: dict[int, int] = {}
    for index, row in enumerate(rows[:4]):
        mapping = {}
        for col, cell in enumerate(row):
            day = _weekday_of(cell)
            if day:
                mapping[col] = day
        if len(mapping) >= 2:
            header_index, column_weekday = index, mapping
            break
    if header_index < 0:
        return [], [], ["表头里没认出星期列"]

    sessions: list[dict] = []
    derived: list[list[str]] = []          # 只有时间的行 → 待定的"作息"
    for row in rows[header_index + 1:]:
        if not row:
            continue
        first = row[0] if row else ""
        slot = _periods_of(first)
        times = _times_of(first)
        if slot is None and times is None:
            continue
        if slot is None and times is not None:
            derived.append([times[0], times[1]])

        for col, day in column_weekday.items():
            if col >= len(row):
                continue
            for cell in parse_cell(row[col]):
                name = cell.name.strip()
                if not name or len(name) < 2:
                    continue
                session = {
                    "course": name,
                    "weekday": day,
                    "weeks": cell.weeks,
                    "location": cell.location,
                    "teacher": cell.teacher,
                }
                if slot is not None:
                    session["start_period"], session["end_period"] = slot
                elif times is not None:
                    session["start"], session["end"] = times
                sessions.append(session)

    periods: list[list[str]] = []
    if derived:
        periods = derived
        if not (4 <= len(periods) <= 16):
            periods = []
            warnings.append("页面只给了时间没给节次，而且时间点太少，没敢改作息")
        else:
            warnings.append("页面没写节次，作息是按这页的 {0} 个时间点推的，"
                            "导入后可在「课节」里改".format(len(derived)))
    return sessions, periods, warnings


# ----------------------------------------------------------------------
# 列表表 → payload
# ----------------------------------------------------------------------
def _match_column(header: list[str], names: tuple[str, ...]) -> int | None:
    """按"名字的优先级"找列：``课程名称`` 要比 ``课程`` 先命中，
    否则"课程号"那一列会被当成课程名（真实教务系统里这两列挨着）。"""
    for name in names:
        for index, cell in enumerate(header):
            if name in re.sub(r"\s+", "", cell or ""):
                return index
    return None


def _looks_like_list(table: Table) -> bool:
    header = table.header_cells(limit=2)
    if not header:
        return False
    has_course = _match_column(header, COL_COURSE) is not None
    has_when = (_match_column(header, COL_WEEKDAY) is not None
                or _match_column(header, COL_TIME) is not None)
    return has_course and has_when


def _parse_list(table: Table) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    header = table.header_cells(limit=2)
    if not header:
        return [], ["没有表头"]
    columns = {
        "course": _match_column(header, COL_COURSE),
        "code": _match_column(header, COL_CODE),
        "weekday": _match_column(header, COL_WEEKDAY),
        "period": _match_column(header, COL_PERIOD),
        "time": _match_column(header, COL_TIME),
        "room": _match_column(header, COL_ROOM),
        "teacher": _match_column(header, COL_TEACHER),
        "weeks": _match_column(header, COL_WEEKS),
    }
    if columns["course"] is None:
        return [], ["没认出课程列"]

    start_row = 0
    for index, row in enumerate(table.rows[:3]):
        if any(cell.strip() == header[0] for cell in row):
            start_row = index + 1
            break

    def raw(key: str) -> str:
        """原始文本：星期 / 周次这些列要留着原文，不能先被 _clean_line 洗掉。"""
        index = columns.get(key)
        if index is None or index >= len(row):
            return ""
        return (row[index] or "").strip()

    sessions: list[dict] = []
    for row in table.rows[start_row:]:
        if len(row) <= (columns["course"] or 0):
            continue
        name = _clean_line(raw("course"))
        if not name:
            continue
        when = raw("time") or raw("period") or raw("weekday")
        day = _weekday_of(raw("weekday") or when)
        if day is None:
            continue
        session = {
            "course": name,
            "weekday": day,
            "weeks": _weeks_of(raw("weeks") or when),
            "location": _clean_line(raw("room")),
            "teacher": _clean_line(raw("teacher")),
            "code": raw("code"),
        }
        times = _times_of(raw("time") or when)
        slot = _periods_of(raw("period") or when)
        if slot is not None:
            session["start_period"], session["end_period"] = slot
        elif times is not None:
            session["start"], session["end"] = times
        sessions.append(session)
    return sessions, warnings


def _cell_at(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return _clean_line(row[index])


# ----------------------------------------------------------------------
# 对外
# ----------------------------------------------------------------------
def parse_html(html: str, *, term_name: str = "", term_start: str = "",
               total_weeks: int = 0) -> dict:
    """解析整页 HTML，返回可交给 ``service.apply_campus`` 的 payload。

    ``sessions`` 用 ``course`` 名字去关联 ``courses``（和 AI 识别同一套 schema）。
    """
    warnings: list[str] = []
    tables = extract_tables(html)
    if not tables:
        return {"version": 1, "term": {}, "courses": [], "sessions": [],
                "warnings": ["页面里没有表格——可能没登录、或者是 JS 渲染的页面"]}

    sessions: list[dict] = []
    periods: list[list[str]] = []
    for table in tables:
        if _looks_like_grid(table):
            gotten, got_periods, notes = _parse_grid(table)
            sessions.extend(gotten)
            if got_periods and not periods:
                periods = got_periods
            warnings.extend(notes)
        elif _looks_like_list(table):
            gotten, notes = _parse_list(table)
            sessions.extend(gotten)
            warnings.extend(notes)

    if not sessions:
        return {"version": 1, "term": {}, "courses": [], "sessions": [],
                "warnings": warnings or ["表格结构没认出来"]}

    courses: list[dict] = []
    seen: dict[str, dict] = {}
    for session in sessions:
        name = session["course"].strip()
        if not name:
            continue
        if name not in seen:
            course = {"name": name}
            if session.get("code"):
                course["code"] = session["code"]
            if session.get("teacher"):
                course["teacher"] = session["teacher"]
            seen[name] = course
            courses.append(course)
        elif not seen[name].get("teacher") and session.get("teacher"):
            seen[name]["teacher"] = session["teacher"]

    clean_sessions = []
    for session in sessions:
        item = {key: value for key, value in session.items()
                if value not in ("", None) and key not in ("code",)}
        clean_sessions.append(item)

    payload = {
        "version": 1,
        "term": {},
        "courses": courses,
        "sessions": clean_sessions,
        "warnings": [note for note in warnings if "轨迹" not in note],
    }
    if term_name:
        payload["term"]["name"] = term_name
    if term_start:
        payload["term"]["start"] = term_start
    if total_weeks:
        payload["term"]["weeks"] = int(total_weeks)
    if periods:
        payload["periods"] = periods
    return payload


def looks_logged_out(html: str) -> bool:
    """登录页的粗略判断：没有表格、但页面上有密码框或"登录"。"""
    if extract_tables(html):
        return False
    lowered = (html or "").lower()
    return ('type="password"' in lowered or "type='password'" in lowered
            or "登录" in html or "login" in lowered)
