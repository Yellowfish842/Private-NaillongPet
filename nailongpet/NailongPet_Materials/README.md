# NailongPet 资料库模块

资料库、文件解析和检索功能集中在本目录；桌宠、Canvas 与 AI 对话使用上一级目录中的主程序。旧的独立桌宠副本已经移除，避免启动时加载到过期代码。

## 目录内容

```text
NailongPet_Materials/
├─ materials/             资料库模块（搜索、导入、分类、删除、面板、接入器）
├─ tests/                 20 个服务层与聊天接入测试
├─ data/                  演示资料、SQLite 数据库和界面截图
├─ requirements.txt       依赖清单
├─ run_panel.bat          独立运行资料库面板
├─ run_integrated.bat     启动统一的奶龙桌宠入口
├─ run_tests.bat          运行测试
└─ README.md              本说明
```

## 启动

macOS 双击项目最外层的 `启动奶龙.command`，或在 `nailongpet/` 目录运行：

```bash
./launch.command
```

Windows 双击项目最外层的 `启动奶龙.bat`，或在 `nailongpet/` 目录运行：

```bat
launch.bat
```

启动器会优先使用项目内的 `.venv`。首次使用或虚拟环境损坏时，在项目根目录执行：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r NailongPet_Materials/requirements.txt
```

Windows 对应命令：

```bat
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r NailongPet_Materials\requirements.txt
```

`run_integrated.bat` 是 Windows 的便捷入口；`run_panel.bat` 只打开资料库面板，不启动桌宠。
如果 Windows 启动器检测到 PyQt5、QtWebEngine 或 requests 缺失，会在首次启动时自动安装依赖并保留错误窗口。

## 命令行运行

在 `NailongPet_Materials/` 目录运行独立面板：

```bash
../.venv/bin/python -m materials.panel
```

运行资料库相关测试：

```bash
../.venv/bin/python -m unittest discover -s tests -v
```

## 已包含的功能

- 独立资料库面板：科目筛选、搜索、添加、刷新、打开资料；
- 导入文件时选择已有类别，或在同一个下拉框里新建类别；
- 删除资料：确认后删除数据库行、资料副本和正文缓存，不删除最初的原文件；
- 接入版：复用原 `PetWindow`，通过 `sig_open_materials` 信号连接，不改原 `pet_window.py`；
- 中文/英文关键词搜索，`search_docs(q)` 严格返回 `{title, path, snippet}`；
- PDF / DOCX / PPTX 解析依赖已在本机 Python 3.13 安装。

## 数据说明

`data/nailongpet.db` 和 `data/materials*` 是移植包里重新生成的演示数据，共 4 份，不包含源项目里后来添加的个人资料。

如果要从空库开始，在命令后加 `--no-seed`，或先备份/删除 `data/nailongpet.db` 后重新运行。

## 验证

```bat
run_tests.bat
```

应看到：

```text
Ran 20 tests ...
OK
```

也可以从项目根目录运行一次完整自检：

```bash
.venv/bin/python launch.py --foreground --selftest
```

它会启动桌宠和资料库面板，打印路由检查结果后自动退出。
