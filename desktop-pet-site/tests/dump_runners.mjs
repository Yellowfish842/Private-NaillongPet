/* 把课程里所有「可运行示例」的代码打到终端，方便批量检查/改写注释。
 *
 * 用法：
 *   node tests/dump_runners.mjs          # 全部 13 个
 *   node tests/dump_runners.mjs l2-1     # 只看某一课
 */
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const here = dirname(fileURLToPath(import.meta.url));
const site = join(here, '..');

global.window = global;
require(join(site, 'assets', 'js', 'content.js'));

const want = process.argv[2];
for (const ch of global.CONTENT.chapters) {
  for (const lesson of ch.lessons) {
    if (want && lesson.id !== want) continue;
    for (const b of lesson.blocks || []) {
      if (b.t !== 'runner') continue;
      console.log(`\n########## ${lesson.id} 「${b.title}」 ##########`);
      console.log(b.code.replace(/^\n/, '').replace(/\s+$/, ''));
    }
  }
}
