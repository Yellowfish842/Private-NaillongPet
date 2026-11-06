import threading

from .canvas_client import CanvasClient, CanvasAuthError, human_due
from .mock_canvas import make_server, TOKEN

PORT = 8799
BASE = "http://127.0.0.1:" + str(PORT)


def line(char="=", n=66):
    print(char * n)


def main():
    server = make_server(PORT)
    thread = threading.Thread(target=server.serve_forever)
    thread.daemon = True
    thread.start()

    try:
        line()
        print("1) Courses (the mock returns 2 per page, so the client must paginate)")
        line()
        client = CanvasClient(BASE, token=TOKEN, cache_path="canvas_cache.db")
        courses, meta = client.courses()
        print("got {0} courses, {1} page(s), from cache: {2}".format(
            len(courses), meta["pages"], meta["from_cache"]))
        for c in courses:
            print("  - [{0}] {1} ({2})".format(c["id"], c["name"], c["course_code"]))

        line()
        print("2) Assignments (due date and submission state)")
        line()
        assignments, meta = client.assignments(101)
        print("{0} assignments, {1} page(s)".format(len(assignments), meta["pages"]))

        mark_map = {"unsubmitted": "Not submitted", "submitted": "Submitted", "graded": "Graded"}
        for a in assignments:
            sub = a.get("submission") or {}
            state = sub.get("workflow_state")
            if state in mark_map:
                mark = mark_map[state]
            else:
                mark = "Unknown"
            print("  - {0:26s} DDL {1}  [{2}]".format(
                a["name"], human_due(a.get("due_at")), mark))

        line()
        print("3) Planner view (assignments and calendar events in one call)")
        line()
        items, meta = client.planner_items("2026-10-01", "2026-10-31")
        print("{0} items, {1} page(s)".format(len(items), meta["pages"]))
        for it in items:
            p = it.get("plannable", {})
            when = p.get("due_at") or p.get("start_at")
            print("  - [{0:15s}] {1:26s} {2}".format(
                it.get("plannable_type", "?"), p.get("title", "?"), human_due(when)))

        line()
        print("4) Error handling: a deliberately wrong token")
        line()
        bad = CanvasClient(BASE, token="wrong-token", cache_path=None)
        try:
            bad.courses()
            print("  unexpected: no error was raised")
        except CanvasAuthError as e:
            print("  caught CanvasAuthError:", e)

        line()
        print("5) Offline fallback: read the cache only")
        line()
        client.offline = True
        cached_courses, meta2 = client.courses()
        print("offline still got {0} courses, from cache: {1}".format(
            len(cached_courses), meta2["from_cache"]))
        client.close()

    finally:
        server.shutdown()
        server.server_close()

    print()
    print("Demo finished. Point BASE at your school and use a real token for production.")


if __name__ == "__main__":
    main()
