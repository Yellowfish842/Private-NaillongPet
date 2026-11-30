"""CapsLock 中英切换兜底（macOS）：系统 gate 偶发失效时主动补切换。

背景：macOS 的「大写锁定键切换中/英」由系统组件（TextInputMenuAgent）执行，
日常使用中偶发失效——短按 CapsLock 后输入源不动、落成硬件大写锁定
（打字全变大写）。探针实测（2026-11-29）窗口属性全部健康，失效与窗口
形态无关，无法从窗口侧预防，因此做应用层兜底：

    Qt 监听 CapsLock 松开 → 400ms 后对比输入源快照
    ├─ 已切换  → 系统正常，不干预
    └─ 未切换  → 判定 gate 失效 → TISSelectInputSource 主动补切
                 + 尝试清除大写锁定位（CGEventSourceSetFlagsState）

约束：
- 仅 darwin 且 QApplication 就绪时生效；NAILONG_CAPS_FALLBACK=0 关闭。
- 只对文本输入焦点兜底（QTextEdit/QLineEdit/QPlainTextEdit/QComboBox）。
- 长按（>500ms）或 auto-repeat 不兜底：长按的意图就是切换大写锁定。
- 连按节流：两次验证间隔 <700ms 时跳过（宁可漏兜底、不误切）。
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

_installed = False
_state = {"press_at": None, "press_src": None, "last_verify": 0.0}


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


# ---------------- TIS 输入源查询 / 切换 ----------------

def _tis():
    """(cf, carbon, tis_key) —— ctypes 绑定，失败抛异常由调用方兜住。"""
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


def _toggle_source():
    """主动切换 拼音 <-> ABC；成功返回目标 ID，失败返回 None。"""
    try:
        import ctypes
        _, cf, carbon, key = _tis()
        cur = current_source_id()
        targets = (_PINYIN_ID, _ABC_ID)
        # 优先在两个已知 ID 里找「非当前」的；都没有就退化为列表里第一个非当前的
        wanted = None
        for tid in targets:
            if tid != cur:
                wanted = tid
                break
        lst = carbon.TISCreateInputSourceList(None, False)
        if not lst:
            _log("toggle: input source list unavailable")
            return None
        n = cf.CFArrayGetCount(ctypes.c_void_p(lst))
        fallback_pick = None
        for i in range(n):
            src = cf.CFArrayGetValueAtIndex(ctypes.c_void_p(lst), i)
            if not src:
                continue
            p = carbon.TISGetInputSourceProperty(ctypes.c_void_p(src), key)
            sid = _cf_str(cf, p)
            if not sid or sid == cur:
                continue
            if sid in targets:
                wanted = sid
                break
            if fallback_pick is None:
                fallback_pick = (src, sid)
        # 在 wanted 对应的源上执行选择
        pick = None
        pick_id = None
        for i in range(n):
            src = cf.CFArrayGetValueAtIndex(ctypes.c_void_p(lst), i)
            if not src:
                continue
            p = carbon.TISGetInputSourceProperty(ctypes.c_void_p(src), key)
            sid = _cf_str(cf, p)
            if sid == wanted:
                pick, pick_id = src, sid
                break
        if pick is None and fallback_pick is not None:
            pick, pick_id = fallback_pick
        if pick is None:
            _log("toggle: no alternative source found (cur=%s)" % cur)
            return None
        rc = carbon.TISSelectInputSource(ctypes.c_void_p(pick))
        _log("toggle: %s -> %s (TISSelectInputSource rc=%d)"
             % (cur, pick_id, rc))
        return pick_id if rc == 0 else None
    except Exception as exc:
        _log("toggle error: %r" % exc)
        return None


def _clear_caps_lock():
    """尝试清除硬件大写锁定位（gate 失效时 caps 常卡住）。

    macOS 26 已移除 CGEventSourceSetFlagsState（dlsym 找不到），合成
    CapsLock 按键也会被系统过滤——应用层无法直接复位硬件大写。
    因此这里只做尽力而为的尝试，失败时静默放弃（由 UI 提示用户
    再短按一次 CapsLock 手动关闭大写）。
    """
    try:
        import ctypes
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/"
                         "Versions/A/CoreGraphics")
        try:
            set_flags = cg.CGEventSourceSetFlagsState
        except AttributeError:
            _log("clear caps: API removed by macOS, skip (user will "
                 "short-press CapsLock to clear)")
            return False
        set_flags.restype = None
        set_flags.argtypes = [ctypes.c_int, ctypes.c_ulonglong]
        cg.CGEventSourceFlagsState.restype = ctypes.c_ulonglong
        cg.CGEventSourceFlagsState.argtypes = [ctypes.c_int]
        COMBINED = 0   # kCGEventSourceStateCombinedSessionState
        ALPHA_SHIFT = 1 << 16   # kCGEventFlagMaskAlphaShift
        flags = cg.CGEventSourceFlagsState(COMBINED)
        if flags & ALPHA_SHIFT:
            set_flags(COMBINED, flags & ~ALPHA_SHIFT)
            _log("caps lock bit cleared (was set)")
        return True
    except Exception as exc:
        _log("clear caps error: %r" % exc)
        return False


# ---------------- Qt 监听 ----------------

_notice_cb = None   # 由 UI 层注册（如聊天窗口状态栏）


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


def _verify_after_release():
    """Release 后 ~400ms 调用：输入源没变 = 系统 gate 失效 → 主动补切。"""
    try:
        st = _state
        st["verify_pending"] = False
        st["last_verify"] = time.monotonic()
        press_src = st.get("press_src")
        now_src = current_source_id()
        held = (time.monotonic() - st["press_at"]
                if st.get("press_at") else 0)
        if press_src is None:
            return
        if now_src != press_src:
            # 系统已正常切换（或兜底后已生效）
            _log("ok: %s -> %s (held %.0fms)" % (press_src, now_src,
                                                 held * 1000))
        else:
            # gate 失效：输入源没动
            _log("gate miss: src stayed %s (held %.0fms) -> manual toggle"
                 % (press_src, held * 1000))
            if _toggle_source() is not None:
                _clear_caps_lock()
                _notify("输入法已自动切换 ✓（系统切换偶发失效已兜底）；"
                        "若打字仍是大写，请再短按一次 CapsLock 关闭大写锁定")
            else:
                _notify("未能自动切换输入法，请手动点击菜单栏输入法图标切换")
        _watch_caps_until_off()
    except Exception as exc:
        _log("verify error: %r" % exc)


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
        _notify("⚠️ 大写锁定开启中——打字会变大写；短按一次 CapsLock 可关闭")
    deadline = time.monotonic() + 30.0

    def poll():
        try:
            on = _caps_is_on()
            if on is False or time.monotonic() > deadline:
                if _caps_watch["warned"]:
                    _notify("")   # 大写已关（或超时）：清状态栏
                _caps_watch["active"] = False
                _caps_watch["warned"] = False
                return
            if on:
                # 持续刷新：盖过其他状态消息/清空定时器，保证警告常驻
                _notify("⚠️ 大写锁定开启中——打字会变大写；"
                        "短按一次 CapsLock 可关闭")
            QTimer.singleShot(600, poll)
        except Exception:
            _caps_watch["active"] = False

    QTimer.singleShot(600, poll)


def install_fallback(app):
    """装到 QApplication 上（进程内幂等）；返回是否安装。"""
    global _installed
    if _installed or sys.platform != "darwin":
        return False
    if os.environ.get("NAILONG_CAPS_FALLBACK", "").strip() == "0":
        return False
    try:
        from PyQt5.QtCore import QEvent, QObject, Qt, QTimer

        class _Spy(QObject):
            def eventFilter(self, obj, event):
                et = event.type()
                if et in (QEvent.KeyPress, QEvent.KeyRelease) and \
                        event.key() == Qt.Key_CapsLock:
                    try:
                        if event.isAutoRepeat():
                            return False   # 长按连发：不干预
                        now = time.monotonic()
                        if et == QEvent.KeyPress:
                            # 新按键序列：重置一次性处理标志
                            _state["handled"] = False
                            _state["press_at"] = now
                            _state["press_src"] = current_source_id()
                        else:   # KeyRelease
                            # 实测一次物理按键会产生多个 Release 事件
                            # （held 逐次 +1ms 的重复日志）：只处理第一个
                            if _state.get("handled"):
                                return False
                            _state["handled"] = True
                            held = (now - _state["press_at"]
                                    if _state["press_at"] else 0)
                            if held > 0.5:
                                # 长按：意图就是切大写，不兜底
                                _log("long press (%.0fms): skip"
                                     % (held * 1000))
                            elif _is_edit_focus():
                                # 防重入：以「上次调度时刻」计。verify 在
                                # 400ms 后才执行，若按「执行时刻」判重，
                                # 延迟窗口内到达的连按 Release 会全部漏网、
                                # 各自调度验证 → 多次重复补切（实测发生）。
                                since_sched = (now - _state["last_sched"]
                                               if _state.get("last_sched")
                                               else 999)
                                if since_sched < 1.0:
                                    _log("debounce: skip (sched %.0fs ago)"
                                         % since_sched)
                                else:
                                    _state["last_sched"] = now
                                    QTimer.singleShot(
                                        400, _verify_after_release)
                    except Exception as exc:
                        _log("spy error: %r" % exc)
                return False

        spy = _Spy(app)
        app.installEventFilter(spy)
        app._capslock_fallback_spy = spy   # 保住 Python 引用
        _installed = True
        _log("installed (pid %d, src=%s)"
             % (os.getpid(), current_source_id()))
        return True
    except Exception as exc:
        _log("install error: %r" % exc)
        return False
