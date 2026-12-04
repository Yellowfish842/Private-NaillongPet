# 奶龙课表（NailongPet_Timetable）

给奶龙桌宠加一份**纯手动维护**的课表：周视图、课程配色、今天高亮、下一节课倒计时，
右键奶龙就能打开，也能单独当一个小程序跑。

没有导入、没有 AI 识别、不连 Canvas、不抓教务系统——所有内容都在面板上手动加。
好处是：不联网、不要账号、不会因为学校系统改版就坏掉。

## 目录内容

```text
NailongPet_Timetable/
├─ timetable/
│  ├─ model.py             数据模型：Term / Course / Session / Board
│  ├─ weeks.py             周次：1-16、1-8,10-16、1-16周(单)、第3周、全角数字
│  ├─ store.py             SQLite 读写（WAL、每次写 bump 一个 revision）
│  ├─ settings.py          data/settings.json（学期名、开学日、总周数、作息）
│  ├─ seed.py              可选的演示课表（10 门课 / 17 节课）
│  ├─ service.py           服务层：组装 Board、增删改、导出、给桌宠的一句话
│  ├─ qtcompat.py          PyQt5 → PySide6 兼容层 + 界面字体 / 高分屏开关
│  ├─ grid.py              自绘周视图（重叠课分栏、今天高亮、现在时刻线）
│  ├─ dialogs.py           课程 / 课节 / 学期 三个对话框
│  ├─ panel.py             独立面板（工具栏 + 周视图 + 侧栏 + 底栏）
│  └─ integrate.py         接入器：把面板挂到已有 PetWindow 上
├─ tests/                  33 个测试（数据层、服务层都是无界面可跑）
├─ tools/
│  ├─ gui_check.py         面板像素自检（逐像素核对色块 / 位置 / 时间栏 / 作息）
│  └─ integration_check.py 接入自检：真开一次桌宠，点一次「📅 课表」
├─ data/                   settings.json、timetable.db、backup/、自检截图
├─ requirements.txt        PyQt5（接入桌宠时还需要 PyQtWebEngine）
├─ run_panel.bat           独立面板
├─ run_integrated.bat      奶龙 + 课表
├─ run_all.bat             奶龙 + 课表 + 资料库 + 对话
├─ run_checks.bat          测试 + 界面自检 + 接入自检
└─ README.md               本说明
```

## 最快启动

双击 `run_panel.bat`：只开课表面板（第一次会铺一份演示课表，方便先看效果）。

双击 `run_integrated.bat`：启动奶龙，**右键奶龙 → 📅 课表**。

双击 `run_all.bat`：奶龙 + 课表 + 资料库 + 对话，一个入口（同 `run_all.py`）。

命令行：

```powershell
cd C:\Users\85079\Desktop\nailongtrue\Private-NaillongPet\nailongpet\NailongPet_Timetable
& $py -m timetable.panel          # 独立面板
& $py -m timetable.integrate      # 桌宠 + 课表
& $py -m timetable.panel --selftest   # 截图到 data/panel_selftest.png
```

Windows 批处理会优先用项目里的 `.venv`，其次 `py -3`、`python`；启动失败会把错误留在窗口里，不会静默退出。

## 怎么加课（全部手动）

| 动作 | 位置 |
| --- | --- |
| **加课程** | 工具栏「＋ 课程」：名称、课程号、老师、颜色、学分 |
| **加课节** | 工具栏「＋ 课节」：选课程、星期、第几节到第几节、周次、地点 |
| **在格子里加** | 双击周视图空白格，星期和节次已经帮你填好 |
| **改 / 删** | 双击色块，或右键色块 |
| **改作息** | 侧栏「学期设置…」：每节课几点到几点（4~16 节）、学期名、开学日、总周数 |

课节用**节次**记录（第 3-5 节），具体时间由作息统一决定，
所以调整作息不用一条条改课节，网格左侧的时间栏会跟着变。

数据都在 `data/` 下：`timetable.db` 是课表库，`settings.json` 是学期与作息，
每次写库前会备份到 `data/backup/`（保留最近 12 份）。删掉它们就会重新回到演示数据。

## 字为什么清楚

三件事一起做才有这个效果：

| 项 | 做法 |
| --- | --- |
| 字体 | 统一 `Microsoft YaHei UI`（退 雅黑 / PingFang / Noto），不再用宋体小字 |
| 字号 | 全部**整数像素**（12 / 13 / 14px）+ `PreferFullHinting`，不做半像素缩放 |
| 高分屏 | `PassThrough` 策略：Windows 125% 时按 1.25 真实像素渲染，而不是画 100% 再被系统拉伸 |
| 排版 | 文字矩形用整数 `QRect`（`_int_rect`），笔画不落在半像素上 |

想再大一点：改 `grid.py` 顶部的 `TIME_FONT_PX` / `PERIOD_FONT_PX` / `CARD_TITLE_PX` 等常量，
或 `qtcompat.ui_font()` 的默认 14px。

## 接进桌宠

```python
from timetable import attach

integration = attach(pet)     # pet 就是项目里的 PetWindow 实例
# 要留引用；退出时 integration.shutdown() 会把 menu_handler 还原
```

接入器按顺序探测宿主接口：

1. `nailongpet.desktop.registry.register_panel`（预留）
2. `PetWindow.sig_open_schedule` 信号
3. `pet.menu_handler` 包一层（拦住「课表」并返回 `True`，吃掉「（待接入）课表」）
4. 都没有 → 只开面板，终端说明原因

实际跑出来是 `signal:sig_open_schedule+menu_handler`。`open_panel()` 是幂等的，
两条路同时触发也只会有一个面板。找不到宿主就退化成独立面板。

新版桌宠的对话模块用 QtWebEngine，所以 `requirements.txt` 里带了 `PyQtWebEngine`；
接入入口（`timetable/integrate.py`、`run_all.py`）都在 `QApplication` 之前设好
`AA_ShareOpenGLContexts` 与高分屏策略。

## 自检与测试

```powershell
& $py -m unittest discover -s tests -v   # 33 个用例：周次 / SQLite / 服务层 / 增删改 / 导出
& $py tools\gui_check.py                 # 面板像素自检（色块、位置、时间栏、作息）
& $py tools\integration_check.py         # 接入自检（会短暂弹出桌宠）
& $py -m timetable.panel --selftest      # 截图到 data/panel_selftest.png
```

`gui_check.py` 不是"看看好不好看"，而是逐项核对：本周该有几个色块、每个色块的左上角
落在"星期 × 节次"对应的格子里、底色等于课程配色、左侧色条等于主色、今天那列有高亮、
选中后详情显示课程名、周切换正常、增删改后能刷新、改作息后左侧时间与行数跟着变。

## 常见问题

**打开是空的？** 说明服务被 `--no-demo` 关了，或者你删过库。手动加，或者用
`data/backup/` 里最近的一份恢复。

**为什么第一次打开有 10 门课？** 那是演示数据，方便先看效果；课程、课节都能直接删，
或者用 `--no-demo` 启动（`python -m timetable.panel --no-demo`）。

**面板关掉桌宠还在吗？** 在。面板和桌宠是两个窗口，关面板不影响桌宠；右键奶龙 → ✖ 退出 才关整个程序。

**换了电脑怎么带走课表？** 拷 `data/timetable.db` + `data/settings.json`，
或者用工具栏「导出」存一份 JSON（只是备份，本版本不再提供导入）。
