"""petlog（证据管道）单测：纯标准库，不联网、不依赖 Qt（Qt 桥接缺失时自动跳过）。"""
import logging
import logging.handlers
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from nailongpet import petlog


class PetlogTestBase(unittest.TestCase):
    """公共脚手架：每个用例独立临时日志目录，测完彻底还原。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="petlog-test-")
        os.environ["NAILONGPET_LOG_DIR"] = self._tmp.name
        petlog.reset()
        self.addCleanup(self._teardown)

    def _teardown(self):
        petlog.reset()
        os.environ.pop("NAILONGPET_LOG_DIR", None)
        self._tmp.cleanup()

    def _log_file(self) -> Path:
        return Path(self._tmp.name) / "nailongpet.log"

    def _read_log(self) -> str:
        p = self._log_file()
        return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


class SetupTests(PetlogTestBase):

    def test_setup_returns_log_path_in_override_dir(self):
        path = petlog.setup_logging(console=False)
        self.assertEqual(path, self._log_file())

    def test_records_land_in_file(self):
        petlog.setup_logging(console=False)
        petlog.get_logger("probe").info("hello-evidence-123")
        petlog.reset()
        self.assertIn("hello-evidence-123", self._read_log())

    def test_setup_is_idempotent(self):
        petlog.setup_logging(console=False)
        petlog.setup_logging(console=False)   # 第二次必须无效果
        root = logging.getLogger()
        file_handlers = [h for h in root.handlers
                         if isinstance(h, logging.handlers.RotatingFileHandler)]
        self.assertEqual(len(file_handlers), 1)
        petlog.reset()

    def test_reset_restores_stderr(self):
        before = sys.stderr
        petlog.setup_logging(console=False)
        self.assertIsNot(sys.stderr, before)   # 已被 tee 包住
        petlog.reset()
        self.assertIs(sys.stderr, before)      # 已还原

    def test_reset_restores_excepthooks(self):
        before = sys.excepthook
        before_thread = threading.excepthook
        petlog.setup_logging(console=False)
        self.assertIsNot(sys.excepthook, before)
        petlog.reset()
        self.assertIs(sys.excepthook, before)
        self.assertIs(threading.excepthook, before_thread)


class CaptureTests(PetlogTestBase):
    """五类自动捕获的现场，各自都要能在日志里找到。"""

    def test_uncaught_main_thread_exception(self):
        petlog.setup_logging(console=False)
        try:
            raise ValueError("boom-main-456")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        petlog.reset()
        content = self._read_log()
        self.assertIn("boom-main-456", content)
        self.assertIn("未捕获异常（主线程）", content)
        self.assertIn("Traceback", content)

    def test_uncaught_thread_exception(self):
        petlog.setup_logging(console=False)
        args = threading.ExceptHookArgs(
            (ValueError, ValueError("boom-thread-789"), None, None))
        threading.excepthook(args)
        petlog.reset()
        content = self._read_log()
        self.assertIn("boom-thread-789", content)
        self.assertIn("未捕获异常（线程", content)

    def test_stderr_is_mirrored_into_log(self):
        petlog.setup_logging(console=False)
        print("stderr-probe-abc", file=sys.stderr)
        print("半行没有换行", end="", file=sys.stderr)   # 缓冲区里悬着的半行不丢
        petlog.reset()
        content = self._read_log()
        self.assertIn("stderr-probe-abc", content)

    def test_stderr_lines_do_not_double_print(self):
        # 镜像行只进文件；透传只走原装 stderr。模拟统计"控制台看到几遍"。
        seen = []

        class FakeOriginal:
            def write(self, text):
                seen.append(text)
                return len(text)

            def flush(self):
                pass

            def isatty(self):
                return False

        petlog._STATE["orig_stderr"] = None
        tee = petlog._StderrTee(FakeOriginal(), logging.NullHandler())

        # 直接连一个只进内存的 logger，验证"一行 stderr = 一次记录 + 一次透传"
        records = []

        class CaptureHandler(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        capture = CaptureHandler()
        stderr_logger = logging.getLogger(petlog._STDERR_LOGGER_NAME)
        stderr_logger.addHandler(capture)
        self.addCleanup(stderr_logger.removeHandler, capture)
        tee.write("only-once\n")
        self.assertEqual(seen, ["only-once\n"])       # 透传一次
        self.assertEqual(records, ["only-once"])      # 落日志一次


class BugReportTests(PetlogTestBase):

    def test_report_contains_error_env_and_count(self):
        petlog.setup_logging(console=False)
        petlog.get_logger("probe").error("report-probe-xyz")
        report = petlog.bug_report()
        self.assertIn("report-probe-xyz", report)
        self.assertIn("平台:", report)
        self.assertIn("Python:", report)
        self.assertIn("ERROR/CRITICAL 条数: 1", report)

    def test_report_without_log_file(self):
        report = petlog.bug_report()
        self.assertIn("日志文件还不存在", report)


class DecoratorTests(PetlogTestBase):

    def test_log_errors_logs_and_reraises(self):
        petlog.setup_logging(console=False)

        @petlog.log_errors
        def boom():
            raise RuntimeError("decorator-probe")

        with self.assertRaises(RuntimeError):
            boom()
        petlog.reset()
        self.assertIn("decorator-probe", self._read_log())

    def test_log_errors_with_custom_label(self):
        petlog.setup_logging(console=False)

        @petlog.log_errors("Canvas 拉取")
        def boom():
            raise RuntimeError("labeled-probe")

        with self.assertRaises(RuntimeError):
            boom()
        petlog.reset()
        content = self._read_log()
        self.assertIn("Canvas 拉取", content)
        self.assertIn("labeled-probe", content)

    def test_log_errors_passes_through_return_value(self):
        @petlog.log_errors
        def fine():
            return 42

        self.assertEqual(fine(), 42)


class ClearTests(PetlogTestBase):

    def test_clear_moves_log_to_timestamped_backup(self):
        petlog.setup_logging(console=False)
        petlog.get_logger("probe").info("pre-clear-marker")
        dst = petlog.clear()
        self.assertIsNotNone(dst)
        self.assertFalse(self._log_file().exists())
        self.assertIn("pre-clear-marker", dst.read_text(encoding="utf-8"))

    def test_clear_without_log_is_noop(self):
        self.assertIsNone(petlog.clear())


if __name__ == "__main__":
    unittest.main()
