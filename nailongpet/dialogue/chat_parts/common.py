import json
from pathlib import Path

from .. import ai_config
from ..file_extract import describe_file, SUPPORTED_EXTS
from ..markdown_render import _fit_display_width


HISTORY_LIMIT = 1000
THINKING_TEXT = "生成中…"
MAX_ATTACHMENTS = 9
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp",
              ".heic", ".heif", ".hif"}
_SUPPORTED_EXTS = SUPPORTED_EXTS


def _input_capsule_label(path, is_image):
    path = str(path or "")
    name = Path(path).name if path else ("图片" if is_image else "文件")
    if path and Path(path).is_dir():
        kind = "DIR"
    else:
        kind = (Path(path).suffix.lstrip(".")
                or ("图片" if is_image else "文件")).upper()
    if is_image:
        icon = "🖼"
    else:
        try:
            icon = describe_file(path).get("icon") or "📄"
        except Exception:
            icon = "📄"
    return "%s %s[%s]" % (icon, _fit_display_width(name, 16), kind[:6])

_HISTORY_PATH = ai_config._config_dir() / "chat_history.json"
_SESSIONS_DIR = ai_config._config_dir() / "sessions"


def _history_load():
    try:
        data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            out = []
            for m in data:
                if not (isinstance(m, dict) and m.get("role")):
                    continue
                c = m.get("content")
                if isinstance(c, str):
                    out.append({"role": m["role"], "content": c})
                elif isinstance(c, list):
                    text = "".join(p.get("text", "") for p in c
                                   if isinstance(p, dict) and p.get("type") == "text")
                    out.append({"role": m["role"], "content": text})
            return out[-HISTORY_LIMIT:]
    except Exception:
        pass
    return []


def _generated_files_meta(paths):
    out = []
    for p in (paths or [])[:9]:
        path = str(p or "")
        if not path or not Path(path).is_file():
            continue
        try:
            meta = dict(describe_file(path))
        except Exception:
            meta = {}
        meta.setdefault("path", path)
        meta.setdefault("name", Path(path).name)
        meta.setdefault("kind", Path(path).suffix.lstrip(".") or "file")
        meta.setdefault("icon", "📄")
        if not meta.get("size"):
            try:
                n = Path(path).stat().st_size
                meta["size"] = ("%.1f MB" % (n / 1048576) if n >= 1048576
                                else "%.1f KB" % (n / 1024) if n >= 1024
                                else "%d B" % n)
            except OSError:
                pass
        out.append(meta)
    return out


def _plain_messages(messages):
    plain = []
    for m in messages[-HISTORY_LIMIT:]:
        c = m.get("content")
        if isinstance(c, list):
            text = "".join(p.get("text", "") for p in c
                           if isinstance(p, dict) and p.get("type") == "text")
            entry = {"role": m.get("role"), "content": text}
        else:
            entry = {"role": m.get("role"), "content": c}
        if m.get("role") == "assistant":
            if m.get("terminated"):
                entry["terminated"] = True
            if isinstance(m.get("tokens"), dict):
                entry["tokens"] = dict(m["tokens"])
            if isinstance(m.get("sources"), list) and m["sources"]:
                entry["sources"] = list(m["sources"])
            if m.get("reasoning"):
                entry["reasoning"] = str(m["reasoning"])
            if isinstance(m.get("steps"), list) and m["steps"]:
                entry["steps"] = [str(s) for s in m["steps"]][:40]
            if isinstance(m.get("elapsed"), (int, float)):
                entry["elapsed"] = float(m["elapsed"])
            if isinstance(m.get("files"), list) and m["files"]:
                entry["files"] = [dict(f) for f in m["files"]
                                  if isinstance(f, dict)]
        plain.append(entry)
    return plain


def _history_save(messages):
    plain = _plain_messages(messages)
    _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _HISTORY_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(plain, ensure_ascii=False, indent=1),
        encoding="utf-8")
    temp_path.replace(_HISTORY_PATH)


def _history_clear():
    try:
        _HISTORY_PATH.unlink()
    except Exception:
        pass


_SESSIONS_PATH = ai_config._config_dir() / "chat_sessions.json"


def _new_session_dict(messages=None, title="", brain=None):
    import time
    import uuid
    now = time.time()
    base_brain = {"persona_enabled": True,
                  "persona_id": ai_config.DEFAULT_PERSONA_ID,
                  "persona_prompt": ai_config.DEFAULT_PERSONA,
                  "reasoning_effort": ai_config.load_config().get(
                      "reasoning_effort", "none")}
    d = {"id": "s-%s" % uuid.uuid4().hex[:10],
         "title": title or "",
         "title_set_by": "user" if title else "",
         "persona_prompt": base_brain["persona_prompt"],
         "persona_label": "",
         "brain": dict(brain) if brain else base_brain,
         "created": now, "updated": now,
         "messages": _plain_messages(messages or []),
         "memo": None}
    d["persona_prompt"] = d["brain"].get("persona_prompt") or ""
    return d


def _sessions_load():
    if _SESSIONS_PATH.exists():
        try:
            data = json.loads(_SESSIONS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sessions"), list):
                data.setdefault("version", 1)
                data.setdefault("active_id", None)
                return data
        except Exception:
            pass
    g = ai_config.load_config()
    legacy_brain = {"persona_prompt": (g.get("persona_prompt") or "")}
    sessions = []
    try:
        legacy = _history_load()
        if legacy:
            sessions.append(_new_session_dict(
                legacy, title="历史对话", brain=dict(legacy_brain)))
    except Exception:
        pass
    try:
        if _SESSIONS_DIR.is_dir():
            for p in sorted(_SESSIONS_DIR.glob("chat-*.json")):
                try:
                    msgs = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(msgs, list) and msgs:
                    sessions.append(_new_session_dict(
                        [m for m in msgs if isinstance(m, dict) and m.get("role")],
                        title="存档对话 " + p.stem.replace("chat-", ""),
                        brain=dict(legacy_brain)))
    except Exception:
        pass
    if not sessions:
        sessions.append(_new_session_dict())
    return {"version": 1, "active_id": sessions[0]["id"], "sessions": sessions}


def _sessions_save(data):
    _SESSIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _SESSIONS_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temp_path.replace(_SESSIONS_PATH)


def _clean_title(text, limit=20):
    import re
    t = (text or "").strip()
    t = re.sub(r"^#+\s*", "", t)
    t = re.sub(r"^标题\s*[：:]\s*", "", t)
    t = t.strip(" \t\"'“”‘’「」『』《》。．.!?！？")
    if len(t) > limit:
        t = t[:limit]
    return t.strip()


def _clean_label(text, limit=12):
    import re
    t = (text or "").strip()
    t = re.sub(r"^(?:第[一二两1-2]行|标签)\s*[:：]\s*", "", t)
    t = _clean_title(t, limit=limit)
    if not t:
        return ""
    if not t.endswith("奶龙") and len(t) <= 6:
        t += "奶龙"
    return t


def _clean_desc(text, limit=12):
    import re
    t = (text or "").strip()
    t = re.sub(r"^(?:第[一二两1-2]行|简介)\s*[:：]\s*", "", t)
    return _clean_title(t, limit=limit)


def _estimate_tokens(text):
    text = text or ""
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - zh
    return max(1, int(zh * 0.6 + other * 0.25))


def _usage_to_tokens(usage, reply_text):
    if isinstance(usage, dict) and (usage.get("total_tokens")
                                    or usage.get("completion_tokens")):
        return {"prompt": int(usage.get("prompt_tokens") or 0),
                "completion": int(usage.get("completion_tokens") or 0),
                "total": int(usage.get("total_tokens")
                             or (usage.get("prompt_tokens") or 0)
                             + (usage.get("completion_tokens") or 0)),
                "estimated": False}
    est = _estimate_tokens(reply_text)
    return {"prompt": 0, "completion": est, "total": est, "estimated": True}


def _flatten_for_model(msg):
    c = msg.get("content")
    if isinstance(c, list):
        text = "".join(p.get("text", "") for p in c
                       if isinstance(p, dict) and p.get("type") == "text")
        return {"role": msg.get("role"), "content": text}
    return {"role": msg.get("role"), "content": c}
