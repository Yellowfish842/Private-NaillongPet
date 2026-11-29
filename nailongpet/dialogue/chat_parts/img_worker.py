"""图片下载线程：把回复里的图片直链在后台批量下载进本地缓存。

UI 侧约定（send_mixin）：
    worker = ImageFetchWorker(urls)
    worker.sig_one.connect(...)      # 每下载成功一张：(url, 本地路径)
    worker.sig_done_all.connect(...) # 全部结束：(成功张数)
窗口关闭时对未结束的 worker 调 stop() + wait()（见 window_mixin.closeEvent）。
"""
from PyQt5.QtCore import QThread, pyqtSignal

try:
    from ..ai_parts.imgfetch import download_image
except ImportError:          # 被当成普通脚本运行
    from ai_parts.imgfetch import download_image


class ImageFetchWorker(QThread):
    """一次回复的图片批量下载。下载在子线程逐张串行进行，
    每张成功即发 sig_one——UI 收到后合批重画气泡，图片逐张浮现。"""

    sig_one = pyqtSignal(str, str)     # url, 本地路径
    sig_done_all = pyqtSignal(int)     # 成功张数

    def __init__(self, urls, parent=None):
        super().__init__(parent)
        self._urls = list(urls or [])
        self._stop = False

    def stop(self):
        """请求尽快停止（当前张下载完即不再继续下一张）。"""
        self._stop = True

    def run(self):
        ok = 0
        for url in self._urls:
            if self._stop:
                break
            path = download_image(url)
            if path:
                ok += 1
                self.sig_one.emit(url, path)
        self.sig_done_all.emit(ok)
