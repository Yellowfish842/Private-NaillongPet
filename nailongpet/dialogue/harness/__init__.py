"""奶龙对话 harness：模型外围的「控制系统」。

Agent = Model + Harness。这里放的是模型之外的一切控制面：
- session_log：会话事件流（append-only，可回放/分叉，轨迹可审计）
- modes：运行模式预设（chat/minimal，行为由配置组合）
- registry：工具注册表（插件式挂载/卸载）

设计参照 DeepSeek Harness（deepseek-ai/dsh）的三条工程经验，
按奶龙单进程桌面应用的规模做了裁剪。模块全部无 Qt 依赖，
未来网页版 UI 可直接复用同一套控制面。
"""
from .session_log import SessionLog, get_session_log, set_session_log
from . import modes, registry

__all__ = ["SessionLog", "get_session_log", "set_session_log",
           "modes", "registry"]
