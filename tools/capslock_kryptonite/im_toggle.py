#!/usr/bin/env python3
"""CapsLock 克星内核：命令行级中英输入源「定点写入」器（纯 stdlib，无 Qt）。

被 Karabiner-Elements 的 shell_command 调用（驱动层截走物理 CapsLock 后，
macOS 收不到原始 caps_lock 事件，系统 gate 及其失灵彻底出局）：

    /usr/bin/python3 im_toggle.py toggle     # 在 拼音 <-> ABC 间翻转（默认）
    /usr/bin/python3 im_toggle.py status     # 打印当前输入源 ID
    /usr/bin/python3 im_toggle.py select <ID>  # 定点切到指定输入源
    /usr/bin/python3 im_toggle.py toggle <ID_A> <ID_B>  # 自定义一对翻转

与旧兜底（capslock_fallback.py）的本质区别：
  · 不是「观察事件后猜测补切」，而是幂等「写入目标态 + 验证重试」——
    写完立刻读回，没到位就再写，最多 3 次；结果只有成/败两种，无竞态可追。
  · 运行在独立 CLI 进程，不依赖奶龙窗口焦点，不依赖 Qt 事件循环。
"""
import ctypes
import sys
import time

LOG_PATH = None  # 运行时按 HOME 定位
_LOG_MAX = 64 * 1024

# 默认中英对：macOS 自带简体拼音（ITABC 模式） <-> ABC 键盘布局
PINYIN_ID = "com.apple.inputmethod.SCIM.ITABC"
ABC_ID = "com.apple.keylayout.ABC"

_VERIFY_STEP_MS = 60
_VERIFY_ROUNDS = 10      # 单次写入后最长等 ~600ms 读回
_SELECT_RETRIES = 3


def _log(msg):
    global LOG_PATH
    try:
        if LOG_PATH is None:
            import os as _os
            LOG_PATH = _os.path.expanduser(
                "~/Library/Application Support/NailongPet/im_toggle.log")
            _os.makedirs(_os.path.dirname(LOG_PATH), exist_ok=True)
            try:
                if _os.path.getsize(LOG_PATH) > _LOG_MAX:
                    _os.truncate(LOG_PATH, 0)
            except OSError:
                pass
        import os as _os
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _suppress_dock_icon():
    """把本进程标记为「禁止激活」，根除程序坞闪现 Python 图标。

    成因（2026-12-09 实测取证）：/usr/bin/python3 底层 CommandLineTools
    的 Python.framework 自带 Python.app 桩；本脚本初始化 Carbon/TIS 时
    必然连上 WindowServer，LaunchServices 随即把进程注册成前台应用
    （lsappinfo 可见 "Python" (in front)）→ 每次切换程序坞弹一下。
    在触碰任何 Carbon/HIToolbox 之前，先把激活策略设为
    NSApplicationActivationPolicyProhibited(2) 即可根除。失败静默，
    最坏情形只是回到「会闪图标」的旧状态。
    """
    try:
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/"
                    "Versions/A/AppKit")
        objc = ctypes.CDLL("/usr/lib/libobjc.dylib")
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_msgSend.restype = ctypes.c_void_p
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        app = objc.objc_msgSend(objc.objc_getClass(b"NSApplication"),
                                objc.sel_registerName(b"sharedApplication"))
        if not app:
            return
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_long]
        objc.objc_msgSend(app,
                          objc.sel_registerName(b"setActivationPolicy:"), 2)
    except Exception:
        pass


def _tis():
    """(cf, carbon, tis_key)：与 capslock_fallback.py 同款 ctypes 绑定。"""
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
    return cf, carbon, key


def _cf_str(cf, handle):
    buf = ctypes.create_string_buffer(256)
    if handle and cf.CFStringGetCString(ctypes.c_void_p(handle), buf, 256,
                                        0x08000100):
        return buf.value.decode("utf-8", "replace")
    return None


def current_source_id():
    """当前输入源 ID；失败返回 None。"""
    try:
        cf, carbon, key = _tis()
        h = carbon.TISCopyCurrentKeyboardInputSource()
        if not h:
            return None
        p = carbon.TISGetInputSourceProperty(ctypes.c_void_p(h), key)
        return _cf_str(cf, p)
    except Exception as exc:
        _log("current error: %r" % exc)
        return None


def select_source_id(want):
    """把输入源定点写入 want；带「写后读回 + 重试」。成功 True。"""
    try:
        cf, carbon, key = _tis()
        for attempt in range(1, _SELECT_RETRIES + 1):
            lst = carbon.TISCreateInputSourceList(None, False)
            if not lst:
                _log("select: source list unavailable")
                return False
            n = cf.CFArrayGetCount(ctypes.c_void_p(lst))
            rc = -1
            for i in range(n):
                src = cf.CFArrayGetValueAtIndex(ctypes.c_void_p(lst), i)
                if not src:
                    continue
                p = carbon.TISGetInputSourceProperty(ctypes.c_void_p(src), key)
                if _cf_str(cf, p) == want:
                    rc = carbon.TISSelectInputSource(ctypes.c_void_p(src))
                    break
            if rc == -1:
                _log("select: %s not enabled in source list" % want)
                return False
            # 写后读回：确认系统真的接受了（幂等写入的核心）
            for _ in range(_VERIFY_ROUNDS):
                time.sleep(_VERIFY_STEP_MS / 1000.0)
                if current_source_id() == want:
                    _log("select %s ok (attempt %d, rc=%d)"
                         % (want, attempt, rc))
                    return True
            _log("select %s not confirmed (attempt %d, rc=%d)"
                 % (want, attempt, rc))
        return False
    except Exception as exc:
        _log("select error: %r" % exc)
        return False


def main():
    _suppress_dock_icon()   # 必须最先执行：赶在 Carbon 初始化连上 WindowServer 之前
    args = [a for a in sys.argv[1:]]
    cmd = args[0] if args else "toggle"

    if cmd == "status":
        cur = current_source_id()
        print(cur or "?")
        return 0 if cur else 1

    if cmd == "select":
        if len(args) < 2:
            print("usage: %s select <input_source_id>" % sys.argv[0],
                  file=sys.stderr)
            return 2
        ok = select_source_id(args[1])
        print(("ok %s" % args[1]) if ok else ("failed %s" % args[1]))
        return 0 if ok else 1

    if cmd == "toggle":
        a, b = (args[1], args[2]) if len(args) >= 3 else (PINYIN_ID, ABC_ID)
        cur = current_source_id()
        if cur is None:
            print("failed: cannot read current input source",
                  file=sys.stderr)
            return 1
        want = a if cur == b else b     # current==B -> A；其余（含 A）-> B
        t0 = time.monotonic()
        ok = select_source_id(want)
        _log("toggle %s -> %s : %s (%.0fms)"
             % (cur, want, "ok" if ok else "FAILED",
                (time.monotonic() - t0) * 1000))
        print(("ok %s -> %s" % (cur, want)) if ok
              else ("failed %s -> %s" % (cur, want)))
        return 0 if ok else 1

    print("usage: %s [toggle|status|select <id>] [idA idB]"
          % sys.argv[0], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
