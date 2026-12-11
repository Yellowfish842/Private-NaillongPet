import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))

from nailongpet.dialogue.ai_parts import verify

ok = 0


def check(name, cond):
    global ok
    assert cond, "FAIL: " + name
    ok += 1
    print("PASS:", name)

materials = "杭州今天白天多云，最高气温18℃，降水概率10%。2025年人口数据。"
check("同义单位邻近匹配通过",
      verify.check_grounding("今天最高18度。", materials) == [])
check("裸数字撞车被判疑点",
      verify.check_grounding("现在气温25度。", materials) == ["25度"])
check("无中生有被判疑点",
      verify.check_grounding("票价37元。", materials) == ["37元"])
check("同义单位组通过",
      verify.check_grounding("距离约12公里。", "该地距市区12千米。") == [])
check("无资料不判", verify.check_grounding("气温25度。", "") == [])

check("空回复=ok", verify.parse_review_reply("") == ("ok", None))
check("标记修正稿", verify.parse_review_reply("【修正稿】\n正文。")
      == ("fixed", "正文。"))
check("带说明的通过", verify.parse_review_reply("自检通过，数据都核对过了。")
      [0] == "ok")
check("解说保护", verify.parse_review_reply("我核对了三处数据，都正确。")
      [0] == "ok")

p = verify.build_review_prompt(["这些数字可疑：25度"], general=False)
check("查证指令已注入", "先查证再下结论" in p and "web_search" in p)

from nailongpet.dialogue import ai_client


class _Noop:

    def emit(self, *a):
        pass


class FakeClient:
    _run_review_round = ai_client.ChatClient._run_review_round

    def __init__(self):
        self._calls = 0
        self._stop = ai_client.threading.Event()
        self.usage = None
        self.sources = []
        self.read_urls = set()
        self.reasoning_text = ""
        self.tool_materials = []
        self.web_material_text = ""
        self.executed = []
        self._fetched_images = []
        self.sig_reasoning = _Noop()

    def _exec_tool(self, tc):
        name = (tc.get("function") or {}).get("name")
        self.executed.append(name)
        out = "搜索结果：实测最高气温18℃（来源略）"
        self.tool_materials.append(out)
        self.web_material_text += out
        return out

    def _attach_fetched_images(self, messages):
        self._fetched_images = []


def ev_tool(name):
    return {"tool_calls": [{"id": "c1", "function":
                            {"name": name, "arguments": "{}"}}],
            "finish_reason": "tool_calls", "usage": None}

fc = FakeClient()
script = [[ev_tool("web_search")], [{"text": "自检通过"},
                                    {"tool_calls": [],
                                     "finish_reason": "stop",
                                     "usage": None}]]


def fake_stream(payload, stop):
    ev = script[min(fc._calls, len(script) - 1)]
    fc._calls += 1
    return iter(ev)
ai_client._stream_round_backup = ai_client._stream_round
ai_client._stream_round = fake_stream
text, finish, msgs = fc._run_review_round({}, [{"role": "user",
                                                "content": "q"}])
check("查证轮执行了工具", fc.executed == ["web_search"])
check("查证轮结论=自检通过", text.strip() == "自检通过")
check("查证轮消息含工具结果",
      any(m.get("role") == "tool" for m in msgs))

fc2 = FakeClient()
seen_tools_keys = []
script2 = [{"events": [ev_tool("web_search")], "payload_tools": True}] * 3


def fake_stream2(payload, stop):
    seen_tools_keys.append("tools" in payload)
    i = fc2._calls
    fc2._calls += 1
    if i < ai_client.VERIFY_TOOL_ROUNDS:
        return iter([ev_tool("web_search")])
    return iter([{"text": "自检通过"}])
ai_client._stream_round = fake_stream2
text2, _, _ = fc2._run_review_round({}, [{"role": "user", "content": "q"}])
check("超额后仍收敛到结论", text2.strip() == "自检通过")
check("payload 工具注入随额度收紧",
      seen_tools_keys[:ai_client.VERIFY_TOOL_ROUNDS] == [True]
      * ai_client.VERIFY_TOOL_ROUNDS)
ai_client._stream_round = ai_client._stream_round_backup

print("\nALL %d CHECKS PASSED" % ok)


class FakeClient2(FakeClient):
    _verify_and_fix = ai_client.ChatClient._verify_and_fix

    def __init__(self):
        FakeClient.__init__(self)
        self.sig_replace = _Noop()
        self.sig_delta = _Noop()
        self.sig_status = _Noop()
        self._complex_question = True
        self.verification = None
        self.fix_stream = None

    def _run_review_round(self, review_cfg, review_msgs, label="查证"):
        return self.fix_stream.pop(0)

fc3 = FakeClient2()
fc3.web_material_text = "票价：全价票20元。"
fc3.tool_materials = [fc3.web_material_text]
fc3.fix_stream = [("【修正稿】\n票价20元。", "stop", None)]
out = fc3._verify_and_fix({"self_check": True},
                          [{"role": "user", "content": "票价多少？"}],
                          ["票价37元。"])
check("修正稿替换草稿", "".join(out) == "票价20元。")
check("verification.fixed 记录", fc3.verification["fixed"] is True)
check("修正后疑点清零", fc3.verification["problems"] == [])

fc4 = FakeClient2()
fc4.web_material_text = "票价：全价票20元。"
fc4.tool_materials = [fc4.web_material_text]
fc4.fix_stream = [("【修正稿】\n票价20元，学生票99元。", "stop",
                   ["m", {"role": "tool", "content": "x"}]),
                  ("自检通过", "stop", None)]
out2 = fc4._verify_and_fix({"self_check": True},
                           [{"role": "user", "content": "票价？"}],
                           ["票价37元。"])
check("第一趟修正生效", "票价20元" in "".join(out2))
check("残留疑点触发第二趟复核", fc4.fix_stream == []
      and any("99元" in p for p in fc4.verification["problems"]))
ai_client._stream_round = ai_client._stream_round_backup
print("END-TO-END OK")
