/* 极简 DOM 桩：只为在 Node 里跑通 app.js / pet-demo.js 的路由与渲染，
 * 验证"页面确实渲染出来了"。不追求通用，只实现站点用到的那部分 API。
 *
 * 特别之处：innerHTML 不是简单存字符串，而是真的解析成子节点树——
 * 因为 pet-demo.js 会 querySelector('[data-pet]') 找自己注入的元素。
 */

class ClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  add(...c) { c.forEach(x => this.set.add(x)); }
  remove(...c) { c.forEach(x => this.set.delete(x)); }
  toggle(c, force) {
    const on = force === undefined ? !this.set.has(c) : !!force;
    if (on) this.set.add(c); else this.set.delete(c);
    return on;
  }
  contains(c) { return this.set.has(c); }
  toString() { return [...this.set].join(' '); }
}

const VOID_TAGS = new Set(['img', 'br', 'hr', 'input', 'meta', 'link', 'source']);

class Node {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attributes = new Map();
    this.dataset = {};
    this.style = {};
    this.classList = new ClassList(this);
    this._text = '';
    this.listeners = {};
  }

  get className() { return this.classList.toString(); }
  set className(v) {
    this.classList.set = new Set(String(v).split(/\s+/).filter(Boolean));
  }

  get id() { return this.attributes.get('id') || ''; }
  set id(v) { this.attributes.set('id', v); }

  get firstChild() { return this.children[0] || null; }

  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text; }

  get innerHTML() { return this._text; }
  set innerHTML(html) {
    this._text = String(html);
    this.children = [];
    parseInto(this, this._text);
  }

  insertAdjacentHTML(pos, html) {
    this._text += html;
    parseInto(this, html);
  }

  appendChild(node) {
    // 真实 DOM 会自动把节点从原父节点摘除。
    // 少了这一步，app.js 里的 `while (div.firstChild) frag.appendChild(...)`
    // 会永远为真，无限循环。
    if (node.parentNode && node.parentNode !== this) {
      node.parentNode.removeChild(node);
    }
    node.parentNode = this;
    const arr = this.children;
    const len = arr.length;
    if (!Array.isArray(arr) || !Number.isInteger(len) || len < 0 || len > 200000) {
      throw new Error(`DOM 桩：${this.tagName} 的 children 异常 -> `
        + `isArray=${Array.isArray(arr)} length=${len}`);
    }
    arr.push(node);
    return node;
  }
  insertBefore(node, ref) {
    node.parentNode = this;
    const i = this.children.indexOf(ref);
    if (i < 0) this.children.push(node);
    else this.children.splice(i, 0, node);
    return node;
  }
  removeChild(node) {
    const i = this.children.indexOf(node);
    if (i >= 0) this.children.splice(i, 1);
    return node;
  }

  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.has(k) ? this.attributes.get(k) : null; }

  addEventListener(type, fn) {
    (this.listeners[type] = this.listeners[type] || []).push(fn);
  }
  dispatch(type, ev) {
    (this.listeners[type] || []).forEach(fn => fn(ev || {}));
  }

  scrollIntoView() {}
  setPointerCapture() {}

  querySelector(sel) { return this._find(sel); }
  querySelectorAll(sel) { return this._findAll(sel); }

  get offsetWidth() { return 54; }
  get clientWidth() { return 800; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 54, height: 54 }; }

  _matches(sel) {
    if (sel === '*') return true;
    if (sel.startsWith('#')) return this.id === sel.slice(1);
    if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
    if (sel.startsWith('[')) {
      const m = /^\[([a-zA-Z-]+)(?:=["']?([^"'\]]*)["']?)?\]$/.exec(sel);
      if (!m) return false;
      const key = m[1];
      const val = this.dataset[key] !== undefined ? this.dataset[key] : this.getAttribute(key);
      if (m[2] === undefined) return val != null;
      return String(val) === m[2];
    }
    return this.tagName === sel.toUpperCase();
  }

  _walk(out) {
    for (const c of this.children) { out.push(c); c._walk(out); }
    return out;
  }

  _find(sel) {
    for (const c of this._walk([])) if (c._matches(sel)) return c;
    return null;
  }

  _findAll(sel) {
    const out = [];
    for (const c of this._walk([])) if (c._matches(sel)) out.push(c);
    return out;
  }
}

// ---------------------------------------------------------------------------
// 把 HTML 串解析成子节点（够用即可：标签、属性、文本、data-*）
// ---------------------------------------------------------------------------

function parseAttrs(src) {
  const attrs = {};
  const re = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)(?:\s*=\s*"([^"]*)"|\s*=\s*'([^']*)'|\s*=\s*([^\s"'>]+))?/g;
  let m;
  while ((m = re.exec(src))) {
    attrs[m[1]] = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : (m[4] !== undefined ? m[4] : ''));
  }
  return attrs;
}

function applyAttrs(el, attrs) {
  for (const [k, v] of Object.entries(attrs)) {
    el.attributes.set(k, v);
    if (k === 'class') el.className = v;
    if (k.startsWith('data-')) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      el.dataset[camel] = v;
    }
    if (k === 'style') {
      for (const part of v.split(';')) {
        const i = part.indexOf(':');
        if (i > 0) {
          const prop = part.slice(0, i).trim().replace(/-([a-z])/g, (_, c) => c.toUpperCase());
          el.style[prop] = part.slice(i + 1).trim();
        }
      }
    }
  }
}

function parseInto(root, html) {
  const stack = [root];
  const re = /<\/?([a-zA-Z][a-zA-Z0-9-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>|([^<]+)/g;
  let m;
  let appended = 0;
  while ((m = re.exec(html))) {
    if (appended > 4000) {
      throw new Error(`DOM 桩：解析 ${root.tagName} 的 HTML 时元素过多（${appended}）。`
        + `html 长度=${html.length}，位置=${m.index}，`
        + `片段=${JSON.stringify(html.slice(Math.max(0, m.index - 40), m.index + 40))}`);
    }
    const [full, tag, attrSrc, text] = m;
    if (text !== undefined) {
      if (text.trim()) stack[stack.length - 1]._text += text;
      continue;
    }
    const closing = full.startsWith('</');
    const parent = stack[stack.length - 1];

    if (closing) {
      if (stack.length > 1) stack.pop();
      continue;
    }

    const el = new Node(tag);
    applyAttrs(el, parseAttrs(attrSrc || ''));
    parent.appendChild(el);
    appended++;
    if (!full.endsWith('/>') && !VOID_TAGS.has(tag.toLowerCase())) stack.push(el);
  }
}

function createDocument() {
  const doc = new Node('document');
  doc.body = new Node('body');
  doc.body.parentNode = doc;
  doc.children.push(doc.body);
  doc.readyState = 'complete';
  doc.title = '';
  doc.scrollTo = () => {};

  doc.createElement = (tag) => new Node(tag);
  doc.createDocumentFragment = () => new Node('fragment');
  doc.createRange = () => ({ selectNodeContents() {} });

  // 顶层查询：从 body 往下找
  doc.querySelector = (sel) => doc.body._find(sel);
  doc.querySelectorAll = (sel) => doc.body._findAll(sel);

  return doc;
}

export function installDom() {
  const doc = createDocument();
  const win = globalThis;

  const storage = new Map();
  win.document = doc;
  win.location = { hash: '#/' };
  Object.defineProperty(win, 'navigator', {
    value: { clipboard: { writeText: async () => {} } },
    writable: true, configurable: true,
  });
  win.localStorage = {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  };
  win.matchMedia = () => ({ matches: false });
  win.scrollTo = () => {};
  win.setInterval = () => 0;
  win.clearInterval = () => {};
  win.getSelection = () => ({ removeAllRanges() {}, addRange() {} });

  win.listeners = {};
  win.addEventListener = Node.prototype.addEventListener.bind(win);
  win.dispatch = Node.prototype.dispatch.bind(win);
  win.dispatchEvent = (ev) => win.dispatch(ev && ev.type, ev);

  return { doc, win };
}
