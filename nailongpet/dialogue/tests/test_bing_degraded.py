"""Bing 免费抓取的「实体降级」修复：关键词压缩 + 降级检测 + 重试。

背景（2026-11 实测）：cn.bing.com 对无登录态请求会把自然语言长查询
降级成单个实体词（"明天杭州的天气怎么样？" → "明天"，搜出鲁迅小说），
导致模型拿不到任何可用结果、永远不会走到 read_webpage 读正文。
修复：0 结果或结果与查询词全不沾边时，用 _keyword_query 压缩出的
关键词重试一次。本文件只测纯函数与分发逻辑，不联网。
"""
import unittest
from unittest import mock

from nailongpet.dialogue import ai_client
from nailongpet.dialogue.ai_parts.websearch import (
    _keyword_query, _looks_degraded, _search_bing,
)


class KeywordQueryTests(unittest.TestCase):
    """自然语言查询 → 关键词串（纯函数）。"""

    def test_question_sentence_compresses(self):
        self.assertEqual(_keyword_query("明天杭州的天气怎么样？"),
                         "明天杭州 天气")

    def test_removes_question_words(self):
        kw = _keyword_query("现在有哪些主流的大模型")
        self.assertNotIn("哪些", kw)
        self.assertNotIn("现在", kw)
        self.assertIn("主流", kw)
        self.assertIn("大模型", kw)

    def test_punctuation_stripped(self):
        kw = _keyword_query("杭州天气，明天。气温多少？")
        self.assertNotIn("，", kw)
        self.assertNotIn("？", kw)

    def test_english_words_kept(self):
        kw = _keyword_query("DeepSeek V3 发布了吗")
        self.assertIn("DeepSeek", kw)
        self.assertIn("V3", kw)

    def test_all_filler_falls_back_to_original(self):
        # 全是虚词时压缩为空 → 回退原查询
        self.assertEqual(_keyword_query("的吗呢吧"), "的吗呢吧")

    def test_plain_keywords_unchanged(self):
        self.assertEqual(_keyword_query("杭州明天天气"), "杭州明天天气")


class LooksDegradedTests(unittest.TestCase):
    """降级判定：0 结果 / 结果与查询词全不沾边。"""

    def test_empty_items_degraded(self):
        self.assertTrue(_looks_degraded([], "杭州天气"))

    def test_relevant_results_not_degraded(self):
        items = [{"title": "杭州天气预报", "url": "https://x",
                  "snippet": "明天杭州气温"}]
        self.assertFalse(_looks_degraded(items, "杭州明天天气"))

    def test_irrelevant_results_degraded(self):
        # 实测场景：查天气返回鲁迅小说《明天》——主题词全落空，
        # 仅"明天"一个 2-gram 撞上 → 仍判降级
        items = [{"title": "明天（鲁迅创作的白话短篇小说）_百度百科",
                  "url": "https://baike.baidu.com/item/x",
                  "snippet": "《明天》是鲁迅创作的白话短篇小说"}]
        self.assertTrue(_looks_degraded(items, "明天杭州的天气怎么样？"))

    def test_two_gram_hits_relevant(self):
        # 中文整词不含空格：靠 ≥2 个 2-gram 命中判定相关
        items = [{"title": "杭州天气预报,杭州7天天气预报",
                  "url": "https://w", "snippet": "明天气温"}]
        self.assertFalse(_looks_degraded(items, "杭州明天天气"))


class SearchBingRetryTests(unittest.TestCase):
    """_search_bing：降级时用关键词查询重试一次。"""

    def test_zero_results_retries_with_keywords(self):
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[[], [
                                   {"title": "杭州天气预报", "url": "https://w",
                                    "snippet": "气温"}]]) as m:
            out = _search_bing("明天杭州的天气怎么样？", 5)
        self.assertEqual(m.call_count, 2)
        self.assertEqual(m.call_args_list[1][0][0], "明天杭州 天气")
        self.assertIn("杭州天气预报", out)

    def test_degraded_results_retried(self):
        bad = [{"title": "明天（鲁迅小说）", "url": "https://b", "snippet": "小说"}]
        good = [{"title": "杭州天气预报", "url": "https://w", "snippet": "气温"}]
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[bad, good]) as m:
            out = _search_bing("明天杭州的天气怎么样？", 5)
        self.assertEqual(m.call_count, 2)
        self.assertIn("杭州天气预报", out)

    def test_good_results_no_retry(self):
        good = [{"title": "杭州天气预报", "url": "https://w", "snippet": "气温"}]
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[good]) as m:
            _search_bing("杭州明天天气", 5)
        self.assertEqual(m.call_count, 1)

    def test_retry_failure_keeps_first_results(self):
        bad = [{"title": "明天（鲁迅小说）", "url": "https://b", "snippet": "小说"}]
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[bad, [], []]) as m:
            out = _search_bing("明天杭州的天气怎么样？", 5)
        self.assertEqual(m.call_count, 3)   # 压缩版 + 截短版都试过
        self.assertIn("鲁迅小说", out)     # 重试无果 → 保留首次结果

    def test_shortened_query_fallback(self):
        # 降级随机发生在关键词式查询上（压缩无变化）→ 截短重试
        bad = [{"title": "杭州市_百度百科", "url": "https://b", "snippet": "杭州"}]
        good = [{"title": "杭州天气预报", "url": "https://w", "snippet": "气温"}]
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[bad, good]) as m:
            out = _search_bing("杭州明天天气预报", 5)
        self.assertEqual(m.call_count, 2)
        self.assertEqual(m.call_args_list[1][0][0], "杭州明天天气")
        self.assertIn("杭州天气预报", out)

    def test_fallback_queries_generation(self):
        from nailongpet.dialogue.ai_parts.websearch import _fallback_queries
        # 自然语言：压缩版 + 截短版
        self.assertEqual(_fallback_queries("明天杭州的天气怎么样？"),
                         ["明天杭州 天气", "明天杭州"])
        # 关键词式（压缩无变化）：只有截短版
        self.assertEqual(_fallback_queries("杭州明天天气预报"),
                         ["杭州明天天气"])
        # 短查询不截短
        self.assertEqual(_fallback_queries("杭州天气"), [])

    def test_chat_error_propagates(self):
        from nailongpet.dialogue.ai_client import ChatError
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=ChatError("搜索请求失败：x")):
            with self.assertRaises(ChatError):
                _search_bing("杭州天气", 5)


if __name__ == "__main__":
    unittest.main()
