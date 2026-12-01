"""chat_window 的模块级公共层：常量、历史/会话文件存取、token 估算。

纯函数、不依赖 Qt；mixin 与装配层统一从这里导入，对外名字与
拆分前的 chat_window 顶层完全一致（测试直接 import 这些名字）。
"""

import json
from pathlib import Path

try:  # 包内运行（正常路径）
    from .. import ai_config
    from ..file_extract import describe_file, SUPPORTED_EXTS
except ImportError:  # dialogue 目录直接在 sys.path 上时（脚本/兜底）
    import ai_config
    from file_extract import describe_file, SUPPORTED_EXTS

# 轻量 Markdown → HTML 渲染在 markdown_render 纯模块（方案九 9.1）。
# 这里 re-import：mixin 们与 chat_window 装配层统一从这里取用，
# cw._md_html 风格的外部引用保持不变。
try:
    from ..markdown_render import (
        _md_html, _md_inline, _esc_html, _display_width,
        _fit_display_width, _is_table_sep, _split_row, _table_aligns,
        _table_html, _math_html,
    )
except ImportError:
    from markdown_render import (
        _md_html, _md_inline, _esc_html, _display_width,
        _fit_display_width, _is_table_sep, _split_row, _table_aligns,
        _table_html, _math_html,
    )


APP_NAME = ai_config.APP_NAME
HISTORY_LIMIT = 200            # 界面最多保留的消息条数
THINKING_TEXT = "生成中…"       # 回答上部显示的进行状态（完成后替换为用时）
MAX_IMAGES_PER_MSG = 9         # 单条消息最多几张图
MAX_ATTACHMENTS = 9            # 单条消息图片+文件合计上限
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_SUPPORTED_EXTS = SUPPORTED_EXTS   # file_extract 支持的文档类型


def _input_capsule_label(path, is_image):
    """输入框内嵌附件胶囊的文字标签：图标 + 截断文件名 + [类型] 后缀。

    与气泡 chip（_attachment_chip_html）同一风格：文件名按显示宽度
    （全角=2 半角=1）截断 16 单位，末尾固定 [KIND]；标签会被 QPainter
    渲染进胶囊位图（_capsule_pixmap）。
    """
    path = str(path or "")
    name = Path(path).name if path else ("图片" if is_image else "文件")
    kind = (Path(path).suffix.lstrip(".")
            or ("图片" if is_image else "文件")).upper()
    if is_image:
        icon = "🖼"
    else:
        try:
            icon = describe_file(path).get("icon") or "📄"
        except Exception:
            icon = "📄"
    return "%s %s[%s]" % (icon, _fit_display_width(name, 16), kind[:6])

# 历史文件位置（跟随配置目录）
_HISTORY_PATH = ai_config._config_dir() / "chat_history.json"
_SESSIONS_DIR = ai_config._config_dir() / "sessions"


def _history_load():
    """读历史。带图消息只保留文字部分（图片不落盘，重启即丢，避免泄露）。"""
    try:
        data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            out = []
            for m in data:
                if not (isinstance(m, dict) and m.get("role")):
                    continue
                c = m.get("content")
                if isinstance(c, str):
                    out.append({"role": m["role"], "content": c})
                elif isinstance(c, list):
                    # vision 数组：抽回纯文本
                    text = "".join(p.get("text", "") for p in c
                                   if isinstance(p, dict) and p.get("type") == "text")
                    out.append({"role": m["role"], "content": text})
            return out[-HISTORY_LIMIT:]
    except Exception:
        pass
    return []


def _generated_files_meta(paths):
    """run_python 产物路径列表 → 气泡附件卡片 meta（复用 describe_file）。

    已不存在的文件直接丢弃（缓存目录可能被系统清理）；meta 里带
    path/name/kind/icon/size，_attachment_chip_html 与历史重建共用。
    """
    out = []
    for p in (paths or [])[:9]:
        path = str(p or "")
        if not path or not Path(path).is_file():
            continue
        try:
            meta = dict(describe_file(path))
        except Exception:
            meta = {}
        meta.setdefault("path", path)
        meta.setdefault("name", Path(path).name)
        meta.setdefault("kind", Path(path).suffix.lstrip(".") or "file")
        meta.setdefault("icon", "📄")
        if not meta.get("size"):
            try:
                n = Path(path).stat().st_size
                meta["size"] = ("%.1f MB" % (n / 1048576) if n >= 1048576
                                else "%.1f KB" % (n / 1024) if n >= 1024
                                else "%d B" % n)
            except OSError:
                pass
        out.append(meta)
    return out


def _plain_messages(messages):
    """压平成落盘/存档用列表：role/content 必留，assistant 消息保留
    tokens/sources/reasoning/steps（重开会话引用仍可点、思考过程
    仍可展开回看每一步做了什么）。"""
    plain = []
    for m in messages[-HISTORY_LIMIT:]:
        c = m.get("content")
        if isinstance(c, list):
            text = "".join(p.get("text", "") for p in c
                           if isinstance(p, dict) and p.get("type") == "text")
            entry = {"role": m.get("role"), "content": text}
        else:
            entry = {"role": m.get("role"), "content": c}
        if m.get("role") == "assistant":
            # 用户中止标记：重开会话后仍渲染「已终止」+「继续」入口
            if m.get("terminated"):
                entry["terminated"] = True
            if isinstance(m.get("tokens"), dict):
                entry["tokens"] = dict(m["tokens"])
            if isinstance(m.get("sources"), list) and m["sources"]:
                entry["sources"] = list(m["sources"])
            if m.get("reasoning"):
                entry["reasoning"] = str(m["reasoning"])
            if isinstance(m.get("steps"), list) and m["steps"]:
                # agent 步骤行（每步做了什么）：短字符串列表，体积可控
                entry["steps"] = [str(s) for s in m["steps"]][:40]
            if isinstance(m.get("elapsed"), (int, float)):
                entry["elapsed"] = float(m["elapsed"])
            # run_python 产物文件（只存路径元信息，体积小；重开会话
            # 卡片仍可点开——产物目录由桌宠自己管理，7 天 TTL）
            if isinstance(m.get("files"), list) and m["files"]:
                entry["files"] = [dict(f) for f in m["files"]
                                  if isinstance(f, dict)]
        plain.append(entry)
    return plain


def _history_save(messages):
    """存历史。带图/带文件消息只存文字部分（附件体积大且含隐私，不落盘）。"""
    plain = _plain_messages(messages)
    _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _HISTORY_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(plain, ensure_ascii=False, indent=1),
        encoding="utf-8")
    temp_path.replace(_HISTORY_PATH)


def _archive_session(messages):
    """把当前对话存档到 sessions 目录，返回存档文件路径（无内容返回 None）。"""
    plain = _plain_messages(messages)
    if not plain:
        return None
    import time
    _SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = _SESSIONS_DIR / ("chat-%s.json" % stamp)
    n = 1
    while path.exists():
        n += 1
        path = _SESSIONS_DIR / ("chat-%s-%d.json" % (stamp, n))
    path.write_text(json.dumps(plain, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    return path


def _history_clear():
    try:
        _HISTORY_PATH.unlink()
    except Exception:
        pass


# ---------------- 对话历史（多会话）----------------
# chat_sessions.json：{"version", "active_id", "sessions": [
#   {"id", "title", "title_set_by"(user/auto), "persona_prompt"(None=继承全局),
#    "created", "updated", "messages": [...]}]}
# chat_history.json 继续作为"当前会话消息"的实时快照（_history_save 语义不变），
# 会话切换/新建/退出时把消息刷回 sessions 对应项。

_SESSIONS_PATH = ai_config._config_dir() / "chat_sessions.json"


def _new_session_dict(messages=None, title="", brain=None):
    import time
    import uuid
    now = time.time()
    # 新会话默认大脑：无角色扮演的基础奶龙（人设空）；迁移旧档时显式传入
    d = {"id": "s-%s" % uuid.uuid4().hex[:10],
         "title": title or "",
         "title_set_by": "user" if title else "",
         "persona_prompt": "",
         "persona_label": "",          # AI 总结的人设标签，如「傲娇奶龙」
         "brain": dict(brain) if brain else {"persona_prompt": ""},
         "created": now, "updated": now,
         "messages": _plain_messages(messages or []),
         "memo": None}                 # 前情纪要（方案一）：{"text", "covers"}
    d["persona_prompt"] = d["brain"].get("persona_prompt") or ""
    return d


def _sessions_load():
    """读会话表；不存在/损坏时从旧数据迁移（chat_history.json + sessions 目录）。"""
    if _SESSIONS_PATH.exists():
        try:
            data = json.loads(_SESSIONS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sessions"), list):
                data.setdefault("version", 1)
                data.setdefault("active_id", None)
                return data
        except Exception:
            pass
    # 首次运行：迁移旧数据——当前对话 + 历次「新聊天」存档文件。
    # 旧"继承全局"语义 → 人设快照全局现值（迁入会话独立大脑）。
    g = ai_config.load_config()
    legacy_brain = {"persona_prompt": (g.get("persona_prompt") or "")}
    sessions = []
    try:
        legacy = _history_load()
        if legacy:
            sessions.append(_new_session_dict(
                legacy, title="历史对话", brain=dict(legacy_brain)))
    except Exception:
        pass
    try:
        if _SESSIONS_DIR.is_dir():
            for p in sorted(_SESSIONS_DIR.glob("chat-*.json")):
                try:
                    msgs = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if isinstance(msgs, list) and msgs:
                    sessions.append(_new_session_dict(
                        [m for m in msgs if isinstance(m, dict) and m.get("role")],
                        title="存档对话 " + p.stem.replace("chat-", ""),
                        brain=dict(legacy_brain)))
    except Exception:
        pass
    if not sessions:
        sessions.append(_new_session_dict())
    return {"version": 1, "active_id": sessions[0]["id"], "sessions": sessions}


def _sessions_save(data):
    _SESSIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = _SESSIONS_PATH.with_suffix(".json.tmp")
    temp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temp_path.replace(_SESSIONS_PATH)


def _clean_title(text, limit=20):
    """把模型输出清洗成对话标题：去引号/前缀/句号，超长截断。"""
    import re
    t = (text or "").strip()
    t = re.sub(r"^#+\s*", "", t)                     # markdown 标题符
    t = re.sub(r"^标题\s*[：:]\s*", "", t)            # "标题：xxx"
    t = t.strip(" \t\"'“”‘’「」『』《》。．.!?！？")
    if len(t) > limit:
        t = t[:limit]
    return t.strip()


def _clean_label(text, limit=12):
    """清洗模型输出的形象标签：去掉「第一行：」等前缀与引号，
    非「…奶龙」结尾且不长时自动补齐（「傲娇」→「傲娇奶龙」）。"""
    import re
    t = (text or "").strip()
    t = re.sub(r"^(?:第[一二两1-2]行|标签)\s*[:：]\s*", "", t)
    t = _clean_title(t, limit=limit)
    if not t:
        return ""
    if not t.endswith("奶龙") and len(t) <= 6:
        t += "奶龙"
    return t


def _clean_desc(text, limit=12):
    """清洗模型输出的人设简介：去掉「第二行：」等前缀与引号。"""
    import re
    t = (text or "").strip()
    t = re.sub(r"^(?:第[一二两1-2]行|简介)\s*[:：]\s*", "", t)
    return _clean_title(t, limit=limit)


def _estimate_tokens(text):
    """没有服务端 usage 时的粗略估算：中文 ≈0.6 token/字，其余 ≈0.25/字符。"""
    text = text or ""
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - zh
    return max(1, int(zh * 0.6 + other * 0.25))


def _usage_to_tokens(usage, reply_text):
    """服务端 usage 优先；缺失时按回复文本粗估（estimated=True）。"""
    if isinstance(usage, dict) and (usage.get("total_tokens")
                                    or usage.get("completion_tokens")):
        return {"prompt": int(usage.get("prompt_tokens") or 0),
                "completion": int(usage.get("completion_tokens") or 0),
                "total": int(usage.get("total_tokens")
                             or (usage.get("prompt_tokens") or 0)
                             + (usage.get("completion_tokens") or 0)),
                "estimated": False}
    est = _estimate_tokens(reply_text)
    return {"prompt": 0, "completion": est, "total": est, "estimated": True}


def _flatten_for_model(msg):
    """把消息压成纯文本形式（发给模型的历史用）：vision 数组 -> 只留文字。

    必须只返回 {"role","content"}：历史 dict 上可能挂界面专用字段
    （如 images），ChatClient 会把 history 原样放进 API 请求体，
    多余字段会导致部分 OpenAI 兼容后端报 400。
    """
    c = msg.get("content")
    if isinstance(c, list):
        text = "".join(p.get("text", "") for p in c
                       if isinstance(p, dict) and p.get("type") == "text")
        return {"role": msg.get("role"), "content": text}
    return {"role": msg.get("role"), "content": c}
