"""Offline KaTeX chat renderer backed by PyQt5 QWebEngineView."""
import json
import os
from pathlib import Path

os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

from PyQt5.QtCore import QObject, QUrl, pyqtSignal, pyqtSlot
from PyQt5.QtWebChannel import QWebChannel
from PyQt5.QtWebEngineWidgets import QWebEngineSettings, QWebEngineView


class _ChatBridge(QObject):
    """Expose checkbox selection events from the local chat page."""

    def __init__(self, view):
        super().__init__(view)
        self._view = view

    @pyqtSlot(str, bool)
    def select(self, message_id, selected):
        self._view.selection_changed.emit(message_id, selected)


class KatexChatView(QWebEngineView):
    """Render chat messages with local KaTeX and fast edge overscroll feedback."""

    ready = pyqtSignal()
    selection_changed = pyqtSignal(str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._root = Path(__file__).resolve().parent / "web"
        self._messages = []
        self._loaded = False
        self._channel = QWebChannel(self.page())
        self._bridge = _ChatBridge(self)
        self._channel.registerObject("chatBridge", self._bridge)
        self.page().setWebChannel(self._channel)
        settings = self.settings()
        settings.setAttribute(QWebEngineSettings.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, False)
        self.loadFinished.connect(self._on_loaded)
        self.setHtml(self._shell(), QUrl.fromLocalFile(str(self._root) + "/"))

    def _on_loaded(self, ok):
        self._loaded = bool(ok)
        if ok:
            self.ready.emit()
            self.set_chat_html(self._messages)

    def _shell(self):
        return r'''<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="katex.min.css">
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<script src="katex.min.js"></script>
<style>
:root { color-scheme: light; }
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; background: transparent; }
html { overscroll-behavior-x: none; overscroll-behavior-y: none; }
body { color: #4d3824; font: 13px -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
       overflow-x: hidden; overflow-y: auto; overscroll-behavior-x: none; overscroll-behavior-y: none; padding: 8px; }
#chat { width: 100%; min-width: 0; }
.message { margin: 6px 0 12px; min-width: 0; }
.who { color: #b08d4f; font-size: 11px; margin-bottom: 3px; }
.content { min-width: 0; line-height: 1.55; overflow-wrap: anywhere; word-break: break-word; }
.math-block { display: block; width: 100%; min-width: 0; max-width: 100%; padding: .35rem .5rem;
              margin: .75rem 0; overflow-x: auto; overflow-y: visible; line-height: normal; }
.math-block .katex-display { margin: 0; overflow-x: visible; overflow-y: visible;
                              padding: .15rem .25rem; min-width: max-content; }
.math-inline { overflow-wrap: normal; }
pre { margin: 6px 0; padding: 7px 9px; overflow-x: auto; white-space: pre;
      background: #f7f2e9; border-radius: 6px; }
code { font-family: Menlo, Consolas, monospace; }
table { border-collapse: collapse; max-width: 100%; width: 100%; display: block; overflow-x: auto; }
th, td { padding: 4px 6px; text-align: left; vertical-align: top; }
img { max-width: 100%; height: auto; }
a { color: #7b4d20; }
.message-tools { margin-top: 5px; font-size: 11px; color: #6b6256; }
.message-tools label { cursor: pointer; user-select: none; }
.message-tools input { vertical-align: middle; accent-color: #c64b3c; }
</style></head><body><main id="chat"></main>
<script>
let chatBridge = null;
if (window.qt && window.QWebChannel) {
  new QWebChannel(qt.webChannelTransport, channel => { chatBridge = channel.objects.chatBridge; });
}
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function renderMath(source, display) {
  const box = document.createElement(display ? 'div' : 'span');
  box.className = display ? 'math-block' : 'math-inline';
  try {
    box.innerHTML = katex.renderToString(source, {displayMode: display, throwOnError: true,
      strict: 'warn', trust: false, output: 'htmlAndMathml'});
  } catch (e) {
    box.innerHTML = '<code title="KaTeX: '+esc(e.message)+'">'+esc(source)+'</code>';
  }
  return box.outerHTML;
}
function inlineMath(text) {
  let out = '', i = 0;
  while (i < text.length) {
    if (text.startsWith('$$', i)) {
      const end = text.indexOf('$$', i + 2);
      if (end >= 0) { out += renderMath(text.slice(i + 2, end), true); i = end + 2; continue; }
    }
    if (text[i] === '$' && (i === 0 || text[i - 1] !== '\\')) {
      const end = text.indexOf('$', i + 1);
      if (end > i + 1) { out += renderMath(text.slice(i + 1, end), false); i = end + 1; continue; }
    }
    if (text.startsWith('\\[', i)) {
      const end = text.indexOf('\\]', i + 2);
      if (end >= 0) { out += renderMath(text.slice(i + 2, end), true); i = end + 2; continue; }
    }
    if (text.startsWith('\\(', i)) {
      const end = text.indexOf('\\)', i + 2);
      if (end >= 0) { out += renderMath(text.slice(i + 2, end), false); i = end + 2; continue; }
    }
    let j = i + 1;
    while (j < text.length && text[j] !== '$' && !text.startsWith('\\[', j) && !text.startsWith('\\(', j)) j++;
    out += esc(text.slice(i, j)); i = j;
  }
  return out;
}
function renderMessage(m) {
  const who = m.role === 'assistant' ? '🐲 奶龙' : '🧑 我';
  const text = String(m.text || '').replace(/\r\n?/g, '\n');
  const lines = text.split('\n'), blocks = [], buf = [];
  function flush() { if (buf.length) { blocks.push('<div>'+inlineMath(buf.join('\n').replace(/\n/g, '<br>'))+'</div>'); buf.length = 0; } }
  let inCode = false, code = [];
  for (const line of lines) {
    if (line.startsWith('```')) { if (inCode) { blocks.push('<pre><code>'+esc(code.join('\n'))+'</code></pre>'); code=[]; inCode=false; } else { flush(); inCode=true; } continue; }
    if (inCode) { code.push(line); continue; }
    if (line.trim() === '') { flush(); continue; }
    buf.push(line);
  }
  if (inCode) blocks.push('<pre><code>'+esc(code.join('\n'))+'</code></pre>');
  flush();
  const tools = m.role === 'assistant' && m.id
    ? '<div class="message-tools"><label><input type="checkbox" data-message-id="'+esc(m.id)+'"> 选择此回复及对应提问</label></div>'
    : '';
  return '<section class="message"><div class="who">'+who+'</div><div class="content">'+(blocks.join('') || '<br>')+'</div>'+tools+'</section>';
}
document.addEventListener('change', event => {
  const input = event.target;
  if (input.matches('.message-tools input') && chatBridge)
    chatBridge.select(input.dataset.messageId, input.checked);
});
window.setChat = function(messages) {
  const selected = new Set(Array.from(document.querySelectorAll('.message-tools input:checked'))
    .map(input => input.dataset.messageId));
  document.getElementById('chat').innerHTML = (messages || []).map(renderMessage).join('');
  document.querySelectorAll('.message-tools input').forEach(input => {
    input.checked = selected.has(input.dataset.messageId);
  });
  requestAnimationFrame(() => window.scrollTo({top: document.body.scrollHeight, behavior: 'auto'}));
};
document.addEventListener('wheel', function(e) {
  const maxY = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
  const maxX = Math.max(0, document.documentElement.scrollWidth - window.innerWidth);
  const atTop = window.scrollY <= 0;
  const atBottom = window.scrollY >= maxY - 1;
  const atLeft = window.scrollX <= 0;
  const atRight = window.scrollX >= maxX - 1;
  // 四个方向到达边界后直接拦截继续滚动，不产生位移。
  if ((atTop && e.deltaY < 0) || (atBottom && e.deltaY > 0) ||
      (atLeft && e.deltaX < 0) || (atRight && e.deltaX > 0)) {
    e.preventDefault();
    e.stopPropagation();
  }
}, {passive: false});
</script></body></html>'''

    def set_chat_html(self, messages):
        self._messages = list(messages or [])
        if not self._loaded:
            return
        payload = json.dumps(self._messages, ensure_ascii=False)
        self.page().runJavaScript("window.setChat(%s);" % payload)
