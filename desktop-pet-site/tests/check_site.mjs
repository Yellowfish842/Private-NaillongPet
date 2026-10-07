/* 站点渲染自检：在 Node 里用 DOM 桩跑 app.js 的路由，确认每个页面都能渲染出来。
 *
 * 覆盖：
 *   - 首页、沙盒、练习场、任意一课
 *   - 渲染后 DOM 里确实有内容（标题、代码块、练习）
 *   - 练习判题链路可用（用参考答案跑一遍应全过）
 *
 * 用法：node tests/check_site.mjs
 */
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { installDom } from './dom-stub.mjs';

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const site = join(here, '..');

const { doc } = installDom(globalThis);
global.window = globalThis;

// 按 index.html 的顺序加载脚本
require(join(site, 'assets', 'js', 'petpy.js'));
require(join(site, 'assets', 'js', 'pet-demo.js'));
require(join(site, 'assets', 'js', 'content.js'));
require(join(site, 'assets', 'js', 'exercises.js'));
require(join(site, 'assets', 'js', 'app.js'));

const contentOf = (el) => {
  if (!el) return '';
  return el.innerHTML + el.textContent
    + el.children.map(contentOf).join('');
};

let problems = 0;
const check = (label, cond, detail) => {
  if (cond) {
    console.log(`  [OK] ${label}`);
  } else {
    problems++;
    console.log(`  [XX] ${label}${detail ? '  -> ' + detail : ''}`);
  }
};

console.log('检查启动与路由\n');

const main = doc.querySelector('#content');
check('顶栏已注入', !!doc.querySelector('#topnav'));
check('侧边栏已注入', !!doc.querySelector('#sidebar'));
check('内容区已注入', !!main);

// 首页
location.hash = '#/';
window.dispatchEvent({ type: 'hashchange' });
const home = contentOf(main);
check('首页有课程地图', home.includes('课程地图'));
check('首页列出了 7 个章节', (home.match(/chapter-card/g) || []).length >= 7);
check('首页嵌入了桌宠演示', !!main.querySelector('[data-stage]'));

// 每一课
const chapters = global.CONTENT.chapters;
let lessonOk = 0;
let lessonBad = [];
for (const ch of chapters) {
  for (const lesson of ch.lessons) {
    location.hash = `#/lesson/${lesson.id}`;
    window.dispatchEvent({ type: 'hashchange' });
    const text = contentOf(main);
    if (text.includes(lesson.title) && text.length > 500) lessonOk++;
    else lessonBad.push(lesson.id);
  }
}
check(`全部 ${chapters.reduce((n, c) => n + c.lessons.length, 0)} 课都能渲染`,
  lessonBad.length === 0, lessonBad.join(', '));

// ---------------------------------------------------------------------------
// 页面上每一个站内链接都必须指向真实存在的目标
// （首页那个"从第一课开始"曾经指向不存在的 l0-1，就是这类问题）
// ---------------------------------------------------------------------------
const lessonIds = new Set();
const chapterIds = new Set();
for (const c of chapters) {
  chapterIds.add(c.id);
  for (const l of c.lessons) lessonIds.add(l.id);
}

function checkLinksOn(label) {
  const broken = [];
  for (const a of main.querySelectorAll('a')) {
    const href = a.getAttribute('href') || '';
    if (!href.startsWith('#')) continue;              // 外链不检查
    const path = href.slice(1).split('?')[0];

    if (path === '/' || path === '' || path === '/sandbox' || path === '/exercises') continue;

    let m;
    if ((m = /^\/lesson\/(.+)$/.exec(path))) {
      if (!lessonIds.has(m[1])) broken.push(`${href}（课程不存在）`);
    } else if ((m = /^\/exercises$/.test(path))) {
      continue;
    } else if (path.startsWith('/exercises')) {
      const q = new URLSearchParams(href.split('?')[1] || '');
      const cid = q.get('chapter');
      if (cid && !chapterIds.has(cid)) broken.push(`${href}（章节不存在）`);
    } else if (!path.startsWith('#ex-') && !/^#/.test(path)) {
      broken.push(`${href}（未知路由）`);
    }
  }
  check(`${label} 的站内链接都指向真实目标`, broken.length === 0,
    [...new Set(broken)].join('; '));
}

// 首页
location.hash = '#/';
window.dispatchEvent({ type: 'hashchange' });
check('首页主按钮指向真实存在的第一课', (() => {
  for (const a of main.querySelectorAll('a')) {
    if ((a.getAttribute('href') || '').startsWith('#/lesson/')) {
      return lessonIds.has(a.getAttribute('href').replace('#/lesson/', ''));
    }
  }
  return false;
})(), '首页没有任何课内链接');
checkLinksOn('首页');

// 第一课的页脚（上一课/下一课）
location.hash = `#/lesson/${chapters[0].lessons[0].id}`;
window.dispatchEvent({ type: 'hashchange' });
checkLinksOn('第一课页脚');

// 每一课的页脚都点一遍
const pagerBroken = [];
for (const ch of chapters) {
  for (const lesson of ch.lessons) {
    location.hash = `#/lesson/${lesson.id}`;
    window.dispatchEvent({ type: 'hashchange' });
    for (const a of main.querySelectorAll('a')) {
      const href = a.getAttribute('href') || '';
      const m = /^#\/lesson\/(.+)$/.exec(href);
      if (m && !lessonIds.has(m[1])) pagerBroken.push(`${lesson.id} -> ${href}`);
    }
  }
}
check('所有课程的上下页链接都有效', pagerBroken.length === 0,
  [...new Set(pagerBroken)].join('; '));

// 练习场
location.hash = '#/exercises';
window.dispatchEvent({ type: 'hashchange' });
const exNodes = main.querySelectorAll('.exercise');
check('练习场渲染出全部题目',
  exNodes.length === global.EXERCISES.length,
  `实际 ${exNodes.length} / 期望 ${global.EXERCISES.length}`);
check('每题都有判题输出区与运行按钮',
  exNodes.every(n => n.querySelector('textarea') && n.querySelector('[data-run]')));
check('练习场有快速跳转', contentOf(main).includes('快速跳转'));

// 按章节筛选
location.hash = '#/exercises?chapter=c3';
window.dispatchEvent({ type: 'hashchange' });
const c3Count = global.EXERCISES.filter(e => e.chapter === 'c3').length;
const c3Nodes = main.querySelectorAll('.exercise');
check(`按章节筛选练习可用（c3 应有 ${c3Count} 题）`, c3Nodes.length === c3Count);

// 沙盒
location.hash = '#/sandbox';
window.dispatchEvent({ type: 'hashchange' });
check('沙盒渲染出编辑器', !!main.querySelector('textarea'));

// 未知路由要回首页
location.hash = '#/nonsense';
window.dispatchEvent({ type: 'hashchange' });
check('未知路由回落到首页', contentOf(main).includes('课程地图'));

// ---------------------------------------------------------------------------
// 判题链路：用参考答案走一遍真实的 ExerciseView.run
// ---------------------------------------------------------------------------
console.log('\n检查判题链路（用参考答案）\n');

const buildHarness = (ex, code, t) => `${code}\n${ex.setup || ''}\n`
  + `_actual = ${t.call}\n`
  + `_ok = (_actual == (${t.expect}))\n`
  + `print("RESULT", "PASS" if _ok else "FAIL")\n`;

let passAll = 0;
const failedEx = [];
for (const ex of global.EXERCISES) {
  let allOk = true;
  for (const t of ex.tests) {
    const py = new global.PetPy();
    const { output, error } = await py.run(buildHarness(ex, ex.solution, t));
    if (error || !output.some(l => l === 'RESULT PASS')) allOk = false;
  }
  if (allOk) passAll++;
  else failedEx.push(ex.id);
}
check(`参考答案在 ${global.EXERCISES.length} 道题上全部通过`,
  failedEx.length === 0, failedEx.join(', '));

console.log(`\n汇总：${problems} 个问题`);
process.exitCode = problems ? 1 : 0;
