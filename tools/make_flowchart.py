#!/usr/bin/env python3
"""生成奶龙桌宠的功能结构图与主流程图（SVG / PNG / Mermaid）。

图形内容按当前源码核对：
  nailongpet/app.py        UnifiedApp.route / _on_menu / open_*
  nailongpet/launch.py     依赖引导、后台实例与控制 socket
  desktop/pet_window.py    右键菜单 13 项、鼠标事件、动画状态机
  canvas/canvas_bridge.py  Canvas 作业与详情窗口
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from PIL import ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs"
FONT_STACK = '"PingFang SC","Hiragino Sans GB","Helvetica Neue",Arial,sans-serif'

INK = "#191A1C"
MUTED = "#6E747C"
LINE = "#9AA0A8"
STROKE = "#D8DBE0"
PAPER = "#FFFFFF"
YELLOW = "#FFF6D8"
YELLOW_LINE = "#E2BE4B"

_measure = ImageFont.truetype("/System/Library/Fonts/Hiragino Sans GB.ttc", 100)
_measure_bold = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 100)


def text_width(text: str, size: float, bold: bool = False) -> float:
    font = _measure_bold if bold else _measure
    return font.getlength(text) * size / 100.0


def esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class Drawing:
    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.parts: list[str] = []
        self.boxes: list[tuple[str, tuple[float, float, float, float]]] = []
        self.edges: list[tuple[str, list[tuple[float, float]]]] = []

    # ---------- primitives ----------
    def add(self, markup: str) -> None:
        self.parts.append(markup)

    def text(self, x, y, s, size=14, color=INK, bold=False, anchor="start"):
        weight = ' font-weight="600"' if bold else ""
        self.add(
            f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{color}"{weight} '
            f'text-anchor="{anchor}">{esc(s)}</text>'
        )

    def register(self, name, x, y, w, h):
        self.boxes.append((name, (x, y, x + w, y + h)))

    @staticmethod
    def _check(line, size, w, bold, kind):
        if text_width(line, size, bold) > w - 22:
            raise SystemExit(
                f"{kind}超宽：「{line}」需要 {text_width(line, size, bold):.0f}px，可用 {w - 22}px"
            )

    def box(self, x, y, w, h, title, note=None, kind="step", key=None,
            title_size=14.5, radius=7, name=None):
        cx, cy = x + w / 2, y + h / 2
        if kind in ("start", "end"):
            fill, stroke, tcolor = INK, INK, "#FFFFFF"
            radius = h / 2
        elif kind == "dark":
            fill, stroke, tcolor = INK, INK, "#FFFFFF"
        elif kind == "group":
            fill, stroke, tcolor = YELLOW, YELLOW_LINE, INK
        elif kind == "menu":
            fill, stroke, tcolor = "#FFFBE8", YELLOW_LINE, INK
        elif kind == "note":
            fill, stroke, tcolor = "#FAFBFC", "#E6E8EC", MUTED
        else:
            fill, stroke, tcolor = PAPER, STROKE, INK
        dash = ' stroke-dasharray="4 4"' if kind == "note" else ""
        self.add(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="1.2"{dash}/>'
        )
        lines = title.split("\n")
        notes = [] if note is None else ([note] if isinstance(note, str) else list(note))
        bold = kind in ("start", "end", "dark", "group")
        title_lh = title_size + 7
        block = len(lines) * title_lh + (6 + len(notes) * 15 if notes else 0)
        ty = cy - block / 2 + title_size
        for line in lines:
            if line:
                self._check(line, title_size, w, bold, "标题")
                self.text(cx, ty, line, title_size, tcolor, bold=bold, anchor="middle")
            ty += title_lh
        for note_line in notes:
            self._check(note_line, 11, w, False, "注解")
            self.text(cx, ty + 1, note_line, 11, MUTED, anchor="middle")
            ty += 15
        if key:
            self.text(x + w - 14, cy + 4, key, 11, "#B4B9C0", anchor="end")
        self.register(name or title.replace("\n", "/"), x, y, w, h)

    def diamond(self, cx, cy, w, h, title, name=None, size=13):
        pts = f"{cx},{cy - h / 2} {cx + w / 2},{cy} {cx},{cy + h / 2} {cx - w / 2},{cy}"
        self.add(f'<polygon points="{pts}" fill="{PAPER}" stroke="{INK}" stroke-width="1.3"/>')
        lines = [ln for ln in title.split("\n") if ln]
        ty = cy - (len(lines) - 1) * 9 + 4
        for line in lines:
            self.text(cx, ty, line, size, INK, anchor="middle")
            ty += 18
        self.register(name or title.replace("\n", "/"), cx - w / 2, cy - h / 2, w, h)

    # ---------- edges ----------
    def edge(self, pts, label=None, dashed=False, label_at=None, color=LINE, head=True, r=9):
        self.edges.append((label or "", [tuple(p) for p in pts]))
        d = f"M {pts[0][0]} {pts[0][1]}"
        for i in range(1, len(pts)):
            x0, y0 = pts[i - 1]
            x1, y1 = pts[i]
            if i < len(pts) - 1:
                x2, y2 = pts[i + 1]
                ux = (1 if x1 > x0 else -1) if x1 != x0 else 0
                uy = (1 if y1 > y0 else -1) if y1 != y0 else 0
                vx = (1 if x2 > x1 else -1) if x2 != x1 else 0
                vy = (1 if y2 > y1 else -1) if y2 != y1 else 0
                rr = min(r, (abs(x1 - x0) + abs(y1 - y0)) / 2, (abs(x2 - x1) + abs(y2 - y1)) / 2)
                c1 = (x1 - ux * rr, y1 - uy * rr)
                c2 = (x1 + vx * rr, y1 + vy * rr)
                d += f" L {c1[0]:.1f} {c1[1]:.1f} Q {x1} {y1} {c2[0]:.1f} {c2[1]:.1f}"
            else:
                d += f" L {x1} {y1}"
        dash = ' stroke-dasharray="5 5"' if dashed else ""
        self.add(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.4" '
                 f'stroke-linecap="round" stroke-linejoin="round"{dash}/>')
        if head:
            x0, y0 = pts[-2]
            x1, y1 = pts[-1]
            dx, dy = x1 - x0, y1 - y0
            length = max((dx * dx + dy * dy) ** 0.5, 1e-6)
            ux, uy = dx / length, dy / length
            bx, by = x1 - ux * 9, y1 - uy * 9
            self.add(
                f'<polygon points="{x1},{y1} {bx - uy * 4.2},{by + ux * 4.2} '
                f'{bx + uy * 4.2},{by - ux * 4.2}" fill="{color}"/>'
            )
        if label:
            if label_at is None:
                seg = max(
                    range(len(pts) - 1),
                    key=lambda i: abs(pts[i + 1][0] - pts[i][0]) + abs(pts[i + 1][1] - pts[i][1]),
                )
                x0, y0 = pts[seg]
                x1, y1 = pts[seg + 1]
                if y0 == y1:
                    label_at = ((x0 + x1) / 2, (y0 + y1) / 2 - 8)
                else:
                    label_at = ((x0 + x1) / 2 + text_width(label, 11) / 2 + 8, (y0 + y1) / 2)
            lx, ly = label_at
            width = text_width(label, 11)
            self.add(f'<rect x="{lx - width / 2 - 4:.1f}" y="{ly - 12:.1f}" width="{width + 8:.1f}" '
                     f'height="16" rx="4" fill="{PAPER}"/>')
            self.text(lx, ly, label, 11, MUTED, anchor="middle")

    def dot(self, x, y):
        self.add(f'<circle cx="{x}" cy="{y}" r="2.4" fill="{LINE}"/>')

    def rule(self, x1, y, x2, color="#EDEFF2"):
        self.add(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="{color}" stroke-width="1"/>')

    # ---------- validation ----------
    def validate(self):
        for i in range(len(self.boxes)):
            for j in range(i + 1, len(self.boxes)):
                n1, (ax0, ay0, ax1, ay1) = self.boxes[i]
                n2, (bx0, by0, bx1, by1) = self.boxes[j]
                if ax0 < bx1 - 1 and bx0 < ax1 - 1 and ay0 < by1 - 1 and by0 < ay1 - 1:
                    raise SystemExit(f"节点重叠：「{n1}」与「{n2}」")
        for index, (label, pts) in enumerate(self.edges):
            for step in range(len(pts) - 1):
                (x0, y0), (x1, y1) = pts[step], pts[step + 1]
                for name, (bx0, by0, bx1, by1) in self.boxes:
                    if (bx0 - 3 <= x0 <= bx1 + 3 and by0 - 3 <= y0 <= by1 + 3) or \
                       (bx0 - 3 <= x1 <= bx1 + 3 and by0 - 3 <= y1 <= by1 + 3):
                        continue
                    ix0, iy0, ix1, iy1 = bx0 + 2, by0 + 2, bx1 - 2, by1 - 2
                    if x0 == x1:
                        crossed = ix0 < x0 < ix1 and max(iy0, min(y0, y1)) < min(iy1, max(y0, y1)) - 1
                    elif y0 == y1:
                        crossed = iy0 < y0 < iy1 and max(ix0, min(x0, x1)) < min(ix1, max(x0, x1)) - 1
                    else:
                        crossed = False
                    if crossed:
                        tag = label or f"#{index}"
                        raise SystemExit(f"连线穿过节点：线「{tag}」 crosses 「{name}」 {pts}")

    def svg(self) -> str:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}" font-family=\'{FONT_STACK}\'>\n'
            f'<rect width="{self.width}" height="{self.height}" fill="{PAPER}"/>\n'
            + "\n".join(self.parts)
            + "\n</svg>\n"
        )

    def save(self, name: str):
        OUT.mkdir(parents=True, exist_ok=True)
        self.validate()
        svg_path = OUT / f"{name}.svg"
        svg_path.write_text(self.svg(), encoding="utf-8")
        png_path = OUT / f"{name}.png"
        subprocess.run(["rsvg-convert", "-z", "2", str(svg_path), "-o", str(png_path)], check=True)
        print(svg_path)
        print(png_path)


# =====================================================================
# 图一：功能结构图
# =====================================================================
FEATURES = ["schedule", "assignments", "materials", "chat", "details"]
ANIMS = ["greet", "eat", "cheer", "walk", "dance", "sleep", "shy"]


def build_structure() -> Drawing:
    d = Drawing(1190, 810)
    root_y, menu_y, group_y, leaf_y = 56, 164, 284, 374

    d.box(430, root_y, 300, 62, "nailongpet", kind="dark", name="root")
    d.box(430, menu_y, 300, 60, "menu", kind="group", name="menu")

    for gx, label in ((30, "function · 5"), (430, "animation · 7"), (830, "quit · 1")):
        d.box(gx, group_y, 300, 54, label, kind="group", name=f"group:{label}")

    feat_step, feat_h = 80, 52
    anim_step, anim_h = 58, 44
    for i, name in enumerate(FEATURES):
        d.box(30, leaf_y + i * feat_step, 300, feat_h, name, name=f"feat:{name}")
    for i, key in enumerate(ANIMS):
        d.box(430, leaf_y + i * anim_step, 300, anim_h, key, name=f"anim:{key}")
    d.box(830, leaf_y, 300, feat_h, "quit", name="feat:quit")

    # root → menu
    d.edge([(580, root_y + 62), (580, menu_y)])
    # menu → 三组：共用主干的 T 形分叉
    bus_y, group_bottom = menu_y + 92, group_y + 54
    d.edge([(580, menu_y + 60), (580, bus_y)], head=False)
    d.edge([(180, bus_y), (980, bus_y)], head=False)
    d.dot(580, bus_y)
    d.edge([(180, bus_y), (180, group_y)])
    d.edge([(580, bus_y), (580, group_y)])
    d.edge([(980, bus_y), (980, group_y)])

    # 组 → 叶子：左侧主干 + 每片叶子一条短支线
    trunk_y = group_bottom + 14
    last_feat = leaf_y + 4 * feat_step + feat_h / 2
    d.edge([(180, group_bottom), (180, trunk_y), (8, trunk_y), (8, last_feat)], head=False)
    for i in range(len(FEATURES)):
        cy = leaf_y + i * feat_step + feat_h / 2
        d.edge([(8, cy), (30, cy)])
    last_anim = leaf_y + 6 * anim_step + anim_h / 2
    d.edge([(580, group_bottom), (580, trunk_y), (408, trunk_y), (408, last_anim)], head=False)
    for i in range(len(ANIMS)):
        cy = leaf_y + i * anim_step + anim_h / 2
        d.edge([(408, cy), (430, cy)])
    d.edge([(980, group_bottom), (980, leaf_y)])
    return d


# =====================================================================
# 图二：主流程图
# =====================================================================
def build_flow() -> Drawing:
    d = Drawing(1800, 2280)
    d.text(56, 64, "奶龙桌宠 · 主流程图", 29, INK, bold=True)
    d.text(56, 94, "双击启动 → 桌面常驻 → 右键菜单 → 五个功能出口；节点与源码一一对应", 12, MUTED)

    # 图例
    d.box(1290, 52, 36, 18, "", kind="start", name="lg:start")
    d.text(1332, 66, "起止", 11, MUTED)
    d.diamond(1398, 61, 30, 20, "", name="lg:decide")
    d.text(1416, 66, "判断", 11, MUTED)
    d.box(1462, 52, 28, 18, "", name="lg:step")
    d.text(1496, 66, "处理", 11, MUTED)

    # ---------------- ① 启动 ----------------
    d.text(56, 200, "① 启动", 17, INK, bold=True)
    d.text(56, 222, "launch.py", 11, MUTED)
    d.rule(56, 620, 1744)

    d.box(240, 272, 196, 56, "双击「启动奶龙」", kind="start", name="start")
    d.box(476, 267, 196, 66, "launch.py", note="选择解释器 · 检查依赖", name="launch")
    d.diamond(806, 300, 160, 92, "依赖齐全？", name="d:dep")
    d.diamond(1070, 300, 188, 104, "已在后台\n运行？", name="d:run")
    d.box(1220, 267, 200, 66, "后台启动", note="子进程 + 控制 socket", name="bg")
    d.box(1470, 267, 200, 66, "app.py", note="QApplication · 主题 · 日志", name="appinit")
    d.box(716, 430, 180, 74, "自动建 .venv", note=["装依赖后重新检查", "失败 → 终端报错退出"], name="venv")
    d.box(970, 168, 200, 50, "提示已在运行 · 退出", kind="end", name="already")

    d.edge([(436, 300), (476, 300)])
    d.edge([(672, 300), (726, 300)])
    d.edge([(886, 300), (976, 300)], label="是", label_at=(931, 290))
    d.edge([(1064, 300), (1220, 300)], label="否", label_at=(1200, 290))
    d.edge([(1420, 300), (1470, 300)])
    d.edge([(1070, 248), (1070, 218)], label="是", label_at=(1096, 234))
    d.edge([(806, 346), (806, 430)], label="否", label_at=(826, 392))
    d.edge([(896, 466), (1070, 466), (1070, 352)], label="装好后继续", label_at=(980, 456))
    d.edge([(1570, 333), (1570, 662), (390, 662), (390, 700)], label="进入事件循环", label_at=(1200, 652))

    # ---------------- ② 主循环与交互 ----------------
    d.text(56, 660, "② 主循环与交互", 17, INK, bold=True)
    d.text(56, 682, "pet_window.py", 11, MUTED)
    d.rule(56, 1180, 1744)

    d.box(240, 700, 300, 76, "PetWindow 显示在右下角", note="无边框 · 透明 · 置顶 · 可拖动", name="pet")
    d.box(620, 700, 330, 76, "QTimer 每 33ms → _tick()", note="推进动画时间与走路位置 → 重绘", name="tick")
    d.box(1030, 700, 340, 76, "动画状态机", note="idle ⇄ 一次性动作 ⇄ walk ⇄ sleep_loop", name="fsm")
    d.box(1030, 806, 340, 46, "待机 90 秒无操作 → 自动入睡", kind="note", name="autosleep")
    d.edge([(570, 738), (620, 738)])
    d.edge([(950, 738), (1030, 738)])
    d.edge([(1200, 776), (1200, 806)], dashed=True)

    d.box(240, 870, 220, 64, "左键拖动", note="限制在屏幕内", name="ev:drag")
    d.box(520, 870, 300, 64, "单击（松开且未拖动）", note="睡着 → 唤醒；否则 → 打招呼", name="ev:click")
    d.box(900, 870, 240, 64, "右键 / 双击", note="打开菜单", name="ev:menu")

    d.edge([(390, 776), (390, 830)], head=False)
    d.edge([(350, 830), (1020, 830)], head=False)
    d.dot(390, 830)
    d.edge([(350, 830), (350, 870)])
    d.edge([(670, 830), (670, 870)])
    d.dot(670, 830)
    d.edge([(1020, 830), (1020, 870)])
    d.edge([(1020, 934), (1020, 1195)], label="菜单", label_at=(1042, 1168))
    d.dot(1020, 830)

    # ---------------- ③ 菜单与功能分流 ----------------
    d.text(56, 1216, "③ 右键菜单与功能分流", 17, INK, bold=True)
    d.text(56, 1238, "app.py route()", 11, MUTED)
    d.rule(56, 2180, 1744)

    d.box(800, 1195, 440, 66, "menu_handler(text) → route()", note="按关键词分发到五个功能出口", kind="group", name="route")

    # 分发主干
    d.edge([(1020, 1261), (1020, 1290), (390, 1290), (390, 2110)], head=False)
    d.dot(1020, 1290)

    for label, cy in [("课表", 1323), ("作业", 1447), ("资料", 1683), ("对话", 1843), ("查看详情", 2020), ("退出", 2110)]:
        d.box(450, cy - 23, 150, 46, label, kind="menu", name=f"menu:{label}")
        d.edge([(390, cy), (450, cy)])
        d.dot(390, cy)

    # 课表
    d.box(650, 1293, 220, 60, "TimetableService", note="读取本地课表数据", name="tt-svc")
    d.box(920, 1287, 380, 72, "课表面板", note="上一周 / 下一周 / 本周 · 新增课节 / 新增课程", name="tt-panel")
    d.edge([(600, 1323), (650, 1323)])
    d.edge([(870, 1323), (920, 1323)])

    # 作业
    d.diamond(770, 1447, 200, 100, "配置了\nCanvas 令牌？", name="d:token")
    d.box(670, 1560, 240, 60, "气泡：点这里填写令牌", name="token-bubble")
    d.box(950, 1560, 240, 60, "详情窗口 · 设置页", name="token-settings")
    d.box(920, 1417, 230, 60, "拉取 Canvas 作业", name="fetch")
    d.box(1190, 1417, 270, 60, "气泡列出待交作业", note="过期条目优先提醒", name="bubble-list")
    d.box(1500, 1417, 240, 60, "点击条目 → 详情定位", name="detail-focus")
    d.edge([(600, 1447), (670, 1447)])
    d.edge([(770, 1497), (770, 1560)], label="否", label_at=(790, 1530))
    d.edge([(910, 1590), (950, 1590)])
    d.edge([(870, 1447), (920, 1447)], label="是", label_at=(894, 1437))
    d.edge([(1150, 1447), (1190, 1447)])
    d.edge([(1460, 1447), (1500, 1447)])
    d.text(1500, 1512, "详情窗口需已填写令牌", 10.5, "#A9AEB5")

    # 资料
    d.box(650, 1653, 220, 60, "MaterialsService", note="索引资料正文", name="mat-svc")
    d.box(910, 1647, 400, 72, "资料库面板", note="科目分类 · 搜索 · 添加 / 删除 / 打开", name="mat-panel")
    d.edge([(600, 1683), (650, 1683)])
    d.edge([(870, 1683), (910, 1683)])

    # 对话
    d.diamond(770, 1843, 210, 104, "已接入\nAI 助手？", name="d:login")
    d.box(665, 1920, 240, 58, "BrainDialog 设置", note="接口地址 / 密钥 / 登录", name="brain")
    d.box(960, 1810, 250, 66, "ChatWindow 聊天窗", note="多会话 · 附件 · 语音", name="chat")
    d.box(1290, 1810, 190, 66, "AI 工具", note="搜资料 / 查课表", name="ai-tools")
    d.edge([(600, 1843), (665, 1843)])
    d.edge([(875, 1843), (960, 1843)], label="是", label_at=(918, 1833))
    d.edge([(770, 1895), (770, 1920)], label="否", label_at=(790, 1912))
    d.edge([(905, 1949), (1085, 1949), (1085, 1876)], label="登录成功", label_at=(985, 1938))
    d.edge([(1210, 1843), (1290, 1843)])
    d.text(1290, 1900, "公式 / 网页在聊天窗内渲染", 10.5, "#A9AEB5")

    # 查看详情
    d.box(650, 1990, 300, 60, "Canvas Viewer 窗口", note="作业 / 公告 / 文件 · 刷新 · 设置", name="viewer")
    d.edge([(600, 2020), (650, 2020)])

    # 退出
    d.box(650, 2085, 150, 50, "sig_quit", name="quit-signal")
    d.box(840, 2085, 170, 50, "QApplication.quit", name="quit-app")
    d.box(1050, 2079, 380, 62, "shutdown()", note="停 Canvas 轮询 · 关课表面板 / 资料库 · 关气泡", name="quit-shutdown")
    d.edge([(600, 2110), (650, 2110)])
    d.edge([(800, 2110), (840, 2110)])
    d.edge([(1010, 2110), (1050, 2110)])

    d.text(56, 2250, "技术栈：PyQt5 · SQLite · Canvas API · OpenAI 兼容接口     源码：launch.py · app.py · desktop/pet_window.py",
           11, MUTED)
    return d


# =====================================================================
# HTML 预览 + Mermaid
# =====================================================================
def build_html() -> None:
    structure = (OUT / "功能结构图.svg").read_text(encoding="utf-8")
    flow = (OUT / "主流程图.svg").read_text(encoding="utf-8")
    html = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>奶龙桌宠 · 流程图</title>
<style>
  body {{ margin:0; background:#FCFBF8; color:#191A1C;
         font: 14px/1.6 "PingFang SC","Hiragino Sans GB","Helvetica Neue",Arial,sans-serif; }}
  .wrap {{ max-width:1240px; margin:0 auto; padding:56px 40px 72px; }}
  header {{ border-bottom:1px solid #191A1C; padding-bottom:18px; margin-bottom:44px; }}
  h1 {{ font-size:26px; margin:0 0 6px; letter-spacing:.5px; }}
  .sub {{ color:#6E747C; font-size:13px; }}
  section {{ margin:0 0 64px; }}
  h2 {{ font-size:15px; font-weight:600; letter-spacing:.06em; margin:0 0 4px; }}
  .hint {{ color:#6E747C; font-size:12px; margin:0 0 22px; }}
  .paper {{ background:#fff; border:1px solid #E9EBEF; border-radius:10px; padding:18px; overflow:auto; }}
  svg {{ display:block; width:100%; height:auto; }}
  @media print {{ body {{ background:#fff; }} .paper {{ border:none; padding:0; }} .wrap {{ padding:0; }} }}
</style></head>
<body><div class="wrap">
<header>
  <h1>奶龙桌宠 · 流程图</h1>
  <div class="sub">按源码核对生成 · Private-NaillongPet / nailongpet</div>
</header>
<section>
  <h2>功能结构图</h2>
  <p class="hint">主程序 → 右键菜单 → 功能 / 动画 / 退出 三组，共 13 个菜单项。</p>
  <div class="paper">{structure}</div>
</section>
<section>
  <h2>主流程图</h2>
  <p class="hint">启动引导 → 桌面主循环 → 右键菜单分流 → 五个功能出口与退出。</p>
  <div class="paper">{flow}</div>
</section>
</div></body></html>"""
    (OUT / "流程图.html").write_text(html, encoding="utf-8")
    print(OUT / "流程图.html")


def build_mermaid() -> None:
    lines = [
        "%% nailongpet structure (paste into mermaid.live / draw.io)",
        "flowchart TD",
        '  root["nailongpet"] --> menu["menu"]',
        '  menu --> fn["function · 5"]',
        '  menu --> anim["animation · 7"]',
        '  menu --> quit["quit · 1"]',
    ]
    for name in FEATURES:
        lines.append(f'  fn --> f_{name}["{name}"]')
    for key in ANIMS:
        lines.append(f'  anim --> a_{key}["{key}"]')
    lines.append('  quit --> q["quit"]')
    (OUT / "功能结构图.mmd").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(OUT / "功能结构图.mmd")


if __name__ == "__main__":
    build_structure().save("功能结构图")
    build_flow().save("主流程图")
    build_html()
    build_mermaid()
