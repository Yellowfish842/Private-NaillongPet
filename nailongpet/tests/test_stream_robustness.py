"""stop_reason 完整分派改造（2026-12-10）行为测试。

覆盖「生成到一半突然停止 / 只思考不出正文」两类线上事故的修复：
1. 半途断流（EOF 无 [DONE] 无 finish_reason）→ 协议层标注
   mid_stream_abort，主循环自动续写而不是把半截回答当完整交付；
2. 断流后续写轮又炸 → 降级交付已生成部分，不整轮报「网络异常」；
3. 空正文（思考吃光输出）不再只认 length——非 length 也能自救：
   先剔 reasoning_effort 重试，再加倍 max_tokens，用尽才放弃；
4. tool_definitions 出口注入 run_python 真实沙箱环境清单。

离屏铁律：不跑网络、不写真实配置目录（_stream_round 全部换成脚本）。
运行：nailongpet/.venv/bin/python nailongpet/tests/test_stream_robustness.py
"""
import os
import sys
import threading

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from nailongpet.dialogue import ai_client

ok = 0


def check(name, cond):
    global ok
    assert cond, "FAIL: " + name
    ok += 1
    print("PASS:", name)


class _Noop:
    def emit(self, *a):
        pass


def make_client():
    c = ai_client.ChatClient.__new__(ai_client.ChatClient)
    c._trace = None
    c._payload = {"config": {}, "messages": [{"role": "user",
                                              "content": "q"}]}
    c._stop = threading.Event()
    c.usage = None
    c.sources = []
    c.used_sources = None
    c.output_files = []
    c.read_urls = set()
    c.reasoning_text = ""
    c.request_started_at = None
    c.first_content_at = None
    c.tool_materials = []
    c.web_material_text = ""
    c.verification = None
    c._complex_question = False
    c.plan = []
    c.sig_delta = _Noop()
    c.sig_reasoning = _Noop()
    c.sig_done = _Noop()
    c.sig_failed = _Noop()
    c.sig_status = _Noop()
    c.sig_replace = _Noop()
    c.sig_reset = _Noop()
    return c


_backup = {"stream": ai_client._stream_round,
           "tools": ai_client.tool_definitions}


def restore():
    ai_client._stream_round = _backup["stream"]
    ai_client.tool_definitions = _backup["tools"]


ai_client.tool_definitions = lambda include_web=True: []

EV_STOP = {"tool_calls": [], "finish_reason": "stop", "usage": None}
EV_FINISH_NONE = {"tool_calls": [], "finish_reason": None, "usage": None}


def ev_abort(abort, val=True):
    if abort is not None:
        abort["mid_stream_abort"] = val


# ---------- 1. 半途断流 → 自动续写 ----------
c = make_client()
calls = []


def stream_abort_then_done(payload, stop):
    calls.append(payload)      # 存引用：messages 列表会被循环续写
    n = len(calls)
    if n == 1:
        def gen1():
            yield {"text": "半截回答"}
            # 模拟协议层半途断流标注（真实实现见 ai_parts/http.py）
            payload["stream_abort"]["mid_stream_abort"] = True
            yield {"tool_calls": [], "finish_reason": None,
                   "usage": None}
        return gen1()

    def gen2():
        yield {"text": "续写完成"}
        yield dict(EV_STOP)
    return gen2()


ai_client._stream_round = stream_abort_then_done
done = []
c.sig_done.emit = lambda s: done.append(s)
ai_client.ChatClient.run(c)
check("断流后续写被触发", len(calls) == 2)
check("续写种子+增量拼接交付", done == ["半截回答续写完成"])
check("续写请求携带续写指令",
      any(m.get("role") == "user"
          and "继续输出" in str(m.get("content"))
          for m in calls[1]["messages"]))

# ---------- 2. 续写轮又炸 → 交付残稿而不是整轮失败 ----------
c = make_client()
calls = []
failed = []
c.sig_failed.emit = lambda s: failed.append(s)


def stream_abort_then_error(payload, stop):
    calls.append(1)
    if len(calls) == 1:
        return iter([{"text": "半截"}, EV_FINISH_NONE])
    raise ai_client.ChatError("连接中断")


ai_client._stream_round = stream_abort_then_error
done = []
c.sig_done.emit = lambda s: done.append(s)
ai_client.ChatClient.run(c)
check("续写失败降级交付残稿", done == ["半截"] and failed == [])

# ---------- 3. 空正文（finish=None）：剔 reasoning_effort 重试 ----------
c = make_client()
calls = []
cfg = {"reasoning_effort": "low", "max_tokens": 8192}
c._payload["config"] = dict(cfg)


def stream_empty(payload, stop):
    calls.append(dict(payload))
    n = len(calls)
    if n == 1:      # 只思考不回答，网关回 stop（非 length）
        return iter([{"reasoning": "想了一堆"}, dict(EV_STOP)])
    return iter([{"text": "正文来了"}, dict(EV_STOP)])


ai_client._stream_round = stream_empty
done = []
c.sig_done.emit = lambda s: done.append(s)
ai_client.ChatClient.run(c)
check("空正文触发剔参重试", len(calls) == 2)
check("重试轮 payload 要求剔除思考参数",
      calls[1].get("drop_reasoning_effort") is True)
check("自救后正常交付正文", done == ["正文来了"])

# ---------- 4. 空正文 + length：保持原有加倍额度语义 ----------
c = make_client()
calls = []
c._payload["config"] = {"max_tokens": 1000}


def stream_empty_length(payload, stop):
    calls.append(dict(payload))
    if len(calls) == 1:
        return iter([{"reasoning": "想吃光额度"},
                     {"tool_calls": [], "finish_reason": "length",
                      "usage": None}])
    return iter([{"text": "好了"}, dict(EV_STOP)])


ai_client._stream_round = stream_empty_length
done = []
c.sig_done.emit = lambda s: done.append(s)
ai_client.ChatClient.run(c)
check("length 空正文加倍额度",
      len(calls) == 2 and calls[1]["config"]["max_tokens"] == 2000)
check("加倍后交付", done == ["好了"])

# ---------- 5. 自救用尽：不再交付正文（UI 按错误态处理） ----------
c = make_client()
calls = []


def stream_always_empty(payload, stop):
    calls.append(1)
    return iter([{"reasoning": "只会想"}, dict(EV_STOP)])


ai_client._stream_round = stream_always_empty
done = []
c.sig_done.emit = lambda s: done.append(s)
ai_client.ChatClient.run(c)
check("重试有上限不死循环", len(calls) == 3)   # 原始1 + 加倍额度2
check("全程空不再发 done（空串不进历史）", done == [])

restore()

# ---------- 6. run_python 环境清单注入工具定义 ----------
from nailongpet.dialogue.ai_parts import tools as tools_mod
from nailongpet.dialogue.ai_parts import local_tools

defs = tools_mod.tool_definitions(include_web=False)
rp = [d for d in defs
      if (d.get("function") or {}).get("name") == "run_python"]
check("run_python 定义存在且是副本（不污染注册表）",
      len(rp) == 1
      and rp[0] is not tools_mod.TOOLS["run_python"]["definition"])
desc = rp[0]["function"]["description"]
hint = local_tools.python_env_hint()
check("描述追加真实环境清单",
      hint in desc and "沙箱环境" in desc and "无 pip" in desc)
check("静态注册表未被追加污染",
      "沙箱环境" not in tools_mod.TOOLS["run_python"]["definition"]
      ["function"]["description"])

print("\nSTREAM-ROBUSTNESS-PASS: %d checks" % ok)
