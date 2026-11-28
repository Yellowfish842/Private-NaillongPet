"""petlog —— 桌宠的"证据管道"。

目的：把"肉眼看现象 → 文字转述给 AI"变成"程序自己留下证据"。
setup_logging() 接好后，下面这些平时会丢掉的现场都会自动落进
logs/nailongpet.log（自动轮转，2MB × 3 份）：

1. 主线程未捕获异常（sys.excepthook）
2. 子线程未捕获异常（threading.excepthook）
3. Qt 槽函数里抛出的异常（接管 sys.excepthook 后，PyQt5 会转交
   给它而不是直接 abort；PySide6 打印到 stderr 的栈也会被镜像抓到）
4. Qt 层的 warning/critical（qInstallMessageHandler，例如
   "QPixmap: It is not safe to use pixmaps outside the GUI thread"）
5. 所有写到 stderr 的内容（PyQt 打印的 QThread 崩溃栈等）

接入方式（放在任何入口的 QApplication 创建之前，三行）：

    from nailongpet import petlog
    petlog.setup_logging()

后台线程/槽函数想单独加保险，用装饰器（异常照常抛出，只是先落日志）：

    from nailongpet.petlog import log_errors

    class FetchThread(QThread):
        @log_errors("Canvas 拉取")
        def run(self):
            ...

出 bug 时一条命令生成可粘贴的报告：

    python -m nailongpet.petlog          # 环境信息 + 最近 120 行
    python -m nailongpet.petlog 400      # 自定义行数
    python -m nailongpet.petlog --path   # 只看日志文件在哪
    python -m nailongpet.petlog --clear  # 当前日志挪到带时间戳的备份，重新记

纯标准库实现，不依赖 Qt；Qt 桥接在 PyQt5/PySide6 任一可用时自动生效。
日志目录默认在仓库根的 logs/，可用环境变量 NAILONGPET_LOG_DIR 覆盖。
"""
from __future__ import annotations

import functools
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
    "clear", "log_errors", "get_logger",
]

# 仓库根 = nailongpet/ 的上一级。日志放在这里而不是 Application Support，
# 为的是"打开项目文件夹就能看到"，便携版副本也会各自独立成套。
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
    """日志目录：默认 <仓库根>/logs/，环境变量 NAILONGPET_LOG_DIR 可覆盖。"""
    override = os.environ.get("NAILONGPET_LOG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return _ROOT / "logs"


def log_path() -> Path:
    return log_dir() / "nailongpet.log"


class _StderrTee:
    """把写向 stderr 的每一行镜像进日志文件。

    PyQt 打印的"QThread 里炸了的 traceback"走的是 stderr，如果不镜像，
    打包成 .app 后（没有终端）这些现场就永远丢了。镜像行只进文件、
    不进控制台（原样透传已经出现在控制台了），所以不会看两遍。
    """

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
                        # propagate=False，只挂文件 handler：不回灌控制台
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
    """主线程未捕获异常。不链回默认钩子：默认钩子会把栈打到 stderr，
    stderr 镜像再记一遍，同一现场就会存两份。"""
    try:
        logging.getLogger(_LOGGER_NAME).critical(
            "未捕获异常（主线程）", exc_info=(exc_type, exc, tb))
    except Exception:
        pass


def _thread_excepthook(args):
    """子线程（threading.Thread）未捕获异常。同理不链回默认钩子。"""
    try:
        name = getattr(args.thread, "name", "?") if args.thread is not None else "?"
        logging.getLogger(_LOGGER_NAME).critical(
            "未捕获异常（线程 %s）" % name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    except Exception:
        pass


def _qt_enum(module, name):
    """兼容 PyQt5 / PySide6 两种枚举暴露方式。"""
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
    """把 Qt 自己的日志系统（qInstallMessageHandler）接进 logging。
    PyQt5 / PySide6 装了哪个用哪个，都没有就跳过。"""
    for module_name in ("PyQt5.QtCore", "PySide6.QtCore"):
        try:
            module = __import__(module_name, fromlist=["qInstallMessageHandler"])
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
            continue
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
    """接通全部证据管道。幂等：重复调用只生效一次（force=True 重装）。

    console=True 时，控制台只显示 WARNING 及以上（细节都在文件里），
    这样 .command 终端和打包后的 .app 都不会被 INFO 刷屏。
    """
    if _STATE["configured"]:
        if not force:
            return log_path()
        reset()

    d = log_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        # 日志目录建不出来（只读盘等）就退到临时目录，绝不影响主程序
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
        ch = logging.StreamHandler(sys.stderr)   # 注意：此时 sys.stderr 还是原装的
        ch.setLevel(logging.WARNING)
        ch.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        ch._petlog_console = True
        root.addHandler(ch)

    # stderr 镜像专用 logger：只挂文件 handler，不向上传播
    stderr_logger = logging.getLogger(_STDERR_LOGGER_NAME)
    stderr_logger.setLevel(logging.DEBUG)
    stderr_logger.propagate = False
    stderr_logger.addHandler(fh)

    # 三个钩子：先保存原装的，供 reset() 恢复
    _STATE["orig_excepthook"] = sys.excepthook
    _STATE["orig_thread_excepthook"] = getattr(threading, "excepthook", None)
    sys.excepthook = _excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_excepthook

    # stderr 镜像（必须在保存 orig_stderr 之后、在 console handler 之后）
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
    """撤销 setup_logging 装的一切（测试隔离用）。"""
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


def log_errors(what=None):
    """装饰器：槽函数 / QThread.run 的保险丝。

    异常先落一条带完整栈的 ERROR 日志，然后照常抛出——行为不变，
    只是现场不再丢失。支持 @log_errors 和 @log_errors("Canvas 拉取")。
    """
    def deco(func):
        label = what or getattr(func, "__qualname__", func.__name__)

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except Exception:
                get_logger().error("后台任务/槽函数崩溃：%s", label, exc_info=True)
                raise
        return wrapper

    if callable(what) and not isinstance(what, str):
        func, what = what, None
        return deco(func)
    return deco


def get_logger(name=None) -> logging.Logger:
    """拿一个挂在 nailongpet 体系下的 logger，日志统一进 logs/nailongpet.log。"""
    return logging.getLogger(name or _LOGGER_NAME)


def bug_report(lines: int = 120) -> str:
    """生成可直接粘贴给 AI 的 bug 报告：环境信息 + 日志尾部 + 错误统计。"""
    path = log_path()
    parts = ["===== NailongPet bug 报告 ====="]
    parts.append("时间: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    parts.append("平台: %s" % platform.platform())
    parts.append("Python: %s (%s)" % (platform.python_version(), sys.executable))
    try:
        from importlib.metadata import version
        for dist in ("PyQt5", "PyQtWebEngine", "PySide6"):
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
    """把当前日志挪到带时间戳的备份（文件被占用时返回 None）。"""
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
    try:  # Windows 控制台编码不支持中文时保命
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
