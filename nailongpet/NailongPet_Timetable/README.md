# NailongPet 课表接入版（移植包）

奶龙桌宠的**课表（Timetable）**功能，做成一个独立的 Python 包：

- **先用独立面板跑起来**（`run_panel.bat` 双击即开，不需要桌宠）；
- **再以接入的方式跑**（`run_integrated.bat`：右键奶龙 → 📅 课表）；
- **接口自动识别**：数据从哪来、宿主暴露了什么钩子、用的是 PyQt5 还是 PySide6，全部运行时探测；
- **课表文件可以直接丢过来**：PDF / Word / Excel 交给对话模块的 API 识别成课表（见「用 AI 识别课表」）。

原项目（`Private-NaillongPet`）里的文件**没有被修改或移动**，本目录是自包含副本，
做法与隔壁的 `NailongPet_Materials` 移植包一致。

全部代码是 Python，没有 Node、没有构建步骤、没有编译产物。

## 目录内容

```text
NailongPet_Timetable/
├─ timetable/              课表模块
│  ├─ model.py             数据模型：Term / Course / Session / Board（周视图的只读快照）
│  ├─ weeks.py             周次：1-16、1-8,10-16、1-16周(单)、第3周、全角数字
│  ├─ store.py             SQLite 读写（WAL、每次写 bump 一个 revision）
│  ├─ settings.py          data/settings.json（学期、作息、总周数；坏文件只记 warning）
│  ├─ seed.py              内置演示课表（10 门课 / 17 节课）
│  ├─ ics.py               iCalendar 解析：RRULE / EXDATE / 折行 / 编码回退
│  ├─ textract.py          课表文件 → 文字：PDF / Word / Excel / CSV / 纯文本
│  ├─ aiimport.py          用对话模块的 API 识别课表（配置自动发现 + 提示词 + JSON 解析）
│  ├─ campus.py            从 i西湖 / 教务系统抓课表（westlake 命令 / ICS / 网页登录）
│  ├─ htmlgrade.py         教务系统网页（表格）→ 课表 payload
│  ├─ sources.py           接口自动识别：找 ICS / JSON / Canvas 配置 / 本地库
│  ├─ service.py           服务层：组装 Board、增删改、四个导入口、给桌宠的一句话
│  ├─ qtcompat.py          PyQt5 → PySide6 兼容层
│  ├─ grid.py              自绘周视图（重叠课自动分栏、今天高亮、现在时刻线）
│  ├─ dialogs.py           课程 / 课节 / 学期 / AI 识别预览 / 长文本 五个对话框
│  ├─ panel.py             独立面板（工具栏 + 周视图 + 信息栏 + 底栏）
│  └─ integrate.py         接入器：把面板挂到已有 PetWindow 上
├─ tests/                  208 个测试（数据层、抽取、AI 识别、网页解析、作息推断、登录网页都是无界面可跑）
├─ tools/
│  ├─ gui_check.py         面板像素自检：色块数量 / 位置 / 颜色 / 时间栏裁字 / 预览框作息 / 交互逐项核对
│  ├─ integration_check.py 接入自检：真开一次桌宠，点一次「📅 课表」
│  ├─ ai_check.py          AI 识别自检：三种格式 + 本机假 OpenAI 服务，不花 token
│  └─ make_samples.py      生成 data/samples 里的示例 docx / xlsx / pdf
├─ data/
│  ├─ samples/             可导入的示例：timetable.example.json / course.example.ics
│  │                       以及 AI 识别用的 timetable.sample.docx / .xlsx / .pdf；
│  │                       campus/ 下是抓取用的网页 fixture（网格表 / 列表表）
│  ├─ imports/             把 .ics / .json / .pdf / .docx / .xlsx 丢这里
│  ├─ ai_config.example.json  复制成 ai_config.json 就能用 AI 识别（也可以不配，见下文）
│  ├─ backup/              每次导入前的自动备份（保留最近 12 份）
│  ├─ settings.json        运行后生成，可以用记事本手改
│  ├─ timetable.db         SQLite，运行后生成
│  └─ *.png                自检截图
├─ requirements.txt        依赖（只有 PyQt5；pypdf / python-docx 可选，装了读 PDF 更准）
├─ run_panel.bat           独立面板
├─ run_integrated.bat      奶龙 + 课表接入
├─ run_all.py              一个入口：桌宠 + 课表 + 资料库 + 对话（不改动原有文件）
├─ run_all.bat             双击版 run_all.py
├─ run_ai_import.bat       把课表文件拖上去 → AI 识别（先打印结果，不写库）
├─ run_campus.bat          从 i西湖抓课表（命令行：先体检，再抓一次预览）
├─ run_tests.bat           数据层测试
├─ run_checks.bat          界面 + 接入 + AI 三项自检
└─ README.md               本说明
```

## 最快启动

双击 `run_all.bat`：**一个奶龙，四种功能**。右键奶龙就是：

| 菜单 | 打开什么 |
| --- | --- |
| 📅  课表 | 本包的课表面板（周视图 / 导入 / AI 识别） |
| 📚  资料 | 原项目的「奶龙资料库」窗口 |
| 💬  对话 | 原项目的聊天窗口（自动带资料库检索结果） |
| 📝  作业 | 仍走 Canvas（没配 token 就冒个气泡，不影响其它三项） |

它不改动仓库里任何原有文件，只是把 `desktop/pet_window.py`、`NailongPet_Materials` 的
资料库、对话模块和本包的接入器拼在同一个 `PetWindow` 上。分三步串起来：

```python
self.bridge = CanvasBridge(self.pet)          # 1) Canvas 先占住 menu_handler
self.pet.menu_handler = self._on_menu         # 2) 包一层：资料 / 对话 落到本地
self.timetable = TimetableIntegration(self.pet, service)   # 3) 课表再包一层
```

菜单是"后包的先看"，所以点「课表」被第三步接住，点「资料」落到第二步，剩下的交回 Canvas。

```powershell
& $py run_all.py              # 正常启动
& $py run_all.py --selftest   # 四条菜单各点一遍 + 截图，然后退出（退出码 0/1）
```

双击 `run_panel.bat`：只打开课表面板（第一次会自动铺一份演示课表，方便先看效果）。

双击 `run_integrated.bat`：只启动奶龙 + 课表，**右键奶龙 → 📅 课表**，
不会再有「（待接入）课表」的占位提示，因为课表模块接管了这个菜单项。

Windows 批处理会优先使用项目内的 `.venv`，其次依次尝试 `py -3`、`python`
和 `python3`。缺少 PyQt5、QtWebEngine 或 requests 时会自动安装依赖；如果安装或启动失败，
窗口会保留并显示错误，不再通过 `pythonw` 静默退出。

## 命令行运行

在本目录下：

```bat
cd /d C:\Users\85079\Desktop\nailongtrue\Private-NaillongPet\nailongpet\NailongPet_Timetable

"C:\Users\85079\AppData\Local\Programs\Python\Python313\pythonw.exe" -m timetable.panel
"C:\Users\85079\AppData\Local\Programs\Python\Python313\pythonw.exe" -m timetable.integrate
```

PowerShell：

```powershell
cd C:\Users\85079\Desktop\nailongtrue\Private-NaillongPet\nailongpet\NailongPet_Timetable
$py = "C:\Users\85079\AppData\Local\Programs\Python\Python313\python.exe"

& $py -m timetable.panel                                  # 独立面板
& $py -m timetable.integrate                              # 桌宠 + 课表
& $py -m timetable.panel --source json                    # 指定数据源
& $py -m timetable.panel --no-demo                        # 不要演示数据
& $py -m timetable.panel --week 3                         # 直接打开第 3 周
& $py -m unittest discover -s tests -v                    # 测试
& $py tools\gui_check.py                                  # 界面自检
& $py tools\integration_check.py                          # 接入自检
```

## 自动识别了哪些接口

### 1. 数据源（启动时探测，优先级从上到下）

| 顺序 | 数据源 | 怎么算"找到了" | 命中后 |
| --- | --- | --- | --- |
| 1 | 本地数据库 | `data/timetable.db` 里已有课节 | 直接用（最快，日常都走这条） |
| 2 | JSON 课表 | `data/`、`data/imports/`、本包目录、上级目录、当前目录里有 `*.json`（`samples/`、`backup/` 除外） | 按"整套替换"导入 |
| 3 | iCalendar | 同上目录里的 `*.ics`；也认 `NAILONGPET_TIMETABLE_ICS` 环境变量 | 解析 RRULE 后导入 |
| 4 | Canvas LMS | 有 `~/.nailongpet/config.json`（或 `NAILONGPET_CONFIG`）且 `base_url` + `token` 齐全 | **只提示可用，不自动联网**，点「导入 → 同步 Canvas 日历」才拉取 |
| 5 | 演示课表 | 永远可用 | 首次运行铺 10 门课 / 17 节课，角标显示「演示数据」 |

三条约束写在代码里：探测不联网、读路径不抛异常（坏文件变成一条 warning）、
用户目录（`~/Downloads`、`~/Desktop`）里只认文件名带"课表/course/schedule/timetable"的，
避免把整个家目录翻一遍。

### 2. 宿主接口（接入模式，按顺序试）

| 顺序 | 探测的接口 | 命中后 |
| --- | --- | --- |
| 1 | `nailongpet.desktop.registry.register_panel` | 交给注册表托管（当前仓库没有这个模块，属于预留） |
| 2 | `PetWindow.sig_open_schedule` | 连信号，点「📅 课表」就开面板 |
| 3 | `pet.menu_handler` | 包一层，拦截菜单里的"课表"三个字，返回 `True` 吃掉「（待接入）」 |
| 4 | 都没有 | 只开面板，终端里说明原因 |

实际跑出来是 `signal:sig_open_schedule+menu_handler`：**两个都接**。
原因很实在——`PetWindow._on_menu` 是先 `sig.emit()` 再问 `menu_handler`，
信号能开面板，而只有 `menu_handler` 返回 `True` 才能让那句「（待接入）课表」不冒出来。
`open_panel()` 是幂等的（已开着就提到前面），所以两条路同时触发也只会有一个面板。

**新版桌宠要装 `PyQtWebEngine`**：现在的 `nailongpet/dialogue/` 用 QtWebEngine 渲染公式，
`pet_window.py` 一 import 就会连带拉它。缺了它，接入器只会安静地退化成
"独立面板（没有找到桌宠）"，所以 `requirements.txt` 里把它列成了接入模式的依赖。
装好之后还有个隐含要求：`Qt.AA_ShareOpenGLContexts` 必须在 `QApplication` 之前设，
否则 WebEngine 报 "initialized from a plugin"。`python -m timetable.integrate`、
`run_all.py`、`tools/integration_check.py` 三个入口都已经替你设好了；
你要是自己写入口，记得补这一行。

### 3. Qt 绑定

`qtcompat.py` 先试 PyQt5，失败再试 PySide6，都没有就报一句能照着做的错。
两个绑定的 `exec_()` / `exec()`、`QShortcut` 所在模块、`sip` / `shiboken6` 判断都收在这一个文件里。

### 4. AI 识别的 API 配置（复用对话模块，不用重新填）

面板启动时按这个顺序找模型接口，找到就用，找不到就把原因说清楚（不会静默失败）：

| 顺序 | 来源 | 说明 |
| --- | --- | --- |
| 1 | 环境变量 `NAILONGPET_AI_CONFIG` 指向的 JSON | 临时换 Key / 自检用 |
| 2 | 本包 `data/ai_config.json` | 复制 `ai_config.example.json` 改名即可 |
| 3 | **对话模块的配置**（`nailongpet/dialogue/ai_config.py`；旧版 `ai对话/ai_config.py` 也认） | 你在「奶龙的智能大脑」里登录过，这里直接复用（keyring 或 `%APPDATA%\NailongPet\ai_config.json`） |
| 4 | 环境变量 `NAILONGPET_AI_BASE` / `NAILONGPET_AI_KEY` / `NAILONGPET_AI_MODEL` | CI / 脚本用 |

读对话模块配置时是**按文件加载** `ai_config.py` 的，不 import 对话包的 `__init__`——
那个 `__init__` 会拉起 Qt 聊天窗，没必要为了一个 Key 把界面创建一遍。

**token 预算**：课表的 JSON 比一句聊天长得多，所以导入请求的 `max_tokens` 至少给
`IMPORT_MIN_TOKENS = 4096`（对话模块里设成 512/1024 也照样放大）。
万一还是被截断（响应里 `finish_reason == "length"`），会自动放大到
`IMPORT_RETRY_TOKENS = 8192` 再要一次；两次都断就明确告诉你"回答被截断了、调大 max_tokens"，
而不是让你对着"找不到 JSON"猜。`tools/ai_check.py` 和 `tests/test_aiimport.py` 都覆盖了这三种情形。

**接口地址**：只要求 OpenAI 兼容（`/chat/completions`）。比如本机现在用的
`https://hpc-api.westlake.edu.cn/v1` + `deepseek-flash`，和官方 `api.deepseek.com` 是两套 Key，
填哪个都能用，改「奶龙的智能大脑」里的两项就行。

### 手动接入（如果你想把这三行写进 `app.py`）

```python
from timetable import attach
integration = attach(pet)      # pet 就是项目里的 PetWindow 实例
# 要留引用；退出时 integration.shutdown() 会把 menu_handler 还原
```

不改也行：`run_integrated.bat` 走的就是外挂这条路。

## 字为什么以前是糊的，现在清楚了

三个原因叠在一起，全是"看着没毛病、其实一直在劣化"：

| 原因 | 以前 | 现在 |
| --- | --- | --- |
| **默认字体是宋体** | `QApplication` 默认 `SimSun 9pt`，网格自绘继承它，小字又细又毛 | 统一用 `Microsoft YaHei UI`（有 ClearType 微调），找不到再退 雅黑 / PingFang / Noto |
| **字号是小数 pt** | `7.5pt` `8.5pt` → 换算成 10px / 11.3px，字体引擎做半像素缩放 | 改成**整数像素**（12 / 13 / 14px）+ `PreferFullHinting`，笔画落在整像素上 |
| **Windows 125% 缩放取整成 1.0** | Qt 默认把 1.25 四舍五入成 1.0，界面按 100% 画完再被 DWM 拉伸 1.25 倍 —— **整屏发虚** | `PassThrough` 保留 1.25，按 1475×975 真实像素渲染（窗口逻辑尺寸仍是 1180×780） |

另外文字矩形从 `QRectF` 改成整数 `QRect`（`_int_rect()`）：`y=18.5` 这种半像素坐标会让笔画落在像素缝里，
现在统一四舍五入到整像素。

改完的效果：面板自检截图从 1180×780 变成 1475×975（125% 下的真实像素），时间栏小字从 10px 变 12px，
`08:00-09:40` 这种最长的时间串仍然放得下（时间栏宽度是**按最终字体量的**，不是写死的 84px）。

想再大一点/小一点：改 `grid.py` 顶上那几个 `*_PX` 常量，或者 `qtcompat.ui_font()` 的默认 14px。
接入类入口（`run_all.py` / `timetable.integrate`）也都调了 `enable_high_dpi()` 和 `apply_ui_font()`，
所以桌宠那边一起变清楚。

## 面板怎么用

- **双击空白格子**：在那一格新增课节（星期、节次已经填好）；
- **双击色块 / 右键色块**：编辑或删除这节课；
- **拖动窗口、点侧栏**：看本周统计、今天几节课、下一节课倒计时；选中色块后在右侧看详情；
- **工具栏**：`＋课节`、`＋课程`、`导入`、`学期`、`导出`、`刷新`；
- **周切换**：`◀ / ▶`、`本周`、周次下拉框，或者快捷键；
- **底栏**：当前状态；有 warning 时出现「⚠ N 条提示」按钮，点开能看到具体是哪条；
- **快捷键**：`Ctrl+←` 上一周、`Ctrl+→` 下一周、`Ctrl+T` 回到本周、`Ctrl+N` 新增课节；
- **显示周末**：工具栏上的勾选框。

窗口拉矮时右侧信息栏会自己滚动（不会把「编辑/删除」切掉），选中一节课时还会自动滚到详情那一块。

周视图是 QPainter 自绘的：同一时段有两门课会自动并排分栏，今天那一列有高亮药丸和底色，
当前时刻有一条红线，正在上的课右上角标"进行中"。

## 数据存在哪

| 文件 | 内容 | 能不能手改 |
| --- | --- | --- |
| `data/timetable.db` | 课程、课节、数据源信息、revision | 不建议，用面板改 |
| `data/settings.json` | 学期名、开学日期、总周数、12 节作息、是否显示周末 | **建议手改**，改完点「刷新」即可 |
| `data/backup/backup-*.json` | 每次导入/重置前的备份，可直接再导入 | 可以，就是导出格式 |
| `data/canvas_cache.db` | Canvas 请求缓存 | 不用管 |

`settings.json` 长这样（节选）：

```json
{
  "term_name": "2026 秋季学期（演示）",
  "term_start": "2026-10-26",
  "total_weeks": 18,
  "periods": [["08:00", "08:45"], ["08:55", "09:40"], ["10:00", "10:45"]],
  "show_weekend": true,
  "preferred_source": "auto"
}
```

- `term_start`：决定"今天第几周"和每列顶上的日期；写成 `null` 也能用，这时第 1 周按本周推算，
  面板会标注"日期按本周推算"；
- `periods`：**几节课、每节几点到几点**，从第 1 节往后排（4–16 节）；导入 ICS / Canvas 时靠这张表把"时间"换算成"第几节"。
  AI 识别课表时如果文件里带了自己的作息，预览里勾一下就能连这张表一起换；
- 手改坏了不会崩：读不出来会保留默认值，并在底栏的「⚠ N 条提示」里说明哪一行有问题。

## 用 AI 识别课表（PDF / Word / Excel）

教务系统给的一般是 PDF 或者 Excel，格式五花八门。不用手抄：把文件交给对话模块已经接好的
API，让它读成结构化课表。

**面板里怎么用**：`导入 → 用 AI 识别课表（PDF / Word / Excel）…` → 选文件 → 等几秒 →
弹出预览（认出哪些课、几节课、有什么提示）→ 觉得对就点「应用到课表」。

预览里有个「看看抽出来的文字」按钮，显示的是**真正发给模型的内容**。识别错了先看这里：
九成情况是文件本身没文字（扫描件）或者表格被拆散了。

**命令行**：

```powershell
& $py -m timetable.aiimport "D:\课表.pdf"              # 只识别，打印结果
& $py -m timetable.aiimport "D:\课表.xlsx" --json      # 打印完整 payload
& $py -m timetable.aiimport "D:\课表.docx" --apply     # 识别完直接写进课表（先备份）
& $py -m timetable.aiimport "D:\课表.pdf" --text       # 只抽文字，不联网、不花 token
```

也可以把文件拖到 `run_ai_import.bat` 上。

#### 一键：工具栏「同步 i 西湖课程」

面板工具栏上有个 **「同步 i 西湖课程」** 按钮。按下去会发生这些事：

1. 本机起一个**只绑 127.0.0.1、带一次性随机 token** 的小网页服务；
2. 浏览器自动打开那个登录页（打不开就把地址复制走）；
3. 你在网页里填**学号 + 统一身份认证密码**，点「登录并同步」；
4. 网页背后直接调 `westlake_survival` 登录并取课表，页面显示「同步成功 · 11 门课」；
5. 面板的等待窗自己关掉，课表立刻换成新的（导入前自动备份）。

![网页登录](data/campus_sync_dialog.png)

几个细节：

- **密码不经过 Qt**，也不落本项目任何文件：浏览器 → 本机回环 → `westlake_survival`
  的进程内存凭据。本项目的代码只拿到「抓好的课表」。
- 页面上的「记住账号」勾了才写 **Windows 凭据管理器**；不勾就是一次性的。
- 已经保存过账号的话，登录页多一个「用本机已保存的账号直接同步」按钮，不用再填密码。
- 学号会从 `data/campus.json` 预填（那个文件只存学号/地址，不存密码）。
- 没装 `westlake-survival` 时按钮会明确提示去装，不会静默失败。

### 直接从 i西湖 / 教务系统抓

不用先导出文件：面板「导入」→「从 i西湖抓取课表…」，或者命令行 `python -m timetable.campus --check` 先体检。

三种取法，对话框里选（`自动` 会按下面顺序挑）：

| 方式 | 适合谁 | 怎么工作 |
| --- | --- | --- |
| **本机 westlake 命令**（推荐） | 已经装了 `westlake-survival` 的人 | 优先用它的 Python API `westlake_survival.sis.get_schedule()`；拿不到再退到 `westlake sis ical --out` |
| **ICS 地址 / 文件** | 学校/工具能给出 `.ics` | 直接解析，和「从文件导入」同一条路 |
| **网页登录** | 有普通「用户名+密码」表单的教务系统 | 找登录页里带密码框的表单，带 hidden 字段 POST，拿到课表页后解析表格 |
| **网页文件** | 登录有验证码 / 页面是 JS 渲染 | 浏览器里另存课表页为 `.html`，选它解析（最稳的兜底） |

关于登录和密码：

- **密码不落盘**。对话框里输入的密码只活在这一次抓取里；`data/campus.json` 只存来源、地址、账号、命令这些不敏感的东西。
- 推荐走 `westlake-survival`：它把统一身份认证（IAM OAuth2）、凭据存系统钥匙串这些事都处理好了，
  装好先跑 `westlake doctor` 体检、再跑 `westlake` 打开网页设置页填一次学号密码（这一步只能你自己做），
  之后本模块就能直接读课表。
  本模块只是调它的命令，不碰你的密码。
- `--web` 那条是自己实现的**通用**表单登录，能过普通用户名/密码页；
  **不支持验证码、短信二步验证、JS 渲染登录**——遇到这类就用「网页文件」。
- 实测西湖的 `https://idp.westlake.edu.cn/` 是 **Shibboleth 欢迎页**（没有密码表单，
  登录要带 SAML/OAuth2 跳转），所以「网页登录」这条路对西湖**走不通**：
  `--check` 会直接这么告诉你。西湖场景请用 `westlake-survival` 或「网页文件」。
- SIS / AMS 只在**校园网或学校 VPN** 内可达（校外先连 `vpn.westlake.edu.cn`）。`--check` 会把命令、
  登录页可达性分别报一遍。

命令行：

```powershell
pip install westlake-survival                            # 一次性：装上才有"推荐"那条路
westlake doctor                                          # 体检：解释器 / 依赖 / 钥匙串 / 账号 / 网络
westlake                                                 # 打开网页设置页，自己填一次学号密码（Agent 别代填）

& $py -m timetable.campus --check                        # 体检：命令 / 登录页能不能通（会转述上面 doctor 的结论）
& $py -m timetable.campus                                # 自动挑一种，只打印预览
& $py -m timetable.campus --ics https://…/kb.ics         # 从 ICS 地址
& $py -m timetable.campus --from-html 课表.html           # 解析另存的网页
& $py -m timetable.campus --web --login-url https://idp.westlake.edu.cn/ --user 2026001
& $py -m timetable.campus --apply                        # 抓完直接写进课表
```

抓到的数据会经过和 JSON 导入一样的清洗：课程按名字合并、节次认不出来就跳过并给提示、
**不会**因为页面只写了时间就擅自改你的作息（只有在整张表一个节次编号都没有时，
才会按那几个时间点推一份作息，并明确告诉你"这是推的"）。

![从 i西湖抓课表](data/campus_dialog.png)

#### 西湖 SIS 的真实数据长什么样（实测）

SIS 的课表页面只给**钟点**，不给"第几节"：

```
time_slot = "星期一 10:40 到 12:15"
time_slot = "星期三 09:50 到 12:15"     # 连上三节
```

所以抓取做了三件推断（都会在预览里说明，不满意可以改）：

1. **单节作息**：一个连堂区间如果能整齐拆成「45 分钟 + 5 分钟课间」，
   就推出单节课表（西湖是 2 节连上、3 节连上两种，推出来正好 12 节：
   08:00-08:45 … 19:20-20:05），课在网格里占 2~3 行，和教务系统上看到的一致。
   有一段拆不齐就**整份不推**，退回"一段一行"，不硬猜。
2. **周次**：`weeks` 为空时用课程的 `date_start` / `date_end` 折算成第几周（例如 1-17周）。
3. **学期**：起始日 = 最早那节课所在周的周一；周数按最晚的结课日算；
   学期名按开学月份推（8~12 月=秋季）。

还有一个坑记在这：`raw["class_section"]` 是 `"1068"` 这样的教学班编号，
**不是第几节**。早先按裸数字猜节次，结果每节课都被排到"第 10 节"；
现在只认明确写了"节"的写法（`1-2节` / `第3节`），只有钟点就按上面第 1 条推。


网页解析（`htmlgrade.py`）认两类表格：**网格表**（行是节次、列是星期、格子里塞课程）
和**列表表**（一行一门课，表头有「课程名称 / 星期 / 节次 / 地点 / 教师 / 周次」）。
合并单元格（rowspan/colspan）、`<br>` 分行、`1-16周(单)`、`第1-2节 08:20-10:00` 这些写法都处理了。

### 能读什么

| 格式 | 怎么读 | 说明 |
| --- | --- | --- |
| `.pdf` | 有 `pypdf` 就用它（能读中文）；没有就退回内置的最小解析器 | 扫描件（整页图片）读不出文字，会直接告诉你 |
| `.docx` / `.docm` | 标准库解 OOXML，段落 + 表格按原顺序拼成 Markdown 表格 | 老式 `.doc` 读不了，会提示另存为 |
| `.xlsx` / `.xlsm` | 标准库解 OOXML，多工作表分别输出；日期序列号按格式换算 | 老式 `.xls` 读不了，会提示另存为 `.xlsx` / `.csv` |
| `.csv` / `.tsv` | 自动猜分隔符，转成 Markdown 表格 | 编码依次试 UTF-8 / GB18030 / UTF-16 |
| `.txt` / `.md` | 直接读（同样试编码） | 适合自己整理的课表 |

`pypdf`、`python-docx` 都是**可选**的：装了读 PDF 更准、版式更完整；没装也能跑（Word / Excel 全靠标准库）。

### 它是怎么"看懂"的

1. **抽文字**：`textract.py` 把文件变成"说明行 + Markdown 表格"，尽量保住行列关系；
2. **发请求**：`aiimport.py` 把这段文字、你的 12 节作息表、输出格式要求一起发给
   `/v1/chat/completions`（`stream: false`，`temperature: 0.1`，方便稳定出 JSON）；
3. **解析**：拿回 JSON 后做容错——去掉 ``` 围栏、前后废话、尾逗号、全角引号，
   也认"按星期分组"或"直接给一个 sessions 数组"的写法；
4. **入库**：和 JSON 导入走同一条路（`service.apply_recognized`），先备份再整套替换。

发给模型的作息表很关键：教务系统课表里写的是"1-2 节"还是"08:00-09:40"都能对上节次，
所以识别结果用的是 `start_period` / `end_period`，不依赖文件里有没有具体时间。

### 顺便把"几节课、几点上"也换过来

同一个学校的作息表和课表通常一起发下来，所以导入时会**自动匹配课节时间**，两条路：

1. **模型给**：prompt 里明确要求"文件里另有作息就一起写进 `periods`，没写就别猜"。
   拿回来的 `periods` 会被清洗（认 `["08:00","08:45"]`、`{"start":…,"end":…}`、`"08:00-08:45"`、
   `{"1":[…],"2":[…]}` 四种写法）、按开始时间排序、去重；
2. **本地兜底**：模型没给（或者给了但不够用）时，`guess_periods()` 直接在抽出来的文字里找
   `第 1 节 08:00-08:45` / `1、08:00~08:45` / `| 1 | 08:00 | 08:45 |` 这种行，凑够 4 节、
   且时间一路递增不打架，才认；课表格子里的时间（`1-2 节(08:00-09:40)`）不算作息。

**宁可不动，也不乱动**，这几条是硬规矩：

- 少于 4 节、多于 16 节 → 丢弃（一句"太少 / 只取前 16 节"写在提示里）；
- 课表用到了第 9 节，识别到的作息只有 4 节 → 丢弃，提示"只到第 4 节"；
- 和你现在用的作息一模一样 → 不写库，提示"一致，不用改"（避免每次导入都动设置）；
- 起止时间反了、不是时间格式的项 → 单个丢掉，不整份作废。

预览框里会多一行勾选框：

```
☑ 一并换掉课节时间：12 节 · 08:20 开始 · 22:30 结束
  现在是 12 节 · 08:00 开始 · 22:25 结束。　换成 → 08:20-09:05 / 09:15-10:00 / 10:20-11:05 / 11:15-12:00 …
```

勾着就一起换（课节时间落在 `data/settings.json` 里，和课表一次写完，先备份）；
取消勾选就只换课表、作息保持原样；两边一致时勾选框是灰的。命令行 `--text` 也会顺手打印
本地找到的作息，方便你先确认再发请求。

```powershell
& $py -m timetable.aiimport "D:\课表.xlsx" --text      # 末尾会列出本地匹配到的作息
```

示例文件（`data/samples/timetable.sample.docx|.xlsx|.pdf`）里都带了一张 12 节作息表
（08:20 开始，故意和内置的 08:00 不一样），可以用来试这条路径。

### 说清楚代价和边界

- **会把文件内容发出去**：文字（不是原文件）会发到你配置的那个模型服务商。在意隐私的话，
  用 `--text` 先看看会发什么，或者本机换成别的 OpenAI 兼容服务。
- **会花 token**：一次识别 = 一次普通对话量。大 PDF 会被截到 6 万字（会明确提示"已截断"）。
- **不是 OCR**：扫描版 PDF 读不出文字；需要先 OCR 或者换电子版。
- **会认错**：模型不是教务系统，偶尔把老师名字串行、把 1-16 周认成 1-8 周。
  所以有预览这一步，`/` 后面就是给你反悔的机会。

## 导入格式

### JSON（推荐自己整理课表时用）

示例见 `data/samples/timetable.example.json`。字段都能省，但课程要么在 `courses` 里定义，要么在课节里直接写 `course` 名字。

```json
{
  "term": {"name": "2026 秋季学期", "start": "2026-09-07", "weeks": 18},
  "periods": [["08:00", "08:45"], ["08:55", "09:40"]],
  "courses": [
    {"name": "高等数学", "code": "MATH101", "teacher": "王建国", "color": "奶黄", "credit": 5}
  ],
  "sessions": [
    {"course": "高等数学", "weekday": "周一", "start": "08:00", "end": "09:40",
     "weeks": "1-16", "location": "A201"}
  ]
}
```

| 字段 | 说明 |
| --- | --- |
| `weekday` | `1`–`7`，或 `"周一"` / `"星期一"` / `"MON"` |
| `start` / `end` | `"08:00"` 这种时间，按 `settings.json` 的 `periods` 换算；也可以直接写 `start_period` / `end_period` 节次 |
| `periods` | 可选：这份文件自己的作息（至少 4 节）。写了就**连课节时间一起换**，不写就沿用现有设置；`start`/`end` 会按这份新的换算，所以"时间 + 作息"一起给时最准 |
| `weeks` | `"1-16"`、`"1-8,10-16"`、`"1-16周(单)"`，或数组 `[1,2,3]`；**留空 = 全学期** |
| `color` | `奶黄` / `蜜桃` / `薄荷` / `天空` / `丁香` / `珊瑚` / `苔绿` / `焦糖` / `青瓷` / `砖红` / `灰蓝` / `藕粉`（随意写也行，认不出就用默认色） |

导入是**整套替换**，不是合并；替换前自动备份。想合并就先导出、改 JSON、再导入。

### ICS（从教务系统 / 日历导出）

示例见 `data/samples/course.example.ics`。支持：

- 单个和循环事件：`RRULE` 的 `FREQ=WEEKLY`、`INTERVAL`、`COUNT`、`UNTIL`、`BYDAY`；
- `EXDATE`（排掉调休/停课的那次）、折行（行首空格续行）、`VALUE=DATE` 的全天事件；
- 编码回退：UTF-8(带BOM) → GB18030 → Latin-1，教务系统导出的 GBK 文件也能读。

事件变成课节的规则：

1. 全天事件、短于 10 分钟、长于 6 小时、开始时间不在 06:00–22:00 的，跳过并计进提示；
2. 开始/结束时间按 `periods` 换算成节次（±10 分钟容差，也认"被这一节包住"的时间）；
3. 同一门课、同一个星期、同节次、同地点的多次课，合并成一节课节，周次取并集；
4. 课程名取事件标题，地点取 `LOCATION`，备注取 `DESCRIPTION`；
5. 学期开始日期没设时，按最早的那次课向前推到周一，作为第 1 周，并给一条提示。

对不上作息表的时间（比如午休 12:30 的课）不会硬塞，会提示"有 N 个事件的时间对不上作息表"。

### Canvas

```bat
"C:\Users\85079\AppData\Local\Programs\Python\Python313\python.exe" -m nailongpet.canvas.setup_token
```

配好之后，面板里「导入 → 同步 Canvas 日历」，或者命令行：

```powershell
& $py -m timetable.panel --source canvas     # 只是把数据源选到 canvas
```

同步做的是：拉 `/api/v1/courses` 和 `/api/v1/calendar_events`（默认前 21 天、后 120 天），
用 `course_code`（没有就用 `name`）当课程名，事件标题进备注，然后和 ICS 走同一套"时间 → 节次"逻辑。
复用的是项目里已有的 `nailongpet.canvas.canvas_client`，没有另写一套 HTTP。

限制说清楚：Canvas 日历里**没有具体时间的事件建不成课节**（它会说"没有带具体时间的事件"）；
老师不在日历里建事件的话，这门课就是空的。同步在后台线程里跑，此时关窗会等它结束再关，
不会把面板关掉一半。

## 自检与测试

```powershell
& $py -m unittest discover -s tests -v      # 208 个用例：周次 / ICS / 抽取 / AI 解析 / 作息 / 网页解析 / class-session 转换 / 作息推断 / 登录网页 / SQLite / 服务 / 探测 / Canvas
& $py tools\gui_check.py                    # 面板像素自检
& $py tools\integration_check.py            # 接入自检（会短暂弹出桌宠）
& $py tools\ai_check.py                     # AI 识别自检（本机假 OpenAI 服务，不联网）
& $py -m timetable.panel --selftest         # 截图到 data/panel_selftest.png
& $py -m timetable.integrate --selftest     # 截图到 data/integrated_selftest.png
& $py run_all.py --selftest                 # 合并入口：四条菜单各点一遍 + 四张截图（退出码 0/1）
& $py -m timetable.campus --check           # i西湖抓取的体检（不联网也能跑）
& $py tools\make_samples.py                 # 重新生成三个示例文件
```

`gui_check.py` 不是"看看好不好看"，而是逐项核对：本周该有 17 个色块、每个色块的左上角落在
"星期 × 节次"对应的格子里、底色等于课程配色、左侧色条等于主色、今天那列有高亮药丸和今日底色、
选中后详情显示课程名、周切换正常、增删改后能刷新、导出再导入能回来、学期设置能改周数、
导入带回来的提示不会被随后的刷新吃掉、关窗会发 `closed` 信号；最后再开一个面板，
把作息换成 08:20 开始，确认左侧时间、网格行数、时间栏宽度都跟着变。

`gui_check.py` 里还有一条容易漏的检查：时间栏宽度是按字体量出来的（8.5pt 的「第 12 节」、7.5pt 的「08:00-09:40」），
再用像素确认文字既没从左边溢出、也没越过右边界——上一版把宽度写死 68px，中文的「08:00-09:40」实际要 77px，
右对齐之后就从左边被裁掉了。后来又补了一条：AI 预览框里那行「一并换掉课节时间：12 节 · 08:20 开始 · 22:30 结束」
也得量一遍字宽、确认框够高、正文没被挤扁。

`integration_check.py` 会真的建一个 `PetWindow`，调一次 `pet._on_menu("📅  课表", …)`，
确认面板打开了、气泡里没有「（待接入）」、再点一次不会开第二个、直接发信号也能开、
`briefing()` 能生成一句话、退出后 `menu_handler` 还原。

`ai_check.py` 起一个本机的假 OpenAI 服务（不联网、不花钱），然后：三种示例文件各走一遍
"抽文字 → 请求 → 解析 → 入库 → 面板重画"、核对入库后的课程/周次/配色/作息（第 1 节是不是
08:20、设置里有没有同步、同一份作息再来一次会不会重复动库）、故意制造 401 /
连不上 / 模型胡说 / 扫描件 / 老 .doc 五种失败确认报错是人话、走一遍后台线程 + 预览对话框、
核对作息勾选框的三种状态（不一样→默认勾上、一样→灰掉、没识别到→不显示），最后检查命令行和菜单项。

Canvas 同步那段测试用的是本机起的假 HTTP 服务，不需要真账号，也不联网。

## 截图

独立面板（演示数据，第 4 周）：

![课表面板](data/panel_selftest.png)

接入桌宠后点「📅 课表」打开的是同一个面板：

![接入模式](data/integration_check.png)

AI 识别一份 Word 课表并入库之后（3 门课 / 4 节课，角标变成「AI 识别」）：

![AI 识别](data/ai_check.png)

识别到文件里另有一套作息时，预览里会多一行勾选框（默认勾上，可以取消）：

![AI 预览里的作息](data/ai_preview_periods.png)

导入把作息换成 08:20 开始之后，左侧时间栏和网格行数都跟着走：

![作息生效后的面板](data/panel_periods_demo.png)

## 常见问题

**双击 `run_panel.bat` 没反应？**
用命令行跑 `python -m timetable.panel` 看报错。没有 PyQt5 就 `pip install -r requirements.txt`。

**终端里一直刷 `QFontDatabase: Cannot find font directory`？**
这是 Qt 在无字体环境（比如 `QT_QPA_PLATFORM=offscreen`）下的固定提示，不影响正常运行；
用 `run_panel.bat` 这种正常方式启动就不会出现。

**为什么右键奶龙点课表没有反应？**
说明接入器没挂上（比如你自己写的入口没调用 `attach(pet)`）。看终端输出的
`[timetable] 接入方式:` 这一行；`none` 就表示既没有信号也没有 `menu_handler`。

**导入之后原来的课表没了？**
导入是整套替换（这是有意的，避免新旧课表混在一起）。去 `data/backup/` 找导入前的那份 JSON，
面板里「导入 → 从文件导入（ICS / JSON）…」选它就能回来。

**导入后课节时间（作息）也跟着变了，能只换课表吗？**
能。AI 识别的预览框里那个「一并换掉课节时间」勾选框取消掉就行；已经导进来了想改回去，
用 `data/backup/` 里那份 JSON 重新导入（它带着当时的作息），或者手工改 `data/settings.json`
的 `periods`（每项 `["开始","结束"]`，至少 4 项）。JSON 导入同理：payload 里不写 `periods` 就不会动作息。

**周次留空是什么意思？**
全学期每周都有。想只上单周就写 `1-16周(单)`。

**AI 识别说「没找到能用的 API 配置」？**
它把找过的地方都列在你的对话框里了。最省事的做法：在「奶龙的智能大脑」里登录一次
（Key 存在 `%APPDATA%\NailongPet\ai_config.json` 或系统 keyring 里），再回面板重试；
不想用对话模块就复制 `data/ai_config.example.json` 成 `data/ai_config.json`，填上 Key。

**AI 识别报「API Key 无效或没有权限（401）」？**
Key 过期 / 复制少了字符 / 用的是别的服务商但 `api_base` 没改。`api_base` 填到域名就行，
`/v1/chat/completions` 会自动补。

**PDF 认不出来？**
先点预览里的「看看抽出来的文字」。如果是空白，那多半是扫描件（图片），
得先 OCR 或者找电子版；如果文字在但表格乱了，换成同内容的 `.xlsx` / `.docx` 通常更稳。

**识别结果有错怎么办？**
别点「应用」，先点「看看抽出来的文字」判断是文件问题还是模型问题。
小错误也可以先应用，然后双击那块课自己改——比重新折腾文件快。

**能离线识别吗？**
识别要调模型，所以本身需要网络。但 `--text` 只做本地抽取；把模型换成局域网里
部署的 OpenAI 兼容服务（`api_base` 指向它）也算离线。

**改了 `settings.json` 没生效？**
点工具栏「刷新」；或者在「学期」对话框里改（它写的也是同一个文件）。

**数据被删了想重来？**
删掉 `data/timetable.db` 和 `data/settings.json`，再打开面板，会重新铺演示课表。

**支持别的作息（比如一天 14 节、每节 40 分钟）？**
改 `settings.json` 的 `periods`，长度随意（1–16 节都行）。改完刷新。

## 与原项目的关系

- 原项目文件**没有改动**：`app.py`、`desktop/pet_window.py`、`canvas/*`、`materials/*`、`dialogue/*` 都没动过；
- 接入靠外部包装：连 `sig_open_schedule`、包 `pet.menu_handler`；
- Canvas 同步直接 import 原项目的 `nailongpet.canvas.canvas_client`，不复制一份 HTTP 代码；
- AI 识别复用对话模块 `ai_config.py` 里的 Key（按文件加载，不拉起聊天窗口），
  自己只实现"抽文字 + 组提示词 + 解析 JSON"，不复制对话逻辑；
- 数据、备份、截图全部落在本包的 `data/` 下，不会污染原项目。
