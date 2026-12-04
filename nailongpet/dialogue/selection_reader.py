"""系统「辅助功能 API」读取鼠标选中的文字（macOS，零新依赖）。

划词讲解的第一步：不经剪贴板、不打扰用户，直接问系统「前台应用
焦点控件里选中的文本是什么」。

实现约束（KNOWN 见 TESTMAP「划词讲解」行）：
    * 运行时只保证 pyobjc-core/Cocoa/Quartz 在场，没有
      pyobjc-framework-ApplicationServices —— 所以 AX 的 C 函数用
      ctypes 直接包，字符串参数走 NSString↔CFStringRef 的
      toll-free bridging（objc 对象自带 __c_void_p__）。
    * get_selected_text() 契约同 extract_text：任何失败都返回
      None，绝不抛——它在采样线程里每 0.5 秒被调一次，异常会带走
      线程；在 Qt 槽里被调时异常会 abort 进程。
    * 跨进程 AX 消息可能被无响应应用拖住，调用前设 0.25s 消息
      超时；连续超时的应用拉黑 30 秒，避免每次轮询都吃满超时。
    * Electron 系应用（豆包/微信/VSCode 等）默认不建无障碍树，
      对每个 pid 一次性补发 AXManualAccessibility 再试。
"""
import os
import sys
import time

# AXError 里我们关心的几个
_ERR_SUCCESS = 0
_ERR_CANNOT_COMPLETE = -25204   # 目标应用没在时限内应答
_ERR_API_DISABLED = -25211      # 没拿到辅助功能权限

_STATE = {"probed": False, "ok": False, "libs": None}
# pid -> 解禁时刻（连续无应答的应用临时拉黑）
_SKIP = {}
_MSG_TIMEOUT_S = 0.25
_SKIP_SECONDS = 30.0


def _load_ax():
    """加载 ApplicationServices/CoreFoundation 并包好需要的 C 函数。

    任何缺环（非 macOS、无 pyobjc、框架挪走）→ (False 并缓存)。
    """
    st = _STATE
    if st["probed"]:
        return st["ok"]
    st["probed"] = True
    if sys.platform != "darwin":
        return False
    try:
        import ctypes
        from ctypes import POINTER, c_char_p, c_double, c_int, c_void_p
        import Foundation  # noqa: F401  NSString（toll-free 传参用）
        import AppKit      # noqa: F401  NSWorkspace（取前台应用）
        ax = ctypes.CDLL("/System/Library/Frameworks/"
                         "ApplicationServices.framework/Versions/A/"
                         "ApplicationServices")
        cf = ctypes.CDLL("/System/Library/Frameworks/"
                         "CoreFoundation.framework/Versions/A/"
                         "CoreFoundation")
        ax.AXUIElementCreateApplication.restype = c_void_p
        ax.AXUIElementCreateApplication.argtypes = [c_int]
        ax.AXUIElementSetMessagingTimeout.restype = c_int
        ax.AXUIElementSetMessagingTimeout.argtypes = [c_void_p, c_double]
        ax.AXUIElementCopyAttributeValue.restype = c_int
        ax.AXUIElementCopyAttributeValue.argtypes = [
            c_void_p, c_void_p, POINTER(c_void_p)]
        ax.AXUIElementSetAttributeValue.restype = c_int
        ax.AXUIElementSetAttributeValue.argtypes = [c_void_p, c_void_p,
                                                    c_void_p]
        ax.AXIsProcessTrusted.restype = c_int
        cf.CFRelease.restype = None
        cf.CFRelease.argtypes = [c_void_p]
        cf.CFGetTypeID.restype = ctypes.c_ulong
        cf.CFGetTypeID.argtypes = [c_void_p]
        cf.CFStringGetTypeID.restype = ctypes.c_ulong
        st["libs"] = {"ax": ax, "cf": cf, "ctypes": ctypes}
        st["ok"] = True
    except Exception:
        st["ok"] = False
    return st["ok"]


def available():
    """本机是否有这条读取通路（非 macOS / 缺 pyobjc 时为 False）。"""
    return bool(_load_ax())


def is_trusted():
    """系统「辅助功能」权限是否已授予本进程。探测失败按 False 处理。"""
    if not _load_ax():
        return False
    try:
        return bool(_STATE["libs"]["ax"].AXIsProcessTrusted())
    except Exception:
        return False


def _cfstr(libs, name):
    """python str → CFStringRef 指针（NSString toll-free）。"""
    from ctypes import c_void_p
    import Foundation
    return c_void_p(Foundation.NSString.stringWithString_(
        name).__c_void_p__().value)


def _release(libs, ptr):
    from ctypes import c_void_p
    try:
        libs["cf"].CFRelease(c_void_p(ptr))
    except Exception:
        pass


def _copy_attr(libs, elem, attr_name):
    """AXUIElementCopyAttributeValue；返回 (err, ptr)。ptr 归调用方释放。"""
    import ctypes
    from ctypes import c_void_p
    out = ctypes.c_void_p()
    attr = _cfstr(libs, attr_name)
    err = libs["ax"].AXUIElementCopyAttributeValue(
        c_void_p(elem), c_void_p(attr.value),
        ctypes.byref(out))
    return err, (out.value or None)


def _ptr_to_str(libs, ptr):
    """CFStringRef 指针 → python str。非字符串类型返回 None。"""
    from ctypes import c_void_p
    if not ptr:
        return None
    try:
        if libs["cf"].CFGetTypeID(c_void_p(ptr)) != \
                libs["cf"].CFStringGetTypeID():
            return None
        import objc
        return str(objc.objc_object(c_void_p=ptr))
    except Exception:
        return None


def _frontmost_pid(libs):
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()) if app else None
    except Exception:
        return None


def _enable_ax_manual(libs, app_elem):
    """给 Electron/Chromium 系应用补发无障碍树开关（一次性、best-effort）。

    两个开关都发：AXManualAccessibility（Chromium 手动开关）与
    AXEnhancedUserInterface（VoiceOver 用的老开关），认哪个算哪个。
    ⚠️ 布尔值指针必须用 ctypes 从 CoreFoundation 取 kCFBooleanTrue：
    NSNumber.numberWithBool_() 会被 pyobjc 自动桥成 Python bool，
    没有 __c_void_p__，旧写法在 try 里静默失败 → 开关从未生效
    （豆包/DeepSeek Harness 实测踩坑，2026-12-03）。
    生效有数秒延迟，本轮不重试——下一轮采样自然读到。
    """
    from ctypes import c_void_p
    try:
        cf = libs["cf"]
        k_true = c_void_p.in_dll(cf, "kCFBooleanTrue")
        for attr in ("AXManualAccessibility", "AXEnhancedUserInterface"):
            libs["ax"].AXUIElementSetAttributeValue(
                c_void_p(app_elem), c_void_p(_cfstr(libs, attr).value),
                k_true)
    except Exception:
        pass


def _read_frontmost_selected():
    """真正干活的一段（测试里整只替换）。失败一律返回 None。"""
    import ctypes
    from ctypes import c_void_p
    libs = _STATE["libs"]
    ax, cf = libs["ax"], libs["cf"]
    pid = _frontmost_pid(libs)
    if pid is None or pid == os.getpid():
        return None            # 前台就是奶龙自己：选区早被采样缓存了
    now = time.monotonic()
    if _SKIP.get(pid, 0) > now:
        return None            # 无应答拉黑期内
    app_elem = ax.AXUIElementCreateApplication(pid)
    if not app_elem:
        return None
    ax.AXUIElementSetMessagingTimeout(c_void_p(app_elem), _MSG_TIMEOUT_S)
    err, elem = _copy_attr(libs, app_elem, "AXFocusedUIElement")
    if err == _ERR_CANNOT_COMPLETE:
        _SKIP[pid] = now + _SKIP_SECONDS
        return None
    if err != _ERR_SUCCESS or not elem:
        # Electron/Chromium 系默认不建无障碍树，而且树在 AT 客户端
        # 静置几十秒后**还会拆掉**（2026-12-03 实测 DeepSeek Harness
        # 补发一次 20 分钟后又回 -25212）→ 读不到就每轮补发，让采样
        # 把树保持唤醒；生效有亚秒级延迟，本轮放弃、下轮自然读到。
        _enable_ax_manual(libs, app_elem)
        return None
    try:
        err2, txt = _copy_attr(libs, elem, "AXSelectedText")
        if err2 != _ERR_SUCCESS:
            return None
        got = _ptr_to_str(libs, txt)
        return got
    finally:
        if elem:
            _release(libs, elem)
        # app_elem 由 Create 规则持有 +1：用完释放
        _release(libs, app_elem)


def get_selected_text():
    """前台应用当前选中的文本；没有选区/不支持/没权限 → None。

    契约：绝不抛异常（采样线程每 0.5s 调一次，异常会带走线程）。
    """
    if not _load_ax():
        return None
    try:
        text = _read_frontmost_selected()
    except Exception:
        return None
    if not text:
        return None
    text = text.strip()
    return text or None


# ---------------------------------------------------------------------------
# 剪贴板兜底源：豆包这类 Electron 应用既不暴露 AXSelectedText、也拒绝
# 补发无障碍开关（实测 -25205），AX 路彻底没救。这类场景用户的肌肉
# 记忆本来就是 ⌘C——剪贴板变化即当作「准选区」接住。changeCount 是一
# 次整数比较，轮询成本近似为零。
# ---------------------------------------------------------------------------

_PB_STATE = {"count": None}


def _pasteboard():
    try:
        from AppKit import NSPasteboard
        return NSPasteboard.generalPasteboard()
    except Exception:
        return None


def clipboard_new_text(state=None):
    """剪贴板相对上次轮询有新文本时返回它（每轮变化只交一次）。

    state 传入自己的 dict（如 {"count": None}）可给每个采样器一份
    独立差分进度——两个采样器共享全局进度时，先轮询的会把变化吃掉。
    """
    st = _PB_STATE if state is None else state
    try:
        pb = _pasteboard()
        if pb is None:
            return None
        count = int(pb.changeCount())
        prev = st["count"]
        st["count"] = count
        if prev == count:
            return None
        raw = pb.stringForType_("public.utf8-plain-text")
        if not raw:
            return None
        text = str(raw).strip()
        return text or None
    except Exception:
        return None
