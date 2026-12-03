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
    _keyword_query, _looks_degraded, _search_bing, web_search,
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

    def test_retry_failure_returns_empty(self):
        # 全部重试都降级 → 返回空串（= 没搜到），不再把不相关结果
        # 塞给模型（旧行为「保留首次结果」会把百科/旅游页当成引用来源）
        bad = [{"title": "明天（鲁迅小说）", "url": "https://b", "snippet": "小说"}]
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[bad, [], []]) as m:
            out = _search_bing("明天杭州的天气怎么样？", 5)
        self.assertEqual(m.call_count, 3)   # 压缩版 + 截短版都试过
        self.assertEqual(out, "")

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


class RelevanceFilterTests(unittest.TestCase):
    """相关性过滤：实体降级垃圾页（地名百科/旅游/政府网）整条剔除。

    背景（2026-11-28 实测）：「苍南明天天气预报」被 Bing 降级成
    "苍南"，返回的全是苍南县百科/县政府/旅游攻略；旧逻辑在全部重试
    降级后仍把最后一份垃圾返回，模型引用后来源区展示 8 条毫不相关的
    网页。本组用例锁定：垃圾页必须被 _relevant_items 剔除。
    """

    # 实测垃圾结果（原样摘自 cn.bing.com 降级响应）
    CANGNAN_JUNK = [
        {"title": "苍南县_百度百科", "url": "https://baike.baidu.com/item/x",
         "snippet": "苍南县，浙江省温州市辖县，素有浙江南大门之称，"
                    "总面积1079.34平方千米，下辖16个镇、2个民族乡"},
        {"title": "苍南县人民政府", "url": "https://www.cncn.gov.cn/",
         "snippet": "关于公开征求《关于扩大苍南县高排放非道路移动机械"
                    "禁用区…的通告（征求意见稿）》"},
        {"title": "浙江苍南，最美黄金海岸，一半山峦，一半浪花",
         "url": "https://www.sohu.com/a/x",
         "snippet": "在168环海公路上，还藏着一座满是烟火气的古朴渔村"},
        {"title": "浙江苍南的八大旅游景点", "url": "https://www.meipian.cn/x",
         "snippet": "苍南渔寮景区是集避暑、度假、休闲、娱乐为一体的"
                    "省级风景名胜区"},
    ]

    def test_place_encyclopedia_junk_filtered(self):
        # 问天气 → 苍南百科/政府/旅游页：主题词全落空，必须全判不相关
        for it in self.CANGNAN_JUNK:
            self.assertFalse(_looks_degraded([it], "苍南明天天气预报") is False,
                             "垃圾页被误判为相关：%s" % it["title"])
        self.assertTrue(_looks_degraded(self.CANGNAN_JUNK, "苍南明天天气预报"))

    def test_real_weather_page_not_degraded(self):
        items = [{"title": "苍南天气预报,苍南7天天气预报",
                  "url": "https://www.weather.com.cn/x",
                  "snippet": "明天苍南气温 10~18℃"}]
        self.assertFalse(_looks_degraded(items, "苍南明天天气预报"))

    def test_search_bing_filters_mixed_results(self):
        # 混合结果：相关天气页 + 降级垃圾页 → 只保留相关页
        good = [{"title": "苍南天气预报_中国天气网",
                 "url": "https://www.weather.com.cn/cn",
                 "snippet": "明天苍南多云，气温 7~18℃"}]
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[good + self.CANGNAN_JUNK]):
            out = _search_bing("苍南明天天气预报", 5)
        self.assertIn("中国天气网", out)
        self.assertNotIn("百度百科", out)
        self.assertNotIn("旅游景点", out)

    def test_search_bing_all_junk_returns_empty(self):
        # 实测主场景：查询被降级成 "苍南"，全部结果都是百科/旅游页
        # → 返回空串（= 没搜到），来源区不再出现垃圾链接
        with mock.patch.object(ai_client, "_bing_fetch",
                               return_value=self.CANGNAN_JUNK):
            out = _search_bing("苍南明天天气预报", 5)
        self.assertEqual(out, "")

    def test_china_entity_junk_filtered(self):
        # 另一实测场景：查询 "中国天气网 苍南" 被降级成 "中国"
        junk = [{"title": "中华人民共和国_百度百科",
                 "url": "https://baike.baidu.com/item/x",
                 "snippet": "中华人民共和国位于亚洲东部"},
                {"title": "中国政府网_中央人民政府门户网站",
                 "url": "https://www.gov.cn/",
                 "snippet": "国务院常务会议"},
                {"title": "中国（世界四大文明古国之一）_百度百科",
                 "url": "https://baike.baidu.com/item/y",
                 "snippet": "中国是世界四大文明古国之一"}]
        self.assertTrue(_looks_degraded(junk, "中国天气网 苍南"))

    def test_short_query_two_gram_still_relevant(self):
        # 短查询（≤4 个 2-gram）阈值仍是 2：正常结果不误杀
        items = [{"title": "杭州天气预报,杭州7天天气预报",
                  "url": "https://w", "snippet": "明天气温"}]
        self.assertFalse(_looks_degraded(items, "杭州明天天气"))

    def test_trigram_signal_keeps_relevant(self):
        # 长查询只命中 2 个 2-gram 但含 3-gram 主题词 → 仍算相关
        items = [{"title": "温州市天气预报一周",
                  "url": "https://w", "snippet": "温州气温"}]
        self.assertFalse(_looks_degraded(items, "温州苍南明天天气预报"))


class ProviderFilterTests(unittest.TestCase):
    """API 后端（博查/智谱/Tavily）的结果同样经相关性过滤。"""

    def test_bocha_junk_results_filtered_to_empty(self):
        from nailongpet.dialogue.ai_parts import websearch
        junk = {"data": {"webPages": {"value": [
            {"name": "苍南县_百度百科", "url": "https://b",
             "summary": "苍南县，浙江省温州市辖县，素有浙江南大门之称"},
            {"name": "走进苍南", "url": "https://c",
             "summary": "苍南属亚热带海洋性季风气候，冬暖夏凉"},
        ]}}}
        cfg = {"search_provider": "bocha", "search_api_key": "k"}
        with mock.patch.object(websearch, "_post_json", return_value=junk):
            out = web_search("苍南明天天气预报", cfg)
        self.assertEqual(out, "")

    def test_bocha_relevant_results_kept(self):
        from nailongpet.dialogue.ai_parts import websearch
        data = {"data": {"webPages": {"value": [
            {"name": "苍南天气预报_中国天气网", "url": "https://w",
             "summary": "明天苍南多云，气温 7~18℃"},
            {"name": "苍南县_百度百科", "url": "https://b",
             "summary": "苍南县，浙江省温州市辖县"},
        ]}}}
        cfg = {"search_provider": "bocha", "search_api_key": "k"}
        with mock.patch.object(websearch, "_post_json", return_value=data):
            out = web_search("苍南明天天气预报", cfg)
        self.assertIn("中国天气网", out)
        self.assertNotIn("百度百科", out)


class WeakAnnotationTests(unittest.TestCase):
    """弱相关标注：通过硬过滤但重合度低的结果加「疑似不相关」提示。

    不剔除（硬过滤已兜底），只提醒模型引用前核实。纯函数级断言 +
    _search_bing 集成断言，全部离线。
    """

    # 查询 "杭州明天天气"：words={"杭州明天天气"}，bigrams 5 个（阈值 2），
    # trigrams 4 个。强相关条目整词命中（得分 1.0）；弱相关条目仅
    # 「杭州/明天」两个 2-gram 撞线（得分 0.24 < 0.34 → 标注）。
    STRONG = {"title": "杭州天气预报", "url": "https://w",
              "snippet": "杭州明天天气，多云转晴"}
    WEAK = {"title": "明天杭州好玩的地方", "url": "https://n",
            "snippet": "西湖游船与灵隐寺一日游"}

    def test_weak_item_annotated_strong_not(self):
        from nailongpet.dialogue.ai_parts import websearch
        out = websearch._format_results(websearch._annotate_weak(
            [dict(self.STRONG), dict(self.WEAK)], "杭州明天天气"))
        self.assertEqual(out.count("疑似不相关"), 1)
        self.assertIn("明天杭州好玩的地方", out)
        self.assertIn("疑似不相关", out.split("明天杭州好玩的地方")[1])
        # 强相关条目在弱条目之前，其行内不含标注
        self.assertNotIn("疑似不相关", out.split("明天杭州好玩的地方")[0])

    def test_single_item_never_annotated(self):
        from nailongpet.dialogue.ai_parts import websearch
        out = websearch._format_results(websearch._annotate_weak(
            [dict(self.WEAK)], "杭州明天天气"))
        self.assertNotIn("疑似不相关", out)

    def test_strong_pair_not_annotated(self):
        from nailongpet.dialogue.ai_parts import websearch
        other = {"title": "杭州明天气温多少", "url": "https://t",
                 "snippet": "杭州明天天气降温"}
        out = websearch._format_results(websearch._annotate_weak(
            [dict(self.STRONG), other], "杭州明天天气"))
        self.assertNotIn("疑似不相关", out)

    def test_search_bing_output_carries_annotation(self):
        with mock.patch.object(ai_client, "_bing_fetch",
                               side_effect=[[dict(self.STRONG),
                                             dict(self.WEAK)]]):
            out = _search_bing("杭州明天天气", 5)
        self.assertEqual(out.count("疑似不相关"), 1)
        self.assertIn("杭州天气预报", out)


class MultiLineSnippetTests(unittest.TestCase):
    """2026-12-03 审计修复：bocha 等 provider 的摘要自带换行、甚至内部
    带「1. 2.」编号列表——不折行会污染 _renumber_results 的行首编号与
    _extract_sources 的来源提取，[n] 引用与来源列表错位。"""

    def test_multiline_snippet_collapsed(self):
        from nailongpet.dialogue.ai_parts import websearch
        from nailongpet.dialogue.ai_parts.tools import (
            _extract_sources, _renumber_results)
        items = [
            {"title": "西湖三杰\n纪念场馆清单",
             "url": "https://a.example.com/xihu",
             "snippet": "三个纪念馆：\n1. 岳王庙\n2. 于谦祠\n3. 张苍水祠"},
            {"title": "杭州天气",
             "url": "https://b.example.com/tq",
             "snippet": "晴，12℃～3℃"},
        ]
        out = websearch._format_results(items)
        # 折行后整段文本只有两条结果行以「N. 」开头
        self.assertEqual(_renumber_results(out, 0), out)   # 编号不再漂移
        srcs = _extract_sources(out)
        self.assertEqual([s["url"] for s in srcs],
                         ["https://a.example.com/xihu",
                          "https://b.example.com/tq"])
        # 二次搜索续号：从 2 起编号，结果行数=2（摘要内部行不受影响）
        renumbered = _renumber_results(out, 2)
        self.assertIn("3. 西湖三杰 纪念场馆清单", renumbered)
        self.assertIn("4. 杭州天气", renumbered)
        self.assertEqual(renumbered.count("\n1. "), 0)
        self.assertEqual(len(_extract_sources(renumbered)), 2)


if __name__ == "__main__":
    unittest.main()
