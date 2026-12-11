from PyQt5.QtCore import QThread, pyqtSignal

from ..ai_parts.imgfetch import download_image


class ImageFetchWorker(QThread):
    sig_one = pyqtSignal(str, str)
    sig_done_all = pyqtSignal(int)

    def __init__(self, urls, parent=None):
        super().__init__(parent)
        self._urls = list(urls or [])
        self._stop = False

    def stop(self):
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
