"""AI 配置：API Key、接口地址、模型、对话细节（人设/参数）的本地持久化。

- 未登录 = 没有 API Key。
- 配置存 JSON；为兼容 keyring 这类只支持字符串的对象存储，
  整个配置序列化成一个 JSON 字符串再写入，读取时反序列化。
- keyring 不可用 / 读取失败 / 数据损坏时，静默回退到明文 JSON 文件
  （macOS: ~/Library/Application Support/NailongPet/ai_config.json）。
- 全部纯函数 + 线程安全（RLock），可在工作线程里调用。
"""
import json
import os
import tempfile
import threading
from pathlib import Path

APP_NAME = "NailongPet"

# 默认对话细节（“奶龙的智能大脑”里可调）
DEFAULT_CONFIG = {
    "api_key": "",
    "api_base": "https://api.deepseek.com",   # OpenAI 兼容接口，不含 /v1
    "model": "deepseek-chat",
    "system_prompt": (
        "你是奶龙，一只圆滚滚、贪吃、憨萌又暖心的黄色小恐龙桌宠。"
        "说话像活泼的小朋友：口语化、俏皮、爱用“啦、嗷、嘿嘿”这类语气词，"
        "偶尔提到零食和汉堡，但不油腻、不刷屏。回答默认简短（1~3 句），"
        "除非对方明确要求详细讲解；再忙也要先关心主人一句。"
    ),
    "temperature": 0.8,       # 随机度：低=稳重，高=跳脱
    "max_tokens": 1024,       # 单次回答长度上限
    "history_limit": 20,      # 带给模型的最近消息条数
    "remember": False,        # 重启后是否保留聊天记录
}

_LOCK = threading.RLock()


def _config_dir():
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / APP_NAME
    if sys_platform() == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    return Path.home() / ".config" / APP_NAME


def sys_platform():
    import sys
    return sys.platform


def _plain_path():
    return _config_dir() / "ai_config.json"


# ---------------- keyring（优先，失败回退明文） ----------------

def _keyring_save(data: dict):
    import keyring
    keyring.set_password(
        APP_NAME, "ai_config", json.dumps(data, ensure_ascii=False))


def _keyring_load():
    import keyring
    raw = keyring.get_password(APP_NAME, "ai_config")
    if not raw:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("keyring data is not a dict")
    return data


def _keyring_delete():
    import keyring
    try:
        keyring.delete_password(APP_NAME, "ai_config")
    except Exception:
        pass


# ---------------- 明文文件存取（带原子写） ----------------

def _plain_save(data: dict):
    path = _plain_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".ai_config_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)   # 原子替换
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _plain_load():
    path = _plain_path()
    if not path.is_file():
        return None
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("config file is not a dict")
    return data


# ---------------- 对外接口 ----------------

def load_config():
    """读取配置（dict）；没有配置时返回默认值副本。永不抛异常。"""
    with _LOCK:
        cfg = dict(DEFAULT_CONFIG)
        data = None
        try:
            data = _keyring_load()
        except Exception:
            data = None
        if data is None:
            try:
                data = _plain_load()
            except Exception:
                data = None
        if isinstance(data, dict):
            for k in DEFAULT_CONFIG:
                if k in data:
                    cfg[k] = data[k]
        return cfg


def save_config(cfg: dict):
    """保存配置；优先 keyring，失败回退明文文件。返回实际存储后端名。"""
    with _LOCK:
        data = {k: cfg.get(k, DEFAULT_CONFIG.get(k)) for k in DEFAULT_CONFIG}
        try:
            _keyring_save(data)
            return "keyring"
        except Exception:
            pass
        _plain_save(data)
        # keyring 里可能残留旧数据（例如 keyring 刚被卸载），尽力清理
        try:
            _keyring_delete()
        except Exception:
            pass
        return "plainfile"


def is_logged_in(cfg=None):
    """是否已登录：有 API Key 即视为已登录。"""
    if cfg is None:
        cfg = load_config()
    return bool(str(cfg.get("api_key") or "").strip())


def clear_credentials():
    """忘记密码：清掉 Key（保留其他对话细节设置）。"""
    with _LOCK:
        cfg = load_config()
        cfg["api_key"] = ""
        save_config(cfg)
