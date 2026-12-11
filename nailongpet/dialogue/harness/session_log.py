from __future__ import annotations

import json
import threading
import time
from pathlib import Path

KIND_FORK = "fork"
KIND_REQUEST_START = "request_start"
KIND_PLAN = "plan"
KIND_TOOL_CALL = "tool_call"
KIND_TOOL_RESULT = "tool_result"
KIND_VERIFY = "verify"
KIND_DONE = "done"
KIND_FAILED = "failed"
KIND_CANCELLED = "cancelled"
KIND_MODE = "mode"


class SessionLog:

    def __init__(self, base_dir):
        self.base = Path(base_dir)
        self._lock = threading.Lock()
        self._seq = {}

    def _path(self, session_id):
        return self.base / ("%s.jsonl" % session_id)

    def _next_seq(self, session_id):
        if session_id not in self._seq:
            count = 0
            p = self._path(session_id)
            if p.exists():
                try:
                    with p.open("r", encoding="utf-8") as f:
                        count = sum(1 for line in f if line.strip())
                except OSError:
                    count = 0
            self._seq[session_id] = count
        self._seq[session_id] += 1
        return self._seq[session_id]

    def append(self, session_id, kind, **data):
        if not session_id:
            return None
        try:
            with self._lock:
                self.base.mkdir(parents=True, exist_ok=True)
                event = {"seq": self._next_seq(session_id),
                         "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                         "kind": kind}
                event.update(data)
                with self._path(session_id).open("a", encoding="utf-8") as f:
                    f.write(json.dumps(event, ensure_ascii=False) + "\n")
            return event
        except Exception:
            return None

    def read(self, session_id):
        out = []
        p = self._path(session_id) if session_id else None
        if p is None or not p.exists():
            return out
        try:
            with p.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(ev, dict):
                        out.append(ev)
        except OSError:
            return []
        return out

    def clear(self, session_id):
        with self._lock:
            self._seq.pop(session_id, None)
            try:
                self._path(session_id).unlink(missing_ok=True)
            except (OSError, TypeError):
                try:
                    if self._path(session_id).exists():
                        self._path(session_id).unlink()
                except OSError:
                    pass

    def fork(self, src_id, dst_id):
        try:
            events = self.read(src_id)
            with self._lock:
                self.base.mkdir(parents=True, exist_ok=True)
                with self._path(dst_id).open("a", encoding="utf-8") as f:
                    for ev in events:
                        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                    self._seq[dst_id] = len(events)
            self.append(dst_id, KIND_FORK, **{"from": src_id})
            return len(events)
        except Exception:
            return 0


_default = None


def get_session_log():
    global _default
    if _default is None:
        from .. import ai_config
        _default = SessionLog(ai_config._config_dir() / "session_events")
    return _default


def set_session_log(log):
    global _default
    _default = log
