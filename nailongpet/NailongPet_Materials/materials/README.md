# 奶龙资料库（Materials library）

这是按 `interfaces.md` v1 和主程序草版 `nailongpet/desktop` 接入的资料库模块。

## 安装依赖

在能用的 Python 环境里：

```bash
python -m pip install -r materials/requirements.txt
```

如果系统里的 `python` 是 Windows Store 的占位程序，改用你实际安装的 Python，例如：

```bat
"%LOCALAPPDATA%\Programs\Python\Python313\python.exe" -m pip install -r materials\requirements.txt
```

## 快速运行

在仓库根目录 `Private-NaillongPet/` 下：

```bash
# 1. 独立运行（不启动桌宠，适合开发/演示资料库本身）
python -m materials.panel

# 2. 接入运行（启动奶龙，右键/双击奶龙 -> 📚 资料）
python -m materials.integrate
```

如果系统里 `python` 命令不可用，把上面的 `python` 换成 `py -3`。

首次运行会自动生成 4 份演示资料。想从空库开始：

```bash
python -m materials.panel --no-seed
python -m materials.integrate --no-seed
```

## 运行测试

```bash
python -m unittest discover -s tests -v
```

当前 20 个服务层与聊天接入测试全部通过，覆盖中文搜索、英文大小写、课程筛选、空结果、缺表容错、重复添加、链接资料、删除资料等。

## 接口自动识别

面板没有写死“只能被某个主窗口调用”，而是按下面的顺序适配：

1. **优先使用页面注册表**  
   如果以后加入了 `nailongpet.desktop.registry.register_panel`，自动调用：
   ```python
   register_panel("materials", factory)
   ```
2. **否则连接现有信号**  
   主程序草版已经有：
   ```python
   pet.sig_open_materials
   pet.show_bubble(text, msec=3000)
   ```
   适配器把 `sig_open_materials` 连到 `MaterialsPanel`，并把 `show_bubble` 作为回调传进去。  
   面板本身**不 import pet / ai / canvas**，不会产生循环依赖。
3. **独立运行**  
   没有 pet 时，`MaterialsPanel` 自己就是一个 `QWidget` 窗口，可以直接 `show()`。

`materials/integrate.py` 里的 `IntegratedPetWindow` 只改了一个行为：点击“资料”后不再显示主程序草版的“（待接入）资料”提示。其他拖动、气泡、菜单都继承原版。

## 文件结构

```text
materials/
├─ db.py           SQLite 连接、material 表、revision
├─ extract.py      txt/md/pdf/docx/pptx 文本提取
├─ search.py       中文二元组/英文分词、打分、snippet
├─ service.py      MaterialsService：add/list/delete/search_docs/open/seed
├─ panel.py        PyQt5 资料库面板（可独立运行）
├─ integrate.py    奶龙 + 资料库接入启动器
└─ README.md
tests/
└─ test_materials.py
data/
├─ nailongpet.db       本地数据库（不进 git）
├─ materials/          复制进来的资料文件
├─ materials_text/     提取出的正文侧车文件
└─ demo_sources/       自动生成的演示源文件
```

## 对外接口

严格按契约：

```python
def search_docs(q: str) -> list[dict]:
    # [{"title": str, "path": str, "snippet": str}, ...]
```

- 只接收 `q`，不接收 `subject` / `limit`。
- 永远返回 `list`；空查询、无结果、缺表、文件读失败都返回 `[]`，不向 UI 抛异常。
- `path` 是本地绝对路径（链接资料是 URL）。
- 内部还有 `search_hits(q, course=None, limit=5)` 给面板用，会多返回 `id/course/kind/score`；`search_docs` 会把它裁剪成契约的三个字段。

如果队友想直接按契约调用，也提供了模块级快捷函数（使用默认 `data/nailongpet.db`）：

```python
from materials import search_docs

hits = search_docs("极限")
```

宿主程序仍建议注入 `service.search_docs`，这样数据库路径和缓存都可控。

给 AI 模块用的时候，建议由 ChatPanel 负责拼 context，不要让 AI import materials：

```python
hits = materials.search_hits(question, course=current_course)
context = materials.build_context(hits)   # 可选 helper
answer = ask(question, context)
```

`build_context` 不是冻结契约的一部分，只是方便调用；不想要可以删掉。

## 数据与检索

共享表完全按契约：

```sql
material(id, course, title, path, kind, mtime, indexed_at)
```

正文没有塞进 `material` 表，而是放在：

```text
data/materials_text/<id>.txt
data/materials_text/<id>.error   # 提取失败时才有
```

这样不用改契约里的表结构，也能搜索正文。

检索不是向量检索，而是大一能解释清楚的关键词匹配：

- 英文按单词拆，大小写不敏感。
- 中文按整串、二元组、少量单字（短查询时）匹配。
- 标题/科目命中权重高于正文。
- 长段落切块，避免一份长 PDF 靠长度霸榜。
- 每份资料只返回一条结果，取最高分段落作为 `snippet`。
- `search_docs` 最多返回 5 条，面板内部最多 20 条。

## 支持的格式

| 格式 | 说明 |
|---|---|
| `.txt` `.md` `.py` `.json` `.csv` | 标准库直接读，无需额外安装 |
| `.pdf` | 需要 `pypdf`；扫描版没有文本层会标记“解析失败” |
| `.docx` | 需要 `python-docx` |
| `.pptx` | 需要 `python-pptx` |
| 其他 | 仍然加入列表，可打开原文件，但只能按标题搜索 |
| 链接 | `add_link()` 支持；面板暂未放“添加链接”按钮，可后续加 |

解析失败不会阻止资料入库：文件仍然在列表里，可以打开；搜索会跳过空的正文。

## 导入时选择类别

点“＋ 添加资料”选完文件后，会弹出一个“选择资料类别”对话框：

- 下拉框里是已有类别，默认选中当前正在筛选的类别；
- 没有类别时默认“未分类”；
- 选“＋ 新建类别…”后，对话框里会直接出现“新类别名称”输入框；
- 输入框为空，或输入“全部科目”这类会与筛选冲突的名称时，会提示并留在对话框里；
- 确定后，资料和这个新类别一起创建，不需要再弹第二个输入框。

实现是一个 `CourseDialog(QDialog)`，已有类别和“新建类别”共用同一个下拉框。

## 删除资料

在面板里选中一行，点右下角“删除资料”，确认后删除。删除操作在 `QThread` 里执行，不阻塞界面。

删除会同时清理：

- `material` 表里的记录；
- `data/materials/<科目>/<id>_原文件名` 这份副本；
- `data/materials_text/<id>.txt` / `<id>.error` 正文缓存。

**不会删除**你最初通过“添加资料”选择的那份原文件；链接资料只删除数据库里的链接记录，不会影响网页。

服务层也可以直接调用：

```python
service.delete(material_id)   # 返回 True/False
```

## 已知限制

- 契约写的是 `PyQt5==5.15.14`，但当前 Python 3.12/3.13 的 PyPI 只提供到 `5.15.11`。代码在 5.15.11 上验证通过，两个版本 API 兼容。
- 不做 OCR；扫描版 PDF 只能按标题找。
- 页面每次点击“资料”都会新建一个；旧页面会先关闭。只有旧页面正在后台提取/删除文件时才保留它，避免关闭时出现两个窗口或孤儿线程。
- 面板的主线程只读；添加、提取、删除在 `QThread` 里完成，写库时每个线程使用独立 SQLite 连接。

## 演示截图

- `data/materials_panel_selftest.png`：面板整体（含“删除资料”按钮）；
- `data/course_dialog_selftest.png`：导入时的类别选择对话框（选中“新建类别”状态）。

截图在无头/真实 Windows Qt 环境渲染，可用于报告；正常桌面上字体会更自然。
