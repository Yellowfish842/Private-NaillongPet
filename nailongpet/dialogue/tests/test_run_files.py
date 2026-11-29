"""run_python 产物文件链路单测：目录快照 / 结果文本 / 解析 / 客户端收集 / 持久化。

产物收集真实跑子进程（只写临时目录小文件，无网络、无副作用）。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nailongpet.dialogue.ai_parts import local_tools
from nailongpet.dialogue.ai_client import ChatClient
from nailongpet.dialogue.chat_parts.common import (
    _generated_files_meta, _plain_messages,
)


def _tool_call(name, code):
    return {"id": "call_1", "type": "function",
            "function": {"name": name,
                         "arguments": json.dumps({"code": code})}}


class RunPythonProductsTests(unittest.TestCase):
    """_tool_run_python：cwd 指到专用目录，新文件出现在结果文本里。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.out_dir = Path(self._tmp.name)
        patcher = mock.patch.object(local_tools, "run_output_dir",
                                    return_value=self.out_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_generated_file_listed(self):
        code = ("open('out.csv', 'w', encoding='utf-8').write('a,b\\n1,2\\n')\n"
                "print('done')")
        out = local_tools._tool_run_python({"code": code}, {})
        self.assertIn("done", out)
        self.assertIn("【已生成的文件", out)
        self.assertIn("out.csv", out)

    def test_no_products_no_section(self):
        out = local_tools._tool_run_python({"code": "print(1+1)"}, {})
        self.assertIn("【代码执行结果】", out)
        self.assertNotIn("【已生成的文件", out)

    def test_error_no_products_section(self):
        out = local_tools._tool_run_python(
            {"code": "open('x.txt','w').write('half')\n1/0"}, {})
        self.assertIn("【代码执行出错", out)
        self.assertNotIn("【已生成的文件", out)

    def test_parse_generated_files(self):
        text = ("【代码执行结果】\nstdout:\ndone\n\n"
                "【已生成的文件（已作为附件展示给用户）】\n"
                "- /tmp/abc/out.csv（9 B）\n"
                "- /tmp/abc/report.txt（12 KB）\n"
                "（这些文件用户已经能看到，回答里提一句文件名即可，"
                "不要把文件内容整段贴进回答。）")
        self.assertEqual(local_tools.parse_generated_files(text),
                         ["/tmp/abc/out.csv", "/tmp/abc/report.txt"])

    def test_parse_no_section(self):
        self.assertEqual(
            local_tools.parse_generated_files("【代码执行结果】\nstdout:\n1"),
            [])


class ClientCollectsFilesTests(unittest.TestCase):
    """ChatClient._exec_tool：run_python 的产物收进 client.output_files。"""

    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out_dir = Path(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_output_files_collected(self):
        patcher = mock.patch.object(local_tools, "run_output_dir",
                                    return_value=self.out_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        client = ChatClient({"api_key": "k"}, [], "hi")
        code = ("open('result.json', 'w', encoding='utf-8')"
                ".write('{\"ok\": true}')\nprint('ok')")
        out = client._exec_tool(_tool_call("run_python", code))
        self.assertIn("【已生成的文件", out)
        self.assertEqual(len(client.output_files), 1)
        path = Path(client.output_files[0])
        self.assertEqual(path.name, "result.json")
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_text(encoding="utf-8"), '{"ok": true}')

    def test_no_duplicates_across_calls(self):
        patcher = mock.patch.object(local_tools, "run_output_dir",
                                    return_value=self.out_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        client = ChatClient({"api_key": "k"}, [], "hi")
        code = "open('dup.txt','w').write('x')"
        client._exec_tool(_tool_call("run_python", code))
        # 同名文件第二次执行（内容没变 → 不算新增产物）
        client._exec_tool(_tool_call("run_python", code + "\nprint('again')"))
        names = [Path(p).name for p in client.output_files]
        self.assertEqual(names.count("dup.txt"), 1)


class GeneratedFilesMetaTests(unittest.TestCase):
    """_generated_files_meta：路径 → 附件卡片 meta；不存在的丢弃。"""

    def test_meta_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "报告.txt"
            p.write_text("hello", encoding="utf-8")
            metas = _generated_files_meta([str(p)])
            self.assertEqual(len(metas), 1)
            meta = metas[0]
            self.assertEqual(meta["name"], "报告.txt")
            self.assertEqual(meta["path"], str(p))
            self.assertIn("kind", meta)
            self.assertIn("icon", meta)
            self.assertTrue(meta["size"])

    def test_missing_file_dropped(self):
        self.assertEqual(_generated_files_meta(["/nonexistent/x.txt"]), [])

    def test_cap_nine(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = []
            for i in range(12):
                p = Path(tmp) / ("f%d.txt" % i)
                p.write_text("x", encoding="utf-8")
                paths.append(str(p))
            self.assertEqual(len(_generated_files_meta(paths)), 9)


class PlainMessagesKeepsFilesTests(unittest.TestCase):
    """_plain_messages：assistant 的 files 元信息随历史落盘。"""

    def test_files_kept(self):
        msgs = [{"role": "assistant", "content": "生成好了",
                 "tokens": {"total": 5},
                 "files": [{"path": "/tmp/a.txt", "name": "a.txt",
                            "kind": "txt", "icon": "📄", "size": "5 B"}]}]
        plain = _plain_messages(msgs)
        self.assertEqual(plain[0]["files"][0]["name"], "a.txt")

    def test_user_files_dropped(self):
        msgs = [{"role": "user", "content": "hi",
                 "files": [{"path": "/tmp/a.txt", "name": "a.txt"}]}]
        self.assertNotIn("files", _plain_messages(msgs)[0])


if __name__ == "__main__":
    unittest.main()
