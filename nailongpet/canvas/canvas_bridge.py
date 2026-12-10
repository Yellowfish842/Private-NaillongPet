import os
import subprocess
import sys
import time
from datetime import datetime,timedelta,timezone
from pathlib import Path

from PyQt5.QtCore import QObject,QThread,QTimer,pyqtSignal

from . import api,token_store

ROOT=Path(__file__).resolve().parents[2]
VIEWER_MODULE="nailongpet.canvas.viewer"
CACHE_SECONDS=60
MAX_ITEMS=5
QUIET_AFTER_DAYS=7
_active_loaders=set()
class Loader(QThread):
    done=pyqtSignal(object)
    def run(self):
        try:
            self.done.emit(api.snapshot())
        except Exception as exc:
            self.done.emit({"_error": str(exc)})
class CanvasBridge(QObject):
    def __init__(self,pet,auto=True,attach_menu=True):
        QObject.__init__(self,pet)
        self.pet=pet
        self._loader=None
        self._data=None
        self._at=0.0
        self._kind="assignments"
        self._viewer=None
        self._requested=False
        self._shutting_down=False
        if attach_menu:
            pet.menu_handler=self._on_menu
        pet.sig_bubble_link.connect(self._on_link_clicked)
        if auto:
            QTimer.singleShot(1500,self._auto)
    def _on_menu(self,text):
        for word,kind in (("作业","assignments"),("资料","materials")):
            if word in text:
                self.refresh(kind)
                return True
        if "详情" in text:
            self.open_viewer()
            return True
        return False
    def refresh(self,kind="assignments"):
        self._kind=kind
        self._requested=True
        if not (os.environ.get("CANVAS_TOKEN","").strip() or token_store.get_token()):
            self._ask_token()
            return
        if self._data and time.time() - self._at<CACHE_SECONDS:
            self._report(self._data)
            return
        if self._start_loader():
            self._say("正在问 Canvas…",1500)
        else:
            self._say("还在问 Canvas，等我一下…",1500)
    def _start_loader(self):
        if self._loader is not None or self._shutting_down:
            return False
        loader=Loader()
        _active_loaders.add(loader)
        loader.finished.connect(lambda: _active_loaders.discard(loader))
        loader.finished.connect(loader.deleteLater)
        self._loader=loader
        loader.done.connect(self._on_loaded)
        loader.finished.connect(self._loader_finished)
        loader.start()
        return True
    def _loader_finished(self):
        loader=self.sender()
        if self._loader is loader:
            self._loader=None
    def _auto(self):
        if (not self._requested and not self._shutting_down
                and (os.environ.get("CANVAS_TOKEN","").strip() or token_store.get_token())):
            self._kind="auto"
            self._start_loader()
    def _on_loaded(self,data):
        if self._shutting_down:
            return
        if data.get("_error"):
            text=data["_error"]
            if "401" in text or "revoked" in text.lower():
                self._ask_token("Canvas 访问令牌失效了")
            elif self._kind!="auto":
                self._say("Canvas 没连上：\n" + text[:70],7000)
            return
        self._data,self._at=data,time.time()
        self._report(data)
    def shutdown(self):
        self._shutting_down=True
        if self._loader is not None:
            self._loader.requestInterruption()
            self._loader.quit()
            if not self._loader.isRunning():
                self._loader.deleteLater()
            self._loader=None
    def _report(self,data):
        if self._kind=="auto":
            _rows,overdue=self._to_hand_in(data)
            if overdue:
                self._say("有 {0} 份作业过期了，点我看看".format(overdue),5000)
        elif self._kind=="assignments":
            self._show_assignments(data)
        else:
            _g,stats=api.group_materials(data.get("materials") or [])
            self._say("资料：{0} 个文件 · {1} 门课 · {2} 个文件夹{3}".format(
                stats["total"],stats["courses"],stats["folders"],self._tail(data)),7000)
    def _tail(self,data):
        errors=data.get("errors") or []
        return "\n（{0} 处错误，数据可能不全）".format(len(errors)) if errors else ""
    def _to_hand_in(self,data):
        groups,_stats=api.group_assignments(data.get("assignments") or [])
        rows=[(course,a)
                for section,by_course in groups if section=="待提交"
                for course,items in by_course for a in items]
        rows.sort(key=lambda pair: pair[1].get("due_iso") or "9999")

        cutoff=datetime.now(timezone.utc) - timedelta(days=QUIET_AFTER_DAYS)
        kept=[]
        for course,a in rows:
            due=a.get("due_iso")
            if due:
                try:
                    dt=datetime.fromisoformat(due)
                except ValueError:
                    dt=None
                if dt is not None:
                    if dt.tzinfo is None:
                        dt=dt.replace(tzinfo=timezone.utc)
                    if dt<cutoff:
                        continue
            kept.append((course,a))
        return kept,sum(1 for _c,a in kept if a.get("_overdue"))
    def _show_assignments(self,data):
        rows,overdue=self._to_hand_in(data)
        if not rows:
            self._say("没有待交作业，玩会儿吧～" + self._tail(data),5000)
            return
        items=[("· " + a.get("title","") + ("（过期）" if a.get("_overdue") else ""),a)
                 for _c,a in rows[:MAX_ITEMS]]
        if len(rows)>MAX_ITEMS:
            items.append(("… 还有 {0} 份".format(len(rows) - MAX_ITEMS),None))
        head="{0} 份待交".format(len(rows))
        if overdue:
            head += "（{0} 份已过期）".format(overdue)
        self.pet.show_bubble_lines(head,items,12000)
    def _ask_token(self,head="还没配置 Canvas 访问令牌"):
        self.pet.show_bubble_lines(head,[("· 点这里填写 Canvas 访问令牌",{"action": "settings"})],12000)
    def _say(self,text,msec=3000):
        self.pet.show_bubble(text,msec)
    def open_viewer(self,note="正在打开详情窗口…",focus=None,settings=False):
        alive=self._viewer is not None and getattr(self._viewer,"poll",lambda: 1)() is None
        if alive:
            self._say("详情窗口已经开着了，切过去看吧",2500)
            return False
        cmd=[_pythonw(),"-m",VIEWER_MODULE]
        if focus:
            cmd += ["--focus",focus]
        if settings:
            cmd += ["--settings"]
        try:
            self._viewer=subprocess.Popen(cmd,cwd=str(ROOT),
                                            env=dict(os.environ,PYTHONPATH=str(ROOT)),
                                            close_fds=True)
        except Exception as exc:
            self._viewer=None
            self._say("打不开详情窗口：{0}".format(str(exc)[:60]),5000)
            return False
        if note:
            self._say(note,3000)
        return True
    def _on_link_clicked(self,payload):
        if isinstance(payload,dict):
            if payload.get("action")=="settings":
                self.open_viewer("在详情窗口里点“设置”填写访问令牌",settings=True)
                return
            title=(payload.get("title") or "").strip()
            self.open_viewer("已打开详情窗口 · " + title[:18],focus=title)
def _pythonw():
    exe=Path(sys.executable)
    if os.name=="nt":
        cand=exe.with_name("pythonw.exe")
        return str(cand if cand.exists() else exe)
    return str(exe)
