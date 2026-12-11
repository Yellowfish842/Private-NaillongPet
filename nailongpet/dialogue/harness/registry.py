"""工具注册表（registry）——插件式挂载/卸载工具的统一入口。

学 DeepSeek Harness 的第三课：一切皆插件（Everything is a plugin）。
工具不是散落的 if/elif，而是一份可注册、可卸载、可枚举的清单：
定义（给模型看的 OpenAI function schema）、执行体、超时、状态提示、
来源收集策略都在同一条目里；卸载 = 撤销注册，不留悬挂引用。

存储沿用 ai_parts.tools.TOOLS 字典（聊天主链路 ChatClient._exec_tool
直接读它，零迁移零风险），本模块只提供 dsh 风格的注册 API 与无状态
执行入口，供动态扩展与未来的网页版 harness 复用：

    from ..harness import registry
    registry.register("my_tool", definition, handler, timeout_s=5)
    ...
    registry.unregister("my_tool")     # 副作用可逆：清单立刻少一项
"""
from __future__ import annotations

from ..ai_parts.tools import TOOLS, tool_definitions


def registered():
    """当前全部工具名（排序稳定，便于展示/断言）。"""
    return sorted(TOOLS)


def spec(name):
    """一个工具的注册条目；未注册返回 None。"""
    return TOOLS.get(name)


def register(name, definition, handler, *, timeout_s=30, status="",
             invalid_msg="工具调用参数无效。请按工具说明修正参数重试；"
                         "仍不行再凭已有知识回答。",
             collect_sources=False, collect_files=False,
             replace=False):
    """挂载一个工具。重复注册默认报错（防手滑覆盖内置工具），
    replace=True 才允许替换。返回工具名，可直接进 with 语法糖。"""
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
    """卸载一个工具（撤销注册的全部副作用）；不存在返回 False。"""
    return TOOLS.pop(name, None) is not None


def definitions(include_web=True):
    """给模型的工具清单（payload["tools"] 同款）。"""
    return tool_definitions(include_web=include_web)


def execute(name, args, config):
    """无状态执行一次工具调用，返回给模型看的文本。

    与 ChatClient._exec_tool 的区别：不碰 UI 信号、不记来源——
    网页版/测试想直接跑工具时用这个。异常统一转成反馈文本，
    永不抛出（与主链路同契约：工具失败让模型自己降级回答）。
    """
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
