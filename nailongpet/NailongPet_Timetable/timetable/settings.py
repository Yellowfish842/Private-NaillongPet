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
        return None, f"settings.term_start「{text}」不是 YYYY-MM-DD，已忽略"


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
    def load(cls, path: Path) -> Settings:
        settings = cls()
        path = Path(path)
        if not path.exists():
            return settings

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            settings.warnings.append(f"settings.json 读不出来（{exc}），已使用默认值")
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
