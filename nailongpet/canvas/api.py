from datetime import date, datetime, timedelta, timezone

from . import token_store
from .canvas_client import (CanvasAuthError, CanvasClient, CanvasError,
                           human_due, parse_due)

__all__ = ["snapshot", "assignments", "upcoming", "materials",
           "group_assignments", "group_materials", "SUBMITTED_STATES"]


def _course_error(code, what, exc):
    if isinstance(exc, CanvasAuthError):
        return "{0} {1}: no access (this course may be restricted; other courses are unaffected)".format(
            code, what)
    return "{0} {1} failed: {2}".format(code, what, exc)


def _client(offline=False):
    c = CanvasClient()
    c.offline = offline
    return c


def _ignored(course_text, title_text, rules):
    """规则 "1895:post-lab" 表示课程里含 1895 且标题含 post-lab 才算命中。"""
    course_text = (course_text or "").lower()
    title_text = (title_text or "").lower()
    for rule in rules:
        if ":" in rule:
            who, what = rule.split(":", 1)
            if who.strip() and who.strip() in course_text and what.strip() in title_text:
                return True
        elif rule in title_text:
            return True
    return False


def _course_map(courses):
    out = {}
    for c in courses or []:
        out[c.get("id")] = {
            "id": c.get("id"),
            "code": c.get("course_code") or "",
            "name": c.get("name") or "",
        }
    return out


def _submission_state(assignment):
    sub = assignment.get("submission") or {}
    raw = sub.get("workflow_state") or ""

    names = {
        "unsubmitted": "Not submitted",
        "submitted": "Submitted",
        "graded": "Graded",
        "pending_review": "Pending review",
    }
    if raw in names:
        if raw == "unsubmitted" and (sub.get("attempt") or sub.get("submitted_at")):
            return "Submitted"          # Canvas 状态有时没跟上，但有提交记录就是交过了
        return names[raw]
    if sub.get("submitted_at"):
        return "Submitted"
    return "Unknown"


def _iso(dt):
    if dt:
        return dt.isoformat()
    return None


SUBMIT_LABELS = {
    "online_upload": "Online upload",
    "online_text_entry": "Online upload",
    "online_url": "Online upload",
    "student_annotation": "Online annotation",
    "media_recording": "Media recording",
    "online_quiz": "Quiz",
    "discussion_topic": "Discussion",
    "external_tool": "External tool",
    "on_paper": "Paper submission",
    "none": "No submission needed",
}


def _submit_info(assignment):
    sub = assignment.get("submission") or {}
    raw_types = assignment.get("submission_types")

    types = []
    for t in (raw_types or []):
        types.append(str(t))

    if sub.get("excused"):
        return False, "Excused", types
    if assignment.get("published") is False:
        return False, "Not published yet", types
    if raw_types is None:
        return True, "Unknown method", types
    if not types or types == ["none"]:
        return False, "No submission needed", types
    if assignment.get("grading_type") == "not_graded":
        return False, "Not graded", types

    labels = []
    for t in types:
        label = SUBMIT_LABELS.get(t)
        if label and label not in labels:
            labels.append(label)
    text = "/".join(labels)
    if not text:
        text = "Unknown method"
    return True, text, types


def _folder_index(folders):
    folders = folders or []


    root_name = ""
    for f in folders:
        if not f.get("parent_folder_id"):
            root_name = f.get("name") or ""
            break


    if not root_name and folders:
        full = folders[0].get("full_name") or ""
        if "/" in full:
            root_name = full.split("/")[0]
        else:
            root_name = ""

    index = {}
    for f in folders:
        full = f.get("full_name") or f.get("name") or ""


        rel = full
        if root_name and rel == root_name:
            rel = ""
        elif root_name and rel.startswith(root_name + "/"):
            rel = rel[len(root_name) + 1:]

        parts = []
        for p in rel.split("/"):
            if p:
                parts.append(p)

        name = f.get("name") or ""
        if not name and parts:
            name = parts[-1]

        index[f.get("id")] = {"name": name, "path": parts}

    return index


def _file_path(folder_id, index):
    info = index.get(folder_id)
    if info is None:
        return ["(Uncategorized)"]
    if not info["path"]:
        return ["(Course root)"]
    return info["path"]


def _absolute(base_url, url):
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("http://") or url.startswith("https://"):
        return url
    return (base_url or "").rstrip("/") + "/" + url.lstrip("/")


def _planner_url(base_url, item, plannable):
    raw = item.get("html_url") or plannable.get("html_url")
    url = _absolute(base_url, raw)
    if url:
        return url

    kind = item.get("plannable_type") or ""
    segments = {
        "assignment": "assignments",
        "quiz": "quizzes",
        "discussion_topic": "discussion_topics",
    }
    segment = segments.get(kind)
    pid = item.get("plannable_id") or plannable.get("id")
    cid = item.get("course_id") or plannable.get("course_id")

    if segment and pid and cid and base_url:
        return "{0}/courses/{1}/{2}/{3}".format(base_url, cid, segment, pid)
    return ""


def _due_key(row):
    value = row.get("due_iso")
    if not value:
        return "9999"
    return value


def _when_key(row):
    value = row.get("when_iso")
    if not value:
        return "9999"
    return value


def assignments(offline=False):
    result = {"items": [], "errors": [], "from_cache": False}

    try:
        client = _client(offline)
    except CanvasError as e:
        result["errors"].append(str(e))
        return result

    try:
        try:
            courses, meta = client.courses()
        except CanvasError as e:
            result["errors"].append("Course list failed: {0}".format(e))
            return result

        result["from_cache"] = meta.get("from_cache", False)
        cmap = _course_map(courses)

        for cid, info in cmap.items():
            try:
                items, meta = client.assignments(cid)
            except CanvasError as e:
                code = info["code"] or info["name"]
                result["errors"].append(_course_error(code, "Assignments", e))
                continue

            result["from_cache"] = result["from_cache"] or meta.get("from_cache", False)

            rules = token_store.get_ignore_rules()
            for a in items:
                dt = parse_due(a.get("due_at"))
                need, kind, types = _submit_info(a)

                unlock = parse_due(a.get("unlock_at"))
                if unlock is not None and unlock > datetime.now(timezone.utc):
                    need, kind = False, "Opens later"
                elif _ignored(info["code"] or info["name"], a.get("name") or "", rules):
                    need, kind = False, "Ignored by rule"

                result["items"].append({
                    "id": a.get("id"),
                    "course_id": cid,
                    "course": info["code"] or info["name"],
                    "title": a.get("name") or "",
                    "due": human_due(a.get("due_at")),
                    "due_iso": _iso(dt),
                    "state": _submission_state(a),
                    "points": a.get("points_possible"),
                    "url": _absolute(client.base_url, a.get("html_url") or ""),

                    "submit_types": types,
                    "submit_kind": kind,
                    "need_submit": need,
                })


        result["items"].sort(key=_due_key)
    finally:
        client.close()

    return result


def upcoming(days_ahead=14, offline=False):
    result = {"items": [], "errors": [], "from_cache": False, "window": ""}

    today = date.today()
    start = (today - timedelta(days=1)).isoformat()
    end = (today + timedelta(days=days_ahead)).isoformat()
    result["window"] = start + " ~ " + end

    try:
        client = _client(offline)
    except CanvasError as e:
        result["errors"].append(str(e))
        return result

    try:
        items, meta = client.planner_items(start, end)
        result["from_cache"] = meta.get("from_cache", False)

        names = {
            "assignment": "Assignments",
            "quiz": "Quiz",
            "calendar_event": "Event",
            "discussion_topic": "Discussion",
        }

        for it in items:
            p = it.get("plannable") or {}
            raw_type = it.get("plannable_type") or ""

            if raw_type in names:
                kind = names[raw_type]
            else:
                kind = raw_type

            when = p.get("due_at") or p.get("start_at")
            dt = parse_due(when)
            course = p.get("context_code") or ""

            result["items"].append({
                "type": kind,
                "title": p.get("title") or "",
                "when": human_due(when),
                "when_iso": _iso(dt),
                "course": course,

                "url": _planner_url(client.base_url, it, p),
            })

        result["items"].sort(key=_when_key)
    except CanvasError as e:
        result["errors"].append(str(e))
    finally:
        client.close()

    return result


def materials(offline=False):
    result = {"items": [], "errors": [], "from_cache": False}

    try:
        client = _client(offline)
    except CanvasError as e:
        result["errors"].append(str(e))
        return result

    try:
        try:
            courses, meta = client.courses()
        except CanvasError as e:
            result["errors"].append("Course list failed: {0}".format(e))
            return result

        result["from_cache"] = meta.get("from_cache", False)
        cmap = _course_map(courses)

        for cid, info in cmap.items():
            try:
                files, meta = client.files(cid)
            except CanvasError as e:
                code = info["code"] or info["name"]
                result["errors"].append(_course_error(code, "Files", e))
                continue

            result["from_cache"] = result["from_cache"] or meta.get("from_cache", False)


            try:
                folders, _meta = client.folders(cid)
                index = _folder_index(folders)
            except CanvasError:
                index = {}

            for f in files:
                updated_raw = f.get("updated_at") or f.get("created_at")
                updated_dt = parse_due(updated_raw)
                path = _file_path(f.get("folder_id"), index)

                name = f.get("display_name") or f.get("filename") or ""
                size = f.get("size") or 0

                if updated_dt:
                    updated = human_due(updated_raw)
                    updated_iso = updated_dt.isoformat()
                else:
                    updated = ""
                    updated_iso = None

                result["items"].append({
                    "course_id": cid,
                    "course": info["code"] or info["name"],
                    "name": name,
                    "size_kb": round(size / 1024.0, 1),
                    "url": _absolute(client.base_url, f.get("url") or ""),

                    "folder_id": f.get("folder_id"),
                    "folder": path[-1],
                    "folder_path": path,
                    "updated": updated,
                    "updated_iso": updated_iso,
                })
    finally:
        client.close()

    return result


def snapshot(days_ahead=14, offline=False):
    errors = []
    courses = []
    base_url = ""

    try:
        client = _client(offline)
        try:
            base_url = client.base_url
            raw, _meta = client.courses()
            cmap = _course_map(raw)
            courses = list(cmap.values())
        finally:
            client.close()
    except CanvasError as e:
        errors.append("Course list failed: {0}".format(e))

    a = assignments(offline)
    u = upcoming(days_ahead, offline)
    m = materials(offline)

    errors = errors + a.pop("errors", []) + u.pop("errors", [])
    errors = errors + m.pop("errors", [])


    seen = set()
    uniq = []
    for e in errors:
        if e not in seen:
            seen.add(e)
            uniq.append(e)

    generated = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    window = u.pop("window", "")

    data = {}
    data["generated_at"] = generated
    data["offline"] = offline
    data["base_url"] = base_url
    data["courses"] = courses
    data["assignments"] = a["items"]
    data["upcoming"] = u["items"]
    data["materials"] = m["items"]
    data["window"] = window
    data["errors"] = uniq
    return data


SUBMITTED_STATES = set(["Submitted", "Graded", "Pending review"])


def group_assignments(items, now=None):
    if now is None:
        now = datetime.now(timezone.utc)

    buckets = {"To hand in": [], "Handed in": [], "No submission needed": []}
    overdue = 0
    total = 0

    for raw in items or []:
        total = total + 1
        a = dict(raw)


        d = None
        text = a.get("due_iso")
        if text:
            try:
                d = datetime.fromisoformat(text)
            except ValueError:
                d = None
            if d is not None and d.tzinfo is None:
                d = d.replace(tzinfo=timezone.utc)

        state = a.get("state")
        submitted = state in SUBMITTED_STATES


        need = a.get("need_submit", True)

        is_overdue = False
        if not submitted and need and d is not None and d < now:
            is_overdue = True
        a["_overdue"] = is_overdue

        if is_overdue:
            overdue = overdue + 1

        if submitted:
            buckets["Handed in"].append(a)
        elif need:
            buckets["To hand in"].append(a)
        else:
            buckets["No submission needed"].append(a)

    groups = []
    for section in ("To hand in", "Handed in", "No submission needed"):
        by_course = {}
        for a in buckets[section]:
            code = a.get("course") or "(Unknown course)"
            if code not in by_course:
                by_course[code] = []
            by_course[code].append(a)

        rows_of_course = []
        for code in sorted(by_course):
            rows = sorted(by_course[code], key=_due_key)
            rows_of_course.append((code, rows))
        groups.append((section, rows_of_course))

    stats = {
        "total": total,
        "unsubmitted": len(buckets["To hand in"]),
        "submitted": len(buckets["Handed in"]),
        "no_submit": len(buckets["No submission needed"]),
        "overdue": overdue,
    }
    return groups, stats


def _name_key(row):
    return (row.get("name") or "").lower()


def group_materials(items):
    total = 0
    by_course = {}

    for raw in items or []:
        total = total + 1
        f = dict(raw)

        raw_path = f.get("folder_path")
        if not raw_path:
            raw_path = ["(Uncategorized)"]
        path = tuple(raw_path)
        f["_folder"] = path

        course = f.get("course") or "(Unknown course)"
        if course not in by_course:
            by_course[course] = {}
        if path not in by_course[course]:
            by_course[course][path] = []
        by_course[course][path].append(f)

    groups = []
    folders = set()

    for code in sorted(by_course):
        rows = []
        for path in sorted(by_course[code]):
            files = sorted(by_course[code][path], key=_name_key)
            rows.append((path, files))


            depth = 1
            while depth <= len(path):
                folders.add((code, path[:depth]))
                depth = depth + 1
        groups.append((code, rows))

    stats = {
        "total": total,
        "courses": len(groups),
        "folders": len(folders),
    }
    return groups, stats



if __name__ == "__main__":
    import json
    import sys

    is_offline = "--offline" in sys.argv
    data = snapshot(offline=is_offline)
    print(json.dumps(data, ensure_ascii=False, indent=2))
