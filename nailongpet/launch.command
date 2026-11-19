#!/bin/sh
# Mac 双击启动 NailongPet（也可以带参数运行：./launch.command --base）
cd "$(dirname "$0")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
    echo "[NailongPet] 未找到 python3。"
    echo "请先安装 Python 3：https://www.python.org/downloads/"
    printf "按回车键关闭窗口..."
    read -r _
    exit 1
fi

python3 launch.py "$@"
status=$?
if [ "$status" -ne 0 ]; then
    echo
    echo "[NailongPet] 启动失败（退出码 $status）。"
    printf "按回车键关闭窗口..."
    read -r _
fi
exit "$status"
