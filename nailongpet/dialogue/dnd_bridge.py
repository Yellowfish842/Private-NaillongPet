import os
import sys

_BRIDGE = {}
_STATE = {}
_STATE_HOOKS = {}
_installed = False
_log_fn = None


def _log(msg):
    if _log_fn is not None:
        try:
            _log_fn(msg)
        except Exception:
            pass


def install_for_window(qt_window, on_paths, on_state=None):
    global _installed
    if sys.platform != "darwin":
        return False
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
        if on_state is not None:
            _STATE_HOOKS[wnum] = on_state
        else:
            _STATE_HOOKS.pop(wnum, None)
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


def _notify_state(wnum, state):
    try:
        hook = _STATE_HOOKS.get(wnum)
        if hook is not None:
            hook(state)
    except Exception as exc:
        _log("拖放状态回调异常: %s" % exc)


def _paths_from_pasteboard(pb):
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


def _make_deliver(cb):
    delivered = [False]
    seen = set()

    def deliver(paths):
        fresh = [p for p in (paths or []) if p and p not in seen]
        if not fresh:
            return
        seen.update(fresh)
        delivered[0] = True
        _log("桥 drop: %s" % fresh[:3])
        cb(fresh)

    return deliver, delivered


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
            accept = bool(paths or has_promise)
            _notify_state(wnum, "enter" if accept else "leave")
            return COPY if accept else NONE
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
                _notify_state(wnum, "enter")
                return COPY
            try:
                if sender.filePromiseReceivers():
                    _notify_state(wnum, "enter")
                    return COPY
            except Exception:
                pass
            try:
                if _paths_from_pasteboard(sender.draggingPasteboard()):
                    _notify_state(wnum, "enter")
                    return COPY
            except Exception:
                pass
            _notify_state(wnum, "leave")
            return NONE
        except Exception:
            return NONE

    def perform(self, sender):
        wnum = None
        try:
            wnum = int(self.window().windowNumber())
            cb = _BRIDGE.get(wnum)
            if cb is None:
                return False
            deliver, delivered = _make_deliver(cb)

            direct = _STATE.pop(wnum, None)
            try:
                pb = sender.draggingPasteboard()
            except Exception:
                pb = None
            if not direct and pb is not None:
                direct = _paths_from_pasteboard(pb)
            _promise_paths(sender, deliver)
            deliver(direct)
            return delivered[0]
        except Exception as exc:
            _log("桥 drop 异常: %s" % exc)
            return False
        finally:
            if wnum is not None:
                _notify_state(wnum, "leave")

    def exited(self, sender):
        try:
            wnum = int(self.window().windowNumber())
            if wnum in _BRIDGE:
                _STATE.pop(wnum, None)
                _notify_state(wnum, "leave")
        except Exception:
            pass

    def conclude(self, sender):
        try:
            wnum = int(self.window().windowNumber())
            _STATE.pop(wnum, None)
            _notify_state(wnum, "leave")
        except Exception:
            pass

    objc.classAddMethods(QNSView, [
        objc.selector(entered, selector=b"draggingEntered:",
                      signature=b"Q@:@"),
        objc.selector(updated, selector=b"draggingUpdated:",
                      signature=b"Q@:@"),
        objc.selector(exited, selector=b"draggingExited:",
                      signature=b"v@:@"),
        objc.selector(perform, selector=b"performDragOperation:",
                      signature=b"B@:@"),
        objc.selector(conclude, selector=b"concludeDragOperation:",
                      signature=b"v@:@"),
    ])
    _log("QNSView 拖放回调已接管（类级，含 draggingExited）")


def register_types(nsview):
    existing = []
    try:
        existing = [str(t) for t in nsview.registeredDraggedTypes()]
    except Exception:
        pass
    types = list(existing)
    for t in [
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
