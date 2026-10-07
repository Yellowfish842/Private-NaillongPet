/* 课程内容自检：
 *   1. runner 块里的代码必须真的能跑通（这是"可运行示例"的承诺）
 *   2. code 块里的 Python 代码至少要通过语法解析
 *      （片段式代码会解析失败，所以只报告、不判定失败，由人工确认）
 *   3. 内容引用的课程 id / 练习 id 必须存在
 *
 * 用法：node tests/check_content.mjs
 */
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const site = join(here, '..');
const PetPy = require(join(site, 'assets', 'js', 'petpy.js'));

global.window = global;
require(join(site, 'assets', 'js', 'content.js'));
require(join(site, 'assets', 'js', 'exercises.js'));
const CONTENT = global.CONTENT;
const EXERCISES = global.EXERCISES;

const runnerBlocks = [];
const codeBlocks = [];
const allLessonIds = new Set();
const allExerciseIds = new Set(EXERCISES.map(e => e.id));

for (const ch of CONTENT.chapters) {
  for (const lesson of ch.lessons) {
    allLessonIds.add(lesson.id);
    for (const b of lesson.blocks || []) {
      if (b.t === 'runner') runnerBlocks.push({ where: lesson.id, ...b });
      if (b.t === 'code' && (b.lang === 'python' || !b.lang) && b.collapse !== false) {
        codeBlocks.push({ where: lesson.id, ...b });
      }
      if (b.t === 'code') codeBlocks.push({ where: lesson.id, ...b });
    }
  }
}

let problems = 0;

// --- 1. runner 必须跑通 -----------------------------------------------------
console.log(`检查 ${runnerBlocks.length} 个可运行示例\n`);
for (const b of runnerBlocks) {
  const py = new PetPy();
  const code = b.code.replace(/^\n/, '').replace(/\s+$/, '');
  const { output, error } = await py.run(code);
  if (error) {
    problems++;
    console.log(`  [XX] ${b.where} 「${b.title || ''}」`);
    console.log(`       ${error.kind}: ${error.message} (行 ${error.line})`);
    const line = code.split('\n')[error.line - 1];
    if (line) console.log(`       出错行: ${line.trim()}`);
  } else {
    console.log(`  [OK] ${b.where} 「${b.title || ''}」 -> ${output.length} 行输出`);
  }
}

// --- 2. code 块的语法 -------------------------------------------------------
console.log(`\n检查 ${codeBlocks.length} 个静态代码块（片段式会解析失败，仅报告）\n`);
const fragments = [];
for (const b of codeBlocks) {
  const lang = b.lang || 'python';
  if (lang !== 'python') {
    console.log(`  [--] ${b.where} 「${b.file || lang}」 非 Python（${lang}），跳过`);
    continue;
  }
  const code = b.code.replace(/^\n/, '').replace(/\s+$/, '');
  try {
    PetPy.parse(code);
    console.log(`  [OK] ${b.where} 「${b.file || 'code'}」`);
  } catch (e) {
    fragments.push({ where: b.where, file: b.file, message: e.message, line: e.line, code });
    console.log(`  [片段] ${b.where} 「${b.file || 'code'}」 ${e.message}`);
  }
}

// --- 3. 引用完整性 ----------------------------------------------------------
console.log('\n检查引用完整性\n');
for (const ch of CONTENT.chapters) {
  for (const lesson of ch.lessons) {
    for (const b of lesson.blocks || []) {
      const texts = [];
      if (b.text) texts.push(b.text);
      if (b.items) texts.push(...b.items.flatMap(x => (typeof x === 'string' ? [x] : [])));
      if (b.rows) texts.push(...b.rows.flat());
      if (b.head) texts.push(...b.head);
      for (const t of texts) {
        for (const m of String(t).matchAll(/\(#\/lesson\/([a-z0-9-]+)\)/g)) {
          if (!allLessonIds.has(m[1])) {
            problems++;
            console.log(`  [XX] ${lesson.id} 链接到不存在的课程 ${m[1]}`);
          }
        }
      }
    }
  }
}
for (const ex of EXERCISES) {
  if (!CONTENT.chapters.some(c => c.id === ex.chapter)) {
    problems++;
    console.log(`  [XX] 练习 ${ex.id} 指向不存在的章节 ${ex.chapter}`);
  }
}
console.log(`  课程 ${allLessonIds.size} 节，练习 ${allExerciseIds.size} 道，引用检查完成`);

console.log(`\n汇总：可运行示例问题 ${problems} 个，静态代码块里 ${fragments.length} 个是片段（需人工确认是否合理）`);

if (fragments.length) {
  console.log('\n片段清单（这些块本来就只展示局部代码，解析失败属正常）：');
  for (const f of fragments) {
    const firstLine = f.code.split('\n').find(l => l.trim() && !l.trim().startsWith('#'));
    console.log(`  - ${f.where} 「${f.file || ''}」 首行: ${(firstLine || '').trim().slice(0, 60)}`);
  }
}

// 片段（只展示局部代码的块）解析失败属正常，不计入失败
process.exitCode = problems ? 1 : 0;
