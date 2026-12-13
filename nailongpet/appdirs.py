"""运行期产物的落地位置。

日志、Canvas 缓存、资料库这类东西一律落在用户目录下的 `.nailongpet/`，
不落在仓库里——按 cwd 拼相对路径会让「在仓库根跑一次测试」就在工作区留下
未追踪文件，而 .gitignore 只能捂住，捂不住产物本身。

配置 `~/.nailongpet/config.json` 已经按这个目录走了（canvas/token_store.py），
这里把日志、缓存、资料库收进同一个目录，避免两套约定。
"""
from __future__ import annotations

import os
import shutil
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


def adopt_legacy(legacy: Path | str, name: str) -> Path:
    """把仓库里的旧数据目录**拷**进 library，只拷一次。

    历史上资料库和课表数据写在仓库内（`NailongPet_Materials/data`、
    `NailongPet_Timetable/data`），直接改默认值会让人以为资料丢了。
    所以：旧目录还在、新位置还没有内容，就先整棵树复制过去。

    只拷不删——删是不可逆的，旧目录留给用户自己决定什么时候清；marker
    保证下次启动不再重复拷贝，也避免把用户后来删掉的条目又搬回来。
    """
    dest = app_dir() / "library" / name
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError:
        return dest
    marker = app_dir() / ("library.%s.adopted" % name)
    if marker.exists():
        return dest
    legacy = Path(legacy)
    try:
        if legacy.is_dir() and any(legacy.iterdir()):
            shutil.copytree(legacy, dest, dirs_exist_ok=True)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(legacy), encoding="utf-8")
    except OSError:
        return dest
    return dest
