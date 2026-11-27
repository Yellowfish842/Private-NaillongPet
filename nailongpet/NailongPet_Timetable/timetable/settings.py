"""``data/settings.json``：学期、作息、界面偏好。

这个文件是给人手改的（改完面板下一次刷新就生效），所以读取时对任何
坏数据都只记一条 warning，绝不抛异常把面板带崩。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .model import DEFAULT_PERIODS

_TIME_RE = re.compile(r"^\s*(\d{1,2})\s*[:：]\s*(\d{1,2})\s*$")
DEFAULT_SOURCE = "auto"
SOURCE_CHOICES = ("auto", "local", "demo", "json", "ics", "canvas")


def _clean_time(text, fallback: str) -> str:
    match = _TIME_RE.match(str(text or ""))
    if not match:
        return fallback
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return fallback
    return "{0:02d}:{1:02d}".format(hour, minute)


def normalise_periods(raw) -> tuple[list[tuple[str, str]], list[str]]:
    """校验作息表；形状不对就整段退回默认，并说明原因。"""
    warnings: list[str] = []
    if not raw:
        return list(DEFAULT_PERIODS), warnings
    if not isinstance(raw, (list, tuple)):
        return list(DEFAULT_PERIODS), ["settings.periods 不是数组，已使用默认作息"]

    periods: list[tuple[str, str]] = []
    for index, item in enumerate(raw[:16]):
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            warnings.append("settings.periods 第 {0} 项格式不对，已跳过".format(index + 1))
            continue
        start = _clean_time(item[0], "")
        end = _clean_time(item[1], "")
        if not start or not end:
            warnings.append("settings.periods 第 {0} 项时间不合法，已跳过".format(index + 1))
            continue
        periods.append((start, end))

    if len(periods) < 4:
        warnings.append("settings.periods 少于 4 节，已使用默认作息")
        return list(DEFAULT_PERIODS), warnings
    return periods, warnings


def _parse_date(raw) -> tuple[date | None, str]:
    text = str(raw or "").strip()
    if not text:
        return None, ""
    try:
        return date.fromisoformat(text), ""
    except ValueError:
        return None, "settings.term_start「{0}」不是 YYYY-MM-DD，已忽略".format(text)


@dataclass
class Settings:
    term_name: str = ""
    term_start: date | None = None
    total_weeks: int = 20
    periods: list[tuple[str, str]] = field(default_factory=lambda: list(DEFAULT_PERIODS))
    show_weekend: bool = True
    preferred_source: str = DEFAULT_SOURCE
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "term_name": self.term_name,
            "term_start": self.term_start.isoformat() if self.term_start else "",
            "total_weeks": int(self.total_weeks),
            "periods": [list(p) for p in self.periods],
            "show_weekend": bool(self.show_weekend),
            "preferred_source": self.preferred_source,
        }

    @classmethod
    def load(cls, path: Path) -> "Settings":
        settings = cls()
        path = Path(path)
        if not path.exists():
            return settings

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            settings.warnings.append("settings.json 读不出来（{0}），已使用默认值".format(exc))
            return settings
        if not isinstance(raw, dict):
            settings.warnings.append("settings.json 不是对象，已使用默认值")
            return settings

        settings.term_name = str(raw.get("term_name") or "")
        settings.term_start, error = _parse_date(raw.get("term_start"))
        if error:
            settings.warnings.append(error)

        try:
            settings.total_weeks = max(1, min(60, int(raw.get("total_weeks") or 20)))
        except (TypeError, ValueError):
            settings.warnings.append("settings.total_weeks 不是整数，已用 20")

        settings.periods, period_warnings = normalise_periods(raw.get("periods"))
        settings.warnings.extend(period_warnings)

        value = raw.get("show_weekend", True)
        settings.show_weekend = bool(value)

        source = str(raw.get("preferred_source") or DEFAULT_SOURCE).strip().lower()
        settings.preferred_source = source if source in SOURCE_CHOICES else DEFAULT_SOURCE
        return settings

    def save(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.as_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return path
