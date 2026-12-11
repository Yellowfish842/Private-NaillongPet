import os
import sys
import time

_LOG_PATH = os.path.expanduser(
    "~/Library/Application Support/NailongPet/capslock_fallback.log")
_LOG_MAX = 256 * 1024

_PINYIN_ID = "com.apple.inputmethod.SCIM.ITABC"
_ABC_ID = "com.apple.keylayout.ABC"

_SHORT_PRESS = 1.2
_POLL_MS = 350
_SETTLE_TIMEOUT = 3.0
_STABLE_STOP = 3
_EV_DEDUP = 0.12
_BURST_MS = 0.6

_installed = False
_KARABINER = False
_state = {
    "desired": None,
    "pressed": False,
    "press_at": 0.0,
    "press_src": None,
    "last_press_evt": 0.0,
    "last_rel_evt": 0.0,
    "settling": False,
    "settle_deadline": 0.0,
    "stable": 0,
    "last_flip_at": float("-inf"),
}


def _now():
    return time.monotonic()


def _schedule(fn, ms):
    from PyQt5.QtCore import QTimer
    QTimer.singleShot(int(ms), fn)


def _log(msg):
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


def _tis():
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


_notice_cb = None


def _ctx_source_id():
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

    def _chk():
        got = _ctx_source_id()
        _log("ctx-after: ctx=%s want=%s %s"
             % (got, want, "OK" if got == want else "!!上下文未跟随!!"))
    _schedule(_chk, 250)


_align_guard = {"last": 0.0}


def _typed_align_guard():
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
    if src == _PINYIN_ID:
        return _ABC_ID
    if src == _ABC_ID:
        return _PINYIN_ID
    return _PINYIN_ID


def _effective_source():
    return _ctx_source_id() or current_source_id()


def _adopt(reason):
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
    st["press_src"] = _effective_source()
    _log("press (src=%s)" % st["press_src"])


def _on_release():
    st = _state
    if not st["pressed"]:
        return
    st["pressed"] = False
    held = _now() - st["press_at"]
    if held >= _SHORT_PRESS:
        _log("release long-press %.0fms" % (held * 1000))
        _adopt("long-press")
        _watch_caps_until_off()
        return
    if not _is_edit_focus():
        _log("release no-edit-focus %.0fms" % (held * 1000))
        _adopt("short-press no-text-focus")
        _watch_caps_until_off()
        return
    cur = _effective_source()
    if cur is None:
        return
    if _now() - st["last_flip_at"] < _BURST_MS:
        _log("burst: skip flip (only %.0fms since last flip)"
             % ((_now() - st["last_flip_at"]) * 1000))
        _watch_caps_until_off()
        return
    base = st["press_src"] or cur
    new = _pair(base)
    st["desired"] = new
    st["last_flip_at"] = _now()
    st["settle_deadline"] = _now() + _SETTLE_TIMEOUT
    st["stable"] = 0
    _log("flip: want %s (base %s, cur %s, ctx %s, held %.0fms)"
         % (new, base, cur, _ctx_source_id(), held * 1000))
    if st["settling"]:
        pass
    else:
        st["settling"] = True
        if cur == new:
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
    st = _state
    if not st["settling"]:
        return
    want = st["desired"]
    cur = _effective_source()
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


_caps_watch = {"active": False, "warned": False}


def _caps_is_on():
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
                    _notify("")
                _caps_watch["active"] = False
                _caps_watch["warned"] = False
                return
            if on:
                _notify("⚠️ 大写锁定开启中——打字会变大写；"
                        "长按 CapsLock 约 1 秒再松开可关闭")
            QTimer.singleShot(600, poll)
        except Exception:
            _caps_watch["active"] = False

    QTimer.singleShot(600, poll)


def _karabiner_active():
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
    global _installed
    if _installed or sys.platform != "darwin":
        return False
    if os.environ.get("NAILONG_CAPS_FALLBACK", "").strip() == "0":
        return False
    if _karabiner_active():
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
                    if (_KARABINER and et == QEvent.KeyPress
                            and key == Qt.Key_CapsLock):
                        _adopt("karabiner-caps")
                        _watch_caps_until_off()
                        return False
                    if caps_like and et in (QEvent.KeyPress,
                                            QEvent.KeyRelease):
                        if event.isAutoRepeat():
                            return False
                        now = _now()
                        if et == QEvent.KeyPress:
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
        app._capslock_fallback_spy = spy
        _installed = True
        _schedule(lambda: None if _state["settling"]
                  else _adopt("startup"), 1500)
        _log("reconcile-mode installed (pid %d)" % os.getpid())
        return True
    except Exception as exc:
        _log("install error: %r" % exc)
        return False
