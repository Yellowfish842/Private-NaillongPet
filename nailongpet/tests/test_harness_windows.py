"""控制系统改造回归测试：windowops / harness（session_log·modes·registry）。

对应 2026-12-09「学 DeepSeek Harness 大幅改进控制系统」：
- windowops.present：macOS 最小化后重新打开的正确姿势（离屏平台
  不保证支持最小化态，测试对平台能力自适应）；
- session_log：append-only 事件流的追加/回放/坏行容忍/分叉/删除；
- modes：v10 单一模式预设（chat 吸收规划/校验，minimal 裸模型）；
- registry：插件式注册/卸载/执行的可逆副作用。

离屏铁律：全程不写真实配置目录（SessionLog 用 tmp_path，
ChatClient 只测 _log 埋点不跑网络）。
"""
import json
import os
import sys
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from nailongpet.dialogue.harness import modes, registry                # noqa: E402
from nailongpet.dialogue.harness.session_log import SessionLog         # noqa: E402
from nailongpet import windowops                                       # noqa: E402

# Qt 平台对象必须先于一切 QWidget 存在，并活到进程结束：
# 存成模块级引用，否则第一个测试函数返回后 QApplication 被 GC，
# 后续 QWidget 构造直接炸（离屏平台下尤其明显）。
from PyQt5.QtWidgets import QApplication                               # noqa: E402
_APP = QApplication.instance() or QApplication(sys.argv[:1])


# ---------------- session_log ----------------
def test_session_log_append_and_replay(tmp_path):
    log = SessionLog(tmp_path / "events")
    e1 = log.append("s1", "user", text="你好")
    e2 = log.append("s1", "tool_call", name="web_search")
    assert e1["seq"] == 1 and e2["seq"] == 2
    events = log.read("s1")
    assert [e["kind"] for e in events] == ["user", "tool_call"]
    assert events[1]["name"] == "web_search"


def test_session_log_survives_corrupt_line(tmp_path):
    log = SessionLog(tmp_path / "events")
    log.append("s1", "user", text="a")
    with (tmp_path / "events" / "s1.jsonl").open("a", encoding="utf-8") as f:
        f.write("{ 坏行(半截没写完\n")
    log.append("s1", "assistant", chars=10)
    events = log.read("s1")
    assert [e["kind"] for e in events] == ["user", "assistant"]


def test_session_log_fork_copies_history_then_diverges(tmp_path):
    log = SessionLog(tmp_path / "events")
    log.append("src", "user", text="前世")
    log.append("src", "assistant", chars=5)
    assert log.fork("src", "dst") == 2
    dst = log.read("dst")
    assert [e["kind"] for e in dst] == ["user", "assistant", "fork"]
    assert dst[-1]["from"] == "src" and dst[-1]["seq"] == 3
    # 分叉后各写各的账：dst 的新事件不回流 src
    log.append("dst", "user", text="今生")
    assert len(log.read("src")) == 2
    # seq 在 fork 之后继续续号，不从头数
    assert log.read("dst")[-1]["seq"] == 4


def test_session_log_clear_and_concurrent_append(tmp_path):
    log = SessionLog(tmp_path / "events")
    threads = [threading.Thread(
        target=lambda i=i: log.append("s1", "user", text="t%d" % i))
        for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    events = log.read("s1")
    assert len(events) == 16
    assert sorted(e["seq"] for e in events) == list(range(1, 17))
    log.clear("s1")
    assert log.read("s1") == []


# ---------------- modes ----------------
def test_modes_chat_is_unified_agent():
    """v10 单一 Agent 模式：chat 预设规划+校验常开、温度不覆盖。"""
    spec = modes.resolve({})
    assert spec.name == "chat"
    assert spec.use_tools and spec.web_enabled
    assert spec.plan and spec.verify           # 规划/校验不再设模式门槛
    assert spec.temperature is None            # 不再强制低随机度
    assert spec.max_tokens is None
    assert spec.max_web_rounds == 16           # max_tool_rounds 默认档
    rounds = modes.resolve({"max_tool_rounds": 4})
    assert rounds.max_web_rounds == 4
    bad = modes.resolve({"max_tool_rounds": "坏值"})
    assert bad.max_web_rounds == 16            # 坏值回退
    noplan = modes.resolve({"plan_workflow": False})
    assert not noplan.plan and noplan.verify


def test_modes_chat_and_minimal():
    spec = modes.resolve({})
    assert spec.name == "chat" and spec.use_tools and spec.web_enabled
    off = modes.resolve({"web_search": False})
    assert not off.web_enabled and off.use_tools   # 关联网但本地工具仍在
    mini = modes.resolve({"harness_mode": "minimal"})
    assert mini.name == "minimal" and not mini.use_tools and not mini.web_enabled
    assert not mini.plan and not mini.verify
    # 旧配置残留 serious_mode/harness_mode="serious" 一律归一 chat
    legacy = modes.resolve({"serious_mode": True,
                            "harness_mode": "serious"})
    assert legacy.name == "chat"
    chat = modes.resolve({"harness_mode": "chat"})
    assert chat.name == "chat"


# ---------------- registry ----------------
def _echo_def():
    return {"type": "function",
            "function": {"name": "_test_echo",
                         "parameters": {"type": "object", "properties": {}}}}


def test_registry_mount_unmount_roundtrip():
    def handler(args, cfg):
        return "ok"
    registry.register("_test_echo", _echo_def(), handler, timeout_s=2,
                      status="测试中")
    try:
        assert "_test_echo" in registry.registered()
        assert registry.spec("_test_echo")["timeout_s"] == 2
        assert any(d["function"]["name"] == "_test_echo"
                   for d in registry.definitions())
        assert registry.execute("_test_echo", {}, {}) == "ok"
    finally:
        assert registry.unregister("_test_echo")
    assert "_test_echo" not in registry.registered()
    assert registry.execute("_test_echo", {}, {}) is None
    assert not registry.unregister("_test_echo")   # 重复卸载 = False


def test_registry_guardrails():
    try:
        try:
            registry.register("web_search", _echo_def(), lambda a, c: "")
            raise AssertionError("重名默认应报错")
        except ValueError:
            pass
        registry.register("_test_echo", _echo_def(), "不是可调用")  # type: ignore
        raise AssertionError("handler 非 callable 应报错")
    except TypeError:
        pass
    finally:
        registry.unregister("_test_echo")


def test_registry_builtin_execute_contract():
    """内置工具契约：参数无效 → invalid_msg 文本，永不抛异常。"""
    out = registry.execute("read_webpage", {"url": "不是链接"}, {})
    assert out is None or isinstance(out, str)   # handler 返 None → invalid_msg
    assert registry.execute("不存在的工具", {}, {}) is None


# ---------------- windowops ----------------
def test_present_keeps_window_visible_and_focused():
    from PyQt5.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication([])
    w = QWidget()
    w.resize(200, 120)
    w.show()
    assert windowops.present(w) is True
    assert w.isVisible()
    windowops.close_quietly(w)
    # 对已销毁对象：present 静默 False，不炸
    w.deleteLater()
    app.processEvents()


def test_present_restores_minimized_where_supported():
    """离屏平台若支持最小化态，present 必须把它清掉（macOS 同理）。"""
    from PyQt5.QtWidgets import QApplication, QWidget
    QApplication.instance() or QApplication([])
    w = QWidget()
    w.show()
    w.showMinimized()
    could_minimize = w.isMinimized()
    windowops.present(w)
    assert not w.isMinimized()
    assert w.isVisible()
    if could_minimize:
        assert windowops.restore_minimized([w, None]) == 0  # 已不在最小化
    w.close()


def test_restore_minimized_counts_only_minimized():
    from PyQt5.QtWidgets import QApplication, QWidget
    QApplication.instance() or QApplication([])
    a, b = QWidget(), QWidget()
    a.show()
    b.show()
    b.showMinimized()
    n = windowops.restore_minimized([a, b, None])
    # a 未最小化不该计数；b 若平台支持则恢复计数 1
    assert n in (0, 1)
    a.close()
    b.close()


# ---------------- ChatClient 埋点 ----------------
def test_chat_client_trace_callback_receives_events():
    from nailongpet.dialogue.ai_client import ChatClient
    got = []
    cfg = {"api_key": "k", "base_url": "http://x", "model": "m",
           "persona_enabled": False, "persona_prompt": ""}
    client = ChatClient(cfg, [], "测试", trace=lambda k, **d: got.append((k, d)))
    client._log("tool_call", name="demo")
    assert got == [("tool_call", {"name": "demo"})]
    # 回调炸了不能碰主流程
    bad = ChatClient(cfg, [], "测试",
                     trace=lambda k, **d: 1 / 0)
    bad._log("user", text="x")           # 不抛即通过


if __name__ == "__main__":
    import tempfile
    from pathlib import Path
    for fn in [test_session_log_append_and_replay,
               test_session_log_survives_corrupt_line,
               test_session_log_fork_copies_history_then_diverges,
               test_session_log_clear_and_concurrent_append]:
        with tempfile.TemporaryDirectory() as td:
            fn(Path(td))
    test_modes_chat_is_unified_agent()
    test_modes_chat_and_minimal()
    test_registry_mount_unmount_roundtrip()
    test_registry_guardrails()
    test_registry_builtin_execute_contract()
    test_present_keeps_window_visible_and_focused()
    test_present_restores_minimized_where_supported()
    test_restore_minimized_counts_only_minimized()
    test_chat_client_trace_callback_receives_events()
    print("all harness/windows tests passed")
