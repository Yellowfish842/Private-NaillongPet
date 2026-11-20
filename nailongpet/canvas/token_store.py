import json
import os
from pathlib import Path

APP_DIR = ".nailongpet"
FILE_NAME = "config.json"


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


def get_base():
    value = load().get("base_url") or ""
    return str(value).strip()


def get_ignore_rules():
    """可选配置 "ignore"：不想被催的作业，写法 "课程码:标题关键字" 或 "标题关键字"。"""
    rules = []
    for item in load().get("ignore") or []:
        text = str(item).strip().lower()
        if text:
            rules.append(text)
    return rules


def mask(token):
    if not token:
        return "(empty)"
    if len(token) <= 12:
        return "{0} (length {1})".format(token, len(token))
    return "{0}...{1} (length {2})".format(token[:4], token[-4:], len(token))


def describe():
    path = config_path()
    token = get_token()
    base = get_base()

    if not token:
        return "no token configured (config file: {0})".format(path)
    if not base:
        base = "(not set)"
    return "configured {0}  base={1}  file: {2}".format(mask(token), base, path)
