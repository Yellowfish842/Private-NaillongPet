/* 打包成可以直接发给别人的压缩包。
 *
 * 做三件事：
 *   1. 复制站点（排除 .tmp 等临时产物）
 *   2. 把配套的桌宠骨架一起放进去（站点 README 引用了它）
 *   3. 生成一份给"收到的人"看的使用说明
 *
 * 用法：node tests/package.mjs
 * 产物：../桌面宠物Python教室.zip
 */
import {
  cpSync, mkdirSync, rmSync, writeFileSync, existsSync, readdirSync, statSync,
} from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const here = dirname(fileURLToPath(import.meta.url));
const site = join(here, '..');
const workspace = join(site, '..');
const skeleton = join(workspace, 'desktop-pet-skeleton');

const stageName = '桌面宠物Python教室';
const stage = join(workspace, '.package-stage', stageName);
const zipPath = join(workspace, `${stageName}.zip`);

// 不打包进压缩包的东西
const EXCLUDE = new Set(['.tmp', '.package-stage', 'node_modules', '.git']);

function copyFiltered(src, dest) {
  mkdirSync(dest, { recursive: true });
  for (const entry of readdirSync(src)) {
    if (EXCLUDE.has(entry)) continue;
    const s = join(src, entry);
    const d = join(dest, entry);
    const st = statSync(s);
    if (st.isDirectory()) copyFiltered(s, d);
    else cpSync(s, d);
  }
}

function countFiles(dir) {
  let n = 0;
  let bytes = 0;
  for (const entry of readdirSync(dir)) {
    const p = join(dir, entry);
    const st = statSync(p);
    if (st.isDirectory()) {
      const sub = countFiles(p);
      n += sub.n; bytes += sub.bytes;
    } else {
      n++; bytes += st.size;
    }
  }
  return { n, bytes };
}

/**
 * 清空一个目录。
 *
 * 不直接删目录本身：Windows 上目录可能被占用，某些受限环境也拒绝删除目录。
 * 所以删不掉就退一步，只把里面的东西清干净，留下一个空目录无伤大雅。
 */
function clearDir(dir) {
  if (!existsSync(dir)) return;
  try {
    rmSync(dir, { recursive: true, force: true });
    return;
  } catch (e) {
    // 继续往下走，改用逐个删除
  }
  for (const entry of readdirSync(dir)) {
    const p = join(dir, entry);
    try {
      rmSync(p, { recursive: true, force: true });
    } catch (e) {
      // 单个条目删不掉就跳过，不影响后续复制
    }
  }
}

// ---------------------------------------------------------------------------
console.log('准备打包目录…');
clearDir(join(workspace, '.package-stage'));
mkdirSync(stage, { recursive: true });

// 1. 站点
copyFiltered(site, join(stage, '网站'));
console.log('  ✓ 网站已复制');

// 2. 骨架代码（如果存在）
if (existsSync(skeleton)) {
  copyFiltered(skeleton, join(stage, '桌宠骨架代码'));
  console.log('  ✓ 骨架代码已复制');
} else {
  console.log('  ! 没找到 desktop-pet-skeleton，跳过');
}

// 3. 给接收者的使用说明
writeFileSync(join(stage, '使用说明.txt'), `桌面宠物 Python 教室
================================================

怎么打开
------------------------------------------------
双击「网站」文件夹里的 index.html 就行。
需要联网吗？不需要，所有内容都在本地。

推荐用 Chrome、Edge 或 Firefox（较新版本）。
如果双击打开后页面样式不对，可以试试在「网站」文件夹里
开一个命令行，运行：

    python -m http.server 8765

然后浏览器访问 http://127.0.0.1:8765

里面有什么
------------------------------------------------
· 7 章 14 节教程，从"桌宠是什么"讲到物理和打包
· 13 个可以在网页里直接运行的 Python 示例
   （点「运行」就能看输出，不用装任何环境）
· 18 道带自动判题的练习
   （写代码 → 点「运行判题」→ 逐项告诉你哪不对）
· 学习进度保存在你自己的浏览器里，不会上传

一个小提醒
------------------------------------------------
网页里的 Python 是专门为教学做的一个子集，
支持类、继承、f-string、列表字典等常用功能，
但不支持 try/except、推导式、lambda，也没有图形界面
（毕竟浏览器开不出真的桌面窗口）。
用不到的语法它会在输出里明确说明是哪一种不支持。

想在本机跑真正的桌宠，看「桌宠骨架代码」文件夹，
里面的 pet_core.py 是完整的 PySide6 实现。
运行它需要先装 Python 和 PySide6：

    pip install PySide6
    python pet_core.py

关于代码
------------------------------------------------
「网站/tests」里是一套自检脚本，用来保证教程里的代码
和练习判题是正确的。想改内容时可以先跑一遍：

    python tests/run_all.py

不需要的话，整个 tests 文件夹删掉也不影响使用。
`, 'utf8');
console.log('  ✓ 使用说明已生成');

// ---------------------------------------------------------------------------
const stat = countFiles(stage);
console.log(`\n打包体积：${stat.n} 个文件，${Math.round(stat.bytes / 1024)} KB`);

// ---------------------------------------------------------------------------
// 在打好的包里真跑一遍自检——防止"打包后才发现路径断了"
//
// 用 stdio: 'inherit'（而不是捕获输出）有两个原因：
//   1. 某些沙箱环境禁止 Node 用管道捕获子进程输出（会报 EPERM）
//   2. 校验失败时，子进程的完整报错能直接显示出来，便于定位
// ---------------------------------------------------------------------------
const stagedSite = join(stage, '网站');
console.log('\n在打包结果里运行自检…');
let verifyOk = true;
for (const [label, cmd, args] of [
  ['练习自检', 'node', ['tests/check_exercises.mjs']],
  ['内容自检', 'node', ['tests/check_content.mjs']],
  ['站点渲染自检', 'node', ['tests/check_site.mjs']],
]) {
  console.log(`  · ${label}`);
  try {
    execFileSync(cmd, args, { cwd: stagedSite, stdio: 'inherit' });
    console.log(`  ✓ ${label} 通过`);
  } catch (e) {
    verifyOk = false;
    console.log(`  ✗ ${label} 失败`);
  }
}
if (!verifyOk) {
  console.log('\n自检未通过，先别打包发出去。');
  process.exitCode = 1;
}

// 自检会在包内重新生成 .tmp 等中间产物，压缩之前必须再清一次
clearDir(join(stagedSite, '.tmp'));
const finalStat = countFiles(stage);
console.log(`\n清理后最终体积：${finalStat.n} 个文件，${Math.round(finalStat.bytes / 1024)} KB`);

console.log('\n压缩中…');
rmSync(zipPath, { force: true });
if (process.platform === 'win32') {
  // Windows 自带 PowerShell，避免引入额外依赖。
  execFileSync('powershell', [
    '-NoProfile', '-Command',
    `Compress-Archive -Path '${join(workspace, '.package-stage', stageName)}' -DestinationPath '${zipPath}' -Force`,
  ], { stdio: 'inherit' });
} else {
  // macOS/Linux 使用系统 zip，Windows 分支不受影响。
  execFileSync('zip', ['-qr', zipPath, stageName], {
    cwd: join(workspace, '.package-stage'), stdio: 'inherit',
  });
}

const zipSize = statSync(zipPath).size;
console.log(`\n完成：${zipPath}`);
console.log(`压缩包大小：${Math.round(zipSize / 1024)} KB`);
console.log(`\n中间目录保留在 ${join(workspace, '.package-stage')}，可以直接拷文件夹，`);
console.log('不需要了就用 rm -r 删掉。');
