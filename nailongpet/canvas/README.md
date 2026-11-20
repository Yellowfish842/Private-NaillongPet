# Canvas 接口层（`nailongpet/canvas/`）

桌宠的数据来源。把 Canvas LMS 的**课程、作业、日程、课程文件**拉下来，
规整成固定字段，界面层只跟这一层打交道。

- 纯标准库实现（不需要 `requests`），只有 `viewer.py` 要 PyQt5
- 与 GUI 无关：桌宠界面换成 PyQt5 / PySide6 / 甚至 Web 都不影响这一层
- 界面上的文案是英文（`Submitted` / `No submission needed` 之类），方便直接映射成图标或配色

## 快速开始

```bash
# 1) 不用账号，先跑一遍看效果（起一个本地假 Canvas）
python -m nailongpet.canvas.demo_canvas

# 2) 接真 Canvas
python -m nailongpet.canvas.setup_token      # 填地址 + token，会联网验证一次
python -m nailongpet.canvas.check_canvas     # 连不上时先跑这个，它会告诉你卡在哪一步
python -m nailongpet.canvas.peek             # 命令行看课程 / 作业 / 文件

# 3) 图形界面的数据查看器（PyQt5）
python -m nailongpet.canvas.viewer
python -m nailongpet.canvas.viewer --offline              # 只读本地缓存
python -m nailongpet.canvas.viewer --focus "作业标题"      # 打开就定位到这条作业
```

token 存在 `~/.nailongpet/config.json`；也可以用环境变量 `NAILONGPET_CONFIG`
指到别的文件（测试时隔离配置就靠它）。

### 哪些作业算「不用交」

`need_submit` 不是只看有没有提交入口，按下面这几条依次判断，命中就归到「无需提交」、
不再计入待交和过期：

| 情况 | Canvas 里的依据 |
| --- | --- |
| 老师豁免 | `submission.excused = true` |
| 还没发布 | `published = false` |
| 不评分 | `grading_type = "not_graded"` |
| 没有线上提交入口 | `submission_types` 为空或 `["none"]` |
| 还没解锁 | `unlock_at` 在将来 |
| 你自己加的忽略规则 | `config.json` 的 `ignore` |

对于需要提交的作业，`submission.workflow_state` 写着 `unsubmitted` 但 `attempt` 或
`submitted_at` 有值，按**已交**算（Canvas 偶发状态没跟上）。无需提交的作业即使已有
提交记录，也归入「无需提交」。

### 忽略规则：把「课上给分、其实不用交」的作业排除掉

```json
{
  "base_url": "https://canvas.westlake.edu.cn",
  "token": "……",
  "ignore": ["BIO2004:post-lab", "attendance"]
}
```

- `"BIO2004:post-lab"`：课程码里含 `BIO2004` 且标题里含 `post-lab`
- `"attendance"`：任意课程、标题里含 `attendance`
- 大小写不敏感；改完不用重启桌宠，下一次拉数据就生效

## 对外接口

```python
from nailongpet.canvas import (snapshot, assignments, upcoming, materials,
                               group_assignments, group_materials)

data = snapshot()            # 首屏要的东西一次拿全
data["courses"]              # [{id, code, name}, ...]
data["assignments"]          # 见下表
data["upcoming"]             # 近 N 天的作业和日程
data["materials"]            # 课程文件，带 folder_path
data["errors"]               # 失败清单，永远是 list
```

### `assignments` 每一条的字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` / `course_id` | int | Canvas 的 id |
| `course` | str | 课程代码，例如 `CS101` |
| `title` | str | 作业标题 |
| `due` | str | 本地时间，可直接显示；没有截止时间时是 `No due date` |
| `due_iso` | str / None | 用来排序和比较 |
| `state` | str | `Not submitted` / `Submitted` / `Graded` / `Pending review` / `Unknown` |
| `points` | float / None | 满分 |
| `url` | str | 作业页链接，可能为空 |
| `submit_types` | list | Canvas 原始枚举，例如 `["online_upload"]` |
| `submit_kind` | str | 给人看的提交方式：`Online upload` / `Paper submission` / `No submission needed` |
| `need_submit` | bool | **这份作业到底要不要交**（见下节） |

### `materials` 的 `folder_path`

课程内文件夹的完整层级，用来直接建树：

```python
["week 2", "Gel results"]     # 两层文件夹
["(Course root)"]             # 文件在课程根目录
["(Uncategorized)"]           # 拿不到文件夹信息
```

## 最容易搞错的一点：`need_submit`

Canvas 用两个不同字段回答两个不同问题：

- **我交了没有** → `submission.workflow_state`
- **有没有东西要交** → `submission_types`（外加 `submission.excused`）

有些作业**永远不需要交**：点名、课堂参与、出勤，`submission_types == ["none"]`。
它们的状态会一直停在"未交"，如果按"未交就标红"处理，桌宠会天天举红牌，
红牌举多了人就学会无视它了。

| 情况 | `need_submit` | 叫什么 |
|---|---|---|
| `submission.excused` 为真 | `False` | `Excused` |
| `submission_types` 字段整个缺失 | `True` | `Unknown method` |
| `submission_types` 是 `[]` 或 `["none"]` | `False` | `No submission needed` |
| 其它 | `True` | 拼接标签，例如 `Online upload` |

"字段缺失"故意算成**要交**：漏掉真作业比多一个提醒更糟。只有明确的空列表或
`["none"]` 才算"没东西要交"。

## 直接给树用的两个分组函数

```python
groups, stats = group_assignments(data["assignments"])
# groups = [("To hand in", [("CS101", [作业...]), ...]),
#           ("Handed in", [...]),
#           ("No submission needed", [...])]
# stats  = {"total": 6, "unsubmitted": 2, "submitted": 2,
#           "no_submit": 2, "overdue": 2}
```

每条作业会多一个 `_overdue`：**要交 + 没交 + 已过截止时间**才为真。
这是唯一该标红的情况。

```python
groups, stats = group_materials(data["materials"])
# groups = [("CS101", [(("Labs",), [...]), (("Labs", "Week 1"), [...]), ...])]
# stats  = {"total": 4, "courses": 2, "folders": 4}
```

文件夹的 key 是**元组**，`("a", "b")` 同时会产出父级 `("a",)`，所以建树时
逐层取前缀就行，父子会自然合并。

## 接到桌宠界面里（PyQt5）

`snapshot()` 要发十几次 HTTP 请求，**绝对不能放在 UI 线程**：

```python
from PyQt5.QtCore import QThread, pyqtSignal
from nailongpet.canvas import snapshot


class CanvasLoader(QThread):
    done = pyqtSignal(object)

    def __init__(self, offline=False):
        QThread.__init__(self)
        self.offline = offline

    def run(self):
        try:
            data = snapshot(offline=self.offline)
        except Exception as exc:          # 只有"完全没配 token"才会走到这里
            data = {"courses": [], "assignments": [], "upcoming": [],
                    "materials": [], "window": "", "offline": False,
                    "errors": ["{0}: {1}".format(type(exc).__name__, exc)]}
        self.done.emit(data)


loader = CanvasLoader()      # 必须留个引用，否则线程会被回收
loader.done.connect(self.on_canvas_data)
loader.start()
```

三条契约：

1. `api.*` **不抛异常**，失败一律进 `errors`；只有"完全没配 token"这种配置问题才会抛。
2. 一门课失败不影响其它课，你会拿到其余数据 + 每门课一行错误。
3. `run()` 里不要碰控件，emit 出来在槽函数里更新界面。

## 缓存与离线

- 响应缓存在工作目录的 `canvas_cache.db`（SQLite）。删掉就是强制重拉。
- 缓存 key 里包含 base URL，换了服务器不会串数据。
- `offline=True`（或 `client.offline = True`）**不发请求**，只读缓存；没缓存会报
  `Offline mode with an empty cache`。
- 每个结果都带 `from_cache`，界面上可以据此显示"数据来自缓存"。

## 用到的 Canvas 端点

| 用途 | 端点 |
|---|---|
| 这个 token 属于谁 | `GET /api/v1/users/self` |
| 我的课程 | `GET /api/v1/courses`（`enrollment_state=active`） |
| 作业 | `GET /api/v1/courses/:id/assignments`（`include[]=submission`） |
| 日程 | `GET /api/v1/planner/items`（`start_date` / `end_date`） |
| 课程文件 | `GET /api/v1/courses/:id/files` |
| 课程文件夹 | `GET /api/v1/courses/:id/folders` |

翻页跟 `Link: <...>; rel="next"`，`per_page=100`，最多 20 页就停（防止服务端给了坏
header 导致死循环）。

## 加一个新接口

1. `canvas_client.py`：加一行 `return self.get("/api/v1/...")`
2. `mock_canvas.py`：加假数据和路由，保证离线也能测
3. `api.py`：加归一化函数，字段名固定，失败往 `errors` 里塞，不许抛
4. 界面要树的话，再加一个 `group_*`
5. 更新本文件

## 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `errors` 里有 `Invalid or revoked token (401)` | token 被撤销或复制错了 | 重跑 `setup_token` |
| `errors` 里有 `No Canvas base URL` | 只存了 token，没存地址 | 重跑 `setup_token` |
| 只有一门课失败 | 那门课有访问限制 | 不用管，已按课程报错 |
| `Offline mode with an empty cache` | 先用了 `--offline` | 先联网跑一次 |
| 全空但没报错 | 课程没发布 / 没选课 | 去 Canvas 确认 |
| 数字像是旧的 | `from_cache` 为真 | 删 `canvas_cache.db` 再拉 |
| `PyQt5 is missing` | 只影响 viewer | `pip install PyQt5` |
