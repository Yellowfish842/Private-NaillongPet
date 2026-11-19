#!/usr/bin/env python3
"""NailongPet 跨平台启动器。

Mac（双击）:      launch.command
Windows（双击）:  launch.bat
命令行:           python3 launch.py   /   python launch.py

首次运行会在本目录创建 .venv 并安装依赖，之后直接启动。
默认启动奶龙统一入口（课表 / 作业 / 资料 / 对话）；加 --base 只启动基础桌宠。
默认脱离终端在后台运行；--foreground 留在前台，--stop 停止后台实例。
其余参数会原样传给程序，例如 --selftest。
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import venv
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - old or redirected streams
        pass

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
VENV_DIR = HERE / ".venv"
FALLBACK_DEPS = (
    "PyQt5==5.15.11",
    "pypdf>=6.0",
    "python-docx>=1.2",
    "python-pptx>=1.0",
    "requests>=2.31",
)

HELP = """NailongPet 启动器

用法:
  python3 launch.py             后台启动奶龙（课表 / 作业 / 资料 / 对话）
  python3 launch.py --base      只启动基础桌宠
  python3 launch.py --foreground  前台运行（调试时查看输出）
  python3 launch.py --stop      停止后台运行的奶龙
  python3 launch.py --selftest  启动并自检后自动退出
  python3 launch.py --help      显示本帮助

Mac 双击 launch.command，Windows 双击 launch.bat 即可（默认后台运行）。
首次运行会自动创建 .venv 并安装 PyQt5 等依赖。
"""


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def run_quiet(cmd: list[str]) -> bool:
    try:
        return subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode == 0
    except OSError:
        return False


def state_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        path = Path(base) / "NailongPet"
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "NailongPet"
    else:
        path = Path.home() / ".local" / "state" / "NailongPet"
    path.mkdir(parents=True, exist_ok=True)
    return path


def pid_file() -> Path:
    return state_dir() / "nailongpet.pid"


def log_file() -> Path:
    return state_dir() / "nailongpet.log"


def read_pid() -> int | None:
    try:
        raw = pid_file().read_text(encoding="ascii").strip()
        return int(raw) if raw else None
    except (OSError, ValueError):
        return None


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            process_query_limited_information, False, pid
        )
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def looks_like_ours(pid: int) -> bool:
    if os.name == "nt":
        return True
    try:
        out = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
            check=False,
        ).stdout
        return "nailongpet" in out.lower()
    except Exception:  # noqa: BLE001 - a failed probe must not kill the PID file
        return True


def running_pid() -> int | None:
    pid = read_pid()
    if pid is None:
        return None
    if pid_alive(pid) and looks_like_ours(pid):
        return pid
    try:
        pid_file().unlink()
    except OSError:
        pass
    return None


def log_tail(lines: int = 15) -> str:
    try:
        text = log_file().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def ensure_venv() -> Path | None:
    py = venv_python()
    if py.is_file() and run_quiet([str(py), "-c", "import sys"]):
        return py

    print("[NailongPet] 首次运行：正在创建虚拟环境 .venv ...")
    try:
        venv.EnvBuilder(with_pip=True, clear=False).create(str(VENV_DIR))
    except Exception as exc:  # noqa: BLE001 - show the real reason to the user
        print(f"[NailongPet] 创建虚拟环境失败：{exc}")
        print("[NailongPet] 请确认已安装 Python 3.10+，并且 python3 -m venv 可用。")
        return None

    if not run_quiet([str(py), "-c", "import sys"]):
        print(f"[NailongPet] 虚拟环境不可用：{py}")
        return None
    return py


def deps_ok(py: Path) -> bool:
    return run_quiet(
        [str(py), "-c", "import PyQt5.QtWidgets, pypdf, docx, pptx, requests"]
    )


def install_deps(py: Path) -> bool:
    requirements = HERE / "NailongPet_Materials" / "requirements.txt"
    if requirements.is_file():
        cmd = [
            str(py), "-m", "pip", "install", "--disable-pip-version-check",
            "-r", str(requirements),
        ]
    else:
        cmd = [
            str(py), "-m", "pip", "install", "--disable-pip-version-check",
            *FALLBACK_DEPS,
        ]

    print("[NailongPet] 首次运行：正在安装依赖（需要联网，请稍候）...")
    print(f"[NailongPet] {' '.join(cmd)}")
    code = subprocess.call(cmd)
    if code != 0:
        print("[NailongPet] 依赖安装失败。")
        print("[NailongPet] 如果卡在 PyQt5，请换用 Python 3.12 / 3.13 再试。")
        print("[NailongPet] 也可以手动执行上面的 pip 命令查看详细报错。")
        return False
    return True


def build_command(base_only: bool, app_args: list[str]) -> tuple[Path, list[str]] | None:
    if not base_only:
        if (REPO_ROOT / "nailongpet" / "app.py").is_file():
            return REPO_ROOT, ["-m", "nailongpet.app", *app_args]
        if (HERE / "app.py").is_file():
            return HERE, ["-m", "app", *app_args]

    if (REPO_ROOT / "nailongpet" / "desktop" / "main.py").is_file():
        return REPO_ROOT, ["-m", "nailongpet.desktop.main", *app_args]

    # 如果只拷贝了 nailongpet 这一层目录，按顶层包方式启动。
    if (HERE / "desktop" / "main.py").is_file():
        return HERE, ["-m", "desktop.main", *app_args]

    return None


def start_background(
    py: Path, cwd: Path, cmd: list[str], env: dict[str, str]
) -> int:
    pid = running_pid()
    if pid is not None:
        print(f"[NailongPet] 奶龙已经在后台运行（PID {pid}）。")
        print(f"[NailongPet] 日志：{log_file()}")
        return 0

    log = log_file()
    try:
        if log.exists() and log.stat().st_size > 2_000_000:
            log.write_text("", encoding="utf-8")
        exe = py
        kwargs = {
            "cwd": str(cwd),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            pythonw = py.with_name("pythonw.exe")
            if pythonw.is_file():
                exe = pythonw
            kwargs["creationflags"] = (
                getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
        else:
            kwargs["start_new_session"] = True

        with open(log, "ab", buffering=0) as handle:
            proc = subprocess.Popen(
                [str(exe), *cmd],
                stdout=handle,
                stderr=handle,
                **kwargs,
            )
    except OSError as exc:
        print(f"[NailongPet] 后台启动失败：{exc}")
        return 1

    try:
        pid_file().write_text(str(proc.pid), encoding="ascii")
    except OSError:
        pass

    # 给 Qt 一个很短的启动窗口；立刻崩掉时还能在终端/提示框里看到原因。
    time.sleep(0.8)
    code = proc.poll()
    if code is not None:
        try:
            pid_file().unlink()
        except OSError:
            pass
        print(f"[NailongPet] 后台启动失败（退出码 {code}）。")
        detail = log_tail()
        if detail:
            print("[NailongPet] 最近日志：")
            print(detail)
        return 1

    print(f"[NailongPet] 已在后台启动（PID {proc.pid}）。")
    print(f"[NailongPet] 日志：{log}")
    return 0


def stop_background() -> int:
    pid = read_pid()
    if pid is None or not pid_alive(pid) or not looks_like_ours(pid):
        try:
            pid_file().unlink()
        except OSError:
            pass
        print("[NailongPet] 没有正在后台运行的奶龙。")
        return 0

    print(f"[NailongPet] 正在停止奶龙（PID {pid}）...")
    try:
        if os.name == "nt":
            subprocess.call(
                ["taskkill", "/PID", str(pid), "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError as exc:
        print(f"[NailongPet] 停止失败：{exc}")
        return 1

    for _ in range(30):
        if not pid_alive(pid):
            break
        time.sleep(0.1)
    else:
        if os.name != "nt":
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    try:
        pid_file().unlink()
    except OSError:
        pass
    print("[NailongPet] 已停止。")
    return 0


def main() -> int:
    raw = sys.argv[1:]
    if "-h" in raw or "--help" in raw:
        print(HELP)
        return 0
    if "--stop" in raw:
        return stop_background()

    foreground = "--foreground" in raw or "--selftest" in raw
    if "--background" in raw or "--detach" in raw:
        foreground = False
    background = not foreground
    base_only = "--base" in raw
    app_args = [
        a for a in raw
        if a not in {"--base", "--background", "--detach", "--foreground"}
    ]

    py = ensure_venv()
    if py is None:
        return 1

    if not deps_ok(py):
        if not install_deps(py):
            return 1
        if not deps_ok(py):
            print("[NailongPet] 依赖已安装但仍无法导入，请检查 Python 版本与架构。")
            return 1

    target = build_command(base_only, app_args)
    if target is None:
        print("[NailongPet] 找不到可用入口：desktop/main.py 不存在。")
        return 1
    cwd, cmd = target

    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env.setdefault("PYTHONUTF8", "1")

    if background:
        return start_background(py, cwd, cmd, env)

    print(f"[NailongPet] 启动：{' '.join(cmd)}")
    print(f"[NailongPet] 目录：{cwd}")

    try:
        return subprocess.call([str(py), *cmd], cwd=str(cwd), env=env)
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        print(f"[NailongPet] 启动失败：{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
