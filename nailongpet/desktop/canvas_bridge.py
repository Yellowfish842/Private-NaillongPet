"""Canvas 桥：把接口层的数据变成奶龙嘴里的一句话。

接线方式（main.py 里两行）：

    bridge = CanvasBridge(pet)
    pet.canvas_bridge = bridge      # 留引用，别被回收

它只通过 PetWindow 的两个公开入口打交道：四个 sig_* 信号 和 show_bubble()，
不 import pet_window，避免循环依赖。

网络请求放在 QThread 里跑：UI 线程一旦卡住，奶龙就不动了。
"""
import os
import subprocess
import sys
import time
from pathlib import Path

from PyQt5.QtCore import QObject, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QDesktopServices

try:                                        # 作为包运行时
    from ..canvas import api, token_store
except (ImportError, ValueError):           # 直接跑 main.py / 单独拷出来时
    from nailongpet.canvas import api, token_store

# 仓库根（.../Private-NaillongPet）：canvas_bridge.py 在 nailongpet/desktop/ 下
ROOT = Path(__file__).resolve().parents[2]
VIEWER_MODULE = "nailongpet.canvas.viewer"

CACHE_SECONDS = 60          # 60 秒内重复点菜单，不再请求网络
STARTUP_DELAY_MS = 1500     # 启动后多久静默检查一次
BUBBLE_MS = 7000            # 纯文本气泡停留时间
LINES_BUBBLE_MS = 12000     # 可点的作业列表停留久一点，方便去点
MAX_BUBBLE_ITEMS = 4        # 气泡里最多列几条作业


def _short(text, limit=14):
    """把过长的标题截断，气泡宽度有限（MAX_W=260）。"""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 1] + "…"


def _pythonw():
    """优先用 pythonw.exe 启动子进程，省得弹一个黑控制台窗口。"""
    exe = Path(sys.executable)
    quiet = exe.with_name("pythonw.exe")
    if quiet.exists():
        return str(quiet)
    return str(exe)


class CanvasLoader(QThread):
    """后台跑一次 api.snapshot()，结果通过 done 信号交回 UI 线程。"""

    done = pyqtSignal(object)

    def __init__(self, offline=False):
        QThread.__init__(self)
        self.offline = offline

    def run(self):
        try:
            data = api.snapshot(offline=self.offline)
        except Exception as exc:            # 没配 token 这类配置问题会走到这
            data = {"_error": "{0}: {1}".format(type(exc).__name__, exc)}
        self.done.emit(data)


class CanvasBridge(QObject):
    """接管右键菜单里的"作业 / 课表 / 资料"，用气泡汇报。"""

    def __init__(self, pet, offline=False, auto=True):
        QObject.__init__(self)
        self.pet = pet
        self.offline = offline

        self._loader = None
        self._data = None
        self._fetched_at = 0.0
        self._kind = "assignments"

        # PetWindow 的 v1 扩展点：返回 True 表示"这个菜单项我处理了"，
        # 窗口就不会再冒"（待接入）"的占位气泡。
        pet.menu_handler = self._on_menu

        # 气泡里点作业名 → 打开那条作业的 Canvas 页面
        pet.sig_bubble_link.connect(self._on_link_clicked)

        if auto:
            QTimer.singleShot(STARTUP_DELAY_MS, self.auto_check)

    # ================= 菜单 =================
    def _on_menu(self, text):
        if "作业" in text:
            self.refresh("assignments")
            return True
        if "课表" in text:
            self.refresh("schedule")
            return True
        if "资料" in text:
            self.refresh("materials")
            return True
        if "详情" in text:
            self.open_viewer()
            return True
        return False        # 对话等还没做的，交回窗口走占位

    # ================= 取数 =================
    def refresh(self, kind="assignments"):
        self._kind = kind

        if not token_store.get_token():
            self._say("还没配 Canvas token\n运行：python -m nailongpet.canvas.setup_token", 6000)
            return

        # 刚拉过就直接用，避免连点菜单打一串请求
        if self._data is not None and (time.time() - self._fetched_at) < CACHE_SECONDS:
            self._report(self._data, kind)
            return

        if self._loader is not None and self._loader.isRunning():
            self._say("还在问 Canvas，等我一下…", 1500)
            return

        self._say("正在问 Canvas…", 1500)
        self._start_loader()

    def auto_check(self):
        """启动后静默检查：只有"有作业过期"才冒泡，平时不打扰。"""
        if not token_store.get_token():
            return
        self._kind = "auto"
        self._start_loader()

    # ================= 详情窗口 =================
    def open_viewer(self):
        """开一个独立进程跑 nailongpet.canvas.viewer（详情窗口）。

        为什么用子进程而不是在主进程里 new 一个窗口：
          - 拉数据/渲染出错也砸不到桌宠本身；
          - 关掉详情窗口不影响奶龙继续待着。
        子进程不知道我们的 sys.path，所以显式给 PYTHONPATH 和 cwd。
        """
        cmd = [_pythonw(), "-m", VIEWER_MODULE]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT)
        try:
            subprocess.Popen(cmd, cwd=str(ROOT), env=env, close_fds=True)
        except Exception as exc:        # 解释器被删、路径不对等
            self._say("打不开详情窗口：{0}".format(str(exc)[:60]), 5000)
            return
        self._say("正在打开详情窗口…", 1500)

    def _start_loader(self):
        self._loader = CanvasLoader(offline=self.offline)
        self._loader.done.connect(self._on_loaded)
        self._loader.finished.connect(self._on_thread_finished)
        self._loader.start()

    def _on_thread_finished(self):
        # done 一定在 finished 之前发，所以这里可以安全清引用
        self._loader = None

    def _on_loaded(self, data):
        if data.get("_error"):
            self._say("Canvas 没连上：\n" + str(data["_error"])[:70], 7000)
            return
        self._data = data
        self._fetched_at = time.time()
        self._report(data, self._kind)

    # ================= 说人话 =================
    def _report(self, data, kind):
        if kind == "auto":
            self._auto_report(data)
            return

        errors = data.get("errors") or []

        if kind == "assignments":
            self._show_assignments(data, errors)
            return

        if kind == "schedule":
            text = self._schedule_text(data)
        else:
            text = self._materials_text(data)

        if errors:
            text = text + "\n（{0} 处错误，数据可能不全）".format(len(errors))
        self._say(text, BUBBLE_MS)

    def _auto_report(self, data):
        rows, overdue = self._to_hand_in(data)
        if overdue:
            self._say("有 {0} 份作业过期了，点我看看".format(overdue), 5000)

    def _to_hand_in(self, data):
        """从分组结果里挑出"待交"的作业，并按截止时间排好序。

        返回 (rows, overdue)，rows 里每项是 (course, assignment)。
        """
        groups, _stats = api.group_assignments(data.get("assignments") or [])
        rows = []
        overdue = 0
        for section, by_course in groups:
            if section != "To hand in":
                continue
            for course, items in by_course:
                for a in items:
                    rows.append((course, a))
                    if a.get("_overdue"):
                        overdue = overdue + 1

        # 越早截止的越靠前，没有截止时间的排最后
        rows.sort(key=lambda pair: (pair[1].get("due_iso") or "9999"))
        return rows, overdue

    def _show_assignments(self, data, errors=None):
        """作业列表气泡：作业名在前、不显示时间，点名字能打开 Canvas 页面。

        和纯文本气泡的区别是走 show_bubble_lines：
        每一行绑着那条作业的字典，点中后由 _on_link_clicked 处理。
        """
        rows, overdue = self._to_hand_in(data)
        if not rows:
            total = len(data.get("assignments") or [])
            self._say("没有要交的作业 🎉（共 {0} 份）".format(total))
            return

        head = "{0} 份待交".format(len(rows))
        if overdue:
            head = head + "（{0} 份已过期）".format(overdue)
        if errors:
            head = head + " · {0} 处错误".format(len(errors))

        items = []
        for _course, a in rows[:MAX_BUBBLE_ITEMS]:
            label = "· " + (a.get("title") or "未命名")
            if a.get("_overdue"):
                label = label + "（过期）"
            items.append((label, a))

        hidden = len(rows) - len(items)
        if hidden > 0:
            items.append(("… 还有 {0} 份".format(hidden), None))

        self.pet.show_bubble_lines(head, items, LINES_BUBBLE_MS)

    def _on_link_clicked(self, payload):
        """点气泡里的作业名：用默认浏览器打开那条作业的 Canvas 页面。"""
        if not isinstance(payload, dict):
            return
        title = _short(payload.get("title"), 16)
        url = payload.get("url") or ""
        if url:
            QDesktopServices.openUrl(QUrl(url))
            self._say("已打开 · " + title, 2600)
        else:
            self._say(title + "\n（这条作业没有链接）", 3000)

    def _schedule_text(self, data):
        items = data.get("upcoming") or []
        window = data.get("window") or ""
        if not items:
            if window:
                return "这段时间没有日程\n（{0}）".format(window)
            return "这段时间没有日程"

        if window:
            lines = ["接下来 {0}：".format(window)]
        else:
            lines = ["接下来："]
        shown = 0
        for it in items:
            if shown >= 3:
                break
            lines.append("· {0} {1}".format(it.get("when") or "", _short(it.get("title"), 12)))
            shown = shown + 1
        if len(items) > shown:
            lines.append("… 还有 {0} 项".format(len(items) - shown))
        return "\n".join(lines)

    def _materials_text(self, data):
        mats = data.get("materials") or []
        _groups, stats = api.group_materials(mats)
        return "资料：{0} 个文件 · {1} 门课 · {2} 个文件夹".format(
            stats["total"], stats["courses"], stats["folders"]
        )

    def _say(self, text, msec=4000):
        self.pet.show_bubble(text, msec)
