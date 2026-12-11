#!/usr/bin/env python3
"""奶龙启动器：本机安全启动、状态、日志和自愿停止。"""
from __future__ import annotations

import argparse
import base64
try:
    import fcntl
except ImportError:
    fcntl = None
import hashlib
import json
import os
import secrets
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REQUIREMENTS = HERE / "NailongPet_Materials" / "requirements.txt"
STATE_NAME = "nailongpet.instance.json"
LOCK_NAME = "nailongpet.start.lock"
IS_WINDOWS = os.name == "nt"
PYTHON_VERSION_MIN = (3, 9)
PYTHON_VERSION_MAX = (3, 14)  # exclusive; PyQt5 wheels stop here for bootstrap


def _project_python() -> Path | None:
    """Return the project virtualenv interpreter when one is available."""
    candidates = (
        HERE / ".venv" / "bin" / "python",
        HERE / ".venv" / "Scripts" / "python.exe",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _prefer_project_python() -> None:
    """Re-run with .venv so direct `python3 launch.py` also uses project deps."""
    if os.environ.get("NAILONGPET_PROJECT_PYTHON") == "1" or os.environ.get("PYTHON"):
        return
    python = _project_python()
    if python is None:
        return
    try:
        if Path(sys.executable).resolve() == python.resolve():
            return
        _exec_python(python)
    except OSError:
        # Fall through to the normal dependency check and its actionable error.
        pass


def _exec_python(python: Path) -> None:
    env = os.environ.copy()
    env["NAILONGPET_PROJECT_PYTHON"] = "1"
    os.execve(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]], env)


def _wheel_python_supported(version: tuple[int, int]) -> bool:
    """Whether bootstrap should try PyQt5 wheels with this Python version."""
    version = tuple(version[:2])
    return PYTHON_VERSION_MIN <= version < PYTHON_VERSION_MAX


def _python_version(python: Path) -> tuple[int, int] | None:
    try:
        result = subprocess.run(
            [str(python), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            text=True, capture_output=True, check=False,
        )
        major, minor = result.stdout.strip().split(".", 1)
        return int(major), int(minor)
    except (OSError, ValueError):
        return None


def _bootstrap_python_candidates() -> list[Path]:
    """Find an interpreter that can create a PyQt5-compatible project venv."""
    candidates: list[Path] = []
    seen: set[Path] = set()

    def add(candidate: str | os.PathLike | None) -> None:
        if not candidate:
            return
        try:
            path = Path(candidate).expanduser().resolve()
        except OSError:
            return
        if path in seen or not path.is_file() or not os.access(path, os.X_OK):
            return
        seen.add(path)
        candidates.append(path)

    add(sys.executable)
    if sys.platform == "darwin":
        add("/usr/bin/python3")
    for version in ("3.13", "3.12", "3.11", "3.10", "3.9"):
        add(shutil.which(f"python{version}"))
        add(f"/opt/homebrew/opt/python@{version}/bin/python{version}")
        add(f"/usr/local/opt/python@{version}/bin/python{version}")
    add(shutil.which("python3"))
    add("/opt/homebrew/bin/python3")
    add("/usr/local/bin/python3")
    for pattern in (
        "/Library/Frameworks/Python.framework/Versions/*/bin/python3",
        "/opt/homebrew/Cellar/python@3.*/*/bin/python3.*",
    ):
        for path in sorted(Path("/").glob(pattern.lstrip("/")), reverse=True):
            add(path)
    return candidates


def _dependencies_for(python: Path) -> tuple[bool, list[str]]:
    code = """import importlib
mods = {'PyQt5.QtWidgets': 'PyQt5', 'PyQt5.QtWebEngineWidgets': 'PyQtWebEngine',
        'requests': 'requests', 'pypdf': 'pypdf', 'docx': 'python-docx', 'pptx': 'python-pptx'}
for module, package in mods.items():
    try:
        importlib.import_module(module)
    except Exception as exc:
        print(f'{package}: {type(exc).__name__}: {exc}')
"""
    result = subprocess.run([str(python), "-c", code], text=True, capture_output=True, check=False)
    problems = result.stdout.splitlines()
    if result.returncode:
        problems.append(result.stderr.strip() or "依赖检查进程失败")
    return not problems, problems


def _bootstrap_project_runtime() -> Path | None:
    """Create/fill the project .venv when the current Python lacks GUI deps."""
    if not REQUIREMENTS.is_file():
        print(f"[NailongPet] 找不到依赖清单：{REQUIREMENTS}")
        return None

    python = _project_python()
    if python is None:
        base = next((p for p in _bootstrap_python_candidates()
                     if _wheel_python_supported(_python_version(p) or (0, 0))), None)
        if base is None:
            print("[NailongPet] 找不到 Python 3.9-3.13，无法创建运行环境。")
            print("请安装 Python 3.12（推荐）后重试。")
            return None
        venv_dir = HERE / ".venv"
        print(f"[NailongPet] 首次启动，正在用 {base} 创建项目环境：{venv_dir}")
        result = subprocess.run([str(base), "-m", "venv", str(venv_dir)], check=False)
        if result.returncode:
            print("[NailongPet] 创建 .venv 失败。")
            return None
        python = _project_python()
        if python is None:
            print("[NailongPet] .venv 已创建，但找不到解释器。")
            return None

    print(f"[NailongPet] 正在把运行依赖安装到项目环境：{python.parent.parent}")
    result = subprocess.run([
        str(python), "-m", "pip", "install", "--disable-pip-version-check",
        "-r", str(REQUIREMENTS),
    ], check=False)
    if result.returncode:
        print("[NailongPet] 依赖安装失败，请检查网络后重试。")
        return None
    ok, _problems = _dependencies_for(python)
    return python if ok else None


def dependencies_ok() -> tuple[bool, list[str]]:
    return _dependencies_for(Path(sys.executable))


def state_dir() -> Path:
    override = os.environ.get("NAILONGPET_STATE_DIR", "").strip()
    if override:
        path = Path(override).expanduser()
    elif os.name == "nt":
        path = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "NailongPet"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "NailongPet"
    else:
        path = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")) / "NailongPet"
    path.mkdir(parents=True, exist_ok=True)
    project_key = hashlib.sha256(os.fsencode(str(ROOT.resolve()))).hexdigest()[:20]
    path = path / project_key
    if not path.exists():
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid()):
        raise OSError("后台状态目录不安全")
    os.chmod(path, 0o700)
    return path


def state_file() -> Path:
    return state_dir() / STATE_NAME


def log_file() -> Path:
    return state_dir() / "nailongpet.log"


def control_socket() -> Path:
    digest = hashlib.sha256(os.fsencode(str(state_dir().resolve()))).hexdigest()[:24]
    directory = Path("/tmp") / f"nailongpet-{os.getuid()}-{digest}"
    if not directory.exists():
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("后台控制目录权限不安全")
    return directory / "control.sock"


def _read_state() -> dict | None:
    try:
        value = json.loads(state_file().read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def _atomic_write(path: Path, value: dict) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=True), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class BackgroundControl:
    """由后台实例持有监听 socket；Qt 定时器在主线程处理退出。"""

    _instance = None  # 强引用锚：防止临时实例被 GC 关闭监听句柄

    def __init__(self, app):
        from PyQt5.QtCore import QTimer

        self.token = os.environ.pop("NAILONGPET_CONTROL_TOKEN", "")
        socket_name = os.environ.pop("NAILONGPET_CONTROL_SOCKET", "")
        self.socket_path = Path(socket_name) if socket_name else None
        state_name = os.environ.pop("NAILONGPET_CONTROL_STATE", "")
        self.state_path = Path(state_name) if state_name else None
        self.server = None
        self.socket_identity = None
        if not self.token and not socket_name and not state_name:
            print("[NailongPet] 后台控制未启用（进程环境缺少控制参数）", file=sys.stderr, flush=True)
            return
        if (not self.token or not self.socket_path or not self.state_path or os.name == "nt"
                or self.socket_path != control_socket() or self.state_path != state_file()):
            raise RuntimeError("后台控制参数无效")
        self.timer = QTimer(app)
        self.timer.timeout.connect(self._poll)
        self.timer.start(50)
        self.heal_timer = QTimer(app)
        self.heal_timer.timeout.connect(self._heal_socket)
        self.heal_timer.start(3000)
        self.app = app
        app.aboutToQuit.connect(self.close)
        # 同步绑定：bind 不依赖事件循环。此前用 singleShot(0) 延后执行，
        # 实测个别环境下单次触发定时器不回调，控制通道永远建不起来。
        self._listen()
        BackgroundControl._instance = self

    def _heal_socket(self):
        """控制 socket 运行期间被外部误删时自动重新绑定，避免双击被误判为启动失败。"""
        if self.server is None or self.socket_path is None:
            return
        try:
            info = self.socket_path.lstat()
        except OSError:
            info = None
        if info is not None and stat.S_ISSOCK(info.st_mode) \
                and (info.st_dev, info.st_ino) == (self.socket_identity or (None, None)):
            return
        try:
            if info is not None and not stat.S_ISSOCK(info.st_mode):
                return  # 路径被非 socket 文件占用，保守不动
            self.server.close()
        except OSError:
            pass
        self._listen(exits_on_error=False)

    def _listen(self, exits_on_error: bool = True):
        try:
            self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.server.bind(str(self.socket_path))
            info = self.socket_path.lstat()
            self.socket_identity = (info.st_dev, info.st_ino)
            os.chmod(self.socket_path, 0o600)
            self.server.listen(8)
            self.server.setblocking(False)
            print(f"[NailongPet] 后台控制已监听：{self.socket_path}", file=sys.stderr, flush=True)
        except OSError as exc:
            print(f"[NailongPet] 后台控制启动失败：{exc}", file=sys.stderr, flush=True)
            self.close()
            if exits_on_error:
                self.app.exit(1)
            else:
                self.server = None  # 交给 heal_timer 下一轮重试

    def _poll(self):
        if self.server is None:
            return
        for _ in range(8):
            try:
                client, _ = self.server.accept()
            except BlockingIOError:
                break
            except OSError:
                return
            with client:
                client.settimeout(0.1)
                try:
                    request = json.loads(client.recv(1024).decode("utf-8"))
                    supplied = request.get("token") if isinstance(request, dict) else None
                    valid = isinstance(supplied, str) and secrets.compare_digest(
                        supplied.encode("utf-8"), self.token.encode("utf-8"))
                    command = request.get("command") if valid else None
                    if command in ("ping", "stop"):
                        client.sendall(b"ok\n")
                        if command == "stop":
                            self.app.quit()
                    else:
                        client.sendall(b"denied\n")
                except (OSError, ValueError, UnicodeError, TypeError):
                    pass

    def close(self):
        if self.server is not None:
            self.server.close()
            self.server = None
        if self.socket_identity is not None:
            try:
                info = self.socket_path.lstat()
                if stat.S_ISSOCK(info.st_mode) and (info.st_dev, info.st_ino) == self.socket_identity:
                    self.socket_path.unlink()
            except OSError:
                pass
            self.socket_identity = None
        if self.state_path is not None:
            try:
                record = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(record, dict) and record.get("token_digest") == _token_digest(self.token):
                    self.state_path.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass


def _control_request(record: dict, command: str) -> bool:
    if os.name == "nt":
        return False
    path = Path(str(record.get("socket", "")))
    token = record.get("token")
    if (not path.is_absolute() or path != control_socket() or not isinstance(token, str)
            or not token or not token.isascii() or record.get("project") != str(ROOT)
            or record.get("token_digest") != _token_digest(token)):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(str(path))
            client.sendall((json.dumps({"token": token, "command": command}) + "\n").encode("utf-8"))
            return client.recv(32).strip() == b"ok"
    except (OSError, ValueError):
        return False


def _running_record() -> dict | None:
    record = _read_state()
    return record if record and _control_request(record, "ping") else None


def _remove_stale_socket() -> None:
    path = control_socket()
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise OSError("后台控制路径不是本用户的 socket，拒绝删除")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1.0)
            client.connect(str(path))
    except ConnectionRefusedError:
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise OSError("后台控制 socket 已变化，拒绝删除")
        path.unlink()
        return
    except OSError as exc:
        raise OSError("无法确认后台控制 socket 是否仍在使用") from exc
    raise OSError("后台控制 socket 仍在使用，拒绝删除")


def _acquire_start_lock(blocking: bool = False):
    if os.name == "nt" or fcntl is None:
        raise RuntimeError("Windows 后台锁未验证")
    handle = open(state_dir() / LOCK_NAME, "a+b")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
    except (BlockingIOError, OSError):
        handle.close()
        return None
    return handle


def _release_start_lock(handle) -> None:
    if handle is None:
        return
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _status() -> int:
    record = _running_record()
    if record:
        print(f"[NailongPet] 正在运行（PID {record.get('pid', '?')}）。")
        print(f"[NailongPet] 日志：{log_file()}")
    else:
        print("[NailongPet] 未运行。")
    return 0


def _stop() -> int:
    record = _read_state()
    if not record:
        print("[NailongPet] 没有可安全停止的奶龙实例。")
        return 0
    if not _control_request(record, "stop"):
        print("[NailongPet] 实例未响应安全停止请求，未发送任何进程信号。")
        return 1
    for _ in range(50):
        if not state_file().exists() and not control_socket().exists():
            print("[NailongPet] 已安全停止。")
            return 0
        time.sleep(0.1)
    print("[NailongPet] 已发送停止请求，但实例仍在退出；未强制终止进程。")
    return 1


def main() -> int:
    _prefer_project_python()
    parser = argparse.ArgumentParser(description="启动奶龙桌宠统一入口")
    parser.add_argument("--install-deps", action="store_true", help="将依赖安装到当前 Python 环境")
    parser.add_argument("--foreground", action="store_true", help="在当前终端运行")
    parser.add_argument("--stop", action="store_true", help="请求停止此项目已运行的桌宠")
    parser.add_argument("--status", action="store_true", help="检查此项目桌宠状态")
    parser.add_argument("--canvas-url", help="Canvas 服务地址")
    parser.add_argument("--no-bootstrap", action="store_true", help="缺少依赖时不自动创建 .venv")
    options, app_args = parser.parse_known_args()
    if IS_WINDOWS and (options.stop or options.status):
        print("[NailongPet] Windows 后台状态和停止功能尚未验证，已拒绝操作。")
        return 1
    if options.stop:
        return _stop()
    if options.status:
        return _status()
    if options.install_deps:
        if not REQUIREMENTS.is_file():
            print(f"[NailongPet] 找不到依赖清单：{REQUIREMENTS}")
            return 1
        if subprocess.call([sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS)]):
            return 1
    ok, problems = dependencies_ok()
    if not ok:
        optional = ("pypdf:", "python-docx:", "python-pptx:")
        required_missing = any(not issue.startswith(optional) for issue in problems)
        if required_missing and not options.no_bootstrap:
            python = _bootstrap_project_runtime()
            if python is not None and Path(sys.executable).resolve() != python.resolve():
                _exec_python(python)
            ok, problems = dependencies_ok()
            required_missing = any(not issue.startswith(optional) for issue in problems)
        if required_missing:
            print("[NailongPet] 当前 Python 的依赖不可用：\n  " + "\n  ".join(problems))
            print("请运行以下命令安装后重试：\n  " + shlex.join([
                sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS)
            ]))
            return 1
        print("[NailongPet] 文档解析功能受限，继续启动。")

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    if options.canvas_url:
        env["CANVAS_BASE_URL"] = options.canvas_url
    elif not env.get("CANVAS_BASE_URL", "").strip() and env.get("CANVAS_BASE", "").strip():
        env["CANVAS_BASE_URL"] = env["CANVAS_BASE"].strip()
    cmd = [sys.executable, "-m", "nailongpet.app", *app_args]
    # Windows 的进程控制尚未实现，默认进入前台模式，避免双击启动时直接退出。
    if options.foreground or IS_WINDOWS or "--selftest" in app_args:
        try:
            return subprocess.call(cmd, cwd=str(ROOT), env=env)
        except OSError as exc:
            print(f"[NailongPet] 启动失败：{exc}")
            return 1

    try:
        lock_handle = _acquire_start_lock()
    except RuntimeError as exc:
        print(f"[NailongPet] {exc}，已拒绝后台操作。")
        return 1
    if lock_handle is None:
        record = _running_record()
        if record:
            print(f"[NailongPet] 已在后台运行（PID {record.get('pid', '?')}）。")
            return 0
        print("[NailongPet] 另一个启动操作正在进行，请稍后重试。")
        return 1
    process = None
    try:
        record = _running_record()
        if record:
            print(f"[NailongPet] 已在后台运行（PID {record.get('pid', '?')}）。")
            return 0
        old = _read_state()
        if old:
            try:
                pid = int(old["pid"])
                if pid > 0:
                    os.kill(pid, 0)
                    print("[NailongPet] 上次实例的 PID 仍存在但无法验证，请人工确认后再启动。")
                    return 1
            except ProcessLookupError:
                pass
            except (KeyError, ValueError, TypeError, PermissionError, OverflowError):
                print("[NailongPet] 上次实例状态无法安全确认，请人工检查状态目录。")
                return 1
        _remove_stale_socket()
        token = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
        env.update(NAILONGPET_CONTROL_TOKEN=token, NAILONGPET_CONTROL_SOCKET=str(control_socket()),
                   NAILONGPET_CONTROL_STATE=str(state_file()))
        log = log_file()
        if log.exists() and log.stat().st_size > 2_000_000:
            log.write_text("", encoding="utf-8")
        with log.open("ab", buffering=0) as handle:
            process = subprocess.Popen(cmd, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                                       stdout=handle, stderr=handle, close_fds=True)
        metadata = {"pid": process.pid, "project": str(ROOT), "socket": str(control_socket()),
                    "token": token, "token_digest": _token_digest(token), "created": time.time()}
        _atomic_write(state_file(), metadata)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if _control_request(metadata, "ping"):
                print(f"[NailongPet] 已在后台启动（PID {process.pid}）。")
                print(f"[NailongPet] 日志：{log}")
                return 0
            if process.poll() is not None:
                state_file().unlink(missing_ok=True)
                print(f"[NailongPet] 后台启动失败（退出码 {process.returncode}），日志：{log}")
                return 1
            time.sleep(0.1)
        if process.poll() is None:
            # 进程还活着，只是首次冷启动较慢（例如加载 PyQtWebEngine），
            # 稍后窗口会自行出现；按成功返回，避免启动器误弹"打开失败"。
            print(f"[NailongPet] 已在后台启动（PID {process.pid}，较慢）。")
            print(f"[NailongPet] 日志：{log}")
            return 0
        print(f"[NailongPet] 后台启动失败（退出码 {process.returncode}），日志：{log}")
        return 1
    except OSError as exc:
        print(f"[NailongPet] 启动失败：{exc}")
        return 1
    finally:
        _release_start_lock(lock_handle)


if __name__ == "__main__":
    raise SystemExit(main())
