"""capslock_fallback 状态调和内核十场景验证（假时钟 + 假输入源世界）。"""
import importlib.util, heapq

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
timeline = []          # [(t, "toggle"|"set:src")] 系统侧动作（含 gate 晚到）
selections = []        # 我们发起的 TIS 定点选择
notifies = []
watch_calls = [0]
queue = []             # 假 QTimer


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
    """假时钟推进：按时间序执行定时器与系统侧时间线。"""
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
    advance(at)                     # 时钟先真实推进到按下时刻（在途定时器落地）
    world["t"] = at
    cf._on_press()
    world["t"] = at + dt_hold
    cf._on_release()
    return at + dt_hold


# 1 系统失效：短按一次 → 首次对表拉平，恰好 1 次选择，收敛后停
reset(ITABC)
press(0.15)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC and not cf._state["settling"], \
    (selections, cf._state)
assert any("已切换" in x for x in notifies)
print("ok  系统失效：每按必翻转（1 次定点选择后收敛停循环）")

# 2 系统正常：gate 已切好 → UI 零打扰（静默幂等 select 一次以拽齐
#   per-context 记忆，不发任何用户提示）
reset(ITABC)
timeline.append((0.12, "toggle"))      # 系统在按下期间正常切换
press(0.15)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
assert notifies == [], notifies
print("ok  系统正常：UI 零打扰（静默幂等 select，无提示）")

# 3 救急连按两次（间隔<0.6s）：视为同一意图，净一次翻转（旧「双击
#   净零把用户切回原点」= 实验室实证的按不动元凶，已修语义）
reset(ITABC)
press(0.1, at=0.0)
press(0.1, at=0.3)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
print("ok  连按两次：合并为一次意图（净一翻，不再切回原点）")

# 3b 慢速双击（间隔 1.2s）：两次独立意图，净零回到原点
reset(ITABC)
press(0.1, at=0.0)
press(0.1, at=1.2)
advance(5.0)
assert selections == [ABC, ITABC] and world["cur"] == ITABC, \
    (selections, world)
print("ok  慢速双击：独立两次意图，净零抵消")

# 4 系统晚到翻转：我们先拉平，晚到又翻走，循环下一轮自愈拉回
reset(ITABC)
press(0.15)
timeline.append((0.9, "toggle"))       # gate 迟到的切换，把我们结果又翻走
advance(4.0)
assert selections == [ABC, ABC] and world["cur"] == ABC, (selections, world)
print("ok  系统晚到翻转：调和循环自愈（竞态免疫）")

# 5 长按 1.5s：切大写语义，不碰输入源
reset(ITABC)
press(1.5)
advance(3.0)
assert selections == [] and cf._state["desired"] == ITABC
assert watch_calls[0] >= 1
print("ok  长按切大写：不干预输入源")

# 5b 608ms 临界按键（2026-12-08 20:38 线上事故复现）：阈值提到 1.2s
#    后必须按短接处理——正常手速按键遇 gate 失灵时兜底照常拉平
reset(ITABC)
press(0.608)
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
print("ok  608ms 临界按键：判短按，兜底照常拉平（事故回归）")

# 6 非文本焦点短按：正常大写用法，对表现实不接管
reset(ABC)
cf._is_edit_focus = lambda: False
press(0.1)
advance(3.0)
assert selections == [] and cf._state["desired"] == ABC
cf._is_edit_focus = lambda: True
print("ok  非文本焦点短按：不接管")

# 7 期望过期（用户在菜单手动切过）：按下以现实为准翻转，该键不被吞
reset(ITABC)
world["cur"] = ABC                     # 用户已手动切到 ABC，desired 仍 ITABC
press(0.12)
advance(3.0)
assert selections == [ITABC] and world["cur"] == ITABC, (selections, world)
print("ok  期望过期：以现实为准翻转，按键不吞")

# 8 零延迟（2026-12-09 事故：兜底等 400ms 宽限+350ms 轮询 ≈1s 才切，
#    用户按键后立刻打字撞进窗口）。松开瞬间即裁决：press() 返回时（尚
#    未推进任何定时器）就必须已经完成切换
reset(ITABC)
press(0.15)                            # gate 失灵场景：timeline 无 toggle
assert selections == [ABC] and world["cur"] == ABC, (selections, world)
assert cf._state["settling"], "确认观察循环应继续在途"
print("ok  零延迟：松开瞬间完成切换，不等任何定时器")

# 9 两域失同步（2026-12-11 用户实测事故「显示切换了，但实际效果没有
#    变」）：全局域已切 ABC、聚焦上下文仍滞后 ITABC。调和以「用户实际
#    打字域」（ctx 优先）判定未完成，拉平到两域都对
reset(ITABC)
ctxv = {"id": ITABC}
cf._ctx_source_id = lambda: ctxv["id"]
def sel_both(want):                      # 模拟 ctx-select 语义：两域同更
    selections.append(want)
    world["cur"] = want
    ctxv["id"] = want
    return True
cf._select_source_id = sel_both
world["cur"] = ABC                       # 全局已被(系统/⌃Space)切走
press(0.15)                              # press_src=ctx=ITABC, want=ABC
advance(3.0)
assert selections == [ABC] and world["cur"] == ABC and ctxv["id"] == ABC, \
    (selections, world, ctxv)
print("ok  两域失同步：以实际打字域判定，拉平到两域一致")

# 10 typed-align 守卫：无在途操作时图标域与打字域不一致（用户在别的
#    通道切了全局但本窗口滞后）→ 下一个字符键即把 ctx 拽齐全局
reset(ITABC)
world["cur"] = ABC                       # 图标已英文
ctxv["id"] = ITABC                       # 打字仍中文
cf._ctx_select = lambda w: (ctxv.update(id=w), True)[-1]
advance(1.0)                             # 越过 300ms 节流窗
cf._typed_align_guard()
assert ctxv["id"] == ABC, ctxv
print("ok  typed-align：打字时上下文滞后即刻拽齐全局")

print("CAPS-RECONCILE-PASS")
