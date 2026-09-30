/* ============================================================================
 * app.js —— 站点外壳：路由、内容渲染、代码着色、内置 Python 运行器、进度
 * ----------------------------------------------------------------------------
 * 内容全部来自 assets/js/content.js（window.CONTENT）与 assets/js/exercises.js
 * （window.EXERCISES），页面本身是静态的，所以整个站点可以直接双击打开。
 * ==========================================================================*/

(function () {
  'use strict';

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  const esc = (s) => String(s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

  const PY_KEYWORDS = new Set([
    'def', 'class', 'if', 'elif', 'else', 'while', 'for', 'in', 'return',
    'break', 'continue', 'pass', 'and', 'or', 'not', 'True', 'False', 'None',
    'import', 'from', 'as', 'global', 'del', 'lambda', 'try', 'except',
    'finally', 'with', 'yield', 'assert', 'raise', 'is', 'nonlocal',
  ]);
  const PY_BUILTINS = new Set([
    'print', 'len', 'range', 'int', 'float', 'str', 'bool', 'list', 'dict',
    'tuple', 'set', 'abs', 'min', 'max', 'sum', 'round', 'sorted', 'reversed',
    'enumerate', 'zip', 'isinstance', 'type', 'repr', 'ord', 'chr', 'any',
    'all', 'divmod', 'hasattr', 'super', 'property', 'staticmethod',
    'classmethod', 'object', 'Exception', 'ValueError', 'TypeError',
  ]);

  // ==========================================================================
  // 行内标记：`代码`、**粗体**、[文字](#链接)
  // ==========================================================================

  function inline(text) {
    if (text == null) return '';
    const src = String(text);
    let out = '';
    let i = 0;
    while (i < src.length) {
      const ch = src[i];

      // 行内代码
      if (ch === '`') {
        const end = src.indexOf('`', i + 1);
        if (end > i) {
          out += `<code>${esc(src.slice(i + 1, end))}</code>`;
          i = end + 1;
          continue;
        }
      }

      // 粗体
      if (ch === '*' && src[i + 1] === '*') {
        const end = src.indexOf('**', i + 2);
        if (end > i) {
          out += `<strong>${inline(src.slice(i + 2, end))}</strong>`;
          i = end + 2;
          continue;
        }
      }

      // 链接 [文字](目标)
      if (ch === '[') {
        const close = src.indexOf(']', i + 1);
        if (close > i && src[close + 1] === '(') {
          const paren = src.indexOf(')', close + 2);
          if (paren > close) {
            const label = src.slice(i + 1, close);
            const href = src.slice(close + 2, paren);
            const external = /^https?:/.test(href);
            out += `<a href="${esc(href)}"${external ? ' target="_blank" rel="noopener"' : ''}>`
              + `${inline(label)}</a>`;
            i = paren + 1;
            continue;
          }
        }
      }

      out += esc(ch);
      i++;
    }
    return out;
  }

  // ==========================================================================
  // Python 语法着色
  // ==========================================================================

  function highlight(code) {
    const lines = String(code).replace(/\t/g, '    ').split('\n');
    return lines.map((line) => {
      // 整行注释
      let body = line;
      let comment = '';
      // 找不在字符串里的 #
      let quote = null;
      let cut = -1;
      for (let i = 0; i < body.length; i++) {
        const c = body[i];
        if (quote) {
          if (c === '\\') { i++; continue; }
          if (c === quote) quote = null;
          continue;
        }
        if (c === '"' || c === "'") {
          // 三引号
          if (body.startsWith(c.repeat(3), i)) { quote = c.repeat(3); i += 2; continue; }
          quote = c;
          continue;
        }
        if (c === '#') { cut = i; break; }
      }
      if (cut >= 0) {
        comment = body.slice(cut);
        body = body.slice(0, cut);
      }

      // 逐段扫描
      let out = '';
      let i = 0;
      while (i < body.length) {
        const c = body[i];

        if (c === '"' || c === "'") {
          const triple = body.startsWith(c.repeat(3), i);
          const closer = triple ? c.repeat(3) : c;
          let j = i + closer.length;
          while (j < body.length) {
            if (body[j] === '\\') { j += 2; continue; }
            if (body.startsWith(closer, j)) { j += closer.length; break; }
            j++;
          }
          out += `<span class="tok-str">${esc(body.slice(i, j))}</span>`;
          i = j;
          continue;
        }

        if (/[0-9]/.test(c)) {
          const m = /^[0-9]*\.?[0-9]+([eE][+-]?[0-9]+)?/.exec(body.slice(i));
          out += `<span class="tok-num">${esc(m[0])}</span>`;
          i += m[0].length;
          continue;
        }

        if (/[A-Za-z_]/.test(c)) {
          let j = i;
          while (j < body.length && /[A-Za-z0-9_]/.test(body[j])) j++;
          const word = body.slice(i, j);
          // 装饰器
          if (body[i - 1] === '@') out += `<span class="tok-dec">${esc(word)}</span>`;
          else if (PY_KEYWORDS.has(word)) out += `<span class="tok-kw">${esc(word)}</span>`;
          else if (word === 'self' || word === 'cls') out += `<span class="tok-self">${esc(word)}</span>`;
          else if (body[j] === '(') out += `<span class="tok-fn">${esc(word)}</span>`;
          else if (PY_BUILTINS.has(word)) out += `<span class="tok-fn">${esc(word)}</span>`;
          else out += esc(word);
          i = j;
          continue;
        }

        out += esc(c);
        i++;
      }

      if (comment) out += `<span class="tok-com">${esc(comment)}</span>`;
      return out;
    }).join('\n');
  }

  // ==========================================================================
  // 进度存储
  // ==========================================================================

  const STORE_KEY = 'petpy-progress-v1';

  const Progress = {
    data: { lessons: {}, exercises: {} },

    load() {
      try {
        const raw = localStorage.getItem(STORE_KEY);
        if (raw) {
          const parsed = JSON.parse(raw);
          this.data.lessons = parsed.lessons || {};
          this.data.exercises = parsed.exercises || {};
        }
      } catch (e) { /* 存储不可用时静默降级 */ }
    },

    save() {
      try { localStorage.setItem(STORE_KEY, JSON.stringify(this.data)); } catch (e) { /* 忽略 */ }
    },

    markLesson(id) {
      if (!this.data.lessons[id]) {
        this.data.lessons[id] = true;
        this.save();
        renderProgressChip();
        renderSidebar();
      }
    },

    isLessonDone(id) { return !!this.data.lessons[id]; },

    setExercise(id, passed) {
      const prev = this.data.exercises[id];
      if (passed) this.data.exercises[id] = true;
      else if (prev === undefined) this.data.exercises[id] = false;
      this.save();
      renderProgressChip();
    },

    isExercisePassed(id) { return this.data.exercises[id] === true; },

    reset() {
      this.data = { lessons: {}, exercises: {} };
      this.save();
      renderProgressChip();
      renderSidebar();
    },

    /** 统计某个章节的完成度 */
    chapterStats(chapter) {
      const lessons = chapter.lessons.map(l => this.isLessonDone(l.id));
      const exIds = (window.EXERCISES || [])
        .filter(e => e.chapter === chapter.id).map(e => e.id);
      const exs = exIds.map(id => this.isExercisePassed(id));
      return {
        lessons: lessons.length,
        lessonsDone: lessons.filter(Boolean).length,
        exercises: exIds.length,
        exercisesDone: exs.filter(Boolean).length,
        complete: lessons.length > 0 && lessons.every(Boolean),
      };
    },

    overall() {
      const chapters = (window.CONTENT && window.CONTENT.chapters) || [];
      const allEx = (window.EXERCISES || []);
      const lessonsDone = chapters.reduce((n, c) =>
        n + c.lessons.filter(l => this.isLessonDone(l.id)).length, 0);
      const lessonsTotal = chapters.reduce((n, c) => n + c.lessons.length, 0);
      const exDone = allEx.filter(e => this.isExercisePassed(e.id)).length;
      return { lessonsDone, lessonsTotal, exDone, exTotal: allEx.length };
    },
  };

  // ==========================================================================
  // 内置 Python 运行器
  // ==========================================================================

  const Runner = {
    /** 在指定容器里创建一个可运行的编辑器 */
    mount(container, { code, title, split, initialOutput }) {
      const id = 'rn-' + Math.random().toString(36).slice(2, 9);
      const wrapper = document.createElement('div');
      wrapper.className = 'runner' + (split ? ' split' : '');
      wrapper.innerHTML = `
        <div class="r-head">
          <span class="dot"></span>
          <span class="ttl">${esc(title || '可运行示例')}</span>
          <span class="spacer"></span>
          <span class="meta faint">在页面内直接运行（内置 Python 子集解释器）</span>
        </div>
        <div class="r-body">
          <div class="r-input">
            <textarea id="${id}" spellcheck="false" wrap="off"></textarea>
          </div>
          <div class="r-output"><span class="ph">点「运行」看输出</span></div>
        </div>
        <div class="r-foot">
          <button class="btn primary sm" data-act="run">▶ 运行</button>
          <button class="btn sm" data-act="reset">↺ 还原</button>
          <span class="spacer"></span>
          <span class="hint-inline">Ctrl + Enter 运行</span>
        </div>`;

      container.appendChild(wrapper);

      const ta = $('textarea', wrapper);
      const out = $('.r-output', wrapper);
      const runBtn = $('[data-act="run"]', wrapper);

      ta.value = code;

      const showOutput = (text, cls) => {
        out.innerHTML = '';
        const span = document.createElement('span');
        span.className = cls || 'out';
        span.textContent = text + '\n';
        out.appendChild(span);
        out.scrollTop = out.scrollHeight;
      };

      const run = async () => {
        if (typeof window.PetPy !== 'function') {
          showOutput('解释器未加载：请确认 assets/js/petpy.js 存在。', 'err');
          return;
        }
        runBtn.disabled = true;
        runBtn.textContent = '运行中…';
        out.innerHTML = '<span class="ph">运行中…</span>';

        const py = new window.PetPy();
        try {
          const { output, error } = await py.run(ta.value);
          out.innerHTML = '';
          if (output.length === 0 && !error) {
            const ph = document.createElement('span');
            ph.className = 'ph';
            ph.textContent = '（没有输出——代码运行成功了，但没调用 print）';
            out.appendChild(ph);
          }
          for (const line of output) {
            const span = document.createElement('span');
            span.className = 'out';
            span.textContent = line + '\n';
            out.appendChild(span);
          }
          if (error) {
            const span = document.createElement('span');
            span.className = 'err';
            const where = error.line ? `  (第 ${error.line} 行)` : '';
            span.textContent = `\n${error.kind}: ${error.message}${where}\n`;
            out.appendChild(span);
          }
          out.scrollTop = 0;
        } catch (e) {
          showOutput('内部错误：' + (e && e.message), 'err');
        } finally {
          runBtn.disabled = false;
          runBtn.textContent = '▶ 运行';
        }
      };

      runBtn.addEventListener('click', run);
      $('[data-act="reset"]', wrapper).addEventListener('click', () => {
        ta.value = code;
        out.innerHTML = '<span class="ph">已还原</span>';
      });
      ta.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); run(); return; }
        // Tab 缩进
        if (e.key === 'Tab') {
          e.preventDefault();
          const s = ta.selectionStart, en = ta.selectionEnd;
          ta.value = ta.value.slice(0, s) + '    ' + ta.value.slice(en);
          ta.selectionStart = ta.selectionEnd = s + 4;
        }
      });

      if (initialOutput) showOutput(initialOutput, 'out');
      return { run };
    },
  };

  // ==========================================================================
  // 内容块渲染
  // ==========================================================================

  function renderBlocks(blocks, mount) {
    const frag = document.createDocumentFragment();

    const add = (html) => {
      const div = document.createElement('div');
      div.innerHTML = html;
      while (div.firstChild) frag.appendChild(div.firstChild);
    };

    for (const b of (blocks || [])) {
      switch (b.t) {
        case 'p':
          add(`<p>${inline(b.text)}</p>`);
          break;

        case 'h3':
          add(`<h3>${inline(b.text)}</h3>`);
          break;

        case 'h4':
          add(`<h4>${inline(b.text)}</h4>`);
          break;

        case 'ul':
          add(`<ul>${b.items.map(x => `<li>${inline(x)}</li>`).join('')}</ul>`);
          break;

        case 'ol':
          add(`<ol>${b.items.map(x => `<li>${inline(x)}</li>`).join('')}</ol>`);
          break;

        case 'code': {
          const codeText = b.code.replace(/^\n/, '').replace(/\s+$/, '');
          const lineCount = codeText.split('\n').length;
          const collapsible = b.collapse !== false && lineCount > 26;
          add(`
            <div class="codeblock${collapsible ? ' collapsed' : ''}">
              <div class="cb-head">
                <span class="fname">${esc(b.lang === 'python' || !b.lang ? (b.file || 'python') : b.lang)}</span>
                <span class="spacer"></span>
                <div class="cb-actions">
                  ${collapsible ? '<button class="btn ghost sm" data-act="expand">展开全部</button>' : ''}
                  <button class="btn ghost sm" data-act="copy">复制</button>
                </div>
              </div>
              <pre><code>${highlight(codeText)}</code></pre>
              ${b.note ? `<div class="cb-foot">${inline(b.note)}</div>` : ''}
            </div>`);
          break;
        }

        case 'callout': {
          const icons = { tip: '💡', warn: '⚠️', danger: '🚫', ok: '✅', pit: '🕳️' };
          add(`
            <div class="callout ${esc(b.kind || 'tip')}">
              <span class="ico">${icons[b.kind] || '💡'}</span>
              <div class="body">
                ${b.title ? `<div class="ttl">${inline(b.title)}</div>` : ''}
                ${inline(b.text || '')}
              </div>
            </div>`);
          break;
        }

        case 'table': {
          add(`
            <table>
              <thead><tr>${b.head.map(h => `<th>${inline(h)}</th>`).join('')}</tr></thead>
              <tbody>${b.rows.map(r =>
                `<tr>${r.map(c => `<td>${inline(c)}</td>`).join('')}</tr>`).join('')}</tbody>
            </table>`);
          break;
        }

        case 'grid': {
          add(`<div class="grid ${esc(b.cols || 'two')}">${b.items.map(it => `
            <div class="feature">
              ${it.icon ? `<div class="ico">${it.icon}</div>` : ''}
              <h3>${inline(it.title)}</h3>
              <p>${inline(it.text)}</p>
            </div>`).join('')}</div>`);
          break;
        }

        case 'runner': {
          const holder = document.createElement('div');
          frag.appendChild(holder);
          Runner.mount(holder, {
            code: b.code.replace(/^\n/, '').replace(/\s+$/, ''),
            title: b.title || '可运行示例',
            split: b.split !== false,
          });
          break;
        }

        case 'demo': {
          const holder = document.createElement('div');
          frag.appendChild(holder);
          if (window.PetDemo) window.PetDemo.mount(holder);
          break;
        }

        case 'hr':
          add('<hr class="hr">');
          break;

        default:
          if (b.text) add(`<p>${inline(b.text)}</p>`);
      }
    }

    // 绑定代码块的复制 / 展开
    $$('.codeblock', frag.nodeType === 11 ? document.createElement('div') : frag);
    return frag;
  }

  /** 代码块的复制与展开交互（事件委托，覆盖整页） */
  function bindCodeActions(root) {
    $$('.codeblock', root).forEach((cb) => {
      const pre = $('pre', cb);
      $$('[data-act]', cb).forEach((btn) => {
        btn.addEventListener('click', async () => {
          if (btn.dataset.act === 'copy') {
            const text = pre.textContent;
            try {
              await navigator.clipboard.writeText(text);
              btn.textContent = '已复制';
            } catch (e) {
              // 剪贴板不可用时的降级：选中代码
              const range = document.createRange();
              range.selectNodeContents(pre);
              const sel = window.getSelection();
              sel.removeAllRanges();
              sel.addRange(range);
              btn.textContent = '已选中';
            }
            setTimeout(() => { btn.textContent = '复制'; }, 1500);
          }
          if (btn.dataset.act === 'expand') {
            cb.classList.toggle('collapsed');
            btn.textContent = cb.classList.contains('collapsed') ? '展开全部' : '收起';
          }
        });
      });
    });
  }

  // ==========================================================================
  // 侧边栏 / 顶栏
  // ==========================================================================

  function renderSidebar(activeLessonId) {
    const host = $('#sidebar');
    if (!host) return;
    const chapters = window.CONTENT.chapters;

    host.innerHTML = chapters.map((c) => {
      const stats = Progress.chapterStats(c);
      const hasActive = c.lessons.some(l => l.id === activeLessonId);
      return `
        <div class="group${hasActive ? ' open' : ''}${stats.complete ? ' done' : ''}">
          <div class="group-title" data-chapter="${esc(c.id)}">
            <span class="num">${c.n}</span>
            <span>${esc(c.title)}</span>
          </div>
          <div class="lessons">
            ${c.lessons.map(l => {
              const done = Progress.isLessonDone(l.id);
              return `<a href="#/lesson/${esc(l.id)}"
                        class="${l.id === activeLessonId ? 'active' : ''}${done ? ' lesson-done' : ''}">
                        ${esc(l.title)}</a>`;
            }).join('')}
            <a href="#/exercises?chapter=${esc(c.id)}"
               class="${activeLessonId === 'ex-' + c.id ? 'active' : ''}">
              本章练习 (${stats.exercisesDone}/${stats.exercises})</a>
          </div>
        </div>`;
    }).join('');

    $$('.group-title', host).forEach((t) => {
      t.addEventListener('click', () => {
        const g = t.parentElement;
        g.classList.toggle('open');
      });
    });
  }

  function renderProgressChip() {
    const chip = $('#progress-chip');
    if (!chip) return;
    const s = Progress.overall();
    const total = s.lessonsTotal + s.exTotal;
    const done = s.lessonsDone + s.exDone;
    const pct = total ? Math.round((done / total) * 100) : 0;
    chip.innerHTML = `
      <span>${done}/${total}</span>
      <span class="bar"><i style="width:${pct}%"></i></span>
      <span>${pct}%</span>`;
  }

  function setActiveNav(route) {
    $$('#topnav a').forEach((a) => {
      const target = a.getAttribute('href') || '';
      a.classList.toggle('active',
        (route.startsWith('lesson') || route.startsWith('exercises')) ? false
          : target === '#/' + route);
    });
  }

  // ==========================================================================
  // 页面渲染
  // ==========================================================================

  function findLesson(id) {
    for (const c of window.CONTENT.chapters) {
      const l = c.lessons.find(x => x.id === id);
      if (l) return { chapter: c, lesson: l };
    }
    return null;
  }

  function renderLesson(id) {
    const found = findLesson(id);
    const main = $('#content');
    if (!found) {
      main.innerHTML = `<article><h1>找不到这一课</h1>
        <p><a href="#/">回到首页</a></p></article>`;
      return;
    }
    const { chapter, lesson } = found;

    const siblings = window.CONTENT.chapters.flatMap(c => c.lessons);
    const idx = siblings.findIndex(l => l.id === lesson.id);
    const prev = idx > 0 ? siblings[idx - 1] : null;
    const next = idx < siblings.length - 1 ? siblings[idx + 1] : null;

    const article = document.createElement('article');
    main.innerHTML = '';
    main.appendChild(article);

    const head = document.createElement('div');
    head.innerHTML = `
      <div class="crumb">
        <a href="#/">首页</a> / 第 ${chapter.n} 章 ${esc(chapter.title)}
      </div>
      <h1>${esc(lesson.title)}</h1>
      ${lesson.lead ? `<p class="lead">${inline(lesson.lead)}</p>` : ''}`;
    article.appendChild(head);

    article.appendChild(renderBlocks(lesson.blocks, { lessonId: lesson.id }));

    // 完成按钮
    const doneBar = document.createElement('div');
    doneBar.className = 'done-bar';
    const isDone = Progress.isLessonDone(lesson.id);
    doneBar.innerHTML = `
      <span>${isDone ? '✓ 这一课已标记完成' : '看完了？标记一下，进度会存在本机。'}</span>
      <span class="spacer"></span>
      <button class="btn ${isDone ? '' : 'primary'} sm" data-done>
        ${isDone ? '取消完成' : '标记为已完成'}
      </button>`;
    article.appendChild(doneBar);

    $('[data-done]', doneBar).addEventListener('click', () => {
      if (Progress.isLessonDone(lesson.id)) {
        delete Progress.data.lessons[lesson.id];
        Progress.save();
        renderProgressChip();
        renderSidebar(lesson.id);
        renderLesson(lesson.id);
      } else {
        Progress.markLesson(lesson.id);
        renderLesson(lesson.id);
      }
    });

    // 上下页
    const pager = document.createElement('div');
    pager.className = 'pager';
    pager.innerHTML = `
      ${prev ? `<a href="#/lesson/${esc(prev.id)}"><span class="pl">上一课</span>${esc(prev.title)}</a>` : '<span></span>'}
      ${next ? `<a class="next" href="#/lesson/${esc(next.id)}"><span class="pl">下一课</span>${esc(next.title)}</a>`
             : `<a class="next" href="#/exercises?chapter=${esc(chapter.id)}"><span class="pl">接下来</span>做第 ${chapter.n} 章练习</a>`}`;
    article.appendChild(pager);

    bindCodeActions(article);
    renderSidebar(lesson.id);
    setActiveNav('lesson');
    document.title = `${lesson.title} · 桌宠 Python 教室`;
    window.scrollTo(0, 0);
  }

  // ==========================================================================
  // 练习页
  // ==========================================================================

  const ExerciseView = {
    /**
     * 拼出「用户代码 + setup + 单项检查」的完整程序。
     *
     * 注意：教学解释器没有 try/except，所以不能在一个程序里捕获异常。
     * 做法是每项检查单独跑一次，异常由 JS 侧捕获——这也让报错定位更准。
     */
    buildHarness(ex, userCode, test) {
      return `${userCode}\n\n# ===== 以下是自动判题代码，不用改动 =====\n`
        + `${ex.setup || ''}\n`
        + `_actual = ${test.call}\n`
        + `_ok = (_actual == (${test.expect}))\n`
        + `print("EXPECT", (${test.expect}))\n`
        + `print("ACTUAL", _actual)\n`
        + `print("RESULT", "PASS" if _ok else "FAIL")\n`;
    },

    /** 跑一项检查，返回 { pass, actual, expect, error } */
    async runOne(ex, userCode, test) {
      const py = new window.PetPy();
      const { output, error } = await py.run(this.buildHarness(ex, userCode, test), {
        maxOutputLines: 200,
      });

      if (error) return { pass: false, error };

      let pass = false;
      let actual = '';
      let expect = '';
      for (const line of output) {
        if (line.startsWith('EXPECT ')) expect = line.slice(7);
        else if (line.startsWith('ACTUAL ')) actual = line.slice(7);
        else if (line === 'RESULT PASS') pass = true;
        else if (line === 'RESULT FAIL') pass = false;
      }
      return { pass, actual, expect, error: null };
    },

    async run(ex, userCode) {
      const results = [];
      let firstError = null;

      for (let i = 0; i < ex.tests.length; i++) {
        const t = ex.tests[i];
        const r = await this.runOne(ex, userCode, t);
        if (r.error && !firstError) firstError = r.error;
        results.push({
          i,
          name: t.name,
          pass: r.pass,
          detail: r.error
            ? `${r.error.kind}: ${r.error.message}`
            : (r.pass ? '' : `期望 ${r.expect}　实际 ${r.actual}`),
        });
      }

      return { ok: results.every(r => r.pass), results, error: firstError };
    },

    render(container, ex) {
      const passed = Progress.isExercisePassed(ex.id);
      const el = document.createElement('div');
      el.className = 'exercise';
      el.id = 'ex-' + ex.id;
      el.innerHTML = `
        <div class="ex-head">
          <span class="ex-id">${esc(ex.id)}</span>
          <div class="h">
            <div class="ttl">${esc(ex.title)}</div>
            <div class="desc">${inline(ex.brief)}</div>
          </div>
          <span class="ex-state ${passed ? 'passed' : ''}" data-state>
            ${passed ? '已通过' : '未通过'}
          </span>
        </div>
        <div class="ex-body"></div>`;

      const body = $('.ex-body', el);

      // 题目正文
      const brief = document.createElement('div');
      brief.className = 'ex-brief';
      brief.appendChild(renderBlocks(ex.blocks || [], {}));
      body.appendChild(brief);

      // 提示
      if (ex.hints && ex.hints.length) {
        const hints = document.createElement('div');
        hints.className = 'hints';
        hints.innerHTML = ex.hints.map((h, i) => `
          <details>
            <summary>提示 ${i + 1}${h.title ? '：' + esc(h.title) : ''}</summary>
            <div class="hint-body">${inline(h.text)}</div>
          </details>`).join('');
        body.appendChild(hints);
      }

      // 编辑器
      const runnerHost = document.createElement('div');
      runnerHost.className = 'runner split';
      const taId = 'ex-ta-' + ex.id;
      runnerHost.innerHTML = `
        <div class="r-head">
          <span class="dot"></span>
          <span class="ttl">你的代码</span>
          <span class="spacer"></span>
          <span class="meta faint">Ctrl + Enter 运行判题</span>
        </div>
        <div class="r-body">
          <div class="r-input"><textarea id="${taId}" spellcheck="false" wrap="off"></textarea></div>
          <div class="r-output"><span class="ph">点「运行判题」查看结果</span></div>
        </div>
        <div class="r-foot">
          <button class="btn primary sm" data-run>▶ 运行判题</button>
          <button class="btn sm" data-reset>↺ 还原初始代码</button>
          <button class="btn ghost sm" data-reveal>看参考答案</button>
          <span class="spacer"></span>
          <span class="hint-inline" data-count></span>
        </div>`;
      body.appendChild(runnerHost);

      const ta = $('#' + taId, runnerHost);
      const output = $('.r-output', runnerHost);
      ta.value = ex.starter.replace(/^\n/, '').replace(/\s+$/, '');

      const stateEl = $('[data-state]', el);
      const countEl = $('[data-count]', runnerHost);

      const updateCount = () => {
        const n = ta.value.split('\n').length;
        countEl.textContent = `${n} 行`;
      };
      updateCount();
      ta.addEventListener('input', updateCount);

      const showResults = (res) => {
        output.innerHTML = '';
        if (res.error) {
          const span = document.createElement('span');
          span.className = 'err';
          const where = res.error.line ? `（第 ${res.error.line} 行）` : '';
          span.textContent = `${res.error.kind}${where}: ${res.error.message}\n`;
          output.appendChild(span);
        }
        for (const r of res.results) {
          const line = document.createElement('div');
          line.className = 't-line';
          line.innerHTML = `<span class="${r.pass ? 't-ok' : 't-no'}">${r.pass ? '✓' : '✗'}</span>`
            + `<span class="t-name">${esc(r.name)}</span>`;
          output.appendChild(line);
          if (!r.pass && r.detail) {
            const d = document.createElement('div');
            d.className = 't-detail';
            d.textContent = r.detail;
            output.appendChild(d);
          }
        }

        const summary = document.createElement('div');
        summary.className = 't-line';
        const passN = res.results.filter(r => r.pass).length;
        summary.innerHTML = `<span class="${res.ok ? 't-ok' : 't-no'}">`
          + `${res.ok ? '全部通过' : '还没通过'}</span>`
          + `<span class="t-name">${passN}/${res.results.length} 项检查</span>`;
        output.appendChild(summary);

        if (res.ok) {
          stateEl.className = 'ex-state passed';
          stateEl.textContent = '已通过';
          Progress.setExercise(ex.id, true);
        } else {
          stateEl.className = 'ex-state failed';
          stateEl.textContent = '未通过';
          if (Progress.data.exercises[ex.id] !== true) Progress.setExercise(ex.id, false);
        }
      };

      const runBtn = $('[data-run]', runnerHost);
      const doRun = async () => {
        if (typeof window.PetPy !== 'function') {
          output.innerHTML = '<span class="err">解释器未加载</span>';
          return;
        }
        runBtn.disabled = true;
        runBtn.textContent = '判题中…';
        output.innerHTML = '<span class="ph">运行中…</span>';
        try {
          const res = await ExerciseView.run(ex, ta.value);
          showResults(res);
        } catch (e) {
          output.innerHTML = `<span class="err">内部错误：${esc(e && e.message)}</span>`;
        } finally {
          runBtn.disabled = false;
          runBtn.textContent = '▶ 运行判题';
        }
      };

      runBtn.addEventListener('click', doRun);
      ta.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); doRun(); return; }
        if (e.key === 'Tab') {
          e.preventDefault();
          const s = ta.selectionStart, en = ta.selectionEnd;
          ta.value = ta.value.slice(0, s) + '    ' + ta.value.slice(en);
          ta.selectionStart = ta.selectionEnd = s + 4;
          updateCount();
        }
      });

      $('[data-reset]', runnerHost).addEventListener('click', () => {
        ta.value = ex.starter.replace(/^\n/, '').replace(/\s+$/, '');
        updateCount();
        output.innerHTML = '<span class="ph">已还原初始代码</span>';
      });

      $('[data-reveal]', runnerHost).addEventListener('click', () => {
        const details = document.createElement('details');
        details.open = true;
        details.style.padding = '0 17px 16px';
        details.innerHTML = `<summary style="cursor:pointer;color:var(--text-dim);font-size:13.5px;padding:8px 0">
          参考答案（先自己写，再看这个）
        </summary>
        <div class="codeblock" style="margin-top:8px">
          <div class="cb-head"><span class="fname">参考实现</span><span class="spacer"></span>
          <div class="cb-actions"><button class="btn ghost sm" data-act="copy">复制</button></div></div>
          <pre><code>${highlight(ex.solution.replace(/^\n/, '').replace(/\s+$/, ''))}</code></pre>
        </div>`;
        runnerHost.parentElement.insertBefore(details, runnerHost.nextSibling);
        bindCodeActions(details);
        details.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      });

      container.appendChild(el);
    },
  };

  function renderExercises(params) {
    const main = $('#content');
    main.innerHTML = '';
    const all = window.EXERCISES || [];
    const chapterFilter = params.get('chapter');

    let list = all;
    if (chapterFilter) list = all.filter(e => e.chapter === chapterFilter);

    // 按章节分组
    const byChapter = new Map();
    for (const e of list) {
      if (!byChapter.has(e.chapter)) byChapter.set(e.chapter, []);
      byChapter.get(e.chapter).push(e);
    }

    const article = document.createElement('article');
    main.appendChild(article);

    const doneN = list.filter(e => Progress.isExercisePassed(e.id)).length;
    article.innerHTML = `
      <div class="crumb"><a href="#/">首页</a> / 练习场${chapterFilter ? ' / ' + esc(chapterFilter) : ''}</div>
      <h1>练习场</h1>
      <p class="lead">
        每题都在浏览器里直接判题：写代码 → 点「运行判题」→ 逐项检查结果。
        代码在本机运行，成绩也只存在你的浏览器里。
        ${list.length ? `<br>当前范围：<strong>${doneN} / ${list.length}</strong> 题已通过。` : ''}
      </p>`;

    if (!list.length) {
      article.insertAdjacentHTML('beforeend', '<p>这个范围还没有练习题。</p>');
      return;
    }

    // 题号快速跳转
    const toc = document.createElement('div');
    toc.className = 'card';
    toc.innerHTML = '<h4 style="margin-top:0">快速跳转</h4>' + Array.from(byChapter.entries())
      .map(([cid, exs]) => {
        const ch = window.CONTENT.chapters.find(c => c.id === cid);
        return `<div style="margin-bottom:6px">
          <span class="tagline">${esc(ch ? '第 ' + ch.n + ' 章 ' + ch.title : cid)}</span>
          ${exs.map(e => `<a href="#ex-${esc(e.id)}" class="tagline" style="margin-left:5px;${Progress.isExercisePassed(e.id) ? 'border-color:var(--ok);color:var(--ok)' : ''}">${esc(e.id)}</a>`).join('')}
        </div>`;
      }).join('');
    article.appendChild(toc);

    for (const [cid, exs] of byChapter) {
      const ch = window.CONTENT.chapters.find(c => c.id === cid);
      const h = document.createElement('h2');
      h.textContent = ch ? `第 ${ch.n} 章 · ${ch.title}` : cid;
      article.appendChild(h);
      for (const ex of exs) ExerciseView.render(article, ex);
    }

    renderSidebar(chapterFilter ? 'ex-' + chapterFilter : null);
    setActiveNav('exercises');
    document.title = '练习场 · 桌宠 Python 教室';
    window.scrollTo(0, 0);

    // 支持 #/exercises?chapter=..&p=id 直接跳到某题
    const target = params.get('p');
    if (target) {
      const node = document.getElementById('ex-' + target);
      if (node) setTimeout(() => node.scrollIntoView({ block: 'start', behavior: 'smooth' }), 60);
    }
  }

  // ==========================================================================
  // 首页 / 沙盒
  // ==========================================================================

  function renderHome() {
    const main = $('#content');
    main.innerHTML = '';
    const chapters = window.CONTENT.chapters;
    const s = Progress.overall();

    const article = document.createElement('article');
    article.style.maxWidth = 'none';
    main.appendChild(article);

    article.innerHTML = `
      <section class="hero">
        <span class="eyebrow">纯前端 · 离线可用 · 代码在本机运行</span>
        <h1>用 Python 做一只<br><span class="grad">属于你的桌宠</span></h1>
        <p class="sub">
          从透明窗口、帧动画、状态机一路写到行为决策与物理。
          每一段代码都能在页面里直接运行，每一章都有自动判题的练习。
          不需要装 Python 环境，也不需要联网。
        </p>
        <div class="cta">
          <a class="btn primary" href="#/lesson/${esc(chapters[0].lessons[0].id)}">从第一课开始 →</a>
          <a class="btn" href="#/exercises">直接去练习场</a>
          <a class="btn ghost" href="#/sandbox">打开沙盒</a>
        </div>

        <div class="stat-row" style="justify-content:center">
          <div class="stat"><div class="v">${chapters.reduce((n, c) => n + c.lessons.length, 0)}</div><div class="k">节课程</div></div>
          <div class="stat"><div class="v">${(window.EXERCISES || []).length}</div><div class="k">道判题练习</div></div>
          <div class="stat"><div class="v">${s.lessonsDone + s.exDone}</div><div class="k">你已完成</div></div>
          <div class="stat"><div class="v">13/13</div><div class="k">解释器差分测试</div></div>
        </div>
      </section>

      <section class="section">
        <h2>课程地图</h2>
        <p class="section-sub">七章，从"窗口能显示出来"走到"它有自己的想法"。</p>
        <div class="grid two">
          ${chapters.map(c => {
            const st = Progress.chapterStats(c);
            return `
              <a class="chapter-card" href="#/lesson/${esc(c.lessons[0].id)}">
                <div class="cc-top">
                  <span class="cc-num">${c.n}</span>
                  <span class="cc-ttl">${esc(c.title)}</span>
                </div>
                <div class="cc-desc">${inline(c.desc)}</div>
                <div class="cc-meta">
                  ${c.lessons.length} 节 · ${st.exercises} 题
                  ${st.complete ? ' · <span style="color:var(--ok)">✓ 已完成</span>' : ''}
                </div>
              </a>`;
          }).join('')}
        </div>
      </section>

      <section class="section">
        <h2>这个站点有什么不一样</h2>
        <div class="grid two">
          <div class="feature">
            <div class="ico">🐍</div>
            <h3>无依赖的 Python 解释器</h3>
            <p>页面内嵌了一个用 JavaScript 写的 Python 子集解释器，支持类、继承、
               property、f-string、列表字典、random/math。它对着真实 Python 3.14
               做了 13 组差分测试，输出逐行一致。</p>
          </div>
          <div class="feature">
            <div class="ico">✅</div>
            <h3>自动判题的练习</h3>
            <p>不是"看一眼答案"，而是真的调用你写的函数、逐项比对结果。
               没通过会告诉你是哪一项、期望什么、实际得到什么。</p>
          </div>
          <div class="feature">
            <div class="ico">🧩</div>
            <h3>取自真实骨架的代码</h3>
            <p>课程里的代码来自一份能跑的分层桌宠骨架：
               资源层切帧、动画层推帧、决策层状态机、表现层透明窗口，职责分明。</p>
          </div>
          <div class="feature">
            <div class="ico">📶</div>
            <h3>离线可用、进度留存</h3>
            <p>整个站点是静态文件，双击 index.html 就能用。
               学习进度存在浏览器 localStorage 里，不上传任何数据。</p>
          </div>
        </div>
      </section>

      <section class="section">
        <h2>先看一眼要做什么</h2>
        <p class="section-sub">下面这只小东西的全部行为——走动、掉头、被拖拽——都是课程里要写的代码。</p>
        <div id="home-demo"></div>
      </section>`;

    const demoHost = $('#home-demo', article);
    if (demoHost && window.PetDemo) window.PetDemo.mount(demoHost);

    renderSidebar(null);
    setActiveNav('');
    document.title = '桌宠 Python 教室';
    window.scrollTo(0, 0);
  }

  function renderSandbox() {
    const main = $('#content');
    main.innerHTML = '';
    const article = document.createElement('article');
    main.appendChild(article);

    article.innerHTML = `
      <div class="crumb"><a href="#/">首页</a> / 沙盒</div>
      <h1>Python 沙盒</h1>
      <p class="lead">
        一块随便写的空地。支持本教学解释器的全部语法；写到不支持的特性时，
        它会在输出里明确告诉你「不支持什么」，而不是给一个莫名其妙的报错。
      </p>
      <div class="callout tip">
        <span class="ico">💡</span>
        <div class="body">
          <div class="ttl">支持的语法</div>
          变量与算术、<code>if/elif/else</code>、<code>while</code>、<code>for</code>、
          <code>def</code>（含默认参数、关键字参数、<code>*args</code>）、
          <code>class</code>（含继承、<code>@property</code>、<code>__init__</code>、<code>__str__</code>）、
          f-string、列表 / 字典 / 元组及其常用方法、<code>import math / random / enum</code>。
          <br>不支持的：<code>try/except</code>、装饰器（除 <code>@property</code>）、
          生成器、推导式、<code>lambda</code>。
        </div>
      </div>`;

    const host = document.createElement('div');
    article.appendChild(host);
    Runner.mount(host, {
      split: true,
      title: '沙盒',
      code: `import random

class Pet:
    """一只会自己溜达的小家伙。"""

    def __init__(self, name, screen_width=20):
        self.name = name
        self.screen_width = screen_width
        self.x = screen_width // 2
        self.facing = 1
        self.energy = 100

    def walk(self):
        self.x += 2 * self.facing
        self.energy -= 5
        if self.x <= 0:
            self.x = 0
            self.facing = 1
        elif self.x >= self.screen_width:
            self.x = self.screen_width
            self.facing = -1
        return self.x

    def __str__(self):
        arrow = "→" if self.facing > 0 else "←"
        return f"{self.name}{arrow} x={self.x} 体力={self.energy}"


pet = Pet("阿蓝")
print(pet)
for step in range(8):
    pet.walk()
    print(f"第 {step + 1} 步:", pet)
`,
    });

    renderSidebar(null);
    setActiveNav('sandbox');
    document.title = '沙盒 · 桌宠 Python 教室';
    window.scrollTo(0, 0);
  }

  // ==========================================================================
  // 路由
  // ==========================================================================

  function parseHash() {
    const raw = (location.hash || '#/').replace(/^#/, '');
    const [path, query] = raw.split('?');
    return {
      path: path || '/',
      params: new URLSearchParams(query || ''),
    };
  }

  function route() {
    const { path, params } = parseHash();
    const parts = path.replace(/^\//, '').split('/');

    if (parts[0] === 'lesson' && parts[1]) renderLesson(parts[1]);
    else if (parts[0] === 'exercises') renderExercises(params);
    else if (parts[0] === 'sandbox') renderSandbox();
    else renderHome();

    $('#sidebar') && $('#sidebar').classList.remove('open');
  }

  // ==========================================================================
  // 启动
  // ==========================================================================

  function boot() {
    Progress.load();
    renderProgressChip();

    if (!$('#topnav')) {
      document.body.insertAdjacentHTML('afterbegin', `
        <header class="topbar">
          <a class="brand" href="#/"><span class="logo">🐾</span><span>桌宠 Python 教室</span></a>
          <button class="menu-btn" id="menu-btn" aria-label="目录">☰</button>
          <nav id="topnav">
            <a href="#/">首页</a>
            <a href="#/exercises">练习场</a>
            <a href="#/sandbox">沙盒</a>
          </nav>
          <div class="progress-chip" id="progress-chip"></div>
        </header>
        <div class="layout">
          <aside class="sidebar" id="sidebar"></aside>
          <main id="content"></main>
        </div>`);
    }

    renderProgressChip();
    $('#menu-btn').addEventListener('click', () => {
      $('#sidebar').classList.toggle('open');
    });

    window.addEventListener('hashchange', route);
    route();
  }

  window.PetSite = { Progress, Runner, highlight, inline, route };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
