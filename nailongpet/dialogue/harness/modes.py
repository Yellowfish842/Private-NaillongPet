from __future__ import annotations

from dataclasses import dataclass

from ..ai_parts.tools import MAX_SEARCH_ROUNDS

MODE_CHAT = "chat"
MODE_MINIMAL = "minimal"
MODES = (MODE_CHAT, MODE_MINIMAL)


def _int_cfg(cfg, key, default, lo=0):
    try:
        value = int(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
    return value if value >= lo else default


@dataclass
class ModeSpec:
    name: str
    use_tools: bool = True
    web_enabled: bool = True
    max_web_rounds: int = MAX_SEARCH_ROUNDS
    plan: bool = False
    verify: bool = False
    temperature: object = None
    max_tokens: object = None


def resolve_mode_name(cfg):
    m = str((cfg or {}).get("harness_mode") or "").strip().lower()
    if m in MODES:
        return m
    return MODE_CHAT


def resolve(cfg):
    cfg = cfg or {}
    name = resolve_mode_name(cfg)
    if name == MODE_MINIMAL:
        return ModeSpec(
            name=MODE_MINIMAL,
            use_tools=False,
            web_enabled=False,
            max_web_rounds=0,
        )
    return ModeSpec(
        name=MODE_CHAT,
        use_tools=True,
        web_enabled=bool(cfg.get("web_search", True)),
        max_web_rounds=_int_cfg(cfg, "max_tool_rounds",
                                MAX_SEARCH_ROUNDS, 1),
        plan=bool(cfg.get("plan_workflow", True)),
        verify=True,
    )
