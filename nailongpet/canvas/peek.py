import argparse
import sys
from datetime import date, timedelta

from . import token_store
from .canvas_client import (CanvasAuthError, CanvasClient, CanvasError,
                           human_due)


def line(ch="=", n=62):
    print(ch * n)


def section(title):
    print()
    line()
    print(title)
    line()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14, help="how many days ahead (default 14)")
    args = ap.parse_args()


    line()
    print("Config")
    line()
    print("  " + token_store.describe())
    if not token_store.get_token():
        print()
        print("  No token yet. Run: python setup_token.py")
        return 2

    try:
        client = CanvasClient()
    except CanvasError as e:
        print()
        print("  Client init failed: " + str(e))
        return 2

    print("  base : " + client.base_url)


    section("1. Whose token is this")
    try:
        me, _meta = client.me()
        print("  {0}  (id={1}, login={2})".format(
            me.get("name", "?"), me.get("id"), me.get("login_id")))
    except CanvasAuthError:
        print("  401: invalid token. It may be revoked, or it belongs to another Canvas.")
        print("  Regenerate: Canvas -> Account -> Settings -> New Access Token")
        return 1
    except CanvasError as e:
        print("  Cannot connect: {0}".format(e))
        print("  Check base_url, and whether the campus network is required.")
        return 1


    section("2. My courses")
    try:
        courses, meta = client.courses()
    except CanvasError as e:
        print("  Fetch failed: {0}".format(e))
        return 1

    if not courses:
        print("  (none. Either the token lacks permission, or no courses this term)")
        return 0

    for c in courses:
        print("  [{0}] {1}  ({2})".format(
            c.get("id"), c.get("name", "?"), c.get("course_code", "")))
    print("  -- {0} courses, {1} page(s)".format(len(courses), meta["pages"]))


    today = date.today()
    start = (today - timedelta(days=1)).isoformat()
    end = (today + timedelta(days=args.days)).isoformat()

    section("3. Deadlines and events from {0} to {1}".format(start, end))
    try:
        items, meta = client.planner_items(start, end)
    except CanvasError as e:
        print("  Fetch failed: {0}".format(e))
        items = []

    if not items:
        print("  (nothing scheduled in this window)")
    else:
        def when_of(item):
            p = item.get("plannable") or {}
            t = p.get("due_at") or p.get("start_at") or ""
            if t:
                return t
            return "9999"

        names = {"assignment": "Assignments", "calendar_event": "Event",
                 "quiz": "Quiz", "discussion_topic": "Discussion"}

        for it in sorted(items, key=when_of):
            p = it.get("plannable") or {}
            t = p.get("due_at") or p.get("start_at")
            raw_type = it.get("plannable_type")
            if raw_type in names:
                kind = names[raw_type]
            else:
                kind = raw_type

            print("  [{0}] {1}".format(kind, p.get("title", "?")))
            print("          {0}".format(human_due(t)))
        print("  -- {0} items, {1} page(s)".format(len(items), meta["pages"]))


    first = courses[0]
    section("4. Files of course \"{0}\"".format(first.get("name")))
    try:
        files, meta = client.files(first["id"])
        if not files:
            print("  (no accessible files in this course)")

        count = 0
        for f in files:
            if count >= 10:
                break
            size = f.get("size") or 0
            print("  {0:40s} {1:8.1f} KB".format(
                f.get("display_name", "?"), size / 1024.0))
            count = count + 1

        if len(files) > 10:
            print("  ... {0} more".format(len(files) - 10))
    except CanvasError as e:
        print("  Fetch failed (possibly a permission issue): {0}".format(e))


    section("5. Fetch statistics")
    print("  Where the data came from and how many pages were read is in meta:")
    print("    meta['pages']      pages read this time")
    print("    meta['from_cache'] whether the local cache was used")
    print()
    print("  Cache file: canvas_cache.db (delete it to refetch)")

    section("Next steps")
    print("  Data flows, so you can wire it into the UI:")
    print("    assignment UI  <- client.assignments(course_id)")
    print("    reminders      <- client.planner_items(start, end)")
    print("    files UI       <- client.files(course_id)")
    print("    chat           <- feed the three sets above as context to the model")
    print()
    print("  With no network set client.offline = True to read the cache instead of failing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
