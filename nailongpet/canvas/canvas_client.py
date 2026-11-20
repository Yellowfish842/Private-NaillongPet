import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime


class CanvasError(Exception):
    pass


class CanvasAuthError(CanvasError):
    pass


class CanvasForbiddenError(CanvasError):
    pass


class CanvasHTTPError(CanvasError):
    def __init__(self, status, message):
        self.status = status
        self.message = message
        CanvasError.__init__(self, "HTTP {0}: {1}".format(status, message))


def parse_next_link(link_header):
    if not link_header:
        return None

    parts = link_header.split(",")
    for part in parts:
        segments = part.split(";")
        if len(segments) < 2:
            continue

        url = segments[0].strip()
        if url.startswith("<") and url.endswith(">"):
            url = url[1:-1]

        if 'rel="next"' in part:
            return url

    return None


def resolve_token(explicit=None):
    if explicit:
        text = explicit.strip().strip("\ufeff")
        if text:
            return text

    env = os.environ.get("CANVAS_TOKEN", "")
    env = env.strip().strip("\ufeff")
    if env:
        return env


    try:
        from .token_store import get_token
        saved = get_token()
        if saved:
            return saved
    except Exception:
        pass

    raise CanvasAuthError(
        "No Canvas token found. Pick one of these three ways:\n"
        "  1. run python setup_token.py (recommended; it verifies what you paste)\n"
        "  2. set the CANVAS_TOKEN environment variable\n"
        "  3. pass it in: CanvasClient(base_url, token='...')")


class CanvasClient:
    def __init__(self, base_url=None, token=None,
                 cache_path="canvas_cache.db", timeout=10.0):
        if not base_url:
            base_url = os.environ.get("CANVAS_BASE_URL", "").strip()
        if not base_url:
            try:
                from .token_store import get_base
                base_url = get_base()
            except Exception:
                base_url = ""

        if not base_url:
            raise CanvasError(
                "No Canvas base URL. Run python setup_token.py to configure it, "
                "or pass CanvasClient('https://your-school.instructure.com').")

        self.base_url = base_url.rstrip("/")
        self.token = resolve_token(token)
        self.timeout = timeout
        self.offline = False
        self._db = None

        if cache_path:
            self._db = sqlite3.connect(cache_path)
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS cache ("
                "  key TEXT PRIMARY KEY,"
                "  body TEXT NOT NULL,"
                "  fetched_at REAL NOT NULL)")


    def _cache_get(self, key):
        if not self._db:
            return None

        row = self._db.execute(
            "SELECT body, fetched_at FROM cache WHERE key = ?", (key,)).fetchone()
        if not row:
            return None

        return json.loads(row[0]), row[1]

    def _cache_put(self, key, body):
        if not self._db:
            return

        self._db.execute(
            "INSERT OR REPLACE INTO cache (key, body, fetched_at) VALUES (?, ?, ?)",
            (key, json.dumps(body), time.time()))
        self._db.commit()


    def _request(self, url):
        headers = {
            "Authorization": "Bearer " + self.token,
            "Accept": "application/json",
            "User-Agent": "NailongPet/0.1 (student project)",
        }
        req = urllib.request.Request(url, headers=headers)

        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout)
            raw = resp.read().decode("utf-8")
            data = json.loads(raw)
            return data, dict(resp.headers)
        except urllib.error.HTTPError as e:
            try:
                body = e.read().decode("utf-8", "replace")
            except Exception:
                body = ""

            if e.code == 401:
                raise CanvasAuthError("Invalid or revoked token (401)")
            if e.code == 403:
                raise CanvasForbiddenError("Access denied, or too many requests (403)")

            message = body[:200] or str(e.reason)
            raise CanvasHTTPError(e.code, message)
        except urllib.error.URLError as e:
            raise CanvasError("Network error: {0}".format(e.reason))


    def get(self, path, params=None, use_cache=True):
        if params is None:
            params = {}
        else:
            params = dict(params)

        if "per_page" not in params:
            params["per_page"] = 100


        query = urllib.parse.urlencode(sorted(params.items()))
        cache_key = self.base_url + path + "?" + query


        if self.offline:
            cached = self._cache_get(cache_key)
            if cached:
                return cached[0], {"pages": 0, "from_cache": True,
                                   "fetched_at": cached[1]}
            raise CanvasError("Offline mode with an empty cache")

        url = self.base_url + path + "?" + urllib.parse.urlencode(params)
        collected = []
        pages = 0

        try:
            while url:
                if pages >= 20:
                    break

                body, headers = self._request(url)

                if isinstance(body, list):
                    collected.extend(body)
                else:
                    collected = body
                    break

                pages = pages + 1
                url = parse_next_link(headers.get("Link"))
        except CanvasError:
            if use_cache:
                cached = self._cache_get(cache_key)
                if cached:
                    return cached[0], {"pages": 0, "from_cache": True,
                                       "fetched_at": cached[1]}
            raise


        if use_cache:
            self._cache_put(cache_key, collected)

        return collected, {"pages": pages, "from_cache": False,
                           "fetched_at": time.time()}


    def me(self):
        return self.get("/api/v1/users/self")

    def courses(self):
        return self.get("/api/v1/courses",
                        {"enrollment_state": "active", "state": "available"})

    def assignments(self, course_id, include_submission=True):
        params = {}
        if include_submission:
            params["include[]"] = "submission"
        return self.get("/api/v1/courses/{0}/assignments".format(course_id), params)

    def todo(self):
        return self.get("/api/v1/users/self/todo")

    def planner_items(self, start_date, end_date):
        return self.get("/api/v1/planner/items",
                        {"start_date": start_date, "end_date": end_date})

    def files(self, course_id):
        return self.get("/api/v1/courses/{0}/files".format(course_id))

    def folders(self, course_id):
        return self.get("/api/v1/courses/{0}/folders".format(course_id))

    def close(self):
        if self._db:
            self._db.close()
            self._db = None


def parse_due(iso):
    if not iso:
        return None

    try:
        text = iso.replace("Z", "+00:00")
        return datetime.fromisoformat(text).astimezone()
    except ValueError:
        return None


def human_due(iso):
    dt = parse_due(iso)
    if dt is None:
        return "No due date"
    return dt.strftime("%Y-%m-%d %H:%M")
