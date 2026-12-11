import importlib.util
import heapq

import os
_MOD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "dialogue", "capslock_fallback.py")
spec = importlib.util.spec_from_file_location(
    "capslock_fallback", _MOD)
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)

ITABC = cf._PINYIN_ID
ABC = cf._ABC_ID

world = {"t": 0.0, "cur": ITABC}
timeline = []
selections = []
notifies = []
watch_calls = [0]
queue = []


def apply_timeline():
    while timeline and timeline[0][0] <= world["t"]:
        _, act = heapq.heappop(timeline)
        if act == "toggle":
            world["cur"] = ABC if world["cur"] == ITABC else ITABC
        else:
            world["cur"] = act.split(":", 1)[1]


def reset(cur=ITABC):
    world.update(t=0.0, cur=cur)
    timeline.clear(); selections.clear(); notifies.clear()
    watch_calls[0] = 0; queue.clear()
    cf._state.update(desired=cur, pressed=False, press_at=0.0,
                     press_src=None,
                     last_press_evt=-9.0, last_rel_evt=-9.0,
                     settling=False, settle_deadline=0.0, stable=0,
                     last_flip_at=float("-inf"))
    cf._caps_watch.update(active=False, warned=False)


def advance(to):
    while True:
        nxt_t = queue[0][0] if queue else None
        if nxt_t is not None and nxt_t <= to:
            world["t"] = nxt_t
            apply_timeline()
            _, fn = heapq.heappop(queue)
            fn()
        else:
            if timeline and timeline[0][0] <= to:
                world["t"] = timeline[0][0]
            else:
                world["t"] = to
            apply_timeline()
            return


cf._now = lambda: world["t"]
cf._schedule = lambda fn, ms: heapq.heappush(queue, (world["t"] + ms / 1000.0, fn))
cf.current_source_id = lambda: (apply_timeline() or world["cur"])
cf._select_source_id = lambda want: (selections.append(want),
                                     world.update(cur=want), True)[-1]
cf._notify = lambda m: notifies.append(m)
cf._watch_caps_until_off = lambda: watch_calls.__setitem__(0, watch_calls[0] + 1)
cf._is_edit_focus = lambda: True


def press(dt_hold, at=0.0):
    advance(at)
    world["t"] = at
    cf._on_press()
    world["t"] = at + dt_hold
    cf._on_release()
    return at + dt_hold


reset(ITABC)
press(0.15)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC and not cf._state["settling"], \
    (selections, cf._state)
assert any("已切换" in x for x in notifies)
print("ok  系统失效：每按必翻转（1 次定点选择后收敛停循环）")

reset(ITABC)
timeline.append((0.12, "toggle"))
press(0.15)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
assert notifies == [], notifies
print("ok  系统正常：UI 零打扰（静默幂等 select，无提示）")

reset(ITABC)
press(0.1, at=0.0)
press(0.1, at=0.3)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
print("ok  连按两次：合并为一次意图（净一翻，不再切回原点）")

reset(ITABC)
press(0.1, at=0.0)
press(0.1, at=1.2)
advance(5.0)
assert selections == [ABC, ITABC] and world["cur"] == ITABC, \
    (selections, world)
print("ok  慢速双击：独立两次意图，净零抵消")

reset(ITABC)
press(0.15)
timeline.append((0.9, "toggle"))
advance(4.0)
assert selections == [ABC, ABC] and world["cur"] == ABC, (selections, world)
print("ok  系统晚到翻转：调和循环自愈（竞态免疫）")

reset(ITABC)
press(1.5)
advance(3.0)
assert selections == [] and cf._state["desired"] == ITABC
assert watch_calls[0] >= 1
print("ok  长按切大写：不干预输入源")

reset(ITABC)
press(0.608)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
print("ok  608ms 临界按键：判短按，兜底照常拉平（事故回归）")

reset(ABC)
cf._is_edit_focus = lambda: False
press(0.1)
advance(3.0)
assert selections == [] and cf._state["desired"] == ABC
cf._is_edit_focus = lambda: True
print("ok  非文本焦点短按：不接管")

reset(ITABC)
world["cur"] = ABC
press(0.12)
advance(3.0)
assert selections == [ITABC] and world["cur"] == ITABC, (selections, world)
print("ok  期望过期：以现实为准翻转，按键不吞")

reset(ITABC)
press(0.15)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
assert cf._state["settling"], "确认观察循环应继续在途"
print("ok  零延迟：松开瞬间完成切换，不等任何定时器")

reset(ITABC)
ctxv = {"id": ITABC}
cf._ctx_source_id = lambda: ctxv["id"]


def sel_both(want):
    selections.append(want)
    world["cur"] = want
    ctxv["id"] = want
    return True
cf._select_source_id = sel_both
world["cur"] = ABC
press(0.15)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC and ctxv["id"] == ABC, \
    (selections, world, ctxv)
print("ok  两域失同步：以实际打字域判定，拉平到两域一致")

reset(ITABC)
world["cur"] = ABC
ctxv["id"] = ITABC
cf._ctx_select = lambda w: (ctxv.update(id=w), True)[-1]
advance(1.0)
cf._typed_align_guard()
assert ctxv["id"] == ABC, ctxv
print("ok  typed-align：打字时上下文滞后即刻拽齐全局")

print("CAPS-RECONCILE-PASS")
