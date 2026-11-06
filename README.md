# 桌宠骨架 · 结构说明

一份"像样可用"档的桌宠骨架：透明窗口 + 帧动画状态机 + 屏幕内随机走动 + 拖动 + 托盘。
代码在 `pet_core.py`，约 800 行（含注释），刻意保留注释密度以便照着自己改。

## 快速开始

```bash
pip install PySide6
python pet_core.py
```

**此时就能跑起来**：`assets/` 目录不存在时，`SpriteSheet` 会自动生成洋红色占位方块，
每个动作显示为一个大色块。逻辑、拖动、走动、边界掉头、托盘全部已经生效——
先确保行为对，再换上真图。

## 目录约定

```
desktop-pet-skeleton/
  pet_core.py            # 全部逻辑（按层分区，注释标了分界）
  pet_config.json        # 首次运行自动生成，可直接改数值调参
  assets/
    idle.png             # 4 帧横排，每帧 128x128
    walk.png             # 6 帧横排
    drag.png             # 2 帧横排
    fall.png             # 2 帧横排
  README.md
```

切帧规则是**等宽等高的横排图**，帧数由 `图片宽 / frame_w` 自动推出，
所以换图时不需要改代码，只要保持单帧尺寸一致。

## 分层与职责

| 层 | 类 | 干什么 | 不该干什么 |
|---|---|---|---|
| 资源 | `SpriteSheet` | 加载大图、按下标切帧、缺图兜底 | 不知道"待机"是什么意思 |
| 动画 | `Animator` | 按 fps 推进帧号，播完发 `finished` | 不碰窗口坐标 |
| 决策 | `Brain` | 状态机：什么时候走、走多久、撞墙掉头 | 不碰任何像素 |
| 表现 | `PetWindow` | 透明窗口、绘制、鼠标、边界收拢 | 不写"该不该走"的逻辑 |
| 数据 | `PetConfig` | 参数集中管理、读写 json | 不含行为 |

分层的实际收益：`Brain` 只通过三个信号对外说话——

```python
move_by.emit(dx)      # 请往右/左移动若干像素
play.emit("walk")     # 请播放某段动画
clamp_requested.emit() # 请把自己拉回屏幕内
```

所以哪天想把 PySide6 换成别的 GUI，决策层可以整块搬走。

## 状态机

```
        ┌──────────────────────── 撞墙 ────────────────────────┐
        ↓                                                      │
     ┌──────┐  随机等待结束   ┌──────┐                        │
     │ IDLE │ ─────────────→ │ WALK │ ───────────────────────┘
     └──────┘ ←───────────── └──────┘   走到时长用完
        ↑
        │ 松手（完整版这里接重力，落到地面才回 IDLE）
     ┌──────┐   按下左键
     │ DRAG │ ←──────────── 任意状态
     └──────┘
        │ 松手
        ↓
     ┌──────┐
     │ FALL │
     └──────┘
```

`IDLE` 和 `WALK` 的持续时长在 `PetConfig` 里是区间，每次切换时取随机值——
这是让桌宠"看起来有自己想法"的成本最低的做法。

## 透明桌宠的四个坑（都已处理）

1. **无边框后拖不动**
   `FramelessWindowHint` 去掉了标题栏，拖动必须自己在 `mousePress/Move/Release` 里实现。

2. **拖动时窗口跟着鼠标漂**
   拖动位移必须用 `event.globalPosition()` 算，并且按下时存的是
   `鼠标全局坐标 - 窗口左上角` 的偏移量（`_drag_offset`）；
   用 `event.position()`（窗口内坐标）会导致窗口以两倍速度飞走。

3. **拖动后窗口飞出屏幕**
   松手时调用 `_clamp_to_screen()`。这一步不做的话，桌宠被拖到屏幕外就永久失联了。

4. **背影方向要两套图**
   用 `QTransform().scale(-1, 1)` 做水平镜像，省掉一半美术量。
   注意镜像应在 `paintEvent` 里做，不要改 `SpriteSheet` 里的原图缓存。

## 调参入口

改 `pet_config.json` 即可，不需要动代码：

| 字段 | 作用 | 建议起点 |
|---|---|---|
| `walk_speed` | 每 tick 移动的像素 | 2.4（慢悠悠）～ 5.0（活泼） |
| `walk_min_ms` / `walk_max_ms` | 一次走动持续多久 | 1500 / 4500 |
| `idle_min_ms` / `idle_max_ms` | 一次发呆持续多久 | 2000 / 6000 |
| `wander_margin` | 离屏幕边缘多远就掉头 | 40 |
| `frame_w` / `frame_h` | 单帧尺寸，必须和切图一致 | 128 / 128 |

## 从这里往"完整版"扩展

按性价比排序，每项大致的新增代码量：

| 功能 | 大致行数 | 落点 |
|---|---|---|
| 重力与落地回弹 | +60 | `Brain._tick` 的 `FALL` 分支改成速度积分 |
| 抛出（按拖动速度给初速度） | +40 | 记录最近几次 `mouseMove` 的位移 |
| 贴边下滑（像 Shimeji 爬墙） | +120 | 新增 `CLIMB` 状态 + 左右边缘检测 |
| 点击穿透 / 只让实体像素接收鼠标 | +80 | 用 `QRegion(pixmap.mask())` 设 `setMask` |
| 点击摸头等交互分支 | +100 | `mouseDoubleClickEvent` 接动作表 |
| 多只桌宠共存 | +150 | 把 `PetWindow` 的实例管理抽成 `PetManager` |
| 行为脚本化（外部 json 描述动作图） | +300 | `Brain` 换成读配置的行为树 |

**最大的时间开销从来不是这些代码，而是美术**：一套 idle/walk/drag/fall 动作
大约 14 帧，如果每个动作还要 4 个方向，就是 56 张手绘图，占总工作量的六成以上。
先用占位色块把行为调舒服，是省时间的正路。

## Canvas 接口层（`nailongpet/canvas/`）

桌宠的数据来源：把 Canvas LMS 的课程、作业、日程、课程文件拉下来，规整成固定字段。
纯标准库实现，与 GUI 无关，界面层只调它。

```bash
python -m nailongpet.canvas.demo_canvas     # 不需要账号，先看效果
python -m nailongpet.canvas.setup_token     # 填 Canvas 地址 + token
python -m nailongpet.canvas.peek            # 命令行看数据
python -m nailongpet.canvas.viewer          # 图形界面的数据查看器
```

```python
from nailongpet.canvas import group_assignments, snapshot

data = snapshot()                           # courses / assignments / upcoming / materials / errors
groups, stats = group_assignments(data["assignments"])
# 三块：To hand in / Handed in / No submission needed
```

三条硬规则（细节见 `nailongpet/canvas/README.md`）：

1. `api.*` **不抛异常**，失败进 `data["errors"]`；一门课 403 不会让界面白屏。
2. 要不要交由 `submission_types` 决定：`["none"]`（点名、课堂参与）和 `excused`
   都不算欠交，**不标红**。红牌只留给"要交 + 没交 + 过期"。
3. `snapshot()` 发十几次请求，**必须放 QThread 里**，不要在 UI 线程调用。
