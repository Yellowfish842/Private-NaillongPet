# 桌宠 Python 教室

一个**纯前端、离线可用**的桌宠 Python 教学站。核心特点：页面里内置了一个
用 JavaScript 写的 Python 子集解释器，所以每一段课程代码都能当场运行，
每一道练习都能当场判题——**学员不需要装 Python**。

## 快速开始

双击 `index.html` 即可。或者起一个静态服务器（推荐，避免某些浏览器限制本地文件）：

```bash
python -m http.server 8765
# 然后打开 http://127.0.0.1:8765
```

## 内容规模

| 项目 | 数量 |
|---|---|
| 章节 | 7 章 |
| 课程 | 14 节 |
| 可运行示例 | 13 个（都能在页面里跑通） |
| 判题练习 | 18 道（共 148 项检查） |
| 静态代码块 | 25 个（骨架真实代码） |

课程主线：透明窗口 → 帧动画 → 状态机 → 行为决策 → 交互与配置 → 物理与进阶 → 工程问题。

## 目录结构

```
desktop-pet-site/
  index.html                 入口（顶栏/目录/内容区由 app.js 注入）
  assets/
    css/site.css             全部样式（深色主题，无框架依赖）
    js/petpy.js              ★ 浏览器内的 Python 子集解释器
    js/app.js                路由 + 内容渲染 + 代码着色 + 内置运行器 + 进度
    js/content.js            ★ 全部课程内容（数据即内容）
    js/exercises.js          ★ 全部练习题与判题用例
    js/pet-demo.js           首页/第一课的桌宠实时演示
  tests/                     自检套件（见下）
```

三处 ★ 是主要编辑对象：**改内容只动 `content.js` / `exercises.js`，改引擎才动 `petpy.js`。**

## 面向零基础的两条设计约定

1. **术语表在第 1 章**（`l1-2` 的"先认几个词"）。变量、注释、函数、参数、返回值、
   列表、字典、循环、类、self、帧、tick、状态——后面注释里出现的词都能在这里查到。
2. **代码注释解释"为什么"，而不是复述"做什么"。** 遇到专业词当场拆开说明，
   例如 `int(...)` 会写成"把小数丢掉，因为帧号必须是整数：第 2.7 帧 = 还在第 2 帧"。

> ⚠ 编辑 `runner` 代码块时注意：它的 `code` 是**反引号模板字符串**，
> 所以 Python 注释里**不能出现反引号**，否则会把字符串提前结束（这个坑踩过一次）。


## 内置解释器支持范围

**支持**：变量与算术、`if/elif/else`、`while`、`for`、`def`（默认参数、关键字参数、
`*args`/`**kwargs`）、`class`（继承、`@property`、`__init__`/`__str__`）、
f-string、列表/字典/元组及常用方法、切片、多行三引号、类型标注（解析但忽略）、
`import math/random/time`、`from enum import Enum`。
内建：`print len range int float str bool list dict tuple abs min max sum round
sorted reversed enumerate zip isinstance type repr ord chr any all divmod hasattr`。

**不支持**（会明确提示是哪种，不会抛莫名错误）：`try/except`、装饰器（除 `@property`）、
推导式、生成器表达式、`lambda`、位运算 `|`、`is not`、多重继承、完整标准库。

这些限制**只影响页面内运行**；课程里需要用到这些语法的完整示例都是静态代码块，
照常复制到本机 Python 运行。

## 自检套件

```bash
python tests/run_all.py
```

五项检查，覆盖"内容、判题、渲染"三个层面：

| 检查 | 做什么 |
|---|---|
| `run_diff.py` | **差分测试**：14 组 Python 代码分别交给真实 Python 3.14 和 `petpy.js` 执行，逐行比对输出 |
| `check_exercises.mjs` | 每道练习必须"参考答案全过、初始代码至少失败一项" |
| `verify_exercises.py` | 148 项判题检查交给真实 Python 复核，确认判题标准本身站得住 |
| `check_content.mjs` | 13 个 runner 示例必须真的能跑通；课程/练习引用完整 |
| `check_site.mjs` | 用 DOM 桩在 Node 里跑通路由，确认每页都渲染出来、判题链路可用 |

差分测试是这套东西里最值钱的一项：它让解释器的行为有真实 Python 背书，
而不是"我觉得应该对"。历史上它抓出过的真 bug 包括——JS 的 `Number` 让 `2**62` 丢精度、
`//` 和 `%` 的负数语义与 Python 不同、块作用域里赋值丢失、类对象漏了 `t` 字段导致无法实例化。

## 编辑约定

1. **`runner` 块里的代码必须真的能跑**——加完内容跑一次 `check_content.mjs`。
2. 练习的 `tests` 里，`call` 和 `expect` 都是被拼接进程序求值的表达式，只能用解释器支持的语法。
3. 判题时**每项检查独立运行**，所以测试项之间看不到彼此的副作用；
   需要跨项复用的对象请写进 `setup`。
4. 别在 setup 或 test 里依赖 `or` 的短路来代替顺序执行（`x.walk() or x.facing`
   在 `walk()` 返回 0 时那一步就白调了）。

## 配套的桌宠骨架

课程里的骨架代码另有一份可直接运行的完整实现，在同级目录：

- 开发时：`../desktop-pet-skeleton/`
- 打包发给别人时：压缩包里的 `桌宠骨架代码/`

按资源层 / 动画层 / 决策层 / 表现层分区，`pet_core.py` 含中文注释约 550 行有效代码，
需要本机装好 Python 和 PySide6 才能运行。

## 打包发给别人

```bash
node tests/package.mjs
```

产物是工作区里的 `桌面宠物Python教室.zip`（当前约 127 KB），包含：

```
桌面宠物Python教室/
  使用说明.txt          ← 给收到的人看的（怎么打开、里面有什么、限制是什么）
  网站/                 ← 双击 index.html 即可，无外部依赖
  桌宠骨架代码/         ← pet_core.py + README
```

站点没有任何外部请求（无 CDN、无字体、无网络图片），所以**不联网、不开服务器也能用**。
`tests/` 会一起打进去（占几 KB），不需要的话删掉不影响使用。
