import json
import os
from pathlib import Path

APP_DIR = ".nailongpet"
FILE_NAME = "config.json"
DEFAULT_BASE_URL = "https://canvas.westlake.edu.cn"


def config_path():
    override = os.environ.get("NAILONGPET_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.home() / APP_DIR / FILE_NAME


def load():
    path = config_path()
    if not path.exists():
        return {}

    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (json.JSONDecodeError, OSError):
        return {}

    if isinstance(data, dict):
        return data
    return {}


def save(**fields):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    data = load()
    data.update(fields)
    text = json.dumps(data, indent=2, ensure_ascii=False)
    path.write_text(text, encoding="utf-8")


    try:
        os.chmod(path, 0o600)
    except OSError:
        pass

    return path


def clear():
    path = config_path()
    if path.exists():
        path.unlink()
        return True
    return False


def get_token():
    value = load().get("token") or ""
    return str(value).strip()


def get_base(default=""):
    value = load().get("base_url") or ""
    return str(value).strip() or str(default or "").strip()


def get_ignore_rules():
    """可选配置 "ignore"：不想被催的作业，写法 "课程码:标题关键字" 或 "标题关键字"。"""
    rules = []
    for item in load().get("ignore") or []:
        text = str(item).strip().lower()
        if text:
            rules.append(text)
    return rules
