"""数据接口自动识别。

面板不该要求用户先做一堆配置。启动时按固定顺序把可能的接口都探一遍：

======  ==========================================  ==========================
优先级  接口                                        判定方式
======  ==========================================  ==========================
1       本地数据库 ``data/timetable.db``             库里有课节
2       JSON 课表 ``timetable.json``                能在几个候选目录里找到
3       iCalendar ``*.ics``                          能在候选目录里找到
4       Canvas LMS                                   配置了 base_url + token
5       演示数据                                      永远可用（最后的兜底）
======  ==========================================  ==========================

探测本身**不联网**：Canvas 只看配置在不在，真正的拉取由用户点"同步"或
``service.sync_canvas()`` 触发。这样启动永远是秒开的。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

CONFIG_ENV = "NAILONGPET_CONFIG"
ICS_ENV = "NAILONGPET_TIMETABLE_ICS"
JSON_ENV = "NAILONGPET_TIMETABLE_JSON"
ROOTS_ENV = "NAILONGPET_TIMETABLE_ROOTS"   # 用 os.pathsep 分隔的额外/限定搜索目录

# 在用户目录（下载/桌面）里扫文件时，必须名字对得上，避免把无关日历当课表。
NAME_HINTS = ("课表", "课程表", "timetable", "schedule", "class", "calendar")

SKIP_DIRS = {"samples", "backup", "__pycache__", ".git", ".venv", "node_modules"}

LABELS = {
    "local": "本地数据库",
    "json": "JSON 课表",
    "ics": "iCalendar 文件",
    "canvas": "Canvas LMS",
    "ai": "AI 识别",
    "demo": "演示数据",
}


@dataclass
class SourceStatus:
    key: str
    label: str
    available: bool
    detail: str = ""
    path: str = ""
    priority: int = 99
    kind: str = "data"      # data / file / network / builtin

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "available": self.available,
            "detail": self.detail,
            "path": self.path,
            "priority": self.priority,
        }


def _is_candidate_name(name: str, strict: bool) -> bool:
    lowered = name.lower()
    if not strict:
        return True
    return any(hint in lowered for hint in NAME_HINTS)


def _scan(root: Path, suffixes: tuple[str, ...], strict: bool) -> list[Path]:
    found: list[Path] = []
    try:
        if not root.is_dir():
            return found
        for entry in root.iterdir():
            if not entry.is_file():
                continue
            if entry.suffix.lower() not in suffixes:
                continue
            if not _is_candidate_name(entry.name, strict):
                continue
            found.append(entry)
    except OSError:
        return found
    return found


def search_roots(package_dir: Path) -> list[tuple[Path, bool]]:
    """候选目录 + 是否要求文件名匹配关键词（用户目录要严格，项目目录不用）。

    设了 ``NAILONGPET_TIMETABLE_ROOTS`` 就只扫这些目录：测试和"课表固定在
    某个网盘文件夹"的场景都用它，避免把整台机器翻一遍。
    """
    package_dir = Path(package_dir)
    override = os.environ.get(ROOTS_ENV, "").strip()
    if override:
        roots = [(Path(chunk).expanduser(), False) for chunk in override.split(os.pathsep) if chunk]
        # 限定了搜索目录也仍然认本包 data/：用户把文件放进去就该被发现
        roots.append((package_dir / "data" / "imports", False))
        roots.append((package_dir / "data", False))
    else:
        roots = [
            (package_dir / "data" / "imports", False),
            (package_dir / "data", False),
            (package_dir, False),
            (package_dir.parent, False),
            (package_dir.parent.parent, False),
            (Path.cwd(), False),
            (Path.home() / "Downloads", True),
            (Path.home() / "Desktop", True),
        ]
    seen: set[str] = set()
    unique: list[tuple[Path, bool]] = []
    for root, strict in roots:
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen:
            continue
        seen.add(key)
        unique.append((root, strict))
    return unique


def find_ics_files(package_dir: Path) -> list[Path]:
    override = os.environ.get(ICS_ENV, "").strip()
    files: list[Path] = []
    if override:
        for chunk in override.split(os.pathsep):
            path = Path(chunk).expanduser()
            if path.is_file():
                files.append(path)
    for root, strict in search_roots(package_dir):
        files.extend(_scan(root, (".ics", ".ical"), strict))
    return _unique(files)


def find_json_files(package_dir: Path) -> list[Path]:
    override = os.environ.get(JSON_ENV, "").strip()
    files: list[Path] = []
    if override:
        for chunk in override.split(os.pathsep):
            path = Path(chunk).expanduser()
            if path.is_file():
                files.append(path)
    for root, strict in search_roots(package_dir):
        if any(part in SKIP_DIRS for part in root.parts[-1:]):
            continue
        for name in ("timetable.json", "courses.json", "课表.json"):
            candidate = root / name
            if candidate.is_file():
                files.append(candidate)
        files.extend(_scan(root, (".json",), True))
    return _unique(files)


def _unique(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    seen: set[str] = set()
    for path in paths:
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key in seen:
            continue
        seen.add(key)
        # 示例文件只是给人照着写，不参与自动识别
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        out.append(path)
    out.sort(key=lambda p: _mtime(p), reverse=True)   # 新文件优先
    return out


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def canvas_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV, "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".nailongpet" / "config.json"


def canvas_credentials() -> tuple[str, str, str]:
    """返回 (base_url, token, 来源说明)。环境变量优先，配置文件兜底。"""
    base = os.environ.get("CANVAS_BASE_URL", "").strip()
    token = os.environ.get("CANVAS_TOKEN", "").strip()
    origin = "环境变量"

    config_file = canvas_config_path()
    if config_file.is_file():
        try:
            data = json.loads(config_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict):
            base = base or str(data.get("base_url") or "").strip()
            token = token or str(data.get("token") or "").strip()
            if not token:
                origin = "环境变量"
            else:
                origin = "配置文件 " + config_file.name
    else:
        origin = "环境变量" if token else "未配置"

    return base, token, origin


def canvas_status() -> SourceStatus:
    base, token, origin = canvas_credentials()
    if base and token:
        return SourceStatus(
            "canvas", LABELS["canvas"], True,
            detail="{0} · {1}".format(origin, _short_base(base)),
            path=str(canvas_config_path()), priority=40, kind="network",
        )
    if token and not base:
        return SourceStatus(
            "canvas", LABELS["canvas"], False,
            detail="有 token 但没有 base_url，补上地址才能用", priority=40, kind="network",
        )
    return SourceStatus(
        "canvas", LABELS["canvas"], False,
        detail="未配置（运行 python -m nailongpet.canvas.setup_token）",
        priority=40, kind="network",
    )


def _short_base(base: str) -> str:
    text = str(base or "")
    return text.replace("https://", "").replace("http://", "").rstrip("/")


def detect(package_dir: Path, db_path: Path | None = None, has_local: bool = False) -> list[SourceStatus]:
    """探测所有接口，返回固定顺序的列表（含不可用的，方便界面显示原因）。"""
    package_dir = Path(package_dir)
    statuses: list[SourceStatus] = []

    json_files = find_json_files(package_dir)
    if json_files:
        statuses.append(SourceStatus(
            "json", LABELS["json"], True,
            detail="找到 {0} 个文件".format(len(json_files)),
            path=str(json_files[0]), priority=10, kind="file",
        ))
    else:
        statuses.append(SourceStatus(
            "json", LABELS["json"], False,
            detail="把 timetable.json 放进 data/ 即可自动识别", priority=10, kind="file",
        ))

    ics_files = find_ics_files(package_dir)
    if ics_files:
        statuses.append(SourceStatus(
            "ics", LABELS["ics"], True,
            detail="找到 {0} 个文件".format(len(ics_files)),
            path=str(ics_files[0]), priority=20, kind="file",
        ))
    else:
        statuses.append(SourceStatus(
            "ics", LABELS["ics"], False,
            detail="把教务系统/WakeUp 导出的 .ics 放进 data/imports/", priority=20, kind="file",
        ))

    statuses.append(SourceStatus(
        "local", LABELS["local"], bool(has_local),
        detail=str(db_path) if has_local and db_path else "库里还没有课节",
        path=str(db_path or ""), priority=30, kind="data",
    ))

    statuses.append(canvas_status())

    statuses.append(SourceStatus(
        "demo", LABELS["demo"], True,
        detail="内置示例课表（10 门课 / 17 节课）", priority=90, kind="builtin",
    ))

    statuses.sort(key=lambda item: item.priority)
    return statuses


def pick_auto(statuses: list[SourceStatus]) -> str:
    """自动模式下的选择：有本地数据就用本地，否则按 JSON → ICS → Canvas → 演示。"""
    for key in ("local", "json", "ics", "canvas"):
        for status in statuses:
            if status.key == key and status.available:
                return key
    return "demo"
