#!/bin/bash
# 只读体检：为什么你的 CapsLock 中英切换靠不住（不修改任何设置）
set -u

hr() { printf '\n\033[1;36m== %s ==\033[0m\n' "$1"; }

hr "macOS 版本"
sw_vers

hr "已启用的输入源（AppleEnabledInputSources）"
defaults read com.apple.HIToolbox AppleEnabledInputSources 2>/dev/null \
  || echo "(读取失败)"

hr "修饰键映射检查（CapsLock 若被映射为 No Action，系统 gate 永远不会触发）"
found=0
domains="$(defaults -currentHost domains 2>/dev/null || true)"
for dom in $(echo "$domains" | tr ',' '\n' | tr -d ' ' | grep modifiermapping || true); do
  echo "发现自定义修饰键映射: $dom"
  defaults -currentHost read "$dom" 2>/dev/null || true
  found=1
done
if [ "$found" = 0 ]; then
  echo "(未发现自定义修饰键映射 —— 正常。请再目视确认："
  echo " 系统设置 → 键盘 → 键盘快捷键 → 修饰键：CapsLock 应为「大写锁定」)"
fi

hr "CapsLock→ABC 开关状态（间接证据）"
echo "系统设置 → 键盘 → 输入法 → 编辑 → 「使用大写锁定键切换到 ABC 并切换回来」"
echo "（该开关无法从命令行直接读取；若开启后短按仍时灵时不灵，即为 macOS 26 已知"
echo "  系统层失灵 —— 这正是必须用 Karabiner 绕过 gate 的原因）"

hr "克星工具链安装状态"
for app in "/Applications/Karabiner-Elements.app" "/Applications/Karabiner-EventViewer.app" "/Applications/Hammerspoon.app"; do
  if [ -d "$app" ]; then echo "已安装: $app"; else echo "未安装: $app"; fi
done
command -v im-select >/dev/null 2>&1 && echo "已安装: im-select" || echo "未安装: im-select（非必需，本方案用 im_toggle.py）"

hr "Karabiner 虚拟驱动状态（装好后这里应显示 karabiner_grabber / karabiner_console_user_server）"
pgrep -fl karabiner || echo "(Karabiner 未运行)"

hr "奶龙兜底日志尾部（旧方案的行为证据）"
LOG="$HOME/Library/Application Support/NailongPet/capslock_fallback.log"
if [ -f "$LOG" ]; then tail -15 "$LOG"; else echo "(无日志)"; fi

hr "结论"
echo "1. 若「使用大写锁定键切换」已开启但仍时灵时不灵 → 系统 gate 不可信，装克星方案。"
echo "2. 若该开关从未打开 → 先打开试试；但 macOS 26 上 gate 仍可能间歇失灵，克星方案同样适用。"
