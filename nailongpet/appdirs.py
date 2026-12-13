"""运行期产物的落地位置。

日志、Canvas 缓存这类东西一律落在用户目录下的 `.nailongpet/`，不落在
仓库里——按 cwd 拼相对路径会让「在仓库根跑一次测试」就在工作区留下
未追踪文件，而 .gitignore 只能捂住，捂不住产物本身。

配置 `~/.nailongpet/config.json` 已经按这个目录走了（canvas/token_store.py），
这里把日志和缓存收进同一个目录，避免两套约定。
"""
from __future__ import annotations

import os
from pathlib import Path

APP_DIR = ".nailongpet"


def app_dir() -> Path:
    override = os.environ.get("NAILONGPET_HOME", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / APP_DIR


def app_path(*parts) -> Path:
    """`app_path("logs")` → `~/.nailongpet/logs`，父目录顺手建好。"""
    path = app_dir().joinpath(*parts)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path
