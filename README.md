# 奶龙桌宠 NailongPet

一个使用 Python + PyQt5 编写的桌面宠物程序。奶龙常驻桌面，可拖动、播放动画，
并通过右键菜单打开对话、课表、资料库和 Canvas 作业信息。

项目按四人分工组织，代码继续放在各自目录中：

| 分工 | 目录 | 主要内容 |
| --- | --- | --- |
| AI 对话 | `nailongpet/dialogue/` | 聊天窗口、流式请求、工具调用、会话记录、划词讲解 |
| 资料与课表 | `nailongpet/NailongPet_Materials/`、`nailongpet/NailongPet_Timetable/` | 资料检索、课程与课节管理 |
| 作业与 Canvas | `nailongpet/canvas/` | Canvas 课程、作业和日程同步 |
| 桌面框架、动画与打包 | `nailongpet/desktop/`、`nailongpet/assets/`、启动与打包脚本 | 桌宠窗口、动画状态机、菜单路由、macOS 打包 |

`nailongpet/app.py` 是统一入口，只负责把上述模块装配起来。

## 快速启动

macOS：

```bash
./启动奶龙.command
```

Windows：

```bat
启动奶龙.bat
```

也可以在 `nailongpet/` 目录运行：

```bash
python launch.py
python launch.py --foreground --selftest   # 无交互自检
python launch.py --status                  # 查看后台实例
python launch.py --stop                    # 安全停止后台实例
```

启动器优先使用 `nailongpet/.venv`，缺少依赖时会尝试创建环境并安装
`NailongPet_Materials/requirements.txt`。

## 功能

- 桌面奶龙：待机、走路、打招呼、吃东西、欢呼、睡觉等帧动画；
- 智能对话：OpenAI 兼容接口、流式回复、图片与文档附件、多会话；
- 联网与本地工具：搜索、读网页、计算器、课表查询、资料检索；
- 课表：手动维护课程和课节，支持周视图、导出与 SQLite 存储；
- 资料库：导入、分类、全文检索和删除资料；
- Canvas：查看课程、作业和近期日程；
- 日志：未捕获异常、Qt 警告和 stderr 自动写入 `logs/nailongpet.log`。

## 目录

```text
Private-NaillongPet/
├─ nailongpet/                   主程序
│  ├─ app.py                     统一入口
│  ├─ launch.py                  依赖引导与后台实例控制
│  ├─ dialogue/                  AI 对话
│  ├─ NailongPet_Materials/      资料库
│  ├─ NailongPet_Timetable/      课表
│  ├─ canvas/                    Canvas 数据接口
│  ├─ desktop/                   桌宠窗口与菜单接入
│  ├─ assets/nailong/            动画帧素材
│  └─ tests/                     桌宠与启动测试
├─ desktop-pet-site/             配套 Python 教学网页
├─ 奶龙桌宠.app/                 macOS 应用包
├─ run_tests.sh                  全量回归入口
└─ KNOWN_ISSUES.md               历史坑与行为契约索引
```

## 测试

提交前必须跑全量回归：

```bash
./run_tests.sh
```

单个模块可用关键字筛选，例如：

```bash
./run_tests.sh dialogue
./run_tests.sh timetable
```

测试使用标准库 `unittest`，不依赖 pytest。需要网页版检查时运行：

```bash
RUN_WEB=1 ./run_tests.sh
```

## 配置与数据

- API Key、模型、人设等配置由对话模块保存到用户配置目录；
- Canvas token 使用 `python -m nailongpet.canvas.setup_token` 配置；
- 数据库、聊天记录、日志和 `.env` 不进版本库；
- 不要把密钥写进源码、测试或提交记录。

行为锁和已知问题见：

- `KNOWN_ISSUES.md`
- `nailongpet/dialogue/tests/TESTMAP.md`
