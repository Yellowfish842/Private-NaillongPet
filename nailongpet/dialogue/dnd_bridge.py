"""macOS 原生拖放桥：pyobjc 接管 QNSView 拖放回调，绕开 Qt 的 pasteboard 转换。

背景（2026-11-25 排查结论）：
    macOS 26.6 + Qt 5.15.11 上，Finder/跨进程拖文件进 Qt 窗口时，
    Qt 的 NSPasteboard→QMimeData 转换链路读不到内容（AppKit 日志
    "Couldn't get a copy of a URL-flavored data"），dragEnter 永远
    收不到 url。同进程 QDrag、普通/无边框窗口、真实文件路径均已
    实测正常，堵点只在「源是 Finder 等外部 app」的 pasteboard 读取。
    本桥在 ObjC 层直接接管 QNSView 的四个拖放回调，用原生 API 读
    文件路径后回调 Python（Qt 主线程，直接安全）。

    - 窗口安装过桥 → 原生桥处理，返回 NSDragOperationCopy；
    - 未安装过桥的窗口（QNSView 是类级覆盖）→ 返回 None，不接收。
    - pyobjc 不可用 → install 静默跳过（退回纯 Qt 路径）。

注意：ObjC 回调里绝不抛 Python 异常（PyQt5 虚方法异常=qFatal 的教训），
所有回调整链 try/except。
"""
import os
import sys

_BRIDGE = {}          # windowNumber -> callable(paths)
_STATE = {}           # windowNumber -> 进入时读到的路径（会话中转）
_installed = False
_log_fn = None


def _log(msg):
    if _log_fn is not None:
        try:
            _log_fn(msg)
        except Exception:
            pass


def install_for_window(qt_window, on_paths):
    """给 qt_window 的原生 QNSView 注册原生拖放桥（幂等）。

    on_paths: 回调 f(list[str])，拖入的本地文件绝对路径列表，
    在 Qt 主线程调用。
    返回 True=安装成功，False=环境不支持（已退回纯 Qt 路径）。
    """
    global _installed
    if sys.platform != "darwin":
        return False
    # offscreen/无头平台：winId 不是真 NSView 指针，往它上面发 ObjC
    # 消息是踩野指针——直接段错误（不是异常，try/except 接不住），
    # 必须在任何 objc 调用之前拦下（2026-11-26 段错误实测结论）。
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        _log("无头平台：跳过原生拖放桥")
        return False
    try:
        import objc
        from AppKit import NSApplication  # noqa: F401  验证 Cocoa 桥
    except Exception as exc:
        _log("原生桥不可用（%s），走纯 Qt 拖放" % exc)
        return False
    try:
        win_id = int(qt_window.winId())
        if not win_id:
            return False
        nsview = objc.objc_object(c_void_p=win_id)
        wnum = int(nsview.window().windowNumber())
        _BRIDGE[wnum] = on_paths
        qt_window._dnd_bridge_wnum = wnum
        if not _installed:
            _install_class_hooks()
            _installed = True
        register_types(nsview)
        _log("原生桥已挂到窗口 #%d" % wnum)
        return True
    except Exception as exc:
        _log("原生桥安装失败（%s）" % exc)
        return False


def set_logger(fn):
    global _log_fn
    _log_fn = fn


# ---------------------------------------------------------------------------
# 类级接管（进程内只装一次）
# ---------------------------------------------------------------------------
def _paths_from_pasteboard(pb):
    """原生 API 读文件路径。空列表 = 读不到（交给上层判定）。"""
    import urllib.parse
    paths = []
    try:
        pl = pb.propertyListForType_("NSFilenamesPboardType")
        if pl:
            paths.extend(str(x) for x in pl)
    except Exception:
        pass
    if not paths:
        try:
            s = pb.stringForType_("public.file-url")
            if s and s.startswith("file://"):
                paths.append(urllib.parse.unquote(s[len("file://"):]))
        except Exception:
            pass
    return paths


def _promise_paths(sender, deliver):
    """处理 NSFilePromiseReceiver（macOS 26 Finder 的现代拖放）。

    源不给 file-url 数据、只给「文件承诺」时，用官方 promise API
    接收：让系统把文件拷到临时目录，拷好一个回调一个。
    deliver(paths) 供同步/异步两种时序调用（去重由调用方闭包保证）。
    返回本次同步收到的路径数。
    """
    try:
        receivers = sender.filePromiseReceivers()
    except Exception:
        return 0
    if not receivers:
        return 0
    try:
        import tempfile
        from Foundation import NSOperationQueue
        dest = tempfile.mkdtemp(prefix="nailong_dnd_")
        queue = NSOperationQueue.mainQueue()
        count = 0
        for r in receivers:
            try:
                rtype = ""
                try:
                    rtype = str(r.fileType())
                except Exception:
                    pass

                def reader(file_name, error, dest=dest):
                    try:
                        if error is None and file_name:
                            _log("promise 落盘: %s" % file_name)
                            deliver([os.path.join(dest, str(file_name))])
                    except Exception as exc:
                        _log("promise reader 异常: %s" % exc)

                r.receivePromisedFilesAtDestination_options_operationQueue_reader_(
                    dest, 0, queue, reader)
                count += 1
                _log("promise 接收已发起 type=%s" % rtype)
            except Exception as exc:
                _log("单个 promise 接收失败: %s" % exc)
        return count
    except Exception as exc:
        _log("promise 处理异常: %s" % exc)
        return 0


def _callback_for(self):
    """dragging 回调（self=QNSView 实例）→ 按窗口号查回调；查不到返回 None。"""
    try:
        wnum = int(self.window().windowNumber())
        cb = _BRIDGE.get(wnum)
        if cb is None:
            _log("桥回调查表失败 wnum=%s 已注册=%s"
                 % (wnum, list(_BRIDGE.keys())))
        return cb
    except Exception as exc:
        _log("桥回调查表异常: %s" % exc)
        return None


def _install_class_hooks():
    import objc
    QNSView = None
    try:
        QNSView = objc.lookUpClass("QNSView")
    except Exception as exc:
        _log("找不到 QNSView 类（%s）" % exc)
        return
    if QNSView is None:
        return

    # NSDragOperationCopy = 1, NSDragOperationNone = 0
    COPY, NONE = 1, 0

    def entered(self, sender):
        try:
            _log("桥 entered 被调（类级钩子收到 AppKit 调用）")
            wnum = int(self.window().windowNumber())
            cb = _BRIDGE.get(wnum)
            if cb is None:
                return NONE
            pb = sender.draggingPasteboard()
            paths = _paths_from_pasteboard(pb)
            _STATE[wnum] = paths
            try:
                _log("桥 dragEnter types=%s"
                     % [str(t) for t in pb.types()][:10])
            except Exception:
                pass
            has_promise = False
            try:
                has_promise = bool(sender.filePromiseReceivers())
            except Exception:
                pass
            _log("桥 dragEnter: %d 个路径 promise=%s"
                 % (len(paths), has_promise))
            return COPY if (paths or has_promise) else NONE
        except Exception as exc:
            import traceback
            _log("桥 entered 异常: %s" % exc)
            _log("".join(traceback.format_exc()[-800:]))
            return NONE

    def updated(self, sender):
        try:
            wnum = int(self.window().windowNumber())
            cb = _BRIDGE.get(wnum)
            if cb is None:
                return NONE
            if _STATE.get(wnum):
                return COPY
            # promise 拖放（macOS 26 Finder）：entered 时文件承诺可能
            # 尚未就绪（读不到路径），updated 里必须再探——否则 + 光标
            # 只在进入一瞬出现、随即消失（实测「+ 时有时无」的根源）。
            try:
                if sender.filePromiseReceivers():
                    return COPY
            except Exception:
                pass
            try:
                if _paths_from_pasteboard(sender.draggingPasteboard()):
                    return COPY
            except Exception:
                pass
            return NONE
        except Exception:
            return NONE

    def perform(self, sender):
        try:
            wnum = int(self.window().windowNumber())
            cb = _BRIDGE.get(wnum)
            if cb is None:
                return False
            delivered = [False]

            def deliver(paths):
                if paths and not delivered[0]:
                    delivered[0] = True
                    _log("桥 drop: %s" % list(paths)[:3])
                    cb(paths)

            direct = _STATE.pop(wnum, None)
            try:
                pb = sender.draggingPasteboard()
            except Exception:
                pb = None
            if not direct and pb is not None:
                direct = _paths_from_pasteboard(pb)
            # 现代 promise 拖放（macOS 26 Finder）：先发起 promise 接收
            _promise_paths(sender, deliver)
            deliver(direct)
            return delivered[0]
        except Exception as exc:
            _log("桥 drop 异常: %s" % exc)
            return False

    def conclude(self, sender):
        try:
            wnum = int(self.window().windowNumber())
            _STATE.pop(wnum, None)
        except Exception:
            pass

    # 签名必须匹配 QNSView 现有实现（dragging* 返回 NSUInteger=Q，
    # perform 返回 BOOL=B——Qt 用的就是这套，NSDraggingDestination 标准
    # 的 I/c 在 QNSView 上不兼容会被 runtime 拒绝）。
    objc.classAddMethods(QNSView, [
        objc.selector(entered, selector=b"draggingEntered:",
                      signature=b"Q@:@"),
        objc.selector(updated, selector=b"draggingUpdated:",
                      signature=b"Q@:@"),
        objc.selector(perform, selector=b"performDragOperation:",
                      signature=b"B@:@"),
        objc.selector(conclude, selector=b"concludeDragOperation:",
                      signature=b"v@:@"),
    ])
    _log("QNSView 拖放回调已接管（类级）")


def register_types(nsview):
    """给 NSView 追加文件类 dragged types（并集，保留 Qt 原注册）。

    registerForDraggedTypes: 是替换语义——直接覆盖会把 Qt 原有的
    19 种挤掉（实测会连带破坏 Qt 原生路径），必须先取现值求并集。
    核心：NSFilePromiseReceiver.readableDraggedTypes() 是 Apple 官方
    给「接收文件拖放」的类型清单——macOS 26 的 Finder 可能只提供
    promise 类型的现代拖放（不再含 file-url 数据）。
    """
    existing = []
    try:
        existing = [str(t) for t in nsview.registeredDraggedTypes()]
    except Exception:
        pass
    types = list(existing)
    for t in [
        # 老式 + 新式 UTI 补齐
        "NSFilenamesPboardType",
        "Apple URL pasteboard type",
        "Apple files promise pasteboard type",
        "NSStringPboardType",
        "public.file-url",
        "public.url",
        "public.folder",
        "public.data",
        "com.apple.pasteboard.promised-file-url",
        "com.apple.NSFilePromiseItemSource",
        "public.utf8-plain-text",
    ]:
        if t not in types:
            types.append(t)
    try:
        from AppKit import NSFilePromiseReceiver
        official = [str(t) for t in
                    NSFilePromiseReceiver.readableDraggedTypes()]
        for t in official:
            if t not in types:
                types.append(t)
        _log("官方拖放类型清单: %s" % official)
    except Exception as exc:
        _log("readableDraggedTypes 不可用（%s）" % exc)
    try:
        nsview.registerForDraggedTypes_(types)
        _log("注册 dragged types 共 %d 种（原 %d 种）"
             % (len(types), len(existing)))
        return True
    except Exception as exc:
        _log("注册 dragged types 失败: %s" % exc)
        return False
