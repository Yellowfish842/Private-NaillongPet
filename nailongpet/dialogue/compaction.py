"""上下文压缩：token 预算内拼装发给模型的历史，超预算部分滚动成前情纪要。

纪要缓存进 session["memo"]，形如：
    {"text": "前情纪要…", "covers": 34}   # covers = 已被纪要覆盖的消息条数
下次只对 covers 之后新增的消息做增量纪要，避免每轮重复摘要。

纯函数、不 import Qt（与 ai_client._stream 同样的可测标准）；
摘要由调用方注入 summarize 回调，本模块自身不联网。
"""

# 预算参考：max_tokens 是「输出」预留；输入预算给足但仍设上界。
# 2026-12-08 额度对齐主流 Agent（8000→24000）；2026-12-09 v9 再对齐
# （24000→60000）：deepseek-chat 官方窗口自 V3.1 起为 128K，24000 是按
# 64K 窗口给的安全上界，已过保守——长对话/多工具结果仍很早被摘要掉。
# 60000 估算 + 8192 输出，即便估算偏低（中文 ≈0.6 token/字）
# 仍在 128K 窗口内；更小窗口的模型由 ai_client 超限裁剪重试兜底。
# 大窗口模型可自行配大，小窗口模型可自行配小。
DEFAULT_CONTEXT_BUDGET = 60000       # 输入侧 token 上限（可配置 context_budget）
MEMO_TRIGGER_RATIO = 0.9             # 历史估算超过预算 90% 才触发摘要
KEEP_RECENT_TOKENS = 12000           # 无论怎么压，最近内容至少保留这么多
#                                    # token（v9 6000→12000：主流 Agent
#                                    # 对近期消息基本全量保真，摘要只压
#                                    # 远期历史）
MEMO_MAX_CHARS = 3200                # 纪要文本长度上限（字）（v9 1600→
#                                    # 3200，与 autotitle_mixin 纪要请求
#                                    # max_tokens=2400/提示 1600 字口径匹配）


def estimate_tokens(text):
    """粗略估算：中文 ≈0.6 token/字，其余 ≈0.25/字符。

    与 chat_window._estimate_tokens 同口径（那边保留原名供用量统计复用）。
    """
    text = text or ""
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - zh
    return max(1, int(zh * 0.6 + other * 0.25))


def _content_of(m):
    return m.get("content") if isinstance(m, dict) else ""


def build_model_history(messages, cfg, memo=None, summarize=None):
    """把界面历史（已是 _flatten_for_model 后的 [{"role","content"}]）
    压成发给模型的列表。返回 (model_history, new_memo)。

    messages:   老→新
    memo:       上一轮的纪要 {"text", "covers"} 或 None
    summarize:  回调 (texts) -> str，由调用方注入（避免本模块依赖网络）；
                None 则不做摘要、退化为纯截断（离线/测试场景）。

    new_memo 语义：未触发压缩 → 原样传回 memo；触发且摘要成功 → 新纪要
    dict；触发但摘要失败/不可用 → None（调用方不要覆盖旧 memo）。
    """
    try:
        budget = int(cfg.get("context_budget", DEFAULT_CONTEXT_BUDGET))
    except (TypeError, ValueError):
        budget = DEFAULT_CONTEXT_BUDGET
    if budget <= 0:
        budget = DEFAULT_CONTEXT_BUDGET

    covers = 0
    old_text = ""
    if isinstance(memo, dict) and memo.get("text"):
        try:
            covers = max(0, int(memo.get("covers") or 0))
        except (TypeError, ValueError):
            covers = 0
        covers = min(covers, len(messages))
        old_text = str(memo["text"])

    # 纪要未覆盖的区间（历史尾部）
    view = list(messages[covers:])
    est = estimate_tokens(old_text) + sum(
        estimate_tokens(_content_of(m)) for m in view)
    if est <= budget * MEMO_TRIGGER_RATIO:
        # 未超预算：原样返回（旧纪要若存在仍作为前缀注入，内容还作数）
        out = []
        if old_text:
            out.append({"role": "system",
                        "content": "【前情纪要】\n" + old_text})
        out.extend(view)
        return out, memo

    # 超预算 → 压缩：a) 找「必须保留」的尾巴
    recent_start = len(view)
    acc = 0
    for i in range(len(view) - 1, -1, -1):
        acc += estimate_tokens(_content_of(view[i]))
        recent_start = i
        if acc >= KEEP_RECENT_TOKENS:
            break
    # b) 待摘要区间 = view[:recent_start]（不含尾巴）
    texts = []
    if old_text:
        texts.append("【旧纪要】\n" + old_text)
    texts.extend("%s: %s" % (m.get("role"), _content_of(m))
                 for m in view[:recent_start] if isinstance(m, dict))
    new_memo = None
    if texts and callable(summarize) and recent_start > 0:
        try:
            text = summarize(texts)
            if text and str(text).strip():
                new_memo = {"text": str(text).strip()[:MEMO_MAX_CHARS],
                            "covers": covers + recent_start}
        except Exception:
            new_memo = None            # 摘要失败 → 退化为纯截断
    # c) 组装：纪要前缀 + 保留尾巴
    out = []
    memo_text = new_memo["text"] if new_memo else old_text
    if memo_text:
        out.append({"role": "system", "content": "【前情纪要】\n" + memo_text})
    out.extend(view[recent_start:])
    return out, new_memo
