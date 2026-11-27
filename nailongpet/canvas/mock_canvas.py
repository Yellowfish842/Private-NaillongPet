from datetime import datetime, timedelta, timezone
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, urlencode

TOKEN = "test-token-123"
PAGE_SIZE = 2
MOCK_BASE = "https://canvas.example.edu"

COURSES = [
    {"id": 101, "name": "Intro to Computer Science", "course_code": "CS101",
     "enrollment_state": "active"},
    {"id": 102, "name": "Data Structures", "course_code": "CS201",
     "enrollment_state": "active"},
    {"id": 103, "name": "Linear Algebra", "course_code": "MA102",
     "enrollment_state": "active"},
]

RECENT_DUE = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")

ASSIGNMENTS = {
    101: [
        {"id": 1, "name": "Lab 7 - Date conversion",
         "due_at": "2026-10-12T23:59:00Z", "points_possible": 2,
         "submission_types": ["online_upload"],
         "submission": {"workflow_state": "unsubmitted", "submitted_at": None}},
        {"id": 2, "name": "Lab 6 - Recursion",
         "due_at": "2026-10-05T23:59:00Z", "points_possible": 2,
         "submission_types": ["online_upload"],
         "submission": {"workflow_state": "submitted",
                        "submitted_at": "2026-10-04T10:00:00Z"}},
        {"id": 3, "name": "Midterm report",
         "due_at": "2026-10-20T23:59:00Z", "points_possible": 20,
         "submission_types": ["on_paper"],
         "submission": {"workflow_state": "unsubmitted", "submitted_at": None}},

        {"id": 5, "name": "In-class participation",
         "due_at": "2026-09-30T23:59:00Z", "points_possible": 5,
         "submission_types": ["none"],
         "submission": {"workflow_state": "unsubmitted", "submitted_at": None}},
        # 下面三条测"不用交"：未发布 / 不评分 / 还没解锁
        {"id": 7, "name": "Draft worksheet", "due_at": "2026-11-01T23:59:00Z", "points_possible": 3,
         "published": False, "submission_types": ["online_upload"], "submission": {"workflow_state": "unsubmitted"}},
        {"id": 8, "name": "Reading check", "due_at": "2026-10-30T23:59:00Z", "points_possible": 0,
         "grading_type": "not_graded", "submission_types": ["online_upload"], "submission": {"workflow_state": "unsubmitted"}},
        {"id": 9, "name": "Week 12 pre-lab", "due_at": "2030-02-01T23:59:00Z", "points_possible": 2,
         "unlock_at": "2030-01-01T00:00:00Z", "submission_types": ["online_upload"], "submission": {"workflow_state": "unsubmitted"}},
        {"id": 10, "name": "Lab 8 - Recursion (late)", "due_at": RECENT_DUE, "points_possible": 2,
         "submission_types": ["online_upload"], "submission": {"workflow_state": "unsubmitted"}},
    ],
    102: [
        {"id": 4, "name": "Problem set 3",
         "due_at": "2026-10-15T23:59:00Z", "points_possible": 10,
         "submission_types": ["online_upload"],
         "submission": {"workflow_state": "graded",
                        "submitted_at": "2026-10-14T09:00:00Z"}},

        {"id": 6, "name": "Lab attendance",
         "due_at": "2026-10-08T23:59:00Z", "points_possible": 1,
         "submission_types": ["none"],
         "submission": {"workflow_state": "unsubmitted", "submitted_at": None,
                        "excused": True}},
    ],
    103: [],
}

PLANNER = [
    {"plannable_type": "assignment", "plannable_id": 1, "course_id": 101,
     "plannable": {"title": "Lab 7 - Date conversion",
                   "due_at": "2026-10-12T23:59:00Z", "points_possible": 2}},
    {"plannable_type": "assignment", "plannable_id": 3, "course_id": 101,
     "plannable": {"title": "Midterm report",
                   "due_at": "2026-10-20T23:59:00Z", "points_possible": 20}},
    {"plannable_type": "calendar_event", "plannable_id": 9, "course_id": 102,
     "plannable": {"title": "Guest lecture", "start_at": "2026-10-16T14:00:00Z"}},
]

FILES = {
    101: [

        {"id": 501, "display_name": "lecture01-intro.pdf", "size": 524288,
         "folder_id": 902, "updated_at": "2026-10-30T10:00:00Z"},
        {"id": 502, "display_name": "lecture02-recursion.pdf", "size": 1048576,
         "folder_id": 904, "updated_at": "2026-10-28T09:30:00Z"},
        {"id": 503, "display_name": "lab7-dates.md", "size": 4096,
         "folder_id": 903, "updated_at": "2026-08-15T12:00:00Z"},
    ],
    102: [
        {"id": 504, "display_name": "ps3-handout.pdf", "size": 262144,
         "folder_id": 912, "updated_at": "2026-09-20T08:00:00Z"},
    ],
}


FOLDERS = {
    101: [
        {"id": 901, "name": "course files", "full_name": "course files",
         "parent_folder_id": None},
        {"id": 902, "name": "Lecture notes",
         "full_name": "course files/Lecture notes", "parent_folder_id": 901},
        {"id": 903, "name": "Labs", "full_name": "course files/Labs",
         "parent_folder_id": 901},
        {"id": 904, "name": "Week 1", "full_name": "course files/Labs/Week 1",
         "parent_folder_id": 903},
    ],
    102: [
        {"id": 911, "name": "course files", "full_name": "course files",
         "parent_folder_id": None},
        {"id": 912, "name": "Handouts", "full_name": "course files/Handouts",
         "parent_folder_id": 911},
    ],
    103: [],
}


def _add_urls():
    for cid in ASSIGNMENTS:
        for a in ASSIGNMENTS[cid]:
            address = MOCK_BASE + "/courses/" + str(cid)
            address = address + "/assignments/" + str(a["id"])
            a["html_url"] = address

    for cid in FILES:
        for f in FILES[cid]:
            f["url"] = MOCK_BASE + "/files/" + str(f["id"]) + "/download"


_add_urls()


def paginate(items, query, path, host):
    try:
        page = int(query.get("page", ["1"])[0])
    except ValueError:
        page = 1

    start = (page - 1) * PAGE_SIZE
    chunk = items[start:start + PAGE_SIZE]

    next_url = None
    if start + PAGE_SIZE < len(items):
        q = {}
        for key in query:
            q[key] = query[key][0]
        q["page"] = page + 1
        next_url = "http://" + host + path + "?" + urlencode(q)

    return chunk, next_url


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, code, body, link=None):
        data = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if link:
            self.send_header("Link", link)
        self.end_headers()
        self.wfile.write(data)

    def _send_page(self, items, query, path, host):
        body, nxt = paginate(items, query, path, host)
        link = None
        if nxt:
            link = '<' + nxt + '>; rel="next"'
        self._json(200, body, link)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        host = self.headers.get("Host", "127.0.0.1")


        auth = self.headers.get("Authorization", "")
        if auth != "Bearer " + TOKEN:
            self._json(401, {"errors": [{"message": "Invalid access token."}]})
            return


        if path == "/api/v1/users/self":
            self._json(200, {"id": 1, "name": "Test Student",
                             "login_id": "student@example.edu"})
            return

        if path == "/api/v1/courses":
            self._send_page(COURSES, query, path, host)
            return

        if path == "/api/v1/planner/items":
            self._send_page(PLANNER, query, path, host)
            return


        if path.startswith("/api/v1/courses/"):
            parts = path.split("/")
            if len(parts) > 4:
                try:
                    cid = int(parts[4])
                except ValueError:
                    cid = 0

                if path.endswith("/assignments"):
                    self._send_page(ASSIGNMENTS.get(cid, []), query, path, host)
                    return
                if path.endswith("/files"):
                    self._send_page(FILES.get(cid, []), query, path, host)
                    return
                if path.endswith("/folders"):
                    self._send_page(FOLDERS.get(cid, []), query, path, host)
                    return

        self._json(404, {"errors": [{"message": "not found"}]})


def make_server(port=8799):
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def main():
    if len(sys.argv) > 1:
        port = int(sys.argv[1])
    else:
        port = 8799

    server = make_server(port)
    print("mock Canvas running at http://127.0.0.1:{0}  (token={1})".format(port, TOKEN),
          flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
