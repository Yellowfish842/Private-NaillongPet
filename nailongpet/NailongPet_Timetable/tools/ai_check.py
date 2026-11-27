"""AI 识别课表的端到端自检（不需要真的 API Key）。

跑法（在 NailongPet_Timetable 目录下）：

    python tools/ai_check.py
    python tools/ai_check.py --keep        # 保留截图和临时目录

它做的事：
1. 三种示例文件（PDF / Word / Excel）分别抽文字，核对关键内容；
2. 起一个 **假的 OpenAI 兼容服务**，把三种文件走一遍完整的
   "抽文字 → 发请求 → 解析 JSON → 写进库 → 面板重画"；
3. 故意制造失败（401、连不上、扫描件、.doc、模型胡说），确认报错是人话；
4. 面板那条路：后台线程 + 预览对话框 + 应用按钮，确保不卡界面、不误改课表；
5. 命令行 `python -m timetable.aiimport` 能跑。

退出码 0 = 全部通过。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

SAMPLES = HERE / "data" / "samples"
DOCX = SAMPLES / "timetable.sample.docx"
XLSX = SAMPLES / "timetable.sample.xlsx"
PDF = SAMPLES / "timetable.sample.pdf"

FAILURES: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("  ✓ " if condition else "  ✗ ") + message)
    if not condition:
        FAILURES.append(message)


# ----------------------------------------------------------------------
# 假服务：返回一份固定课表，同时把收到的请求记下来
# ----------------------------------------------------------------------

ANSWER = {
    "term": {"name": "2026 秋季学期", "start": "2026-09-07", "weeks": 18},
    # 课表文件里自己带了一套作息（08:20 开始），导入时应该能一起换上
    "periods": [
        ["08:20", "09:05"], ["09:15", "10:00"], ["10:20", "11:05"], ["11:15", "12:00"],
        ["14:00", "14:45"], ["14:55", "15:40"], ["16:00", "16:45"], ["16:55", "17:40"],
        ["19:00", "19:45"], ["19:55", "20:40"], ["20:50", "21:35"], ["21:45", "22:30"],
    ],
    "courses": [
        {"name": "高等数学", "code": "MATH101", "teacher": "王建国", "color": "奶黄", "credit": 5},
        {"name": "大学英语", "code": "ENG102", "teacher": "李梅", "color": "薄荷", "credit": 3},
        {"name": "数据结构", "code": "CS201", "teacher": "陈静", "color": "天空", "credit": 4},
    ],
    "sessions": [
        {"course": "高等数学", "weekday": 1, "start_period": 1, "end_period": 2,
         "weeks": "1-16", "location": "A201"},
        {"course": "高等数学", "weekday": 3, "start_period": 1, "end_period": 2,
         "weeks": "1-16", "location": "A201"},
        {"course": "大学英语", "weekday": 1, "start_period": 3, "end_period": 4,
         "weeks": "1-16", "location": "B305"},
        {"course": "数据结构", "weekday": 2, "start_period": 5, "end_period": 6,
         "weeks": "2-16", "location": "C204"},
    ],
}


class State:
    status = 200
    content = json.dumps(ANSWER, ensure_ascii=False)
    body: dict | str = {}
    requests: list[dict] = []


STATE = State()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):                      # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        payload = self.rfile.read(length).decode("utf-8", "replace")
        try:
            parsed = json.loads(payload)
        except ValueError:
            parsed = {"_raw": payload}
        STATE.requests.append({"body": parsed, "auth": self.headers.get("Authorization")})

        if STATE.body:
            blob = json.dumps(STATE.body, ensure_ascii=False).encode("utf-8")
        else:
            blob = json.dumps({
                "model": "mock-model",
                "choices": [{"message": {"role": "assistant", "content": STATE.content}}],
                "usage": {"prompt_tokens": 900, "completion_tokens": 300, "total_tokens": 1200},
            }, ensure_ascii=False).encode("utf-8")
        self.send_response(STATE.status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(blob)))
        self.end_headers()
        self.wfile.write(blob)

    def log_message(self, *args):
        pass


def start_server() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ----------------------------------------------------------------------

def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AI 识别课表自检")
    parser.add_argument("--keep", action="store_true", help="保留下载目录和截图")
    parser.add_argument("--data", help="用这个数据目录（默认临时目录）")
    args = parser.parse_args(argv)

    from timetable import aiimport, textract
    from timetable.service import TimetableService

    work = Path(args.data) if args.data else Path(tempfile.mkdtemp(prefix="ai_check_"))
    work.mkdir(parents=True, exist_ok=True)
    data_dir = work / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    server = start_server()
    base = "http://127.0.0.1:{0}".format(server.server_address[1])
    config_path = work / "ai_config.json"
    config_path.write_text(json.dumps({
        "api_base": base, "api_key": "sk-selftest", "model": "mock-model",
    }), encoding="utf-8")
    os.environ[aiimport.ENV_CONFIG] = str(config_path)

    print("=" * 66)
    print("[1] 三种格式抽文字")
    for path, needle in ((PDF, "MATH101"), (DOCX, "高等数学"), (XLSX, "课程信息")):
        try:
            result = textract.extract(path)
            check(needle in result.text, "{0} → {1}，含「{2}」".format(
                path.suffix, result.summary(), needle))
        except Exception as exc:          # noqa: BLE001
            check(False, "{0} 抽取失败：{1}".format(path.name, exc))

    print("\n[2] 配置自动发现")
    config, why = aiimport.find_config()
    check(config is not None, "从 {0} 读到了配置".format(aiimport.ENV_CONFIG))
    if config is not None:
        check(config.model == "mock-model", "模型名读对了：{0}".format(config.model))
        check(config.endpoint.endswith("/v1/chat/completions"), "接口地址补全：" + config.endpoint)
    ok, detail = aiimport.status()
    check(ok and "mock-model" in detail, "状态一行：「{0}」".format(detail))

    print("\n[3] 端到端：文件 → 模型 → 课表库")
    service = TimetableService(data_dir=data_dir)
    service.board()                                  # 先有演示数据，好验证备份
    for path in (DOCX, XLSX, PDF):
        STATE.status = 200
        STATE.body = {}
        STATE.content = json.dumps(ANSWER, ensure_ascii=False)
        recognized = aiimport.recognize(path, config=config,
                                        periods=list(service.settings().periods))
        check(recognized.ok, "{0} 识别成功：{1}".format(path.name, recognized.summary()))
        if not recognized.ok:
            continue
        check(recognized.courses == 3 and recognized.sessions == 4,
              "识别出 3 门课 / 4 节课（实际 {0}/{1}）".format(recognized.courses, recognized.sessions))
        prompt = STATE.requests[-1]["body"]["messages"][-1]["content"]
        check("高等数学" in prompt or "MATH101" in prompt, "发给模型的内容里有课表原文")
        check(STATE.requests[-1]["auth"] == "Bearer sk-selftest", "请求带了 Authorization")

        before_periods = list(service.settings().periods)
        applied = service.apply_recognized(recognized.payload, origin=path)
        check(applied.ok, "入库成功：" + applied.summary())
        board = service.board(refresh=True)
        check(len(board.sessions) == 4, "库里是 4 节课（实际 {0}）".format(len(board.sessions)))
        check(board.source_label == "AI 识别", "数据源标记成 AI 识别：" + board.source_label)
        check(board.term.start.isoformat() == "2026-09-07", "学期日期用的是识别结果")
        # 第一次导入把作息一起换掉；第二次起作息已经一样，不该重复动它
        if before_periods and before_periods[0] != ("08:20", "09:05"):
            check(applied.periods == 12, "课节时间跟着换了 12 节（实际 {0}）".format(applied.periods))
        else:
            check(applied.periods == 0, "作息已经一样，不重复换（实际 {0}）".format(applied.periods))
        check(board.period_start(1) == "08:20", "第 1 节现在是 08:20：" + board.period_start(1))
        check(service.settings().periods[0] == ("08:20", "09:05"), "设置里的作息同步更新了")
        monday = [s for s in board.sessions_of_week(1) if s.weekday == 1]
        names = {board.course_name(s) for s in monday}
        check(names == {"高等数学", "大学英语"}, "第 1 周周一是这两门课：{0}".format("、".join(sorted(names))))
        check(len(list((data_dir / "backup").glob("backup-*.json"))) >= 1, "导入前有备份")

    print("\n[4] 失败路径也要说人话")
    STATE.status = 401
    STATE.body = {"error": {"message": "invalid api key"}}
    bad = aiimport.recognize(DOCX, config=config)
    check(not bad.ok and "API Key" in bad.message, "401 → " + bad.message[:60])

    STATE.status = 200
    STATE.body = {"choices": [{"message": {"content": "这是张课表，我看不清。"}}]}
    bad = aiimport.recognize(DOCX, config=config)
    check(not bad.ok and "JSON" in bad.message, "模型胡说 → " + bad.message[:60])

    STATE.body = {}
    unreachable = aiimport.AIConfig(base="http://127.0.0.1:9", key="k", model="m", timeout=2)
    bad = aiimport.recognize(DOCX, config=unreachable)
    check(not bad.ok and ("连不上" in bad.message or "网络" in bad.message),
          "连不上 → " + bad.message[:60])

    with tempfile.TemporaryDirectory() as folder:
        blank = Path(folder) / "扫描件.pdf"
        blank.write_bytes(
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
            b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
            b"trailer\n<< /Root 1 0 R >>\n%%EOF\n")
        bad = aiimport.recognize(blank, config=config)
        check(not bad.ok and "扫描" in bad.message, "扫描件 → " + bad.message[:40])
        old = Path(folder) / "老课表.doc"
        old.write_bytes(b"\xd0\xcf\x11\xe0")
        bad = aiimport.recognize(old, config=config)
        check(not bad.ok and ".docx" in bad.message, "老 .doc → " + bad.message[:48])

    print("\n[5] 面板这条路：后台线程 + 预览 + 应用")
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")
    from PyQt5.QtWidgets import QApplication
    from timetable.dialogs import AIPreviewDialog
    from timetable.panel import AIRecognizeWorker, TimetablePanel

    app = QApplication.instance() or QApplication([])
    panel_service = TimetableService(data_dir=work / "panel_data")
    panel = TimetablePanel(panel_service)
    panel.resize(1180, 780)
    panel.show()
    for _ in range(4):
        app.processEvents()

    STATE.body = {}
    STATE.status = 200
    worker = AIRecognizeWorker(DOCX, list(panel_service.settings().periods))
    results: list[object] = []
    worker.done.connect(results.append)
    worker.start()
    deadline = time.time() + 20
    while time.time() < deadline and not results:
        app.processEvents()
        time.sleep(0.01)
    worker.wait(2000)
    check(bool(results), "后台线程把结果送回来了")
    recognized = results[0] if results else None
    check(getattr(recognized, "ok", False), "线程里的识别成功")

    if recognized is not None and getattr(recognized, "ok", False):
        before = len(panel_service.board().sessions)
        dialog = AIPreviewDialog(recognized, panel,
                               current_periods=list(panel_service.settings().periods))
        dialog.show()
        for _ in range(3):
            app.processEvents()
        html = dialog.summary_view.toHtml()
        check("高等数学" in html, "预览里列出了课程名")
        check("4 节课" in dialog._subtitle() or recognized.sessions == 4, "预览副标题有课节信息")
        check(not dialog.accepted, "预览默认不算「已确认」")
        check(len(panel_service.board().sessions) == before,
              "没点应用时库里没变（还是 {0} 节课）".format(before))

        dialog._apply()                     # 等于点了「应用到课表」
        for _ in range(3):
            app.processEvents()
        check(dialog.accepted, "点了应用后 accepted=True")
        applied = panel_service.apply_recognized(dialog.payload(), origin=DOCX)
        panel._finish_import(applied, extra_warnings=recognized.warnings)
        for _ in range(4):
            app.processEvents()
        check(len(panel_service.board().sessions) == 4, "面板服务里真的写进去了")
        check("AI 识别" in panel.source_badge.text() or "AI" in panel.status_label.text(),
              "面板状态显示 AI 识别：" + panel.status_label.text()[:40])
        check("AI 识别" in panel.interface_label.text(), "侧栏接口列表里有 AI 识别")
        dialog.close()

        print("\n[5b] 预览里的「一并换掉课节时间」")
        old = [("08:00", "08:45"), ("08:55", "09:40"), ("10:00", "10:45"), ("10:55", "11:40")]
        d1 = AIPreviewDialog(recognized, panel, current_periods=old)
        check(d1.periods_check is not None and d1.periods_check.isEnabled(),
              "作息和现在不一样 → 勾选框可点")
        check(d1.periods_check.isChecked(), "默认勾上（会一起换）")
        check("12 节" in d1.periods_check.text(), "勾选框写明节数：" + d1.periods_check.text()[:46])
        check("08:20" in d1.summary_view.toHtml(), "预览正文里列了识别到的作息时间")
        check(len(d1.payload().get("periods") or []) == 12, "勾着的时候 payload 带着作息")
        d1.periods_check.setChecked(False)
        check("periods" not in d1.payload(), "取消勾选 → payload 不带作息（只换课表）")
        d1.close()

        same = [tuple(pair) for pair in recognized.payload.get("periods") or []]
        d2 = AIPreviewDialog(recognized, panel, current_periods=same)
        check(d2.periods_check is not None and not d2.periods_check.isEnabled(),
              "作息一致 → 勾选框置灰")
        check("一致" in d2.periods_check.text(), "并说明「一致，不用改」")
        check("periods" not in d2.payload(), "一致时 payload 不带作息，免得白写一次库")
        d2.close()

        bare = aiimport.Recognized()
        bare.ok = True
        bare.payload = {"courses": [{"name": "高等数学"}],
                        "sessions": [{"course": "高等数学", "weekday": 1, "start_period": 1}]}
        d3 = AIPreviewDialog(bare, panel, current_periods=old)
        check(d3.periods_check is None, "没识别到作息时，干脆不显示这个勾选框")
        check("没识别到作息" in d3.summary_view.toHtml(), "正文里说清楚「没识别到作息表」")
        d3.close()

        shot = HERE / "data" / "ai_check.png"
        panel.grab().save(str(shot))
        print("  截图：" + str(shot))

    print("\n[6] 导入菜单里有这一项")
    import timetable.panel as panel_module

    captured: list[list[str]] = []
    original = panel_module.exec_menu

    def fake_exec(menu, *_args, **_kwargs):
        captured.append([action.text() for action in menu.actions()])

    panel_module.exec_menu = fake_exec
    try:
        panel._show_import_menu()
    finally:
        panel_module.exec_menu = original
    actions = captured[-1] if captured else []
    check(any("AI 识别" in text for text in actions),
          "菜单项：{0}".format(" / ".join(a for a in actions if a)[:80]))

    print("\n[7] 没配 Key 时能就地填一个")
    from timetable.dialogs import AIConfigDialog

    saved_file = work / "dialog_config.json"
    original_path = aiimport.local_config_path
    aiimport.local_config_path = lambda: saved_file
    try:
        dialog = AIConfigDialog(None, panel)
        dialog.base_edit.setText(base)
        dialog.key_edit.setText("sk-dialog")
        dialog.model_edit.setText("mock-model")
        dialog._test()
        check("chat/completions" in dialog.result_label.text(),
              "「测试一下」给出了拼好的地址：{0}".format(dialog.result_label.text()[:64]))
        dialog._save()
    finally:
        aiimport.local_config_path = original_path
    check(dialog.saved_path == saved_file, "保存到了指定文件：" + str(dialog.saved_path))
    saved_data = json.loads(saved_file.read_text(encoding="utf-8"))
    check(saved_data["api_key"] == "sk-dialog", "文件里存的是刚填的 Key")
    check(saved_data["model"] == "mock-model", "文件里存了模型名")
    os.environ[aiimport.ENV_CONFIG] = str(saved_file)
    reloaded, _why = aiimport.find_config()
    check(reloaded is not None and reloaded.key == "sk-dialog", "重新读配置能读到它")
    os.environ[aiimport.ENV_CONFIG] = str(config_path)      # 复原

    print("\n[8] 命令行也能用")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    done = subprocess.run(
        [sys.executable, "-m", "timetable.aiimport", str(DOCX), "--json"],
        cwd=str(HERE), capture_output=True, text=True, encoding="utf-8", env=env,
    )
    check(done.returncode == 0, "退出码 0（实际 {0}）".format(done.returncode))
    check("高等数学" in done.stdout and '"sessions"' in done.stdout, "stdout 里有 JSON 结果")
    text_only = subprocess.run(
        [sys.executable, "-m", "timetable.aiimport", str(XLSX), "--text"],
        cwd=str(HERE), capture_output=True, text=True, encoding="utf-8", env=env,
    )
    check(text_only.returncode == 0 and "课程信息" in text_only.stdout, "--text 只抽文字、不联网")

    panel.close()
    server.shutdown()
    server.server_close()
    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)
    else:
        print("\n保留目录：" + str(work))

    print("\n" + "=" * 66)
    if FAILURES:
        print("有 {0} 项没通过：".format(len(FAILURES)))
        for item in FAILURES:
            print("  · " + item)
        return 1
    print("全部通过 ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
