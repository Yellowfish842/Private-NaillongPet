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

from PyQt5.QtWidgets import QApplication                               # noqa: E402
_APP = QApplication.instance() or QApplication(sys.argv[:1])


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
    log.append("dst", "user", text="今生")
    assert len(log.read("src")) == 2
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


def test_modes_chat_is_unified_agent():
    spec = modes.resolve({})
    assert spec.name == "chat"
    assert spec.use_tools and spec.web_enabled
    assert spec.plan and spec.verify
    assert spec.temperature is None
    assert spec.max_tokens is None
    assert spec.max_web_rounds == 16
    rounds = modes.resolve({"max_tool_rounds": 4})
    assert rounds.max_web_rounds == 4
    bad = modes.resolve({"max_tool_rounds": "坏值"})
    assert bad.max_web_rounds == 16
    noplan = modes.resolve({"plan_workflow": False})
    assert not noplan.plan and noplan.verify


def test_modes_chat_and_minimal():
    spec = modes.resolve({})
    assert spec.name == "chat" and spec.use_tools and spec.web_enabled
    off = modes.resolve({"web_search": False})
    assert not off.web_enabled and off.use_tools
    mini = modes.resolve({"harness_mode": "minimal"})
    assert mini.name == "minimal" and not mini.use_tools and not mini.web_enabled
    assert not mini.plan and not mini.verify
    legacy = modes.resolve({"serious_mode": True,
                            "harness_mode": "serious"})
    assert legacy.name == "chat"
    chat = modes.resolve({"harness_mode": "chat"})
    assert chat.name == "chat"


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
    assert not registry.unregister("_test_echo")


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
    out = registry.execute("read_webpage", {"url": "不是链接"}, {})
    assert out is None or isinstance(out, str)
    assert registry.execute("不存在的工具", {}, {}) is None


def test_present_keeps_window_visible_and_focused():
    from PyQt5.QtWidgets import QApplication, QWidget
    app = QApplication.instance() or QApplication([])
    w = QWidget()
    w.resize(200, 120)
    w.show()
    assert windowops.present(w) is True
    assert w.isVisible()
    windowops.close_quietly(w)
    w.deleteLater()
    app.processEvents()


def test_present_restores_minimized_where_supported():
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
        assert windowops.restore_minimized([w, None]) == 0
    w.close()


def test_restore_minimized_counts_only_minimized():
    from PyQt5.QtWidgets import QApplication, QWidget
    QApplication.instance() or QApplication([])
    a, b = QWidget(), QWidget()
    a.show()
    b.show()
    b.showMinimized()
    n = windowops.restore_minimized([a, b, None])
    assert n in (0, 1)
    a.close()
    b.close()


def test_chat_client_trace_callback_receives_events():
    from nailongpet.dialogue.ai_client import ChatClient
    got = []
    cfg = {"api_key": "k", "base_url": "http://x", "model": "m",
           "persona_enabled": False, "persona_prompt": ""}
    client = ChatClient(cfg, [], "测试", trace=lambda k, **d: got.append((k, d)))
    client._log("tool_call", name="demo")
    assert got == [("tool_call", {"name": "demo"})]
    bad = ChatClient(cfg, [], "测试",
                     trace=lambda k, **d: 1 / 0)
    bad._log("user", text="x")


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
