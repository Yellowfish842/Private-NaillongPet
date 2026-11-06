"""Small, explainable keyword search for Chinese and English course material.

No tokenizer package and no embeddings are required:

* English is split on word characters.
* Chinese is matched with the whole run, two-character bigrams and single
  characters (low weight, so "高数" can still find "高等数学").
* Title / course matches weigh more than body matches.
* Long paragraphs are split so one huge PDF page does not win by length alone.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Query:
    full: str
    phrases: tuple[str, ...]
    chars: tuple[str, ...]
    use_chars: bool = True


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or ""))
    return re.sub(r"\s+", " ", text.lower()).strip()


def _unique(values):
    seen = set()
    result = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)


def parse_query(q: str) -> Query:
    full = normalize(q)
    phrases: list[str] = []
    chars: list[str] = []

    if full:
        phrases.append(full)

    for token in re.findall(r"[a-z0-9_+#]+", full):
        if len(token) >= 2:
            phrases.append(token)

    for run in re.findall(r"[\u4e00-\u9fff]+", full):
        if len(run) >= 2:
            phrases.append(run)
            for index in range(len(run) - 1):
                phrases.append(run[index:index + 2])
        chars.extend(run)

    # Single characters are only a fallback for short queries such as "高数".
    # Using them for a long sentence would make almost every Chinese document
    # match because characters like "的" are everywhere.
    use_chars = len(chars) <= 3 and len(full) <= 6
    return Query(full=full, phrases=_unique(phrases), chars=_unique(chars), use_chars=use_chars)


def _count(haystack: str, needle: str, cap: int) -> int:
    if not needle or not haystack:
        return 0
    return min(haystack.count(needle), cap)


def _meta_score(query: Query, title: str, course: str) -> float:
    score = 0.0
    if query.full:
        if query.full in title:
            score += 12.0
        if query.full in course:
            score += 4.0

    for phrase in query.phrases:
        if phrase == query.full:
            continue
        score += 3.0 * _count(title, phrase, 2)
        score += 2.0 * _count(course, phrase, 1)

    # Low-weight single characters make abbreviations such as "高数" find
    # "高等数学" even when the two-character bigram is not present.
    if query.use_chars:
        for char in query.chars[:20]:
            if char in title:
                score += 0.6
            if char in course:
                score += 0.3
    return score


def _body_score(query: Query, chunk: str) -> float:
    score = 0.0
    if query.full and query.full in chunk:
        score += 8.0
    for phrase in query.phrases:
        if phrase == query.full:
            continue
        score += 1.0 * _count(chunk, phrase, 3)

    for char in query.chars[:20]:
        if query.use_chars and char in chunk:
            score += 0.12
    return score


def _chunks(text: str):
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    if not paragraphs:
        paragraphs = [text.strip()] if text.strip() else []
    for paragraph in paragraphs:
        if len(paragraph) <= 900:
            yield paragraph
        else:
            start = 0
            while start < len(paragraph):
                yield paragraph[start:start + 700]
                start += 600


def make_snippet(text: str, query: Query, width: int = 60) -> str:
    if not text.strip():
        return "（正文暂未提取）"

    haystack = normalize(text)
    best_pos = -1
    best_term = ""
    for term in (query.full, *query.phrases, *query.chars):
        if not term:
            continue
        pos = haystack.find(term)
        if pos < 0:
            continue
        if best_pos < 0 or pos < best_pos or (pos == best_pos and len(term) > len(best_term)):
            best_pos, best_term = pos, term

    if best_pos < 0:
        start, end = 0, min(len(text), width * 2)
    else:
        start = max(0, best_pos - width)
        end = min(len(text), best_pos + len(best_term) + width)

    snippet = re.sub(r"\s+", " ", text[start:end]).strip()
    if start > 0:
        snippet = "……" + snippet
    if end < len(text):
        snippet = snippet + "……"
    if len(snippet) > 220:
        snippet = snippet[:220] + "……"
    return snippet


def score_document(query: Query, title: str, course: str, text: str) -> tuple[float, str]:
    """Return ``(score, snippet)`` for one document.

    A title/course match still returns the document even when the body has not
    been extracted yet; that makes failed PDFs discoverable by filename.
    """
    title_n = normalize(title)
    course_n = normalize(course)
    meta = _meta_score(query, title_n, course_n)

    if not text.strip():
        return (meta, "（正文暂未提取）") if meta > 0 else (0.0, "")

    best_score = 0.0
    best_chunk = ""
    for chunk in _chunks(text):
        chunk_n = normalize(chunk)
        body = _body_score(query, chunk_n)
        if body <= 0:
            continue
        length_penalty = 1.0 + max(0, len(chunk) - 300) / 1200.0
        # Tiny preference for a content-bearing paragraph over a one-line
        # heading, so the result snippet is useful rather than just the title.
        score = meta + body / length_penalty + min(len(chunk), 300) / 2000.0
        if score > best_score:
            best_score, best_chunk = score, chunk

    if best_score <= 0 and meta > 0:
        best_chunk = next(iter(_chunks(text)), text)

    if best_score <= 0:
        return 0.0, ""
    return best_score, make_snippet(best_chunk, query)
