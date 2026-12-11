from __future__ import annotations

import json
import threading
import time
from pathlib import Path

KIND_REQUEST_START = "request_start"
KIND_TOOL_CALL = "tool_call"
KIND_TOOL_RESULT = "tool_result"
KIND_DONE = "done"
KIND_FAILED = "failed"
KIND_CANCELLED = "cancelled"


class SessionLog:

    def __init__(self, base_dir):
        self.base = Path(base_dir)
        self._lock = threading.Lock()

    def _path(self, session_id):
        return self.base / ("%s.jsonl" % session_id)

    def append(self, session_id, kind, **data):
        if not session_id:
            return None
        try:
            with self._lock:
                self.base.mkdir(parents=True, exist_ok=True)
                event = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                         "kind": kind}
                event.update(data)
                with self._path(session_id).open("a", encoding="utf-8") as f:
                    f.write(json.dumps(event, ensure_ascii=False) + "\n")
            return event
        except Exception:
            return None

    def clear(self, session_id):
        with self._lock:
            try:
                self._path(session_id).unlink(missing_ok=True)
            except (OSError, TypeError):
                pass

_default = None


def get_session_log():
    global _default
    if _default is None:
        from . import ai_config
        _default = SessionLog(ai_config._config_dir() / "session_events")
    return _default
