#!/bin/bash
# 奶龙桌宠终端/双击启动入口（与 奶龙桌宠.app 内置启动器逻辑一致）。
#   1) 查找带 PyQt5/QtWebEngine/requests 的 Python 解释器；
#   2) 调用 nailongpet/launch.py 后台模式（自管日志与 ping/stop）。
# 诊断：每次尝试写入 ~/Library/Application Support/NailongPet/launcher.log，
# 失败弹窗会提示日志位置，方便排查。

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"

LOG_DIR="$HOME/Library/Application Support/NailongPet"
LOG_FILE="$LOG_DIR/launcher.log"
mkdir -p "$LOG_DIR" 2>/dev/null
log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG_FILE" 2>/dev/null; }

log "===== .command 启动尝试 ====="

# 关键保险：若本脚本被放进 Rosetta（x86_64）环境运行，arm64 版 PyQt5 将
# 无法加载（dlopen 报 incompatible architecture），检测到即切回原生 arm64。
if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  log "检测到 Rosetta（x86_64）环境，切换为原生 arm64 重新执行。"
  exec /usr/bin/arch -arm64 /bin/bash "$0" "$@"
fi

# 让 command -v 也能覆盖 Homebrew 等常见位置
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"

PYTHON_BIN=""
if [ -n "$PYTHON" ]; then
  log "使用 PYTHON 环境变量指定的解释器：$PYTHON"
  PYTHON_BIN="$PYTHON"
else
  for candidate in \
    /Library/Frameworks/Python.framework/Versions/*/bin/python3 \
    /usr/local/bin/python3 \
    /opt/homebrew/bin/python3 \
    /usr/local/opt/python/bin/python3 \
    "$(command -v python3 2>/dev/null || true)"; do
    if [ -z "$candidate" ] || [ ! -x "$candidate" ]; then
      [ -n "$candidate" ] && log "跳过（不可执行）：$candidate"
      continue
    fi
    if "$candidate" -c 'import PyQt5.QtWidgets, PyQt5.QtWebEngineWidgets, requests' 2>>"$LOG_FILE" >/dev/null; then
      PYTHON_BIN="$candidate"
      log "解释器检查通过：$candidate"
      break
    else
      log "解释器检查失败（依赖缺失或导入报错，详见上一行）：$candidate"
    fi
  done
fi

if [ -z "$PYTHON_BIN" ] || [ ! -x "$PYTHON_BIN" ]; then
  log "全部候选失败，弹出错误对话框。"
  /usr/bin/osascript -e "display dialog \"找不到包含 PyQt5、QtWebEngine 和 requests 的 Python。\\n各候选解释器的检查结果已写入日志：\\n$LOG_FILE\" with title \"奶龙启动失败\" buttons {\"好\"} default button \"好\""
  exit 1
fi

log "调用 launch.py：$PYTHON_BIN $PROJECT_DIR/nailongpet/launch.py"
exec "$PYTHON_BIN" "$PROJECT_DIR/nailongpet/launch.py" "$@"
