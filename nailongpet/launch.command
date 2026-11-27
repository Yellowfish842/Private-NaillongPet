#!/bin/sh
# macOS 双击启动统一入口。
cd "$(dirname "$0")" || exit 1

if [ -n "${PYTHON:-}" ]; then
    PYTHON_BIN="$PYTHON"
elif [ -x ".venv/bin/python" ]; then
    PYTHON_BIN="$PWD/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
else
    echo "[NailongPet] 找不到 Python 3。请先安装 Python 3，或设置 PYTHON 指定解释器。" >&2
    exit 1
fi

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "[NailongPet] Python 不可执行：$PYTHON_BIN" >&2
    exit 1
fi

exec "$PYTHON_BIN" launch.py "$@"
