"""方案六：配置迁移链测试——各版本特征样例、幂等、坏数据兜底。

运行：
    python -m unittest nailongpet.dialogue.tests.test_config_migration -v
"""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from nailongpet.dialogue import ai_config


class MaskSecretTests(unittest.TestCase):
    """方案九 9.3：密钥掩码——任何回显不出现完整 Key。"""

    def test_long_key_masked(self):
        self.assertEqual(ai_config.mask_secret("sk-abcdefgh12345678"),
                         "sk-****5678")

    def test_short_key_fully_hidden(self):
        self.assertEqual(ai_config.mask_secret("sk-x"), "****")
        self.assertEqual(ai_config.mask_secret("12345678"), "****")

    def test_empty_and_none(self):
        self.assertEqual(ai_config.mask_secret(""), "")
        self.assertEqual(ai_config.mask_secret(None), "")
        self.assertEqual(ai_config.mask_secret("   "), "")

    def test_no_full_key_leak(self):
        key = "sk-verylongsecretkey123456"
        masked = ai_config.mask_secret(key)
        self.assertNotIn(key, masked)
        self.assertNotIn("verylongsecretkey", masked)


class MigrationChainTests(unittest.TestCase):
    """_migrate：v1~v6 各版本样例升级到当前版本，终态正确。"""

    def test_v1_full_chain(self):
        """v1（最老：system_prompt 全量人设）一路升到 v6。"""
        data = {"system_prompt": "你是奶龙，爱吃零食",
                "max_tokens": 1024}
        ai_config._migrate(data)
        self.assertEqual(data["style_prompt"], "你是奶龙，爱吃零食")
        self.assertEqual(data["persona_prompt"], "你是奶龙，爱吃零食")
        self.assertTrue(data["remember"])
        self.assertTrue(data["remember_migrated_v4"])
        self.assertTrue(data["persona_enabled"])       # 人设非空 → 开启
        self.assertEqual(data["max_tokens"], 1024)     # v6 定版：闲聊 1024
        self.assertEqual(data["serious_max_tokens"], 4096)
        self.assertTrue(data["migrated_v5"])
        self.assertTrue(data["migrated_v6"])
        # v7（Agent 化改造）：工具轮数 6→10 + 自检轮默认开
        self.assertEqual(data["max_tool_rounds"], 10)
        self.assertTrue(data["serious_self_check"])
        self.assertTrue(data["migrated_v7"])
        self.assertEqual(data["_schema_version"], ai_config.SCHEMA_VERSION)

    def test_v2_style_prompt_carried(self):
        data = {"system_prompt": "全量卡", "style_prompt": "仅风格"}
        ai_config._migrate(data)
        # v2 已有 style_prompt 不覆盖；v3 时 persona_prompt 取 style 优先
        self.assertEqual(data["style_prompt"], "仅风格")
        self.assertEqual(data["persona_prompt"], "仅风格")

    def test_v4_sentinel_config_not_re_migrated(self):
        """老哨兵键推断版本：v4 标记存在 → 不再重跑 v4（保住用户关闭项）；
        v6 则按定版语义把回复上限重置回默认（界面已不可改）。"""
        data = {"remember": False,            # 用户迁移后主动关闭
                "remember_migrated_v4": True, "migrated_v5": True,
                "max_tokens": 8192, "persona_enabled": False}
        ai_config._migrate(data)
        self.assertFalse(data["remember"])   # 用户的关闭选择不被覆盖
        self.assertEqual(data["max_tokens"], 1024)   # v6 重置为闲聊默认
        self.assertFalse(data["persona_enabled"])

    def test_v4_only_sentinel_skips_v4(self):
        """只有 remember_migrated_v4（v5 前崩溃过）：跳过 v4、只跑 v5+。"""
        data = {"remember": False, "remember_migrated_v4": True,
                "max_tokens": 1024}
        ai_config._migrate(data)
        self.assertFalse(data["remember"])          # v4 未重跑
        self.assertEqual(data["max_tokens"], 1024)  # v5 升 4096 → v6 定版 1024
        self.assertTrue(data["migrated_v5"])
        self.assertTrue(data["migrated_v6"])

    def test_explicit_schema_version_wins(self):
        """_schema_version=当前版本：哨兵键缺失也直接跳过全部迁移。"""
        data = {"max_tokens": 4096,
                "_schema_version": ai_config.SCHEMA_VERSION}
        ai_config._migrate(data)
        self.assertEqual(data["max_tokens"], 4096)   # 未被动过
        self.assertEqual(data["_schema_version"],
                         ai_config.SCHEMA_VERSION)

    def test_v6_resets_tokens_to_defaults(self):
        """v5→v6：闲聊/认真的回复上限统一重置为新默认。"""
        data = {"max_tokens": 8192, "serious_max_tokens": 1024,
                "_schema_version": 5}
        ai_config._migrate(data)
        self.assertEqual(data["max_tokens"], 1024)
        self.assertEqual(data["serious_max_tokens"], 4096)
        self.assertTrue(data["migrated_v6"])

    def test_idempotent(self):
        """同一份配置跑两遍，第二遍不再变化（幂等）。"""
        data = {"system_prompt": "老卡", "max_tokens": 1024}
        ai_config._migrate(data)
        snapshot = dict(data)
        ai_config._migrate(data)
        self.assertEqual(data, snapshot)

    def test_garbage_values_no_raise(self):
        """坏值（max_tokens 非数字等）不抛异常，回退安全默认。"""
        data = {"system_prompt": "x", "max_tokens": "abc"}
        ai_config._migrate(data)          # 不应抛
        self.assertEqual(data["max_tokens"], 1024)   # v5 兜底 → v6 定版

    def test_load_config_end_to_end_migration_saved(self):
        """load_config 对旧文件迁移后落盘一次；二次读取不再迁移。"""
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            plain = Path(td) / "ai_config.json"
            plain.write_text(json.dumps(
                {"api_key": "sk-x", "system_prompt": "老卡",
                 "max_tokens": 1024}), encoding="utf-8")
            orig = (ai_config._plain_path, ai_config._keyring_load,
                    ai_config._keyring_save)
            ai_config._plain_path = lambda: plain
            ai_config._keyring_load = lambda: None
            ai_config._keyring_save = lambda d: (_ for _ in ()).throw(
                RuntimeError("no keyring"))
            try:
                cfg = ai_config.load_config()
                self.assertEqual(cfg["persona_prompt"], "老卡")
                self.assertTrue(cfg["migrated_v6"])
                self.assertEqual(cfg["_schema_version"],
                                 ai_config.SCHEMA_VERSION)
                saved = json.loads(plain.read_text(encoding="utf-8"))
                self.assertEqual(saved["_schema_version"],
                                 ai_config.SCHEMA_VERSION)
                # 二次读取：不再写盘（迁移已固化）
                before = plain.read_text(encoding="utf-8")
                ai_config.load_config()
                self.assertEqual(plain.read_text(encoding="utf-8"), before)
            finally:
                (ai_config._plain_path, ai_config._keyring_load,
                 ai_config._keyring_save) = orig


if __name__ == "__main__":
    unittest.main()
