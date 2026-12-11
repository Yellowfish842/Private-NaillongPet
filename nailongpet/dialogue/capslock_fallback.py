"""CapsLock 中英切换兜底（macOS）——状态调和（reconcile）路径。

为什么换路径（2026-12-08 反思，日志实证）：
旧实现是「事件观察 + 定时猜测 + 事后补切」：按下拍输入源/大写位快照，
松开 400ms 后对比快照，分类成 ok / gate miss / stale / no-change / long
press 再决定补不补切。三个根本问题：
1. 系统 gate 是异步内部行为，靠两次采样猜「系统切没切」必有竞态——为此
   不断打补丁（1s 节流→误吞连敲；收窄去重→乱序快照 -380ms；补切冷却
   →又误杀用户救急连敲），永远在追竞态，永远追不完。
2. 日志统计 gate miss 49 次 vs 正常 37 次，12-08 早上爆发段 6/6 全 miss：
   兜底其实长期超载在干主活，却不掌握确定性。
3. 事件级彻底接管（CGEventTap 吞事件，Karabiner 式）在应用层走不通：
   CapsLock 大写锁存在 HID 层照常落锁，且 macOS 26 移除了程序清大定位
   的 API——吞了事件也管不了大写位。

新路径：不再猜「系统做了什么」，只维护「用户现在应该在哪个输入源」
（desired）。每次短按 CapsLock 把期望翻转一次；调和循环只对比
「现实 vs 期望」，不一致就用 TISSelectInputSource 定点拉平（幂等写入，
不是翻转动作）。它天然免疫竞态：
  · 系统正常切了   → 现实==期望，循环确认两轮即停手，零干预
  · 系统没切       → 首次对表就拉平，每次按下必翻转
  · 系统切晚了     → 晚到把状态又翻走，下一轮循环再拉回来（自愈）
  · 用户连按 N 次  → 期望翻转 N 次，净效果确定（旧冷却误杀的根因消除）
  · 用户手动切过   → 窗口激活/输入框聚焦/无在途操作时都对表现实
快照、400ms 验证、五分类、宽节流、补切冷却全部删除。

长按（≥0.5s）语义不变：那是切大写锁定，不碰输入源；大写开着时状态栏
持续警告「长按 CapsLock 约 1 秒再松开可关闭」。

约束：
- 仅 darwin 且 QApplication 就绪时生效；NAILONG_CAPS_FALLBACK=0 关闭。
- 只在文本输入焦点（QTextEdit/QLineEdit/QPlainTextEdit/QComboBox）上
  短按才翻转输入源；非文本焦点的短按是正常大写用法，对表现实不干预。
- auto-repeat（长按连发）与同一物理键的毫秒级重复事件忽略。
- 全程静默容错，任何异常都不影响应用本身。
"""
import os
import sys
import time

_LOG_PATH = os.path.expanduser(
    "~/Library/Application Support/NailongPet/capslock_fallback.log")
_LOG_MAX = 256 * 1024

_PINYIN_ID = "com.apple.inputmethod.SCIM.ITABC"
_ABC_ID = "com.apple.keylayout.ABC"

# 短按/长按分界。原 0.5s 过苛：日志实证（2026-12-08 20:38）用户正常
# 按键 608ms 被判长按 → 兜底拒切 → 恰逢系统 gate 失灵 = 「变成大写」
# 事故复现。真人「故意长按开大写锁定」通常 >1s，取 1.2s 兼顾两义。
_SHORT_PRESS = 1.2
# 调和循环轮询间隔与最长收敛时间。原 400ms 首拍宽限已废：2026-12-09
# 日志实证系统 gate 正常时都在按下期间完成切换，松开瞬间未切=不会切，
# 宽限纯属白等（失灵日 gate 自发切换 0/5，兜底晚 ~1s = 用户打字撞窗口）
_POLL_MS = 350
_SETTLE_TIMEOUT = 3.0
# 连续 N 轮 现实==期望 判定收敛完成、停循环。3 轮 ≈1s 观察窗，覆盖
# 极少数「晚到 toggle 把结果又翻走」的竞态（调和循环会自愈拉回）
_STABLE_STOP = 3
# 一次物理按键的毫秒级重复 press/release 事件（日志实证）：只认第一个
_EV_DEDUP = 0.12
# 连按合并窗口（2026-12-08 实验室实证：<0.3s 连按时系统 gate 失败率
# 31%，且用户连按的语义是「没反应再来一次」而非「再翻转一次」）：
# 窗口内的后续短按不再翻转期望，否则双击净零会把用户切回原点
_BURST_MS = 0.6

_installed = False
_KARABINER = False     # Karabiner 转发模式：CapsLock 被其吞掉转成 ⌃Space
_state = {
    "desired": None,         # 期望输入源；None=尚未接管
    "pressed": False,        # 正在一次物理按下中
    "press_at": 0.0,
    "press_src": None,       # 按下瞬间的输入源（翻转基准，含系统正常切换）
    "last_press_evt": 0.0,
    "last_rel_evt": 0.0,
    "settling": False,       # 调和循环运行中
    "settle_deadline": 0.0,
    "stable": 0,
    "last_flip_at": float("-inf"),  # 上次翻转期望时刻（连按合并用）
}


def _now():
    return time.monotonic()


def _schedule(fn, ms):
    """延时执行（模块级，测试可替换）。"""
    from PyQt5.QtCore import QTimer
    QTimer.singleShot(int(ms), fn)


def _log(msg):
    """诊断日志：状态变化才写，超限截断；失败静默。"""
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        try:
            if os.path.getsize(_LOG_PATH) > _LOG_MAX:
                os.truncate(_LOG_PATH, 0)
        except OSError:
            pass
        with open(_LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


# ---------------- TIS 输入源查询 / 定点选择 ----------------

def _tis():
    """(ctypes, cf, carbon, tis_key) —— ctypes 绑定，失败抛异常由调用方兜住。"""
    import ctypes
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/"
                     "Versions/A/CoreFoundation")
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/"
                         "Versions/A/Carbon")
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p,
                                             ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                      ctypes.c_long, ctypes.c_uint32]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    carbon.TISCopyCurrentKeyboardInputSource.restype = ctypes.c_void_p
    carbon.TISCreateInputSourceList.restype = ctypes.c_void_p
    carbon.TISCreateInputSourceList.argtypes = [ctypes.c_void_p,
                                                ctypes.c_bool]
    carbon.TISGetInputSourceProperty.restype = ctypes.c_void_p
    carbon.TISGetInputSourceProperty.argtypes = [ctypes.c_void_p,
                                                 ctypes.c_void_p]
    carbon.TISSelectInputSource.restype = ctypes.c_int
    carbon.TISSelectInputSource.argtypes = [ctypes.c_void_p]
    key = ctypes.c_void_p.in_dll(carbon, "kTISPropertyInputSourceID")
    return ctypes, cf, carbon, key


def _cf_str(cf, handle):
    import ctypes
    buf = ctypes.create_string_buffer(256)
    if handle and cf.CFStringGetCString(ctypes.c_void_p(handle), buf, 256,
                                        0x08000100):
        return buf.value.decode("utf-8", "replace")
    return None


def current_source_id():
    """当前输入源 ID；失败返回 None。"""
    try:
        import ctypes
        _, cf, carbon, key = _tis()
        h = carbon.TISCopyCurrentKeyboardInputSource()
        if not h:
            return None
        p = carbon.TISGetInputSourceProperty(ctypes.c_void_p(h), key)
        return _cf_str(cf, p)
    except Exception:
        return None


def _ctx_select(want):
    """在当前聚焦输入上下文内选源（NSTextInputContext.selectInputSource）。
    等价于用户在本窗口内手动切换：同时更新「本窗口记住的源」与全局。
    2026-12-09 取证实证：纯 TIS 全局切换不刷新聚焦上下文 → 打字仍用旧源
    （select rc=0 但「显示切了实际没变」）。成功 True / 不可用 False。"""
    try:
        from AppKit import NSTextInputContext
        ctx = NSTextInputContext.currentInputContext()
        if ctx is None:
            return False
        for proxy in (ctx.keyboardInputSources() or []):
            try:
                if str(proxy.inputSourceID()) == want:
                    ctx.selectInputSource(proxy)
                    _log("ctx-select %s ok" % want)
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _select_source_id(want):
    """把输入源定点切到 want（ID）；成功 True。幂等——写入目标态，非翻转。
    优先上下文内切换（ctx-select，带 per-window 记忆修正），无上下文时
    退回全局 TISSelectInputSource。"""
    if _ctx_select(want):
        return True
    try:
        import ctypes
        _, cf, carbon, key = _tis()
        lst = carbon.TISCreateInputSourceList(None, False)
        if not lst:
            _log("select: input source list unavailable")
            return False
        n = cf.CFArrayGetCount(ctypes.c_void_p(lst))
        for i in range(n):
            src = cf.CFArrayGetValueAtIndex(ctypes.c_void_p(lst), i)
            if not src:
                continue
            p = carbon.TISGetInputSourceProperty(ctypes.c_void_p(src), key)
            if _cf_str(cf, p) == want:
                rc = carbon.TISSelectInputSource(ctypes.c_void_p(src))
                _log("select %s (rc=%d)" % (want, rc))
                return rc == 0
        _log("select: %s not in source list" % want)
        return False
    except Exception as exc:
        _log("select error: %r" % exc)
        return False


# ---------------- 状态调和内核 ----------------

_notice_cb = None   # 由 UI 层注册（聊天窗口状态栏）


def _ctx_source_id():
    """取证用：当前聚焦文本上下文真正使用的输入源 ID（Cocoa 层真相，
    与全局 TIS 是两回事——「切了但打字没变」的最后一环）。失败 None。"""
    try:
        from AppKit import NSTextInputContext
        ctx = NSTextInputContext.currentInputContext()
        if ctx is None:
            return None
        src = ctx.selectedInputSource()
        return str(src.inputSourceID()) if src is not None else None
    except Exception:
        return None


def _schedule_ctx_confirm(want):
    """select 后延迟复核：聚焦上下文是否真的换到了 want。
    2026-12-09 事故焦点：全局 rc=0 但用户体感没切，需区分两域。"""
    def _chk():
        got = _ctx_source_id()
        _log("ctx-after: ctx=%s want=%s %s"
             % (got, want, "OK" if got == want else "!!上下文未跟随!!"))
    _schedule(_chk, 250)


_align_guard = {"last": 0.0}


def _typed_align_guard():
    """打字时的两域滞后守卫：全局域已切（菜单栏图标变了）但本窗口
    上下文滞后（打字还是旧语言）——2026-12-11 用户实测事故形态
    「显示切换了，但实际效果没有变」。在下一个字符键上把上下文域
    拽齐全局（300ms 节流；在途翻转/调和期间不插手）。"""
    now = _now()
    if now - _align_guard["last"] < 0.3:
        return
    _align_guard["last"] = now
    if _state["pressed"] or _state["settling"]:
        return
    g = current_source_id()
    c = _ctx_source_id()
    if g and c and c != g:
        _log("typed-align: ctx %s != global %s -> ctx-select 全局" % (c, g))
        _ctx_select(g)


def set_notice_callback(cb):
    """注册兜底动作的 UI 提示回调：cb(message)（在 Qt 主线程被调用）。"""
    global _notice_cb
    _notice_cb = cb


def _notify(msg):
    try:
        if _notice_cb is not None:
            _notice_cb(msg)
    except Exception:
        pass


def _is_edit_focus():
    try:
        from PyQt5.QtWidgets import (QApplication, QTextEdit, QLineEdit,
                                     QPlainTextEdit, QComboBox)
        focus = QApplication.focusObject()
        return isinstance(focus, (QTextEdit, QLineEdit, QPlainTextEdit,
                                  QComboBox))
    except Exception:
        return False


def _pair(src):
    """拼音 <-> ABC；src 不在对里返回拼音（保守默认）。"""
    if src == _PINYIN_ID:
        return _ABC_ID
    if src == _ABC_ID:
        return _PINYIN_ID
    return _PINYIN_ID


def _effective_source():
    """用户实际打字的「现实」：聚焦上下文域优先，读不到退回全局域。
    2026-12-11 用户实测「显示切换了但实际没变」= 全局域切了、本窗口
    上下文域滞后——只读全局域会把半同步误判成已完成。"""
    return _ctx_source_id() or current_source_id()


def _adopt(reason):
    """对表现实：期望=当前（用户可能刚在菜单/别的 app 手动切过）。

    在途物理键/调和循环期间禁止对表：否则 activate/focus 事件会把
    desired 覆盖成「翻转半途的现实」，把用户刚按下的一次翻转吃掉。
    """
    if _state["pressed"] or _state["settling"]:
        return
    cur = _effective_source()
    if cur is not None and cur != _state["desired"]:
        _log("adopt %s: desired -> %s" % (reason, cur))
        _state["desired"] = cur


def _on_press():
    st = _state
    st["pressed"] = True
    st["press_at"] = _now()
    # 按下瞬间拍基准源（用户实际打字域优先）：即便系统 gate 在按住期间
    # 正常切了源，本次翻转的语义仍是「从按下前的源翻过去」，不会被系统
    # 正常结果反向拉回
    st["press_src"] = _effective_source()
    # 取证级日志：没有 press 行 = 按键根本没到奶龙（焦点/事件层问题）
    _log("press (src=%s)" % st["press_src"])


def _on_release():
    """一次物理 CapsLock 松开（已去重）：翻转期望，或判长按。"""
    st = _state
    if not st["pressed"]:
        return
    st["pressed"] = False
    held = _now() - st["press_at"]
    if held >= _SHORT_PRESS:
        # 长按 = 切大写锁定：不碰输入源，对表现实
        _log("release long-press %.0fms" % (held * 1000))
        _adopt("long-press")
        _watch_caps_until_off()
        return
    if not _is_edit_focus():
        # 非文本焦点的短按是正常大写用法，不接管
        _log("release no-edit-focus %.0fms" % (held * 1000))
        _adopt("short-press no-text-focus")
        _watch_caps_until_off()
        return
    cur = _effective_source()      # 用户实际打字域（ctx 优先，全局兜底）
    if cur is None:
        return
    if _now() - st["last_flip_at"] < _BURST_MS:
        # 连按合并：0.6s 内的后续按键视为「上一键没反应，再来一次」，
        # 不再翻转期望（否则双击/四击净零，把用户切回原点=「按不动」）
        _log("burst: skip flip (only %.0fms since last flip)"
             % ((_now() - st["last_flip_at"]) * 1000))
        _watch_caps_until_off()
        return
    # 以按下瞬间的源为基准（用户可能刚手动切过；系统即便晚切了半拍，
    # 期望仍是「从按下前的源翻过去」，调和循环对不平就拉回）
    base = st["press_src"] or cur
    new = _pair(base)
    st["desired"] = new
    st["last_flip_at"] = _now()
    st["settle_deadline"] = _now() + _SETTLE_TIMEOUT
    st["stable"] = 0
    _log("flip: want %s (base %s, cur %s, ctx %s, held %.0fms)"
         % (new, base, cur, _ctx_source_id(), held * 1000))
    if st["settling"]:
        pass  # 已有在途调和循环，会按自己的节奏使用新期望
    else:
        # 松开瞬间即时裁决（不再等宽限——见 _POLL_MS 处注释的实证）：
        # 系统已切好则零干预只确认；没切好立刻定点拉平
        st["settling"] = True
        if cur == new:
            # 全局已切好：UI 零打扰，但静默补一次同源幂等 select——
            # 「全局切了但聚焦上下文没跟上」时，重选同域源会促使系统
            # 重发切换通知，把滞后上下文拽回来（正常情形无害）
            _select_source_id(new)
            st["stable"] = 1
            _schedule_ctx_confirm(new)
            _schedule(_settle_tick, _POLL_MS)
        elif _select_source_id(new):
            _notify("已切换为%s ✓（系统 CapsLock 切换失效，奶龙已兜底）"
                    % ("英文 ABC" if new == _ABC_ID else "拼音"))
            _schedule_ctx_confirm(new)
            _schedule(_settle_tick, _POLL_MS)
        else:
            _notify("未能自动切换输入法，请点击菜单栏输入法图标手动切换")
            st["settling"] = False
    _watch_caps_until_off()


def _settle_tick():
    """调和循环：现实 != 期望就定点拉平；连续 _STABLE_STOP 轮一致则停。"""
    st = _state
    if not st["settling"]:
        return
    want = st["desired"]
    cur = _effective_source()      # 两域合并：全局切了但上下文滞后=未完成
    if cur is None or want is None:
        st["settling"] = False
        return
    if cur == want:
        st["stable"] += 1
        if st["stable"] >= _STABLE_STOP:
            st["settling"] = False
            return
    else:
        st["stable"] = 0
        if _select_source_id(want):
            _notify("已切换为%s ✓（系统 CapsLock 切换失效，奶龙已兜底）"
                    % ("英文 ABC" if want == _ABC_ID else "拼音"))
        else:
            _notify("未能自动切换输入法，请点击菜单栏输入法图标手动切换")
            st["settling"] = False
            return
    if _now() > st["settle_deadline"]:
        after = current_source_id()
        if after != want:
            _log("settle timeout: want %s cur %s" % (want, after))
        st["settling"] = False
        return
    _schedule(_settle_tick, _POLL_MS)


# ---------------- 大写锁定卡住的持续提示 ----------------

_caps_watch = {"active": False, "warned": False}


def _caps_is_on():
    """当前大写锁定是否开启；失败返回 None。"""
    try:
        import ctypes
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/"
                         "Versions/A/CoreGraphics")
        cg.CGEventSourceFlagsState.restype = ctypes.c_ulonglong
        cg.CGEventSourceFlagsState.argtypes = [ctypes.c_int]
        return bool(cg.CGEventSourceFlagsState(0) & (1 << 16))
    except Exception:
        return None


def _watch_caps_until_off():
    """大写开着时在状态栏持续警告，直到关闭（或 30s 超时）。"""
    from PyQt5.QtCore import QTimer
    if _caps_watch["active"]:
        return
    on = _caps_is_on()
    if on is None:
        return
    _caps_watch["active"] = True
    _caps_watch["warned"] = bool(on)
    if on:
        _notify("⚠️ 大写锁定开启中——打字会变大写；"
                "长按 CapsLock 约 1 秒再松开可关闭")
    deadline = _now() + 30.0

    def poll():
        try:
            on = _caps_is_on()
            if on is False or _now() > deadline:
                if _caps_watch["warned"]:
                    _notify("")   # 大写已关（或超时）：清状态栏
                _caps_watch["active"] = False
                _caps_watch["warned"] = False
                return
            if on:
                # 持续刷新：盖过其他状态消息/清空定时器，保证警告常驻
                _notify("⚠️ 大写锁定开启中——打字会变大写；"
                        "长按 CapsLock 约 1 秒再松开可关闭")
            QTimer.singleShot(600, poll)
        except Exception:
            _caps_watch["active"] = False

    QTimer.singleShot(600, poll)


# ---------------- Qt 监听 ----------------

def _karabiner_active():
    """Karabiner-Elements 驱动是否已在驱动层接管 CapsLock。

    v17+ 架构：karabiner_grabber 已被取代，改为检测
    Karabiner-VirtualHIDDevice-Daemon / Karabiner-Core-Service。
    驱动接管后物理 caps_lock 被拦截，不再到达系统与应用；应用内
    兜底应自动让位，避免长按场景两套机制双通道动作。
    """
    try:
        if not os.path.isdir("/Applications/Karabiner-Elements.app"):
            return False
        import subprocess
        r = subprocess.run(
            ["/usr/bin/pgrep", "-f",
             "Karabiner-VirtualHIDDevice-Daemon|Karabiner-Core-Service"],
            capture_output=True, timeout=3)
        return r.returncode == 0
    except Exception:
        return False


def install_fallback(app):
    """装到 QApplication 上（进程内幂等）；返回是否安装。"""
    global _installed
    if _installed or sys.platform != "darwin":
        return False
    if os.environ.get("NAILONG_CAPS_FALLBACK", "").strip() == "0":
        return False
    if _karabiner_active():
        # 不再缴械退场（2026-12-11 反思）：Karabiner 把 CapsLock 转发为
        # ⌃Space 走系统快捷键通道，该通道在 macOS 26 同样会失灵/半程
        # （全局切了、上下文滞后=「显示切了实际没变」）。进入看守模式：
        # 事件层把 ⌃Space 当作 CapsLock 等价物做翻转+调和；全局域与
        # 上下文域两域都必须对齐期望才算完成。
        global _KARABINER
        _KARABINER = True
        _log("karabiner detected: watchdog-mode installed")
    try:
        from PyQt5.QtCore import QEvent, QObject, Qt
        from PyQt5.QtWidgets import (QTextEdit, QLineEdit, QPlainTextEdit,
                                     QComboBox)
        _EDIT = (QTextEdit, QLineEdit, QPlainTextEdit, QComboBox)

        class _Spy(QObject):
            def eventFilter(self, obj, event):
                et = event.type()
                try:
                    if et == QEvent.FocusIn and isinstance(obj, _EDIT):
                        _adopt("focus-in")
                        return False
                    if et == QEvent.ApplicationActivate:
                        _adopt("activate")
                        return False
                    if et == QEvent.KeyPress:
                        _typed_align_guard()
                    key = event.key()
                    caps_like = key == Qt.Key_CapsLock or (
                        _KARABINER and key == Qt.Key_Space
                        and event.modifiers() == Qt.ControlModifier)
                    # 看守模式下 Karabiner 把短按 CapsLock 转发成 ⌃Space，
                    # 语义等价；它注入的 CapsLock 键码则是长按=切大写语义。
                    if (_KARABINER and et == QEvent.KeyPress
                            and key == Qt.Key_CapsLock):
                        _adopt("karabiner-caps")
                        _watch_caps_until_off()
                        return False
                    if caps_like and et in (QEvent.KeyPress,
                                            QEvent.KeyRelease):
                        if event.isAutoRepeat():
                            return False   # 长按连发：不干预
                        now = _now()
                        if et == QEvent.KeyPress:
                            # 同一物理键的毫秒级重复 press：忽略
                            if now - _state["last_press_evt"] < _EV_DEDUP:
                                return False
                            _state["last_press_evt"] = now
                            _on_press()
                        else:
                            if now - _state["last_rel_evt"] < _EV_DEDUP:
                                return False
                            _state["last_rel_evt"] = now
                            _on_release()
                except Exception as exc:
                    _log("spy error: %r" % exc)
                return False

        spy = _Spy(app)
        app.installEventFilter(spy)
        app._capslock_fallback_spy = spy   # 保住 Python 引用
        _installed = True
        # 首次对表必须推迟到事件循环转起来之后（2026-12-08 段错误实证）：
        # 旧版在这里同步调 current_source_id()——彼时 app.exec_() 还没启动，
        # 第一次 ctypes TIS 调用会触发 HIToolbox 输入源子系统的 ObjC 类
        # 懒加载注册，与 AppKit 自身的初始化抢 dyld/libobjc 全局锁，输了
        # 直接 SIGSEGV（macOS 崩溃报告：ctypes→libffi→CoreFoundation
        # 转发→dyld ObjC 选择器表踩空；try/except 接不住信号级崩溃，
        # 用户侧现象=「Python 意外退出、窗口根本没出现」）。事件循环
        # 启动后 AppKit 早已按键路径自己加载好这套子系统，同样的调用
        # 变成纯读取，竞态窗口彻底消失。
        _schedule(lambda: None if _state["settling"]
                  else _adopt("startup"), 1500)
        _log("reconcile-mode installed (pid %d)" % os.getpid())
        return True
    except Exception as exc:
        _log("install error: %r" % exc)
        return False
