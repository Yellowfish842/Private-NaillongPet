# NailongPet 资料库接入版（移植包）

这是从原项目复制出来的**自包含移植包**。源项目
`C:\Users\85079\Desktop\nailongpet12111\Private-NaillongPet`
中的文件没有被修改或移动；本目录是独立副本。

## 目录内容

```text
NailongPet_Materials/
├─ materials/             资料库模块（搜索、导入、分类、删除、面板、接入器）
├─ nailongpet/            原桌宠主程序的副本（未改源码）
├─ tests/                 16 个服务层测试
├─ data/                  干净的 4 份演示资料 + 两张界面截图
├─ requirements.txt       依赖清单
├─ run_panel.bat          独立运行资料库面板
├─ run_integrated.bat     运行奶龙 + 资料库接入版
├─ run_tests.bat          运行测试
└─ README.md              本说明
```

## 最快启动

双击：

- `run_integrated.bat`：启动奶龙桌宠；右键/双击奶龙 → **📚 资料** 打开资料库；
- `run_panel.bat`：只打开资料库面板，不启动桌宠；
- `run_tests.bat`：运行 16 个测试。

批处理默认使用本机的 Python 3.13：

```text
C:\Users\85079\AppData\Local\Programs\Python\Python313\pythonw.exe
```

如果换到别的电脑，请把 `run_*.bat` 里的 `PYW` / `PY` 改成那台机器的 Python 路径，或直接使用命令行。

## 命令行运行

在本目录下打开 CMD：

```bat
cd /d C:\Users\85079\Desktop\nailongtrue\Private-NaillongPet\nailongpet\NailongPet_Materials

"C:\Users\85079\AppData\Local\Programs\Python\Python313\pythonw.exe" -m materials.panel
"C:\Users\85079\AppData\Local\Programs\Python\Python313\pythonw.exe" -m materials.integrate
```

PowerShell：

```powershell
cd C:\Users\85079\Desktop\nailongtrue\Private-NaillongPet\nailongpet\NailongPet_Materials
& "C:\Users\85079\AppData\Local\Programs\Python\Python313\pythonw.exe" -m materials.integrate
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
Ran 16 tests ...
OK
```

也可以运行一次无头自检：

```bat
"C:\Users\85079\AppData\Local\Programs\Python\Python313\python.exe" -m materials.integrate --selftest --no-seed
```

它会自动打开面板、截图到 `data/materials_panel_selftest.png`，然后退出。
