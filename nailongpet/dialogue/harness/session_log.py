"""会话事件流（session event log）——append-only，一次会话的全部足迹。

学 DeepSeek Harness 的第一课：Every run is traceable。
模型看到的每一条消息、每一次工具调用与结果、每一回模式/模型切换，
都按时间顺序追加写入 `session_events/<会话id>.jsonl`（一行一个事件）。

与既有 chat_sessions.json 的分工：
- chat_sessions.json  = 面向 UI 的「快照缓存」（渲染历史用，可覆写）；
- session_events/*.jsonl = 面向审计与复现的「事实流」（只追加，不覆写）。
快照损坏可以从事件流重建；反过来事件流永远保留完整轨迹，
支持回放（replay）与分叉（fork）。

本模块刻意不依赖 Qt：未来的网页版/CLI 版 harness 直接复用。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

# 事件类型全集（写入不强制，读侧按 kind 分派渲染）
KIND_SESSION_START = "session_start"   # 会话创建
KIND_FORK = "fork"                     # 从别的会话分叉而来 {from}
KIND_USER = "user"                     # 用户消息 {text, files?, images?}
KIND_REQUEST_START = "request_start"   # 一轮请求开始 {mode, model, web, messages}
KIND_PLAN = "plan"                     # 规划轮产物 {steps}
KIND_TOOL_CALL = "tool_call"           # 模型发起工具调用 {name, args}
KIND_TOOL_RESULT = "tool_result"       # 工具返回 {name, chars, seconds}
KIND_VERIFY = "verify"                 # 交付前校验 {problems}
KIND_ASSISTANT = "assistant"           # 最终回答落定 {chars, model}
KIND_TERMINATED = "terminated"         # 回答被停止/关窗终止 {chars}
KIND_DONE = "done"                     # 请求正常收尾 {chars, usage}
KIND_FAILED = "failed"                 # 请求失败 {error}
KIND_CANCELLED = "cancelled"           # 用户中途停止
KIND_MODEL_SWITCH = "model_switch"     # 会话换模型/账号 {account, model}
KIND_MODE = "mode"                     # 运行模式切换 {mode}
KIND_COMPACTION = "compaction"         # 上下文压缩 {dropped}


class SessionLog:
    """一个目录 = 一本事件账。文件不存在 = 空会话，一切读写永不抛异常。"""

    def __init__(self, base_dir):
        self.base = Path(base_dir)
        self._lock = threading.Lock()
        self._seq = {}   # session_id -> 已写序号（进程内缓存）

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
        """追加一个事件；返回写入的事件 dict（失败返回 None，绝不抛出）。

        调用方多在工作线程里，写失败（磁盘满/路径怪）不能让聊天中断，
        所以这里全面吞异常——事件流是观测面，不是业务依赖。
        """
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
        """回放：按序返回事件列表；坏行跳过（半行=上次写崩，不影响后续）。"""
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
        """删会话时连事件流一起删；缓存序号一并清零。"""
        with self._lock:
            self._seq.pop(session_id, None)
            try:
                self._path(session_id).unlink(missing_ok=True)
            except (OSError, TypeError):
                # 老版本 Python 无 missing_ok / 权限问题：查存在再删
                try:
                    if self._path(session_id).exists():
                        self._path(session_id).unlink()
                except OSError:
                    pass

    def fork(self, src_id, dst_id):
        """分叉：把源会话的事件流整体复制给新会话，并追加 fork 事件。

        新会话因此天然带着「前世记忆」的完整轨迹——fork 之后两条
        账本独立演化（与 DeepSeek Harness 的 resume/fork 同一语义）。
        """
        try:
            events = self.read(src_id)
            with self._lock:
                self.base.mkdir(parents=True, exist_ok=True)
                with self._path(dst_id).open("a", encoding="utf-8") as f:
                    for ev in events:
                        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                    # 续号从复制过来的条数之后开始（fork 事件本身占下一号）
                    self._seq[dst_id] = len(events)
            self.append(dst_id, KIND_FORK, **{"from": src_id})
            return len(events)
        except Exception:
            return 0


_default = None


def get_session_log():
    """全应用共享一本账：目录 = 配置目录/session_events（懒建）。"""
    global _default
    if _default is None:
        from .. import ai_config
        _default = SessionLog(ai_config._config_dir() / "session_events")
    return _default


def set_session_log(log):
    """测试/网页版注入替身（假目录或纯内存实现）。"""
    global _default
    _default = log
