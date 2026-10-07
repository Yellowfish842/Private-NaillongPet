/* 出题自检：确保每一道练习都是"可解、且初始代码不解"的。
 *
 * 检查三件事：
 *   1. 参考答案必须通过全部检查项（否则题出错了）
 *   2. 初始代码必须至少失败一项（否则这题是白送的）
 *   3. 导出参考答案的判题程序，交给真实 Python 复核
 *
 * 用法：node tests/check_exercises.mjs
 */
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import { writeFileSync, mkdirSync } from 'node:fs';

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const site = join(here, '..');
const PetPy = require(join(site, 'assets', 'js', 'petpy.js'));

global.window = global;
require(join(site, 'assets', 'js', 'content.js'));
require(join(site, 'assets', 'js', 'exercises.js'));
const EXERCISES = global.EXERCISES;
const CONTENT = global.CONTENT;

/** 与 app.js 中 ExerciseView.buildHarness 保持一致 */
function buildHarness(ex, userCode, test) {
  return `${userCode}\n\n# ===== 以下是自动判题代码，不用改动 =====\n`
    + `${ex.setup || ''}\n`
    + `_actual = ${test.call}\n`
    + `_ok = (_actual == (${test.expect}))\n`
    + `print("EXPECT", (${test.expect}))\n`
    + `print("ACTUAL", _actual)\n`
    + `print("RESULT", "PASS" if _ok else "FAIL")\n`;
}

async function runOne(ex, code, test) {
  const py = new PetPy();
  const { output, error } = await py.run(buildHarness(ex, code, test));
  if (error) return { pass: false, error };
  let pass = false;
  for (const line of output) {
    if (line === 'RESULT PASS') pass = true;
    if (line === 'RESULT FAIL') pass = false;
  }
  return { pass, error: null };
}

async function runAll(ex, code) {
  const out = [];
  for (const t of ex.tests) out.push(await runOne(ex, code, t));
  return out;
}

let bad = 0;
const pyDump = [];

console.log(`逐个自检 ${EXERCISES.length} 道练习\n`);

for (const ex of EXERCISES) {
  const sol = await runAll(ex, ex.solution);
  const sta = await runAll(ex, ex.starter);

  const solFail = sol.filter(r => !r.pass).length;
  const staPass = sta.filter(r => r.pass).length;

  const problems = [];
  const firstErr = sol.find(r => r.error);
  if (firstErr) {
    problems.push(`参考答案抛异常 ${firstErr.error.kind}: ${firstErr.error.message}`
      + ` (行 ${firstErr.error.line})`);
  }
  if (solFail > 0) problems.push(`参考答案有 ${solFail} 项没过`);

  const starterAllPass = sta.every(r => r.pass);
  if (starterAllPass) problems.push('初始代码就已经全部通过（题目太简单或 starter 写错了）');

  const tag = problems.length ? 'XX' : 'OK';
  console.log(`  [${tag}] ${ex.id}  ${ex.title}`);
  console.log(`        检查项 ${ex.tests.length} | 参考答案过 ${ex.tests.length - solFail}`
    + ` | 初始代码过 ${staPass}`);
  for (const p of problems) {
    console.log(`        ! ${p}`);
    bad++;
  }

  pyDump.push({
    id: ex.id,
    ok: problems.length === 0,
    programs: ex.tests.map(t => ({ name: t.name, code: buildHarness(ex, ex.solution, t) })),
  });
}

console.log(`\n共 ${bad} 个问题`);

mkdirSync(join(site, '.tmp'), { recursive: true });
const dumpFile = join(site, '.tmp', 'exercise_harness.json');
writeFileSync(dumpFile, JSON.stringify(pyDump, null, 1), 'utf8');
console.log(`已导出判题程序到 ${dumpFile}，接下来用真实 Python 复核`);

process.exitCode = bad ? 1 : 0;
