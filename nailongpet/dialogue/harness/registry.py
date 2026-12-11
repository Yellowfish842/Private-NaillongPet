from __future__ import annotations

from ..ai_parts.tools import TOOLS, tool_definitions


def registered():
    return sorted(TOOLS)


def spec(name):
    return TOOLS.get(name)


def register(name, definition, handler, *, timeout_s=30, status="",
             invalid_msg="工具调用参数无效。请按工具说明修正参数重试；"
                         "仍不行再凭已有知识回答。",
             collect_sources=False, collect_files=False,
             replace=False):
    if not name or not str(name).strip():
        raise ValueError("工具名不能为空")
    if name in TOOLS and not replace:
        raise ValueError("工具 %s 已注册（要覆盖请传 replace=True）" % name)
    if not callable(handler):
        raise TypeError("handler 必须是可调用对象")
    if not isinstance(definition, dict) or "function" not in definition:
        raise ValueError("definition 需是 OpenAI function 格式 dict")
    TOOLS[name] = {
        "definition": definition,
        "handler": handler,
        "timeout_s": timeout_s,
        "status": status,
        "invalid_msg": invalid_msg,
        "collect_sources": collect_sources,
        "collect_files": collect_files,
    }
    return name


def unregister(name):
    return TOOLS.pop(name, None) is not None


def definitions(include_web=True):
    return tool_definitions(include_web=include_web)


def execute(name, args, config):
    entry = TOOLS.get(name)
    if entry is None:
        return None
    try:
        result = entry["handler"](dict(args or {}), config or {})
    except Exception as exc:
        return ("工具执行失败（%s）。可重试或换姿势（换关键词/换工具/"
                "换来源）；仍不行再凭已有知识回答。" % exc)
    if result is None:
        return entry.get("invalid_msg")
    return result
