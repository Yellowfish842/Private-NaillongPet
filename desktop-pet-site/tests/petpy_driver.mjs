/* petpy 批量执行驱动：读入用例 JSON，逐个跑 petpy，输出结果 JSON。
 * 由 tests/run_diff.py（Python 主进程）调用。
 *
 * 用法：node tests/petpy_driver.mjs <cases.json>
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const PetPy = require(join(here, '..', 'assets', 'js', 'petpy.js'));

const casesFile = process.argv[2];
if (!casesFile) {
  process.stderr.write('用法: node petpy_driver.mjs <cases.json>\n');
  process.exit(2);
}

const cases = JSON.parse(readFileSync(casesFile, 'utf8'));
const results = [];
const wantTrace = process.env.PETPY_TRACE === '1';

for (const [name, code] of Object.entries(cases)) {
  const py = new PetPy();
  try {
    if (wantTrace) process.stderr.write(`\n##### ${name}\n${code}\n`);
    const { output, error } = await py.run(code);
    results.push({
      name,
      output: output.join('\n') + (output.length ? '\n' : ''),
      error: error ? { kind: error.kind, message: error.message, line: error.line } : null,
    });
  } catch (e) {
    results.push({ name, output: '', error: { kind: 'Crash', message: String(e && e.stack || e), line: null } });
  }
}

process.stdout.write(JSON.stringify(results));
