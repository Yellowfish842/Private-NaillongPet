"""``data/settings.json``：学期和界面偏好。

这个文件是给人手改的（改完面板下一次刷新就生效），所以读取时对任何
坏数据都只记一条 warning，绝不抛异常把面板带崩。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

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
    show_weekend: bool = True
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "term_name": self.term_name,
            "term_start": self.term_start.isoformat() if self.term_start else "",
            "total_weeks": int(self.total_weeks),
            "show_weekend": bool(self.show_weekend),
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

        value = raw.get("show_weekend", True)
        settings.show_weekend = bool(value)

        return settings

    def save(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.as_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return path
