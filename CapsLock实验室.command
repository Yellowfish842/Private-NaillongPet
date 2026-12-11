#!/bin/sh
# CapsLock 实验室：测「你的机器上系统 gate 裸行为」，纯只读不写输入源。
set -u
DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$DIR" || exit 1
if [ -x "nailongpet/.venv/bin/python" ]; then
  PY="nailongpet/.venv/bin/python"
else
  PY="python3"
fi
exec "$PY" tools/capslock_lab.py "$@"
