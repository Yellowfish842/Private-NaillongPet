# tools/ 出处说明

这些脚本不是运行路径（启动器只走 `nailongpet/launch.py`），用来重新生成仓库里已提交的素材/文档：

| 脚本 | 生成什么 |
|---|---|
| `build_loli_sheets.py` | `nailongpet/assets/nailong*/` 下的 `*_sheet.png` + `*_sheet.json`（10 个动作精灵表，源为 FreeVideo 白底 MP4） |
| `matte.swift` | `build_loli_sheets.py` 调用的抠图步骤（Apple Vision 前景分割，输出带 alpha 的单帧） |
| `make_flowchart.py` | `docs/主流程图.svg/png`、`docs/功能结构图.svg/png/mmd`、`docs/流程图.html` |
| `capslock_lab.py` | 只读测量 CapsLock 行为，输出 `~/Library/Application Support/NailongPet/capslock_lab.jsonl`（不进仓库） |

产品运行用的 CapsLock 逻辑在 `nailongpet/dialogue/capslock_fallback.py`；
`tools/capslock_lab.py` 只是测量工具，不参与运行。
