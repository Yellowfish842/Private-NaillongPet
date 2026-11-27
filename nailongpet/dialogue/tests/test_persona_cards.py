"""人设卡外置（方案九 9.2）单测：目录加载、坏卡兜底、导出回读。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from nailongpet.dialogue import ai_config


class PersonaCardsTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="nailong_personas_")
        self._orig_config_dir = ai_config._config_dir
        ai_config._config_dir = lambda: Path(self._tmp)

    def tearDown(self):
        ai_config._config_dir = self._orig_config_dir

    def _write(self, fname, obj):
        d = ai_config.personas_dir()
        d.mkdir(parents=True, exist_ok=True)
        p = d / fname
        if isinstance(obj, str):
            p.write_text(obj, encoding="utf-8")
        else:
            p.write_text(json.dumps(obj, ensure_ascii=False),
                         encoding="utf-8")
        return p

    def test_builtin_presets_always_present(self):
        cards = ai_config.load_persona_cards()
        self.assertGreaterEqual(len(cards), len(ai_config.PERSONA_PRESETS))
        for name, prompt in ai_config.PERSONA_PRESETS:
            self.assertIn((name, prompt), cards)

    def test_custom_card_discovered(self):
        self._write("star.json", {"name": "星尘侦探",
                                  "prompt": "你是喵星侦探星尘。"})
        cards = ai_config.load_persona_cards()
        self.assertIn(("星尘侦探", "你是喵星侦探星尘。"), cards)

    def test_broken_cards_skipped(self):
        d = ai_config.personas_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / "bad.json").write_text("{oops", encoding="utf-8")
        (d / "list.json").write_text("[1,2]", encoding="utf-8")
        (d / "empty.json").write_text('{"name": "空卡", "prompt": " "}',
                                      encoding="utf-8")
        self._write("good.json", {"name": "好卡", "prompt": "内容"})
        cards = ai_config.load_persona_cards()
        self.assertIn(("好卡", "内容"), cards)
        self.assertNotIn("空卡", [n for n, _ in cards])

    def test_builtin_name_wins(self):
        builtin_name = ai_config.PERSONA_PRESETS[0][0]
        self._write("fake.json", {"name": builtin_name,
                                  "prompt": "冒牌货"})
        cards = ai_config.load_persona_cards()
        self.assertNotIn(("冒牌货", builtin_name),
                         [(p, n) for n, p in cards])
        self.assertNotIn("冒牌货", [p for _n, p in cards])

    def test_save_and_roundtrip(self):
        path = ai_config.save_persona_card("我的卡:试/验", "正文内容")
        self.assertTrue(Path(path).exists())
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "我的卡:试/验")
        self.assertEqual(data["prompt"], "正文内容")
        cards = ai_config.load_persona_cards()
        self.assertIn(("我的卡:试/验", "正文内容"), cards)

    def test_save_filename_sanitized(self):
        path = ai_config.save_persona_card('a/b\\c:d*e?"<>|', "x" * 10)
        name = Path(path).name
        self.assertTrue(name.endswith(".json"))
        for ch in '\\/:*?"<>|':
            self.assertNotIn(ch, name)


if __name__ == "__main__":
    unittest.main()
