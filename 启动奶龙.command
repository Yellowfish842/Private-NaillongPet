#!/bin/sh
set -u
PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  exec /usr/bin/arch -arm64 /bin/sh "$0" "$@"
fi

cd "$PROJECT_DIR/nailongpet" || exit 1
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

exec "$PYTHON_BIN" launch.py "$@"
