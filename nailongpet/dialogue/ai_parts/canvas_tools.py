import os
from datetime import datetime, timezone

_MAX_LIMIT = 60
_DEFAULT_LIMIT = 30


def _api():
    from ...canvas import api
    return api


def _has_token():
    if os.environ.get("CANVAS_TOKEN", "").strip():
        return True
    try:
        from ...canvas import token_store
        return bool(token_store.get_token())
    except Exception:
        return False


def canvas_available():
    return _has_token()


def _int_arg(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clean(text):
    return " ".join(str(text or "").split())


def _course_match(row, needle):
    if not needle:
        return True
    haystack = (str(row.get("course") or "") + " " +
                str(row.get("course_name") or "") + " " +
                str(row.get("title") or "")).lower()
    return needle.lower() in haystack


def _due_note(row):
    due = row.get("due_iso")
    if not due:
        return "无截止时间"
    text = row.get("due") or ""
    try:
        dt = datetime.fromisoformat(due)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = dt - datetime.now(dt.tzinfo)
        seconds = int(delta.total_seconds())
        if seconds < 0:
            days = abs(seconds) // 86400
            return "%s（已过期%s）" % (
                text, " %d 天" % days if days else "")
        days = seconds // 86400
        hours = (seconds % 86400) // 3600
        if days:
            return "%s（还剩 %d 天 %d 小时）" % (text, days, hours)
        return "%s（还剩 %d 小时）" % (text, hours)
    except ValueError:
        return text or "无截止时间"


def _fmt_courses(courses):
    lines = ["【Canvas 课程 · 共 %d 门】" % len(courses)]
    for course in courses:
        code = course.get("code") or ""
        name = course.get("name") or ""
        lines.append("- %s%s（id=%s）" % (
            code + "｜" if code else "", name, course.get("id")))
    return "\n".join(lines)


def _fmt_assignments(data, limit, course):
    api = _api()
    rows = [a for a in (data.get("items") or [])
            if _course_match(a, course)]
    groups, stats = api.group_assignments(rows)
    pending = []
    submitted = []
    for section, by_course in groups:
        for _code, items in by_course:
            for a in items:
                if section == "待提交":
                    pending.append(a)
                elif section == "已提交":
                    submitted.append(a)
    pending.sort(key=lambda a: a.get("due_iso") or "9999")
    submitted.sort(key=lambda a: a.get("due_iso") or "9999")
    submitted_show = min(len(submitted), min(5, limit))

    head = ("【Canvas 作业%s · 共 %d 份｜待提交 %d（过期 %d）"
            "｜已提交 %d｜无需提交 %d】" % (
                "（%s）" % course if course else "",
                stats.get("total", 0), stats.get("unsubmitted", 0),
                stats.get("overdue", 0), stats.get("submitted", 0),
                stats.get("no_submit", 0)))
    lines = [head]
    if not pending:
        lines.append("待提交：无，作业都处理完了。")
    else:
        lines.append("待提交：")
        for a in pending[:limit]:
            flag = "（已过期）" if a.get("_overdue") else ""
            lines.append("- [%s] %s%s" % (
                a.get("course") or "未知课程",
                _clean(a.get("title")), flag))
            lines.append("  截止：%s · 状态：%s · %s" % (
                _due_note(a), a.get("state") or "未知",
                a.get("submit_kind") or ""))
            if a.get("url"):
                lines.append("  %s" % a["url"])
    if submitted:
        lines.append("已提交（最近 %d 份）：" % submitted_show)
        for a in submitted[-submitted_show:]:
            lines.append("- [%s] %s · %s · %s" % (
                a.get("course") or "未知课程", _clean(a.get("title")),
                a.get("state") or "已提交", a.get("due") or "无截止时间"))
    _append_errors(lines, data)
    return "\n".join(lines)


def _fmt_upcoming(data, days, limit, course):
    items = [x for x in (data.get("items") or [])
             if _course_match(x, course)]
    lines = ["【Canvas 近期日程 · 未来 %d 天（%s ~ %s）】" % (
        days, data.get("window", "").split("~")[0] if data.get("window") else "",
        data.get("window", "").split("~")[-1] if data.get("window") else "")]
    if not items:
        lines.append("这段时间没有日程。")
    for item in items[:limit]:
        lines.append("- %s [%s] %s%s" % (
            item.get("when") or "时间未知", item.get("type") or "日程",
            _clean(item.get("title")),
            " · " + item["course"] if item.get("course") else ""))
        if item.get("url"):
            lines.append("  %s" % item["url"])
    _append_errors(lines, data)
    return "\n".join(lines)


def _fmt_materials(data, limit, course):
    api = _api()
    rows = [f for f in (data.get("items") or [])
            if _course_match(f, course)]
    groups, stats = api.group_materials(rows)
    lines = ["【Canvas 课程资料 · 共 %d 个文件｜%d 门课｜%d 个文件夹】" % (
        stats.get("total", 0), stats.get("courses", 0),
        stats.get("folders", 0))]
    shown = 0
    for code, by_folder in groups:
        lines.append("● %s" % code)
        for path, files in by_folder:
            folder = " / ".join(path) if path else "（课程根目录）"
            lines.append("  %s/" % folder)
            for f in files:
                if shown >= limit:
                    break
                lines.append("  - %s（%.1f KB）" % (
                    _clean(f.get("name")), float(f.get("size_kb") or 0)))
                shown += 1
            if shown >= limit:
                break
        if shown >= limit:
            break
    if shown >= limit:
        lines.append("（只显示前 %d 个；可用 course 过滤，或换更具体的关键词。）"
                     % limit)
    _append_errors(lines, data)
    return "\n".join(lines)


def _append_errors(lines, data):
    errors = data.get("errors") or []
    if errors:
        lines.append("（部分数据读取失败：%s）" % "；".join(
            str(e) for e in errors[:3]))


def _auth_failure(data):
    text = " ".join(str(e) for e in (data.get("errors") or [])).lower()
    return ("401" in text or "令牌无效" in text or "revoked" in text
            or "访问令牌已被撤销" in text)


def _tool_canvas_data(args, config):
    action = str(args.get("action") or "").strip().lower()
    if action not in ("assignments", "upcoming", "courses", "materials"):
        return None
    if not _has_token():
        return ("本机还没有保存 Canvas 访问令牌，暂时读不到 Canvas。"
                "请告诉用户：在桌宠「作业」或「查看详情」窗口的设置里"
                "填写 Canvas 地址和 token 后，我就能直接查课程、作业和"
                "资料；不要假装已经查过。")
    limit = _int_arg(args.get("limit"), _DEFAULT_LIMIT, 1, _MAX_LIMIT)
    course = _clean(args.get("course"))
    try:
        api = _api()
        if action == "assignments":
            data = api.assignments()
            if _auth_failure(data):
                return ("Canvas 访问令牌失效或没有权限（401）。请让用户在"
                        "桌宠的 Canvas 设置里更新访问令牌；不要编造数据。")
            return _fmt_assignments(data, limit, course)
        if action == "materials":
            data = api.materials()
            if _auth_failure(data):
                return ("Canvas 访问令牌失效或没有权限（401）。请让用户在"
                        "桌宠的 Canvas 设置里更新访问令牌；不要编造数据。")
            return _fmt_materials(data, limit, course)
        if action == "upcoming":
            days = _int_arg(args.get("days"), 14, 1, 60)
            data = api.upcoming(days)
            if _auth_failure(data):
                return ("Canvas 访问令牌失效或没有权限（401）。请让用户在"
                        "桌宠的 Canvas 设置里更新访问令牌；不要编造数据。")
            client = None
            try:
                from ...canvas.canvas_client import CanvasClient
                client = CanvasClient(cache_path="", timeout=15)
                courses, _meta = client.courses()
                cmap = {c.get("id"): (c.get("course_code") or c.get("name") or "")
                        for c in courses}
                for item in data.get("items") or []:
                    raw = str(item.get("course") or "")
                    if raw.startswith("course_"):
                        cid = raw.split("_", 1)[1]
                        item["course"] = cmap.get(int(cid), raw) if cid.isdigit() else raw
            except Exception:
                pass
            finally:
                if client is not None:
                    client.close()
            return _fmt_upcoming(data, days, limit, course)
        from ...canvas.canvas_client import CanvasClient
        client = CanvasClient(cache_path="", timeout=15)
        try:
            courses, _meta = client.courses()
        finally:
            client.close()
        return _fmt_courses(courses)
    except Exception as exc:
        return ("Canvas 读取失败（%s）。可以稍后重试；如果是 401，"
                "请让用户在桌宠的 Canvas 设置里更新访问令牌。不要编造"
                " Canvas 数据。" % str(exc)[:160])


_DEF = {
    "type": "function",
    "function": {
        "name": "canvas_data",
        "description": (
            "直接读取用户学校 Canvas 的真实数据（本机已保存 Canvas token 时"
            "可用）。用户问作业、ddl、近期要交什么、课程列表、课程资料/"
            "课件时优先调用，不要用 web_search 代替，也不要假装没有权限。"
            "action=assignments 查作业（含待提交/已提交/过期）；"
            "action=upcoming 查未来 days 天的日程；"
            "action=courses 查课程；action=materials 查课程文件。"
            "返回的是 Canvas 当前数据；链接可直接给用户打开。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["assignments", "upcoming", "courses", "materials"],
                    "description": "要查的数据类型",
                },
                "days": {
                    "type": "integer",
                    "description": "upcoming 使用：未来多少天，默认 14，最大 60",
                },
                "course": {
                    "type": "string",
                    "description": "按课程代码/名称过滤，如 2610CHEM1006；留空查全部",
                },
                "limit": {
                    "type": "integer",
                    "description": "最多列出多少条，默认 30，最大 60",
                },
            },
            "required": ["action"],
        },
    },
}

CANVAS_TOOLS = {
    "canvas_data": {
        "definition": _DEF,
        "handler": _tool_canvas_data,
        "timeout_s": 30,
        "status": "正在读取 Canvas…",
        "invalid_msg": "参数无效：canvas_data 的 action 只能是 "
                       "assignments / upcoming / courses / materials。",
        "collect_sources": False,
    },
}
