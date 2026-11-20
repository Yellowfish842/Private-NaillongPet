#!/bin/sh
set -e
PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

if [ -n "${PYTHON:-}" ]; then
  PYTHON_BIN="$PYTHON"
else
  PYTHON_BIN=""
  for candidate in \
    /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 \
    "$(command -v python3 2>/dev/null || true)"; do
    [ -n "$candidate" ] && [ -x "$candidate" ] || continue
    if "$candidate" -c 'import PyQt5.QtWidgets, PyQt5.QtWebEngineWidgets, requests' >/dev/null 2>&1; then
      PYTHON_BIN="$candidate"
      break
    fi
  done
fi

if [ -z "$PYTHON_BIN" ] || [ ! -x "$PYTHON_BIN" ]; then
  osascript -e 'display dialog "找不到包含 PyQt5、QtWebEngine 和 requests 的 Python。可设置 PYTHON 指定解释器。" with title "奶龙启动失败" buttons {"好"} default button "好"'
  exit 1
fi
exec "$PYTHON_BIN" "$PROJECT_DIR/nailongpet/launch.py" "$@"
