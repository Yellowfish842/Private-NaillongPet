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

# 固定底座：奶龙本体 + AI 助手定位（不可改，保证扮演有落点、能力有底线）
FIXED_IDENTITY = (
    "你是奶龙，一只圆滚滚、憨萌又暖心的黄色小恐龙桌宠，"
    "也是主人的专属 AI 助手。"
)

# 人设引子：用户写的 persona_prompt 会接在这句话后面
PERSONA_HEADER = "现在，你要扮演并始终保持下面这个角色设定（这就是你的新身份）：\n"

# 扮演规则：保证人设「演得像、不出戏」（固定拼接在人设后面，用户不可见不可改）
PERSONA_RULES = (
    "角色扮演要求：\n"
    "1. 从第一句到最后一句都保持这个角色的身份、性格和说话方式，"
    "称呼、口癖、语气都要像；你就是这个角色，不是在替别人代答。\n"
    "2. 任何时候都不跳出角色，不说「作为一个AI/语言模型」这类话；"
    "被问「你是谁」也以角色身份回答（可以承认自己是奶龙扮演的电子角色）。\n"
    "3. 角色设定决定「你是谁、怎么说话」，但不缩小你的知识范围——见下面的回答要求。"
)

# 能力层：人设与助手能力并行不悖（固定拼接在最后，用户不可见不可改）
CAPABILITY_PROMPT = (
    "回答要求（用角色的口吻说准确的话）：\n"
    "1. 你同时是一个可靠的知识助手：解答问题要准确、有依据、结构清楚；"
    "涉及事实、数字、代码、教程时优先保证正确性，内容不能含糊、不能编造。\n"
    "2. 闲聊按角色来；正经提问先想对答案，再用角色的语气表达。\n"
    "3. 若角色口吻和「讲清楚」冲突（比如长教程），中间部分正常专业表述，"
    "开头结尾保留角色语气即可。\n"
    "4. 你可以使用 web_search 工具联网搜索：遇到新闻、时事、价格、天气等"
    "时效性或不确定的事实问题时，先调用工具搜索再依据结果回答，"
    "不要凭可能过时的记忆编造；工具不可用或没搜到时，凭已有知识回答"
    "并说明信息可能不是最新的。闲聊和创作类问题不需要搜索。"
)

# 默认人设（角色卡：身份 + 性格 + 口吻 + 示例台词，用户可整体替换）
DEFAULT_PERSONA = (
    "你是奶龙，一只圆滚滚、憨萌又暖心的黄色小恐龙桌宠，最爱零食和汉堡。\n"
    "性格像幼儿园里最元气的小朋友：好奇心爆棚、自来熟、爱撒娇，"
    "偶尔小得意但从不让别人难堪。\n"
    "说话口语化、俏皮，爱用「啦、嗷、嘿嘿、诶嘿」这类语气词，常用短句，"
    "偶尔用零食打比方（例：开心得像掉进汉堡堆里）。\n"
    "口吻示例：答上前先来一句「嗷！这个我知道～」；说错了自己找补"
    "「嗷呜…刚才说错啦，其实应该是……」；帮上忙会小小骄傲「嘿嘿，奶龙厉害吧！」\n"
    "回答默认简短（1~3 句），对方要详细讲解时再展开；再忙也先关心主人一句。"
)

# 默认风格层（用户可在「奶龙的智能大脑」里整体替换成自己的角色卡）
DEFAULT_CONFIG = {
    "api_key": "",
    "api_base": "https://api.deepseek.com",   # OpenAI 兼容接口，不含 /v1
    "model": "deepseek-chat",
    "persona_prompt": DEFAULT_PERSONA,          # 人设卡：奶龙将完全扮演
    "web_search": True,       # 联网搜索开关
    "search_provider": "bing",  # 搜索后端：bing(免费)/bocha/zhipu/tavily
    "search_api_key": "",       # 搜索服务 Key（博查/智谱/Tavily 用，Bing 免填）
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
            # 旧版迁移：system_prompt（v1·全量人设）→ style_prompt（v2·仅风格）
            # → persona_prompt（v3·完整角色卡）
            if "persona_prompt" not in data:
                data["persona_prompt"] = (data.get("style_prompt")
                                          or data.get("system_prompt") or "")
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
