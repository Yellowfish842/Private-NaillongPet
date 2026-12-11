DEFAULT_CONTEXT_BUDGET = 60000
MEMO_TRIGGER_RATIO = 0.9
KEEP_RECENT_TOKENS = 12000
MEMO_MAX_CHARS = 3200


def estimate_tokens(text):
    text = text or ""
    zh = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - zh
    return max(1, int(zh * 0.6 + other * 0.25))


def _content_of(m):
    return m.get("content") if isinstance(m, dict) else ""


def build_model_history(messages, cfg, memo=None, summarize=None):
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

    view = list(messages[covers:])
    est = estimate_tokens(old_text) + sum(
        estimate_tokens(_content_of(m)) for m in view)
    if est <= budget * MEMO_TRIGGER_RATIO:
        out = []
        if old_text:
            out.append({"role": "system",
                        "content": "【前情纪要】\n" + old_text})
        out.extend(view)
        return out, memo

    recent_start = len(view)
    acc = 0
    for i in range(len(view) - 1, -1, -1):
        acc += estimate_tokens(_content_of(view[i]))
        recent_start = i
        if acc >= KEEP_RECENT_TOKENS:
            break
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
            new_memo = None
    out = []
    memo_text = new_memo["text"] if new_memo else old_text
    if memo_text:
        out.append({"role": "system", "content": "【前情纪要】\n" + memo_text})
    out.extend(view[recent_start:])
    return out, new_memo
