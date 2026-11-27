#!/bin/sh
# 奶龙桌宠终端/双击启动入口（跨平台统一转发）。
# macOS：先做 Rosetta 保险再转发 nailongpet/launch.command（统一查找
# .venv/系统 Python 并调 launch.py）；Windows/Linux：无 sysctl 自动跳过
# 保险，直接转发。
set -u
PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"

# Rosetta 保险（仅 macOS 生效）：脚本被放进 x86_64 环境运行时，arm64 版
# PyQt5 无法加载（dlopen 报 incompatible architecture），检测到即切回
# 原生 arm64 重新执行本脚本。
if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  exec /usr/bin/arch -arm64 /bin/sh "$0" "$@"
fi

exec "$PROJECT_DIR/nailongpet/launch.command" "$@"
