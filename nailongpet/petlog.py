from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

__all__ = [
    "setup_logging", "reset", "log_path", "log_dir", "bug_report",
    "clear", "get_logger",
]

_ROOT = Path(__file__).resolve().parent.parent
_LOGGER_NAME = "nailongpet"
_STDERR_LOGGER_NAME = "nailongpet.stderr"

_STATE = {
    "configured": False,
    "file_handler": None,
    "orig_stderr": None,
    "orig_excepthook": None,
    "orig_thread_excepthook": None,
    "tee": None,
    "qt_module": None,
}


def log_dir() -> Path:
    override = os.environ.get("NAILONGPET_LOG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return _ROOT / "logs"


def log_path() -> Path:
    return log_dir() / "nailongpet.log"


class _StderrTee:

    def __init__(self, original, file_handler):
        self._original = original
        self._file_handler = file_handler
        self._line_buffer = ""
        self._active = False

    def write(self, text):
        if not self._active:
            self._active = True
            try:
                self._line_buffer += text
                while "\n" in self._line_buffer:
                    line, self._line_buffer = self._line_buffer.split("\n", 1)
                    line = line.rstrip()
                    if line:
                        logging.getLogger(_STDERR_LOGGER_NAME).error("%s", line)
            except Exception:
                pass
            finally:
                self._active = False
        try:
            return self._original.write(text)
        except Exception:
            return 0

    def flush(self):
        try:
            self._original.flush()
        except Exception:
            pass

    def isatty(self):
        try:
            return self._original.isatty()
        except Exception:
            return False

    def __getattr__(self, name):
        return getattr(self._original, name)


def _excepthook(exc_type, exc, tb):
    try:
        logging.getLogger(_LOGGER_NAME).critical(
            "未捕获异常（主线程）", exc_info=(exc_type, exc, tb))
    except Exception:
        pass


def _thread_excepthook(args):
    try:
        name = getattr(args.thread, "name", "?") if args.thread is not None else "?"
        logging.getLogger(_LOGGER_NAME).critical(
            "未捕获异常（线程 %s）" % name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    except Exception:
        pass


def _qt_enum(module, name):
    enum_cls = getattr(module, "QtMsgType", None)
    if enum_cls is not None and hasattr(enum_cls, name):
        return getattr(enum_cls, name)
    return getattr(module, name)


def _qt_message_handler(msg_type, context, message, mapping):
    level = mapping.get(msg_type, logging.WARNING)
    suffix = ""
    try:
        if getattr(context, "file", None):
            suffix = " [%s:%s]" % (context.file, context.line)
    except Exception:
        pass
    get_logger("qt").log(level, "%s%s", message, suffix)


def _install_qt_bridge() -> bool:
    try:
        module = __import__("PyQt5.QtCore", fromlist=["qInstallMessageHandler"])
        mapping = {
            _qt_enum(module, "QtDebugMsg"): logging.DEBUG,
            _qt_enum(module, "QtInfoMsg"): logging.INFO,
            _qt_enum(module, "QtWarningMsg"): logging.WARNING,
            _qt_enum(module, "QtCriticalMsg"): logging.ERROR,
            _qt_enum(module, "QtFatalMsg"): logging.CRITICAL,
        }

        def handler(msg_type, context, message, _mapping=mapping):
            _qt_message_handler(msg_type, context, message, _mapping)

        module.qInstallMessageHandler(handler)
        _STATE["qt_module"] = module
        return True
    except Exception:
        return False


def _banner():
    try:
        log = get_logger()
        log.info("===== 会话开始 =====")
        log.info("python %s | %s", platform.python_version(), platform.platform())
        log.info("argv: %s", " ".join(sys.argv))
        log.info("日志文件: %s", log_path())
    except Exception:
        pass


def setup_logging(level=logging.INFO, console=True, force=False) -> Path:
    """配置根 logger：文件滚动 + stderr tee + excepthook + Qt 消息桥。

    为什么不用 logging.dictConfig：这里要在进程内接管已存在的 handler、
    把 stderr 复制进日志文件、并挂钩 sys.excepthook / threading.excepthook
    和 Qt 的 qInstallMessageHandler，dictConfig 只声明配置、做不了这些运行时接管。
    """
    if _STATE["configured"]:
        if not force:
            return log_path()
        reset()

    d = log_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path(tempfile.gettempdir())

    fh = logging.handlers.RotatingFileHandler(
        str(d / "nailongpet.log"),
        maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s",
        datefmt="%m-%d %H:%M:%S"))

    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(fh)

    if console and sys.stderr is not None:
        ch = logging.StreamHandler(sys.stderr)
        ch.setLevel(logging.WARNING)
        ch.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        ch._petlog_console = True
        root.addHandler(ch)

    stderr_logger = logging.getLogger(_STDERR_LOGGER_NAME)
    stderr_logger.setLevel(logging.DEBUG)
    stderr_logger.propagate = False
    stderr_logger.addHandler(fh)

    _STATE["orig_excepthook"] = sys.excepthook
    _STATE["orig_thread_excepthook"] = getattr(threading, "excepthook", None)
    sys.excepthook = _excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_excepthook

    if sys.stderr is not None:
        _STATE["orig_stderr"] = sys.stderr
        tee = _StderrTee(sys.stderr, fh)
        _STATE["tee"] = tee
        sys.stderr = tee

    _install_qt_bridge()
    _STATE["file_handler"] = fh
    _STATE["configured"] = True

    _banner()
    return log_path()


def reset():
    if _STATE["orig_stderr"] is not None:
        sys.stderr = _STATE["orig_stderr"]
    if _STATE["orig_excepthook"] is not None:
        sys.excepthook = _STATE["orig_excepthook"]
    if _STATE["orig_thread_excepthook"] is not None:
        threading.excepthook = _STATE["orig_thread_excepthook"]
    qt_module = _STATE.get("qt_module")
    if qt_module is not None:
        try:
            qt_module.qInstallMessageHandler(None)
        except Exception:
            pass
    root = logging.getLogger()
    for h in list(root.handlers):
        if h is _STATE.get("file_handler") or getattr(h, "_petlog_console", False):
            root.handlers.remove(h)
    stderr_logger = logging.getLogger(_STDERR_LOGGER_NAME)
    for h in list(stderr_logger.handlers):
        stderr_logger.handlers.remove(h)
    fh = _STATE.get("file_handler")
    if fh is not None:
        try:
            fh.close()
        except Exception:
            pass
    for key in ("file_handler", "orig_stderr", "orig_excepthook",
                "orig_thread_excepthook", "tee", "qt_module"):
        _STATE[key] = None
    _STATE["configured"] = False


def get_logger(name=None) -> logging.Logger:
    return logging.getLogger(name or _LOGGER_NAME)


def bug_report(lines: int = 120) -> str:
    path = log_path()
    parts = ["===== NailongPet bug 报告 ====="]
    parts.append("时间: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    parts.append("平台: %s" % platform.platform())
    parts.append("Python: %s (%s)" % (platform.python_version(), sys.executable))
    try:
        from importlib.metadata import version
        for dist in ("PyQt5", "PyQtWebEngine"):
            try:
                parts.append("%s: %s" % (dist, version(dist)))
            except Exception:
                pass
    except Exception:
        pass
    parts.append("日志: %s" % path)

    err_count = 0
    if path.exists():
        try:
            all_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            all_lines = []
        err_count = sum(1 for ln in all_lines
                        if " ERROR " in ln or " CRITICAL " in ln)
        tail = "\n".join(all_lines[-lines:])
    else:
        tail = "（日志文件还不存在：%s）" % path
    parts.append("全文件 ERROR/CRITICAL 条数: %d" % err_count)
    parts.append("===== 最近 %d 行 =====" % lines)
    parts.append(tail)
    return "\n".join(parts)


def clear():
    src = log_path()
    if not src.exists():
        return None
    dst = src.with_name("nailongpet-%s.log" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        os.replace(src, dst)
    except OSError:
        return None
    return dst


def _cli(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(
        prog="python -m nailongpet.petlog",
        description="生成可粘贴给 AI 的 bug 报告（来自桌宠运行日志）")
    parser.add_argument("lines", nargs="?", type=int, default=120,
                        help="报告里带的日志行数（默认 120）")
    parser.add_argument("--path", action="store_true", help="只打印日志文件路径")
    parser.add_argument("--clear", action="store_true",
                        help="把当前日志挪到带时间戳的备份后重新开始")
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    if args.path:
        print(log_path())
        return 0
    if args.clear:
        dst = clear()
        print("已挪到: %s" % dst if dst else
              ("还没有日志: %s" % log_path() if dst is None and not log_path().exists()
               else "挪不动（桌宠可能正在运行，先退出再试）"))
        return 0
    print(bug_report(args.lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
