#!/bin/sh
# macOS 双击启动统一入口。
cd "$(dirname "$0")" || exit 1
exec python3 launch.py "$@"
