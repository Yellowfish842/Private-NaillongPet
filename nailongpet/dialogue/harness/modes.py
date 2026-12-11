"""运行模式预设（modes）——一轮回答「怎么跑」由配置组合而来，而非写死。

学 DeepSeek Harness 的第二课：Agent = Model + Harness，且 harness 的
行为由「模式（预设）+ 配置」组合决定，模型循环本身保持中立。

奶龙现在只有两种模式（2026-12-10 删除认真模式，与 dsh 统一为
单一 Agent 循环——dsh 没有"闲聊/认真"之分，一个循环带全套工具，
复杂与否由模型自己判断）：
- chat     默认：人设（可选）+ 全工具（联网可关），复杂问题自动
           走规划轮，交付前统一走校验（查证轮开关 self_check）；
- minimal  极简：不带任何工具（对齐 dsh Minimal mode——裸模型基准，
           也给用户一个「别乱查、就你本人回答我」的纯净档）。

模式选择：配置键 harness_mode 显式指定；缺省一律 chat（旧配置里的
serious_mode/harness_mode="serious" 由 ai_config v10 迁移归一）。
"""
from __future__ import annotations

from dataclasses import dataclass

from ..ai_parts.tools import MAX_SEARCH_ROUNDS, TOTAL_TOOL_CAP

MODE_CHAT = "chat"
MODE_MINIMAL = "minimal"
MODES = (MODE_CHAT, MODE_MINIMAL)


def _int_cfg(cfg, key, default, lo=0):
    """整型配置读取 + 坏值回退（与 ai_client 原语义一致）。"""
    try:
        value = int(cfg.get(key, default))
    except (TypeError, ValueError):
        return default
    return value if value >= lo else default


@dataclass
class ModeSpec:
    """一次回答的运行参数包：循环层只消费它，不再自己判断模式。"""
    name: str
    use_tools: bool = True        # 是否注入工具
    web_enabled: bool = True      # 联网三件套是否可用
    max_web_rounds: int = MAX_SEARCH_ROUNDS   # 联网轮数上限
    total_tool_cap: int = TOTAL_TOOL_CAP      # 全部工具轮数兜底
    plan: bool = False            # 复杂问题先跑规划轮
    verify: bool = False          # 交付前校验（查证轮/反思轮）
    temperature: object = None    # 非 None 时覆盖 cfg.temperature
    max_tokens: object = None     # 非 None 时覆盖 cfg.max_tokens


def resolve_mode_name(cfg):
    m = str((cfg or {}).get("harness_mode") or "").strip().lower()
    if m in MODES:
        return m
    return MODE_CHAT


def resolve(cfg):
    """把用户配置解析成本轮运行的 ModeSpec（纯函数，无副作用）。"""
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
        # 用户可关联网；关掉后本地工具仍在（见 tool_definitions）
        web_enabled=bool(cfg.get("web_search", True)),
        # 联网轮数上限：与原认真模式 max_tool_rounds 同键统一（v10）
        max_web_rounds=_int_cfg(cfg, "max_tool_rounds",
                                MAX_SEARCH_ROUNDS, 1),
        # 单一 Agent 模式：复杂问题规划 + 交付前校验常开，
        # 不再按「认真/闲聊」设门槛（对齐 dsh 一个循环跑到底）
        plan=bool(cfg.get("plan_workflow", True)),
        verify=True,
    )
