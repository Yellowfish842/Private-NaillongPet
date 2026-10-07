/* ============================================================================
 * content.js —— 课程内容
 * ----------------------------------------------------------------------------
 * 全部课程数据集中在这里，app.js 负责渲染。
 *
 * 块的类型（t 字段）：
 *   p        段落            { text }
 *   h3/h4    小标题          { text }
 *   ul/ol    列表            { items: [] }
 *   code     静态代码块      { code, file, note, collapse }
 *   runner   可运行编辑器    { code, title, split }
 *   callout  提示框          { kind: tip|warn|danger|ok|pit, title, text }
 *   table    表格            { head: [], rows: [[]] }
 *   grid     卡片网格        { cols: two|three, items: [{icon,title,text}] }
 *   demo     桌宠演示        {}
 *   hr       分隔线
 *
 * 行内标记：`代码`、**粗体**、[文字](#/lesson/xxx)
 *
 * ⚠ 编写约定：runner 里的代码必须真的能跑通（受教学解释器的语法子集限制）。
 *    不支持 try/except、推导式、lambda、格式说明符（如 f"{x:.2f}" 里的 :.2f 可用，
 *    但不要用 ; 分隔语句）。改完内容请用 tests/run_diff.py 之外的方式在页面里点一遍。
 * ==========================================================================*/

window.CONTENT = {
  chapters: [

    /* ==================================================================== */
    {
      id: 'c1',
      n: 1,
      title: '先搞清楚要做什么',
      desc: '桌宠本质上不是一个"程序"，而是三样东西叠在一起：一个透明窗口、一套帧动画、一个会自己做决定的循环。',
      lessons: [
        {
          id: 'l1-1',
          title: '拆开一只桌宠',
          lead: '在写第一行代码之前，先把"桌宠"这个词拆开。拆不对，后面每一行都会写得别扭。',
          blocks: [
            { t: 'p', text: '一只桌宠看起来是"一个小人在屏幕上自己走来走去"，但把它的行为拆成可以被代码描述的部分，只有四件事：' },
            { t: 'grid', cols: 'two', items: [
              { icon: '🪟', title: '一个没有边框、背景透明的窗口', text: '操作系统允许你开一个不画标题栏、背景能透出桌面的窗口。桌宠就住在这个窗口里。' },
              { icon: '🎞️', title: '一个按时间换图的循环', text: '会动是因为每秒换几十次图片。每一帧只是一张 PNG，连续播放就成了动画。' },
              { icon: '🤖', title: '一个决定"现在该干嘛"的状态机', text: '它什么时候走、什么时候发呆、撞墙后往哪边转，都是状态之间的迁移规则。' },
              { icon: '🖱️', title: '一套鼠标与系统的交互', text: '能拖、能放、能右键退出、关掉窗口后还能从托盘找回来。' },
            ] },
            { t: 'p', text: '这四件事正好对应四层代码。这也是后面骨架的目录结构为什么那样分——**不是按文件类型分，而是按职责分**。' },
            { t: 'code', lang: 'python', file: '分层结构', collapse: false, code: `
PetWindow      透明无边框窗口：负责渲染与鼠标交互
  ↓ 只通过信号说话
Animator       帧动画播放器：负责推进"现在是第几帧"
  ↓ 只通过信号说话
Brain          行为状态机：负责决定"接下来做什么"
  ↓ 读取
SpriteSheet    图片资源：负责切帧
Config         参数数据：负责存可调数值
` },
            { t: 'callout', kind: 'tip', title: '为什么这个分层值得认真对待', text: '新手写桌宠最常见的写法是把所有东西塞进一个 `paintEvent` 里：既算位置、又切帧、又判断方向。结果是"想让它走得慢一点"都要改五处。分层之后，调速度只改 `Config` 里的一个数。' },
            { t: 'h3', text: '先看看目标长什么样' },
            { t: 'p', text: '下面这只小蓝块就是后面每一章逐步拼出来的东西。它现在会自己在舞台里走、撞到边界掉头、把它拖走松手后会回到地面上。这些行为分别来自第 3、4、5 章的代码。' },
            { t: 'demo' },
            { t: 'p', text: '注意它的**朝向**：往左走时图片是镜像的。这不是准备了左右两套图，而是绘制时用 `QTransform().scale(-1, 1)` 翻了水平方向——省掉一半美术量，这是桌宠开发里性价比最高的一个小技巧。' },
            { t: 'h3', text: '这门课的技术选择' },
            { t: 'table', head: ['选择', '是什么', '为什么', '代价'], rows: [
              ['**Python + PySide6**', 'Qt 的 Python 绑定', '透明窗口、定时器、托盘全都是现成 API，最少代码出效果', '打包体积偏大（约 60MB）'],
              ['**帧图动画**', '每秒换几十张 PNG', '行为好调、跨平台一致、不依赖骨骼动画工具', '美术资源是主要工作量'],
              ['**随机时长区间**', '每次发呆/走动的时长在区间内随机', '最低成本让桌宠"看起来有自己想法"', '需要调参才自然'],
            ] },
            { t: 'callout', kind: 'warn', title: '本教程的代码和"能跑的桌宠"差什么', text: '课程里的代码是**真实可用的骨架**，不是伪代码。但要变成能发布的作品，还差两块：美术资源（每个动作几十张图），以及平台细节（多屏 DPI、点击穿透）。第 7 章会专门讲这两块怎么补。' },
          ],
        },
        {
          id: 'l1-2',
          title: '环境准备',
          lead: '装好两个东西就能开始：Python 3.10+ 和 PySide6。五分钟。',
          blocks: [
            { t: 'h3', text: '第一步：装 Python' },
            { t: 'p', text: '去 python.org 下载 3.10 或更高版本。安装时**一定要勾选 "Add Python to PATH"**，否则后面命令行里敲 `python` 会提示"不是内部或外部命令"。' },
            { t: 'code', lang: 'bash', file: '终端', collapse: false, code: `
# 验证装好了
python --version
# 期望看到 Python 3.10.x 或更高
` },
            { t: 'h3', text: '第二步：装 PySide6' },
            { t: 'code', lang: 'bash', file: '终端', collapse: false, code: `
pip install PySide6

# 如果 pip 太慢，用国内镜像
pip install PySide6 -i https://pypi.tuna.tsinghua.edu.cn/simple
` },
            { t: 'callout', kind: 'tip', title: '为什么用 PySide6 而不是 PyQt5', text: 'PySide6 是 Qt 官方出的 Python 绑定，许可证宽松（LGPL），个人和商业项目都不用担心授权问题。API 和 PyQt5 几乎一样，网上搜到的 PyQt5 例子基本能直接改用。' },
            { t: 'h3', text: '第三步：确认能开窗口' },
            { t: 'runner', title: '验证环境：先认识窗口的三个开关', split: true, code: `
# 先说明一件事：网页里的解释器没有图形界面，开不出真的窗口，
# 所以这里只把"逻辑"跑给你看。等你在本机装好 PySide6，
# 照着最后几行打印出来的代码敲进去，就能看到真窗口了。

# from ... import ... 的意思是：从某个工具箱里拿出一个工具来用。
# 这行就是从 enum 工具箱里，拿出叫 Enum 的工具。
from enum import Enum

# class 是"定义一个类别"。这里定义了一类东西，叫 WindowFlags（窗口标志）。
# Enum 是"枚举"：这一类东西只有固定的几个，不会多也不会少。
# 等号右边那个字符串，是这个标志真正的名字——以后要交给 Qt 用。
class WindowFlags(Enum):
    FRAMELESS = "Qt.FramelessWindowHint"       # 去掉标题栏和边框
    ON_TOP = "Qt.WindowStaysOnTopHint"         # 永远浮在别的窗口上面
    TOOL = "Qt.Tool"                           # 不在任务栏、Alt+Tab 里出现

# 列表就是一串东西排成一队，用方括号 [] 表示。
# 这里把刚才那三个标志装进了一个列表。
flags = [WindowFlags.FRAMELESS, WindowFlags.ON_TOP, WindowFlags.TOOL]

print("桌宠窗口需要同时设置这三个标志：")
# for ... in ... 的意思是：把列表里的东西一个一个拿出来，
# 每拿出一个，就执行一次下面缩进的代码。这里的 f 就是"这次拿到的那个"。
for f in flags:
    # f.value 表示"取出这个标志真正的名字"。
    # 引号里那两个空格只是为了让输出缩进一点，好看而已。
    print("  -", f.value)

print()
print("等你装好 PySide6，本机代码大致长这样：")
print("  app = QApplication(sys.argv)   # 创建程序本体")
print("  window = PetWindow()           # 创建我们的桌宠窗口")
print("  window.show()                  # 让它显示出来")
print("  sys.exit(app.exec())           # 进入等待循环，一直等用户操作")
` },
            { t: 'callout', kind: 'ok', title: '一个判断装没装好的小技巧', text: '在终端里敲 `python -c "import PySide6; print(PySide6.__version__)"`。能打印出版本号就说明装好了。如果报 `ModuleNotFoundError`，八成是因为你装了多个 Python，`pip` 装到了另一个上面——用 `python -m pip install PySide6` 明确指定解释器即可。' },

            { t: 'h3', text: '先认几个词（后面到处都会用到）' },
            { t: 'p', text: '这门课会反复出现下面这些词。现在不用记，扫一眼有个印象就行，遇到时再回来查。' },
            { t: 'table', head: ['词', '用大白话说', '在桌宠里长什么样'], rows: [
              ['**变量**', '给一个值起个名字，方便以后用它', '`speed = 2.4` —— 把"速度"这个名字指给 2.4'],
              ['**注释**', '写给**人**看的说明，`#` 开头，程序会跳过不看', '`# 这里判断有没有撞墙`'],
              ['**函数**', '一小段可以反复使用的代码，起个名字', '`clamp()` 负责"把数字夹进一个范围"'],
              ['**参数**', '调用函数时"喂"给它的信息', '`clamp(50, 0, 100)` 里的三个数'],
              ['**返回值**', '函数算完后"交回来"的结果', '`return low` 就是把结果交回去'],
              ['**列表**', '一串东西排成一队，用方括号 `[]`', '所有桌宠装在一个列表里统一管理'],
              ['**字典**', '一对一对的"名字 → 值"，用大括号 `{}`', '`{"idle": 4, "walk": 6}` 表示各动作几帧'],
              ['**循环**', '把同一段代码重复做很多遍', '每一帧都重新算一次位置'],
              ['**if / else**', '"如果……就……，否则……"', '如果撞到墙，就掉头'],
              ['**类 / 对象**', '类是一张"设计图"，对象是按图造出来的实物', '`class Pet` 是设计图，`Pet("阿蓝")` 造出一只'],
              ['**self**', '类里面的方法用它指"我自己这个对象"', '`self.x` 表示"我自己的横坐标"'],
              ['**帧**', '一张静态图片。连续快速播放就成了动画', '走路动作由 6 张图连着播'],
              ['**tick**', '引擎的一小步，大约 1/60 秒一次', '每走一步，桌宠就问自己一次"现在该干嘛"'],
              ['**状态**', '此刻处于哪种情况', '`IDLE` 发呆 / `WALK` 走路 / `DRAGGED` 被拖'],
            ] },
            { t: 'callout', kind: 'tip', title: '看不懂代码时的正确做法', text: '**不要一行一行死抠。** 先看注释说的"这段是干什么的"，再看代码怎么实现。实在卡住，就把代码复制到下面的运行器里，改几个数字跑一遍看输出怎么变——比盯着看快十倍。' },

            { t: 'h3', text: '本课程怎么用这个网站' },
            { t: 'ul', items: [
              '**灰色代码块**：完整示例，可以点右上角「复制」贴到本机运行。',
              '**带运行按钮的编辑器**：直接在页面里跑。页面用的是内置的 Python 子集解释器，**不需要装任何东西**。',
              '**练习场**：每道题都会真的调用你写的函数并逐项比对结果，不是让你"看一眼答案"。',
              '**进度**：每课可以标记完成，成绩存在浏览器本地，不联网。',
            ] },
            { t: 'callout', kind: 'warn', title: '页面内解释器的边界', text: '它支持变量、控制流、函数、类与继承、`@property`、f-string、列表字典元组、`random` / `math` / `enum`。**不支持** `try/except`、装饰器（除 `@property`）、推导式、`lambda`、生成器，也没有图形界面。遇到不支持的写法，它会明确说明是哪一种不支持，而不是抛一个看不懂的错。' },
          ],
        },
      ],
    },

    /* ==================================================================== */
    {
      id: 'c2',
      n: 2,
      title: '让它出现在桌面上',
      desc: '透明无边框窗口。这一步的坑最多，也最容易劝退——无边框之后拖动、置顶、边界收拢全都要自己写。',
      lessons: [
        {
          id: 'l2-1',
          title: '透明窗口与窗口标志',
          lead: '让窗口"没有边框、背景透明、永远在最前、不在任务栏出现"——四个标志，加上一个必须配合的属性。',
          blocks: [
            { t: 'p', text: '普通窗口有标题栏、有白色背景、会出现在任务栏。桌宠这四样全都不需要。控制它们的是 `setWindowFlags()`。' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
self.setWindowFlags(
    Qt.FramelessWindowHint      # 去掉标题栏和边框
    | Qt.WindowStaysOnTopHint   # 永远浮在其他窗口上面
    | Qt.Tool                   # 不占任务栏、不进 Alt+Tab
)
self.setAttribute(Qt.WA_TranslucentBackground)   # 让背景真的透明
self.setFixedSize(frame_w, frame_h)              # 尺寸固定成单帧大小
` },
            { t: 'callout', kind: 'danger', title: '只设标志是不够的', text: '很多人写完 `FramelessWindowHint` 发现窗口变成**黑色方块**，以为是透明没生效。实际上透明需要两步：标志去掉边框，`WA_TranslucentBackground` 让背景透明，**并且 `paintEvent` 里绝对不能填背景色**。只要你在绘制时铺了一个矩形，透明就白设了。' },
            { t: 'h3', text: '四个标志分别管什么' },
            { t: 'table', head: ['标志', '作用', '不设的后果'], rows: [
              ['`FramelessWindowHint`', '去掉标题栏与边框', '窗口顶部多一条灰条，还有最小化按钮'],
              ['`WindowStaysOnTopHint`', '窗口置顶', '一打开别的程序，桌宠就被压在下面看不见了'],
              ['`Qt.Tool`', '工具窗口', '任务栏多一个图标，Alt+Tab 里也会出现，很出戏'],
              ['`WA_TranslucentBackground`', '背景透明', '桌宠周围是一块不透明的方块'],
            ] },
            { t: 'h3', text: '它们之间的组合关系' },
            { t: 'p', text: '在页面里跑一下这段，理解"标志位"是怎么组合的。`|` 是按位或——每个标志其实是二进制里的一位，或起来就是"同时要这几个"。' },
            { t: 'runner', title: '窗口标志：一个个打开开关', split: true, code: `
# 想象桌宠窗口上有一排开关，每打开一个，窗口就多一种特性。
# 这段代码就是把这排开关一个个打开，看看窗口最后变成什么样。
#
# （说明：Qt 里这些开关其实是"二进制的一位"，可以用 | 连起来写。
#   网页解释器不做位运算，所以这里换成"按顺序一个个加进列表"的写法，
#   效果完全一样，也更容易看懂。）

# 用大写字母命名，是 Python 里的一个习惯：表示"这是个常量，不会中途改"。
FLAGS = ["FramelessWindowHint", "WindowStaysOnTopHint", "Tool"]

# 大括号 {} 表示字典：里面是一对一对的"名字 -> 解释"。
# 每一对的写法是 "名字": "解释"，中间用逗号隔开。
DESC = {
    "FramelessWindowHint": "去掉标题栏和边框",
    "WindowStaysOnTopHint": "永远浮在其他窗口上面",
    "Tool": "不占任务栏、不进 Alt+Tab",
}

# def 是"定义函数"。函数就是一小段可以反复使用的代码，起个名字方便多次调用。
# 括号里的 enabled 是"调用时要传进来的东西"（叫参数）。
# 下面的三引号是文档字符串，用来说明这个函数是干什么的——它不影响运行。
def build_flags(enabled):
    """传入已经打开的开关，返回真正生效的那些"""
    result = []                       # 先准备一个空列表，用来装结果
    for name in FLAGS:                # 把每个开关的名字轮流拿出来
        if name in enabled:           # 问一句：这个名字在 enabled 里吗？
            result.append(name)       # 在的话，就追加到 result 末尾
    return result                     # 把结果交回去

print("逐个加上标志，看组合的变化：")
enabled = []                          # 一开始一个开关都没打开
for name in FLAGS:
    enabled.append(name)              # 打开下一个开关
    active = build_flags(enabled)     # 调用上面那个函数，看现在生效几个
    print()
    print("加上", name, "->", len(active), "个标志生效")   # len 是"数一数有几个"
    for a in active:
        print("   +", a, "：", DESC[a])                     # DESC[a] 是查字典

print()
print("三个都设上之后，窗口才会长成桌宠该有的样子。")
print("注意：透明不是窗口标志，它要单独设置——")
print("  self.setAttribute(Qt.WA_TranslucentBackground)")
print("这是新手最容易漏的一步：只设了标志，窗口会变成一块不透明的黑方块。")
` },
            { t: 'callout', kind: 'pit', title: '踩坑记录：置顶偶尔失效', text: '在某些窗口管理器（尤其是 Linux 的 GNOME）下，`WindowStaysOnTopHint` 会被系统策略压掉。可靠的兜底做法是：加一个定时器，每 2 秒把窗口重新 `raise_()` 一次。这是"脏但有效"的方案，Shimeji 这类老牌桌宠也这么干。' },
          ],
        },
        {
          id: 'l2-2',
          title: '拖动与边界收拢',
          lead: '无边框之后，拖动必须自己实现。这里有一个会让窗口"飞出去"的经典 bug，以及一个防止桌宠永久失联的兜底。',
          blocks: [
            { t: 'p', text: '有标题栏时，拖动由操作系统负责。现在标题栏没了，拖动得自己在三个鼠标事件里实现：按下记住偏移、移动时跟随、松手结束。' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
def mousePressEvent(self, event):
    if event.button() == Qt.LeftButton:
        # 关键：存的是「鼠标全局坐标 - 窗口左上角」的差值
        self._drag_offset = event.globalPosition().toPoint() - self.pos()
        event.accept()

def mouseMoveEvent(self, event):
    if self._drag_offset is None:
        return
    self.move(event.globalPosition().toPoint() - self._drag_offset)
    event.accept()

def mouseReleaseEvent(self, event):
    if self._drag_offset is not None:
        self._drag_offset = None
        self._clamp_to_screen()      # 松手时收拢回屏幕内
        event.accept()
` },
            { t: 'callout', kind: 'danger', title: '那个"窗口飞出去"的 bug', text: '如果你把 `globalPosition()` 换成 `position()`，窗口会以**大约两倍于鼠标的速度**飞出去。原因：`position()` 是相对窗口内部的坐标，而窗口自己也在跟着鼠标移动——两者一叠加，就变成了正反馈。记住一条规则：**凡是移动窗口，一律用全局坐标算差值。**' },
            { t: 'h3', text: '为什么必须做边界收拢' },
            { t: 'p', text: '桌宠可以被拖到屏幕外面。一旦拖出去，它既看不见、也点不到、还占着一个窗口句柄——等于永久失联。`_clamp_to_screen()` 把坐标强行夹回可用区域：' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
def _screen_rect(self):
    """当前所在屏幕的可用区域（已排除任务栏）"""
    screen = self.screen() or QApplication.primaryScreen()
    return screen.availableGeometry()

def _clamp_to_screen(self):
    area = self._screen_rect()
    x = max(area.left(), min(self.x(), area.right() - self.width()))
    y = max(area.top(), min(self.y(), area.bottom() - self.height()))
    self.move(x, y)
` },
            { t: 'p', text: '注意用的是 `availableGeometry()` 而**不是** `geometry()`。前者排除了任务栏，后者是整块屏幕。用错了桌宠会有一部分被任务栏盖住。' },
            { t: 'h3', text: '夹取逻辑长什么样' },
            { t: 'p', text: '边界收拢的核心就是"夹取"（clamp）：把任意数值拉进一个区间。这个操作在整个桌宠项目里会出现很多次——限制位置、限制体力、限制帧号。先在页面里把它练熟：' },
            { t: 'runner', title: '边界夹取：把坐标拉回屏幕内', split: true, code: `
SCREEN_W = 800      # 屏幕可用宽度（像素）
PET_W = 64          # 桌宠自己有多宽
TASKBAR = 40        # 底部任务栏有多高
SCREEN_H = 600      # 屏幕可用高度

# def 是"定义函数"：把一段常用逻辑起个名字，以后反复调用。
# 括号里三个是参数，也就是"调用时要告诉它的信息"。
def clamp(value, low, high):
    """把 value 限制在 low 和 high 之间。

    这个词读作"夹取"，意思是：太小就抬到下限，太大就压到上限。
    桌宠里到处都要用它——限制坐标、限制体力、限制帧号。
    """
    if value < low:          # 如果比下限还小
        return low           # 那就返回下限
    if value > high:         # 如果比上限还大
        return high          # 那就返回上限
    return value             # 不大不小，原样返回

def clamp_to_screen(x, y):
    """把桌宠的坐标拉回屏幕内，返回修正后的 (x, y)"""
    # 为什么要减掉自身宽度？因为窗口的坐标记的是"左上角"。
    # 如果 x 等于屏幕宽度，整个桌宠就都跑到屏幕外面去了。
    max_x = SCREEN_W - PET_W
    # y 还要再减掉任务栏，否则桌宠的下半身会被任务栏盖住。
    max_y = SCREEN_H - TASKBAR - PET_W
    # 这一行同时返回两个值，用逗号隔开就变成一个"元组"（一对数据）。
    return clamp(x, 0, max_x), clamp(y, 0, max_y)

print("把桌宠拖到各种越界位置，看看收拢后的结果：")
# 下面这个循环每次从列表里取出一对数字，分别交给 x 和 y。
# 这种"一次取两个"的写法叫解包，用起来很方便。
for x, y in [(100, 200), (-50, 100), (900, 300), (400, 9999), (790, 560)]:
    nx, ny = clamp_to_screen(x, y)
    # f"..." 叫 f-string：字符串前面加个 f，里面用 {} 就能把变量塞进去。
    print(f"拖到 ({x}, {y})  ->  收拢到 ({nx}, {ny})")

print()
print("最后一次 (790, 560) 是刻意选的：x 只越界一点，")
print("y 越界很多。夹取会各自独立生效，不会互相影响。")
` },
            { t: 'callout', kind: 'tip', title: '多显示器要注意什么', text: '`self.screen()` 返回窗口**当前所在**的那块屏幕。如果用户把桌宠从主屏拖到副屏，这个值会自动变——所以上面那段代码在多屏下天然正确。前提是每次都重新调用 `_screen_rect()`，不要在 `__init__` 里缓存一次就算完。' },
            { t: 'h3', text: '还有一条保命线：托盘图标' },
            { t: 'p', text: '万一桌宠被拖到某个奇怪的位置（比如全屏游戏下面）、或者尺寸被缩成 1 像素看不见了，用户需要一个"能把它找回来"的入口。这就是系统托盘的作用：' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
class TrayController(QObject):
    """托盘图标：桌宠看不见时，仍然有办法操作它"""

    def __init__(self, app, pet):
        super().__init__()
        self.pet = pet
        icon = pet.animator.pixmap() or QPixmap(32, 32)

        self.tray = QSystemTrayIcon(QIcon(icon), self)
        menu = QMenu()
        menu.addAction("显示 / 隐藏").triggered.connect(self._toggle_visible)
        menu.addAction("回到屏幕中央").triggered.connect(self._recenter)
        menu.addSeparator()
        menu.addAction("退出").triggered.connect(app.quit)
        self.tray.setContextMenu(menu)
        self.tray.show()
` },
            { t: 'callout', kind: 'warn', title: '别忘了 setQuitOnLastWindowClosed(False)', text: '桌宠隐藏后，最后一个窗口就关掉了。Qt 默认会在最后一个窗口关闭时退出程序——于是"隐藏"变成了"退出"。必须显式关掉这个行为：`app.setQuitOnLastWindowClosed(False)`。这个坑几乎每个人都会踩一次。' },
          ],
        },
      ],
    },

    /* ==================================================================== */
    {
      id: 'c3',
      n: 3,
      title: '让它动起来',
      desc: '帧动画：一张大图切成一帧一帧，按固定频率推进。听起来简单，但"和真实时间解耦"这件事决定了动画在任何机器上是否一样快。',
      lessons: [
        {
          id: 'l3-1',
          title: '切帧：SpriteSheet',
          lead: '美术给的是几张横排大图，代码要的是"第 n 帧那张小图"。切帧层就干这一件事。',
          blocks: [
            { t: 'p', text: '桌宠的资源目录通常长这样：每个动作一张横排图，帧宽帧高固定。' },
            { t: 'code', lang: 'bash', file: 'resources/', collapse: false, code: `
assets/
  idle.png      # 待机，4 帧横排，每帧 128x128
  walk.png      # 走路，6 帧横排
  drag.png      # 被拖拽，2 帧横排
  fall.png      # 下落，2 帧横排
` },
            { t: 'p', text: '切帧的代码只有几行，但有一个设计决定值得注意：**帧数不要手写死在配置里，而是用图片宽度除以帧宽算出来**。这样美术换图时不用改代码。' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
class SpriteSheet:
    def __init__(self, image_path, frame_w, frame_h):
        self.frame_w = frame_w
        self.frame_h = frame_h
        self._pixmap = QPixmap(str(image_path))

        if self._pixmap.isNull():
            # 缺图不崩：生成一张占位图，方便先把逻辑跑通
            self._pixmap = self._make_placeholder(frame_w * 4, frame_h)

        self.count = max(1, self._pixmap.width() // frame_w)

    def frame(self, index):
        """取第 index 帧；越界自动取模，调用方不必自己防越界"""
        i = index % self.count
        return self._pixmap.copy(
            i * self.frame_w, 0, self.frame_w, self.frame_h
        )
` },
            { t: 'callout', kind: 'tip', title: '两个细节都是刻意的', text: '一是**缺图不崩**：`QPixmap` 加载失败时返回空图，如果不处理，程序会在第一次 `paintEvent` 里崩溃，而且报错信息完全看不出是"图没找到"。二是**越界取模**：调用方传 `index=7` 而只有 4 帧时，自动变成 `3`。这样上层算帧号时不用到处写 `% count`。' },
            { t: 'h3', text: '在页面里练一下切帧' },
            { t: 'p', text: '下面这段模拟了真实的切帧计算：给定帧宽和总宽，算出第 n 帧要从大图的哪个像素位置开始裁。' },
            { t: 'runner', title: '切帧坐标计算', split: true, code: `
# 背景：美术给的是一整张大图，比如"走路"这张图里横着排了 6 个小人。
# 代码要做的，是每次只显示其中一个小人——这叫"切帧"。

FRAME_W = 128       # 每一帧有多宽（像素）
FRAME_H = 128       # 每一帧有多高

# 三个动作的大图。右边用乘法写出总宽度，一眼就能看出有几帧。
# 比如 "walk": 128 * 6 就是"6 个 128 宽的小人横着排"。
sheets = {
    "idle": 128 * 4,    # 4 帧
    "walk": 128 * 6,    # 6 帧
    "drag": 128 * 2,    # 2 帧
}

def frame_count(sheet_width, frame_w):
    """这张大图一共有几帧。

    用的是 // （两个斜杠），这叫整除：除完之后小数点后面直接丢掉。
    128*6 // 128 = 6。如果只用 / 会得到 6.0（带小数），后面算位置就会出错。
    max(1, ...) 是为了兜底：万一图比一帧还窄，也至少算它 1 帧，避免除以 0。
    """
    return max(1, sheet_width // frame_w)

def frame_rect(sheet_width, frame_w, frame_h, index):
    """算出第 index 帧要从大图的哪个位置裁，返回 (x, y, 宽, 高)"""
    total = frame_count(sheet_width, frame_w)
    # % 是"取余数"，这里的作用是"绕回来"：
    # 一共 6 帧，你要第 7 帧，7 % 6 = 1，就自动变成第 1 帧。
    # 这样调用的人随便传多大的数字都不会出错。
    i = index % total
    return (i * frame_w, 0, frame_w, frame_h)

print("每个动作的帧数：")
# .items() 让我们能一次拿到字典里的"名字"和"对应的值"。
# 这里 name 是动作名，w 是大图宽度。
for name, w in sheets.items():
    print(f"  {name:5s} 总宽 {w:5d}  ->  {frame_count(w, FRAME_W)} 帧")

print()
print("walk 动作的前 9 帧裁剪位置（注意第 6 帧绕回了 0）：")
for i in range(9):
    x, y, w, h = frame_rect(sheets["walk"], FRAME_W, FRAME_H, i)
    print(f"  第 {i} 帧 -> x = {x:5d}   (即 {i} % 6 = {i % 6})")
` },
            { t: 'callout', kind: 'warn', title: '为什么不把帧数写进配置', text: '如果你写 `frames = 6`，那么美术把走路图从 6 帧改成 8 帧时，你必须记得同步改代码。忘了改的症状很隐蔽：动画只播前 6 帧，或者每轮多出半帧的错位。让代码从图片本身推导帧数，这类 bug 就再也不会出现。' },
          ],
        },
        {
          id: 'l3-2',
          title: '推帧：让时间决定第几帧',
          lead: '核心问题：怎么保证在 60Hz 屏幕和 144Hz 屏幕上，动画看起来一样快？答案是"不要靠帧数计时，要靠真实时间"。',
          blocks: [
            { t: 'p', text: '最容易写错的一版动画逻辑是这样的：' },
            { t: 'code', lang: 'python', file: '❌ 错误示范', collapse: false, code: `
# 每次 update() 就让帧号 +1
def update(self):
    self.frame_index += 1

# 问题：如果渲染循环在某些机器上跑得更快，动画就会更快。
# 掉帧的时候又会突然变慢。动画速度被绑死在了机器性能上。
` },
            { t: 'p', text: '正确的做法是：**记录已经过去了多少秒，用秒数算出应该是第几帧**。这样无论循环跑多快，画面在第 0.5 秒时永远是同一帧。' },
            { t: 'runner', title: '时间驱动 vs 帧驱动', split: true, code: `
# 这一节要解决一个很实际的问题：
# 同样的代码，为什么在有的电脑上动画快、有的电脑上慢？

FPS = 8          # 我们想要的速度：每秒播放 8 帧
FRAMES = 4       # 这个动画一共 4 张图

def frame_by_time(elapsed, fps, frames):
    """正确做法：看"已经过了多少秒"，再决定该显示第几帧"""
    if fps <= 0:                 # 防止下面除以 0（分母不能是 0）
        return 0
    # elapsed * fps = "到现在为止，按目标速度应该播过多少帧了"。
    # int(...) 是把小数丢掉，因为帧号必须是整数：第 2.7 帧 = 还在第 2 帧。
    # 最后 % frames 是绕回来：播完第 4 帧回到第 1 帧。
    return int(elapsed * fps) % frames

def frame_by_tick(tick_count, frames):
    """错误做法：每次被调用就往前推一帧（速度会被电脑性能带跑）"""
    return tick_count % frames

print("同一个动画，两种算法在「第 N 次刷新」时各自播到哪一帧")
print()
print("假设 60Hz 屏幕（每秒刷新 60 次）：")
for tick in range(6):
    # 60Hz 表示每秒刷新 60 次，所以第 tick 次刷新时，时间过去了 tick/60 秒。
    elapsed = tick / 60.0
    print(f"  刷新 {tick} 次时  elapsed={elapsed:.4f}s  "
          f"时间驱动={frame_by_time(elapsed, FPS, FRAMES)}  "
          f"帧驱动={frame_by_tick(tick, FRAMES)}")

print()
print("假设 144Hz 屏幕（每秒刷新 144 次，游戏显示器常见）：")
for tick in range(6):
    # 144Hz 就是每秒刷新 144 次，两次刷新之间的间隔更短。
    elapsed = tick / 144.0
    print(f"  刷新 {tick} 次时  elapsed={elapsed:.4f}s  "
          f"时间驱动={frame_by_time(elapsed, FPS, FRAMES)}  "
          f"帧驱动={frame_by_tick(tick, FRAMES)}")

print()
print("看出问题了吗：")
print("  时间驱动：两种屏幕在 0.1 秒时都是第 0 帧，在 0.5 秒时都是第 2 帧 -> 一致")
print("  帧驱动  ：144Hz 机器播得快了一倍多 -> 动画速度被显示器决定了")
` },
            { t: 'callout', kind: 'ok', title: '一句话记住', text: '**动画速度只能由 `fps` 参数决定，绝不能由"循环跑了多少次"决定。** 只要你在代码里写了"每次 update 就 frame += 1"，这个动画迟早会在某台机器上快得离谱。' },
            { t: 'h3', text: '三种播放模式' },
            { t: 'p', text: '桌宠的动画不止"循环播放"一种。落地这类动作播完要停住，呼吸感这类要来回播。三种模式覆盖全部需求：' },
            { t: 'runner', title: '三种播放模式', split: true, code: `
def frame_index(elapsed, fps, frames, mode):
    """算出在 elapsed 秒时应该显示第几帧"""
    if fps <= 0:
        return 0
    idx = int(elapsed * fps)

    if mode == "loop":
        # 循环：播完回到第一帧
        return idx % frames

    if mode == "once":
        # 只播一次：播完停在最后一帧
        return min(idx, frames - 1)

    if mode == "pingpong":
        # 来回播：0 1 2 3 2 1 0 1 2 ...（注意首尾不重复）
        period = 2 * frames - 2
        if period <= 0:
            return 0
        k = idx % period
        return k if k < frames else period - k

    return 0

print("4 帧动画，fps=4，三种模式逐帧对比：")
print()
print(" 时间     loop    once    pingpong")
for step in range(16):
    elapsed = step * 0.25
    lo = frame_index(elapsed, 4, 4, "loop")
    on = frame_index(elapsed, 4, 4, "once")
    pp = frame_index(elapsed, 4, 4, "pingpong")
    print(f" {elapsed:5.2f}s   {lo:^6d}  {on:^6d}  {pp:^6d}")

print()
print("pingpong 的周期是 2*4-2 = 6 步：0 1 2 3 2 1 | 0 1 2 3 2 1 ...")
print("用 2*frames 而不是 2*frames-2 的话，首尾两帧会各多停一拍，看起来会卡一下。")
` },
            { t: 'callout', kind: 'pit', title: '这个"卡一下"很难查', text: '`2 * frames - 2` 里的 `-2` 是很多人会漏掉的细节。用 `2 * frames` 时序列变成 `0 1 2 3 3 2 1 0`，端点重复了一帧——肉眼能看出"顿一下"，但很难定位到是周期算错了。记住：**乒乓序列的首尾只出现一次**。' },
            { t: 'h3', text: '完整的 Animator' },
            { t: 'p', text: '把上面的逻辑组装成一个类。注意它的职责边界：**只管"现在是第几帧"，完全不知道窗口在哪、行为是什么。**' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: true, code: `
class Animator(QObject):
    """帧动画播放器

    职责边界：只管"当前是第几帧"，不关心窗口在哪、行为是什么。
    通过 finished 信号把"这段播完了"广播给决策层。
    """

    finished = Signal(str)   # 参数是刚播完的 clip 名

    def __init__(self, clips, parent=None):
        super().__init__(parent)
        self._clips = clips
        self._current = None
        self._frame_index = 0
        self._elapsed = 0.0
        self._direction = 1          # PINGPONG 用

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60fps 的 tick 频率
        self._timer.timeout.connect(self._tick)

    def play(self, name, restart=False):
        """切换到指定动画。同一段正在播且未要求重启时，不做任何事。"""
        clip = self._clips.get(name)
        if clip is None:
            return
        if self._current is clip and not restart:
            return
        self._current = clip
        self._frame_index = 0
        self._elapsed = 0.0
        self._direction = 1
        if not self._timer.isActive():
            self._timer.start()

    def _tick(self):
        clip = self._current
        if clip is None:
            return

        self._elapsed += self._timer.interval() / 1000.0
        frame_duration = 1.0 / clip.fps if clip.fps > 0 else 0.125

        while self._elapsed >= frame_duration:
            self._elapsed -= frame_duration
            self._advance(clip)
` },
            { t: 'callout', kind: 'tip', title: '为什么用 while 而不是 if', text: '如果某一帧卡了 200 毫秒才回来，`_elapsed` 会一次性累积到远超一帧的时长。用 `if` 只会推进一帧，动画就"欠账"了；用 `while` 会把欠下的帧一次性补上，动画依然是匀速的。这是所有固定步长动画的标准写法。' },
          ],
        },
      ],
    },

    /* ==================================================================== */
    {
      id: 'c4',
      n: 4,
      title: '让它有自己的想法',
      desc: '状态机与行为决策。这一章决定桌宠是"会动的图片"还是"有点自己的脾气"。',
      lessons: [
        {
          id: 'l4-1',
          title: '状态机：它现在在干嘛',
          lead: '桌宠的行为可以用四个状态描述完：发呆、走路、被拖、下落。所有"智能感"都来自它们之间的迁移规则。',
          blocks: [
            { t: 'p', text: '先明确一件事：**状态机不是高级技巧，它是把 `if` 写好的一种纪律。** 没有状态机时，你会写出这样的代码：' },
            { t: 'code', lang: 'python', file: '❌ 面条代码', collapse: false, code: `
if self.is_dragging and not self.is_walking and self.energy > 0:
    ...   # 已经数不清有几种情况了
` },
            { t: 'p', text: '问题在于"当前处于什么情况"没有被显式表达出来，全靠一堆布尔变量隐含地表示。状态机做的就是给每种情况起个名字：' },
            { t: 'code', lang: 'python', file: 'state.py', collapse: false, code: `
from enum import Enum

class State(Enum):
    IDLE = 1      # 发呆：原地播放待机动画
    WALK = 2      # 走路：水平移动 + 播放走路动画
    DRAGGED = 3   # 被拖拽：位置跟随鼠标，不自己动
    FALL = 4      # 下落：松手后的过渡状态
` },
            { t: 'h3', text: '迁移规则' },
            { t: 'table', head: ['从', '事件', '到', '动作'], rows: [
              ['任意状态', '按下左键', '`DRAGGED`', '暂停决策定时器，播放拖拽动画'],
              ['`DRAGGED`', '松开左键', '`FALL`', '收拢到屏幕内，播放下落动画'],
              ['`FALL`', '播完落地', '`IDLE`', '随机等待 2~6 秒'],
              ['`IDLE`', '等待结束', '`WALK`', '50% 概率换个方向，随机走 1.5~4.5 秒'],
              ['`WALK`', '走到时长上限', '`IDLE`', '重新随机等待'],
              ['`WALK`', '撞到边界', '`IDLE`', '掉头 + 收拢回屏幕'],
            ] },
            { t: 'p', text: '把它画出来是这样：' },
            { t: 'code', lang: 'text', file: '状态图', collapse: false, code: `
        ┌──────────────────────── 撞墙 ────────────────────────┐
        ↓                                                      │
     ┌──────┐  随机等待结束   ┌──────┐                        │
     │ IDLE │ ─────────────→ │ WALK │ ───────────────────────┘
     └──────┘ ←───────────── └──────┘   走到时长用完
        ↑
        │ 落地（完整版这里接重力）
     ┌──────┐   按下左键
     │ DRAG │ ←──────────── 任意状态
     └──────┘
        │ 松手
        ↓
     ┌──────┐
     │ FALL │
     └──────┘
` },
            { t: 'callout', kind: 'ok', title: '这个设计最值钱的地方', text: '**"随机时长"是让桌宠看起来有想法的最低成本手段。** 如果它每次都是"走 2 秒、停 2 秒"，一分钟内就会被看穿是机器。把每次走和停的时长在区间内随机，行为立刻就有了"它好像在想事情"的错觉。这个效果的成本是——两行代码。' },
            { t: 'h3', text: '把状态机写出来' },
            { t: 'runner', title: '状态机模拟：跑 30 步看它怎么变', split: true, code: `
# 这一节把"桌宠怎么决定自己该干嘛"写成代码。
# 先说明一个词：tick（读作"踢克"）就是"引擎的一小步"，
# 大约每 1/60 秒走一步。桌宠每走一步就问自己一次：现在该干嘛？

class Brain:
    """桌宠的"脑子"：决定下一步做什么。

    它只负责做决定，完全不碰画面——不知道窗口在哪，也不知道图片长什么样。
    这样做的好处是：以后换别的界面库，这个脑子可以原样搬过去。
    """

    # __init__ 是"初始化"，也就是"这只桌宠刚出生时，各项数据定成什么"。
    # 第一个参数 self 表示"这只桌宠自己"，是所有方法的固定写法。
    def __init__(self, screen_width=60):
        self.screen_width = screen_width    # 屏幕有多宽，用来判断有没有撞墙
        self.state = "IDLE"                 # 现在的状态：IDLE = 发呆
        self.facing = 1                     # 朝向：1 表示朝右，-1 表示朝左
        self.x = screen_width // 2          # 位置：先站在屏幕正中间
        self.history = []                   # 用来记录每一次状态变化，方便一会打印
        # 自己写一个"随机数"，是为了让这个示例每次运行的结果都一样，
        # 方便你对照着看。（真实项目直接用 random 模块就行。）
        self.seed = 12345

    def rand(self, lo, hi):
        """自己造一个随机整数，范围在 lo 到 hi 之间（含两端）"""
        # 这几行是固定的数学公式，作用是"把一个数搅乱"。
        # 现在只要知道：同一个种子出发，得到的序列每次都一样。
        self.seed = (self.seed * 1103515245 + 12345) % 2147483648
        ratio = self.seed / 2147483648
        return lo + int(ratio * (hi - lo + 1))

    def to(self, new_state, reason):
        """切换状态，并顺手记一笔日志"""
        self.history.append(f"{self.state} -> {new_state}  ({reason})")
        self.state = new_state

    def tick(self):
        """走一小步：看看现在什么状态，再决定要不要改变"""
        if self.state == "IDLE":
            # 发呆的时候，给自己 25% 的概率决定"走吧"。
            # rand(0, 100) 会得到一个 0~100 的数，小于 25 就相当于 1/4 的机会。
            if self.rand(0, 100) < 25:
                # 再掷一次"硬币"：一半概率转身，免得一直朝同一个方向走。
                if self.rand(0, 1) == 1:
                    self.facing *= -1        # 乘 -1 就是正负号反过来
                self.to("WALK", "发呆够了")

        elif self.state == "WALK":
            self.x += 2 * self.facing        # 朝哪边就加还是减，由 facing 决定
            if self.x <= 0:                  # 撞到左边界了
                self.x = 0                   # 把位置钉住，别跑出屏幕
                self.facing = 1              # 掉头往右
                self.to("IDLE", "撞到左边界，掉头")
            elif self.x >= self.screen_width:  # 撞到右边界了
                self.x = self.screen_width
                self.facing = -1             # 掉头往左
                self.to("IDLE", "撞到右边界，掉头")
            elif self.rand(0, 100) < 20:      # 没撞墙，但走累了
                self.to("IDLE", "走累了")

        return self.state

# 创建一只桌宠（Brain() 就是"用它造一个出来"），然后让它走 30 步。
brain = Brain()
print("步数  状态    位置   朝向")
print("-" * 34)
for t in range(30):
    st = brain.tick()
    # 下面这行是"三元表达式"的写法，读作：如果 facing > 0 就用 "->"，否则用 "<-"。
    arrow = "->" if brain.facing > 0 else "<-"
    print(f"{t:3d}   {st:6s} {brain.x:4d}   {arrow}")

print()
print("状态迁移日志（看看它为什么改变主意）：")
for line in brain.history:
    print("  ", line)
` },
            { t: 'callout', kind: 'tip', title: '为什么决策层要"不碰像素"', text: '`Brain` 只发出三种意图：`move_by(dx)`、`play(name)`、`clamp_requested()`。它不知道窗口在哪、不知道图片什么颜色。好处是当你哪天想把 PySide6 换成别的 GUI 框架时，整个决策层可以**原封不动搬过去**。这在第 6 章的练习里会体现出来——那些练习完全不涉及 GUI，纯粹是决策逻辑。' },
          ],
        },
        {
          id: 'l4-2',
          title: '随机与参数调优',
          lead: '同样一套逻辑，参数不同就是"呆板"和"活泼"的区别。这一节把可调参数集中管理起来，并聊聊怎么调。',
          blocks: [
            { t: 'p', text: '桌宠的手感几乎全在几个数字上。把它们散落在代码各处是灾难——想让它走得快一点，得先在三百行里找到那个 `2.4`。集中到一个 `Config` 里：' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
@dataclass
class PetConfig:
    """可调参数集中放这里——调参是桌宠开发的主要时间开销"""
    walk_speed: float = 2.4          # 像素 / tick
    walk_min_ms: int = 1500          # 一次走路最短持续多久
    walk_max_ms: int = 4500          # 最长
    idle_min_ms: int = 2000          # 一次发呆最短
    idle_max_ms: int = 6000          # 最长
    tick_ms: int = 16                # 决策周期，约 60fps
    frame_w: int = 128
    frame_h: int = 128
    wander_margin: int = 40          # 离屏幕边缘多远就掉头
` },
            { t: 'p', text: '用 `@dataclass` 的好处是：字段声明即文档，而且能一行代码序列化成 JSON，做成玩家可改的配置文件。' },
            { t: 'h3', text: '各个参数怎么影响手感' },
            { t: 'table', head: ['参数', '调大的效果', '建议起点', '典型错误'], rows: [
              ['`walk_speed`', '走得更快、更急躁', '2.4', '超过 6 看起来像在抽搐'],
              ['`walk_min/max_ms`', '一次走得更久，更像在"巡场"', '1500 / 4500', '区间太窄会看出规律'],
              ['`idle_min/max_ms`', '"思考"时间更长，更悠闲', '2000 / 6000', '上下限差不到 500ms 就白设了'],
              ['`wander_margin`', '更早掉头，活动范围更小', '40', '设成 0 会让它贴着屏幕边缘蹭'],
            ] },
            { t: 'callout', kind: 'warn', title: '随机区间的宽度比中心值更重要', text: '把 `idle` 设成 2000/6000（差 4000ms）比设成 4000/4000 好得多。前者看起来像"它有时很快决定、有时想很久"，后者是精确的节拍器。**如果区间太窄，人会立刻察觉规律**——这是"像活的"和"像程序"的分界线。' },
            { t: 'h3', text: '调参练习' },
            { t: 'p', text: '下面这段把参数做成可调的，跑一跑看不同参数的差异。改改数字再运行，感受一下区间宽度对"自然感"的影响。' },
            { t: 'runner', title: '参数如何影响行为', split: true, code: `
import random

# ★ 试着改下面这几个数字，然后点"运行"看结果怎么变。
#   初学的建议：一次只改一个，不然不知道是哪个起了作用。
WALK_SPEED = 2.4     # 每走一步移动几个像素（越大越急躁）
WALK_MIN = 1500      # 一次走路最少持续多少毫秒
WALK_MAX = 4500      # 一次走路最多持续多少毫秒
IDLE_MIN = 2000      # 一次发呆最少多少毫秒
IDLE_MAX = 6000      # 一次发呆最多多少毫秒

def rand_in(lo, hi):
    """在 lo 到 hi 之间随便取一个整数"""
    return lo + int(random.random() * (hi - lo))

def simulate(seed_value, minutes=1):
    """模拟桌宠活动一段时间，统计它有多少时间在走、走了多远

    括号里 minutes=1 的意思是：这个参数可以不传，不传就当 1 分钟。
    这种"带默认值"的参数用起来很方便。
    """
    # random.seed(数字) 表示"把随机数固定下来"。
    # 这样同一个种子每次跑出来的结果都一样，方便你比较不同参数的效果。
    random.seed(seed_value)
    elapsed = 0      # 已经过去多少毫秒
    walked = 0       # 累计走了多少毫秒
    idled = 0        # 累计发呆多少毫秒
    distance = 0     # 累计移动了多少像素
    while elapsed < minutes * 60 * 1000:   # 还没到设定时长就继续
        idle_time = rand_in(IDLE_MIN, IDLE_MAX)
        walk_time = rand_in(WALK_MIN, WALK_MAX)
        # 先发呆一段
        idled += idle_time
        elapsed += idle_time
        # 再走一段
        walked += walk_time
        elapsed += walk_time
        # 走路这段时间一共走了多远。
        # 引擎大约每 16 毫秒走一步，所以"毫秒数 / 16"就是一共走了多少步。
        ticks = walk_time / 16
        distance += ticks * WALK_SPEED

    # 一次 return 可以同时交回三个值
    return idled, walked, distance

print("当前的参数设置：")
print(f"  速度 {WALK_SPEED} 像素/步")
print(f"  走路时长 {WALK_MIN} ~ {WALK_MAX} 毫秒（跨度 {WALK_MAX - WALK_MIN}）")
print(f"  发呆时长 {IDLE_MIN} ~ {IDLE_MAX} 毫秒（跨度 {IDLE_MAX - IDLE_MIN}）")
print()

total_idle = 0
total_walk = 0
total_dist = 0
# 跑 5 次，每次用不同的随机种子，看看结果稳不稳定
for seed_value in range(5):
    i, w, d = simulate(seed_value)      # 三个值分别装进 i、w、d
    total_idle += i
    total_walk += w
    total_dist += d
    ratio = w * 100 / (i + w)           # 走动时间占总时间的百分比
    print(f"  第 {seed_value + 1} 次模拟：发呆 {i / 1000:5.1f} 秒  "
          f"走路 {w / 1000:5.1f} 秒  走动占比 {ratio:4.1f}%")

print()
print(f"5 次平均：走动占比约 {total_walk * 100 / (total_idle + total_walk):.1f}%")
print(f"          累计移动 {total_dist:.0f} 像素")

print()
print("试试看：")
print("  1. 把 IDLE_MAX 改成 2100（区间变窄），再运行")
print("     虽然平均发呆时间差不多，但每次几乎一模一样——")
print("     实测手感会明显变差，因为规律被看穿了。")
print("  2. 把 WALK_SPEED 改成 6.0，看累计移动距离的变化。")
` },
            { t: 'callout', kind: 'tip', title: '调参的正确顺序', text: '先定 `walk_speed`（决定整体气质），再定 `idle` 区间（决定"悠闲感"），最后调 `walk` 区间（决定活跃度）。反过来调会把前面的结论全部推翻。另外每次只改一个参数——同时改三个，你不可能知道是哪个起了作用。' },
          ],
        },
      ],
    },

    /* ==================================================================== */
    {
      id: 'c5',
      n: 5,
      title: '和它互动',
      desc: '鼠标事件、右键菜单、配置持久化、托盘。这些是把"动画演示"变成"真的能用的小工具"的部分。',
      lessons: [
        {
          id: 'l5-1',
          title: '鼠标事件与右键菜单',
          lead: '除了拖动，桌宠还需要"点一下有反应"。Qt 提供了一整套鼠标事件，难点在于想清楚哪个事件该干什么。',
          blocks: [
            { t: 'p', text: 'Qt 的鼠标事件有几个容易混淆的地方，先理清：' },
            { t: 'table', head: ['事件', '什么时候触发', '桌宠里通常用在哪'], rows: [
              ['`mousePressEvent`', '按下', '开始拖动、记录偏移'],
              ['`mouseMoveEvent`', '按住时移动', '跟随鼠标移动窗口'],
              ['`mouseReleaseEvent`', '松开', '结束拖动、收拢到屏幕、进入下落'],
              ['`mouseDoubleClickEvent`', '双击', '摸头 / 跳跃 / 触发表情'],
              ['`contextMenuEvent`', '右键', '弹出菜单（暂停、退出）'],
            ] },
            { t: 'callout', kind: 'warn', title: '双击会先触发两次单击', text: 'Qt 的事件顺序是 `Press → Release → DoubleClick → Release`。如果你在 `mousePressEvent` 里就开始拖动，双击时会先进入拖拽状态。处理办法：双击处理里显式地结束拖拽状态，或者用一个时间差判断这一下到底是单击还是双击。' },
            { t: 'h3', text: '右键菜单' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
def contextMenuEvent(self, event):
    menu = QMenu(self)
    act_pause = QAction("暂停走动", self)
    act_pause.triggered.connect(self._toggle_pause)
    menu.addAction(act_pause)
    menu.addSeparator()
    act_quit = QAction("退出", self)
    act_quit.triggered.connect(QApplication.quit)
    menu.addAction(act_quit)
    menu.exec(event.globalPos())
` },
            { t: 'p', text: '注意 `menu.exec(event.globalPos())` 用的是**全局坐标**。用错成 `event.pos()` 菜单会弹到屏幕左上角——和前面拖动那个坑同源。' },
            { t: 'h3', text: '暂停/继续的状态管理' },
            { t: 'p', text: '"暂停"看起来简单，但要暂停的是**三个**东西：决策定时器、动画定时器、以及可能的物理更新。漏掉任何一个都会出现"暂停了但腿还在动"这种诡异现象。' },
            { t: 'runner', title: '暂停状态怎么管', split: true, code: `
class PausablePet:
    """演示"暂停"到底要管住哪几样东西

    先解释一个词：定时器（timer）就是"每隔一小段时间自动执行一次"的机制。
    桌宠身上通常有三个各管一摊的定时器：
      - 决策定时器：隔一会儿决定一次"现在该不该走"
      - 动画定时器：负责把动画往后推一帧（让图动起来）
      - 渲染定时器：负责把画面重新画一遍

    按"暂停"的时候，必须三个一起停。
    只停其中一两个，就会出现"明明暂停了，腿还在动"这种怪现象。
    """

    # True 和 False 是"真"和"假"，专门用来表示开关状态。
    def __init__(self):
        self.decision_timer_on = True      # 决策定时器开着吗
        self.animation_timer_on = True     # 动画定时器开着吗
        self.render_timer_on = True        # 渲染定时器开着吗
        self.state = "IDLE"                # 当前状态
        self.frame = 0                     # 当前播到第几帧
        self.paused = False                # 记住自己现在是不是暂停中

    def pause(self):
        """暂停：把两个该停的定时器关掉"""
        self.paused = True
        self.decision_timer_on = False
        self.animation_timer_on = False
        # 渲染定时器故意不停：就算暂停了，窗口被别的程序挡住再露出来时
        # 还是得重画一次，否则会留下一块黑。
        print("  [暂停] 决策定时器 = 关, 动画定时器 = 关, 渲染定时器 = 保持开")

    def resume(self):
        """继续：把定时器打开，并且回到一个干净的初始状态"""
        self.paused = False
        self.decision_timer_on = True
        self.animation_timer_on = True
        # 关键：把状态重置回 IDLE。
        # 如果不重置，而暂停前它正在走路，那么一点"继续"它会立刻开始移动，
        # 看起来就像"诈尸"。
        self.state = "IDLE"
        self.frame = 0
        print("  [继续] 决策定时器 = 开, 动画定时器 = 开, 重置到 IDLE 状态")

    def tick(self):
        """走一小步"""
        # 只有动画定时器开着的时候，帧号才往前走。
        # % 4 表示一共 4 帧，数到 3 之后再回到 0。
        if self.animation_timer_on:
            self.frame = (self.frame + 1) % 4
        return self.state, self.frame

    def report(self):
        """把当前各项状态打印出来，方便观察"""
        # 下面几段都是同一个套路：把 True/False 翻译成看得懂的"开"/"关"
        if self.decision_timer_on:
            d = "开"
        else:
            d = "关"
        if self.animation_timer_on:
            a = "开"
        else:
            a = "关"
        if self.render_timer_on:
            r = "开"
        else:
            r = "关"
        print(f"    决策={d} 动画={a} 渲染={r} -> 状态={self.state} 帧={self.frame}")


pet = PausablePet()
print("正常运行时：")
for _ in range(3):
    pet.tick()
pet.report()

print()
pet.pause()
print("暂停后连续 tick 三次（帧号应该纹丝不动）：")
# 这里的下划线 _ 是一个约定：表示"这个值我拿到了，但用不上"。
# 因为下面只关心循环跑几次，不关心循环变量本身。
for _ in range(3):
    pet.tick()
pet.report()

print()
pet.resume()
print("继续后 tick 两次：")
for _ in range(2):
    pet.tick()
pet.report()

print()
print("注意 resume() 里把 state 重置成了 IDLE。")
print("如果不重置，桌宠会从暂停前的状态继续——")
print("假如暂停时正在 WALK，继续后它会立刻开始移动，看起来像诈尸。")
` },
            { t: 'callout', kind: 'pit', title: '"诈尸"是桌面小工具的常见 bug', text: '暂停期间用户可能在拖窗口、切屏幕，恢复时如果直接从旧状态继续，桌宠会突然开始走路或跳到别的位置。养成习惯：**恢复时先回到一个中性的初始状态**（通常是 IDLE），再让状态机自己决定下一步。' },
          ],
        },
        {
          id: 'l5-2',
          title: '配置持久化与托盘',
          lead: '用户改过的参数要能存下来，关掉程序再打开还在。顺便处理"配置被改坏了"这种一定会发生的情况。',
          blocks: [
            { t: 'p', text: '把参数字典序列化成 JSON 存到文件，是最简单也最够用的方案：' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
def save(self, path):
    path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

@classmethod
def load(cls, path):
    if not path.exists():
        cfg = cls()
        cfg.save(path)          # 首次运行：写一份默认配置出来
        return cfg
    try:
        return cls(**json.loads(path.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, TypeError):
        # 配置坏了就用默认值，不能让桌宠起不来
        return cls()
` },
            { t: 'callout', kind: 'danger', title: '这一行 try/except 千万别省', text: '用户手改 JSON 时打个多余的逗号，或者程序在写文件时被强杀，配置就坏了。如果 `load()` 直接抛异常，症状是**桌宠完全打不开**，而且用户根本不会想到是自己三天前改的那个逗号。宁可丢掉配置，也要能启动。' },
            { t: 'h3', text: '合并配置：用户只改了一部分怎么办' },
            { t: 'p', text: '实际项目里会有"默认配置 + 用户覆盖"的需求。用字典合并可以做到：用户文件里写了的字段用用户的，没写的用默认值。' },
            { t: 'runner', title: '默认值 + 用户覆盖的合并逻辑', split: true, code: `
# 场景：程序自带一份"出厂设置"，用户可以在配置文件里只改自己关心的那几项。
# 问题是——用户没写的那几十项怎么办？答案是：全部退回出厂设置。

# 大括号 {} 是字典，里面是"字段名: 值"这样一对一对的数据。
DEFAULTS = {
    "walk_speed": 2.4,        # 走路速度
    "walk_min_ms": 1500,      # 一次走路最短时长（毫秒）
    "walk_max_ms": 4500,      # 一次走路最长时长
    "idle_min_ms": 2000,      # 一次发呆最短时长
    "idle_max_ms": 6000,      # 一次发呆最长时长
    "wander_margin": 40,      # 离屏幕边缘多远就掉头
    "always_on_top": True,    # 是否永远置顶
}

def merge_config(defaults, user):
    """把用户配置合并到默认配置上，返回一份新的完整配置

    规则只有两条：
      - 用户写了的字段，用用户的
      - 用户没写的字段，用默认值
    另外：用户写了一个默认值里没有的字段名，直接忽略。
    （为什么忽略？因为多半是拼错了。后面 check_config 会专门把它报出来。）
    """
    result = {}                       # 先准备一个空字典
    # 注意这里遍历的是 defaults 的字段，而不是 user 的。
    # 这样做的好处很直接：用户多写的那些字段，根本不会被搬进结果里。
    for key in defaults:
        if key in user:               # 用户填了这个字段吗？
            result[key] = user[key]   # 填了就用用户的
        else:
            result[key] = defaults[key]   # 没填就用出厂值
    return result

def check_config(defaults, user):
    """检查用户配置有没有问题，返回一个"问题清单"（列表）"""
    problems = []
    # 第一类问题：写了不存在的字段（八成是拼错了）
    for key in user:
        if key not in defaults:
            problems.append(f"未知字段 {key}（是不是拼错了？）")
    # 第二类问题：数值填成了负数
    for key, value in user.items():
        # isinstance(value, int) 是问"这个值是不是整数"。
        # 再加一句 not isinstance(value, bool)，是因为在 Python 里
        # True/False 也算整数，这里要把它们排除掉。
        if key in defaults and isinstance(value, int) and not isinstance(value, bool):
            if value < 0:
                problems.append(f"{key} = {value} 是负数，不合法")
    # 第三类问题：区间写反了（下限比上限还大，这样的区间是空的）
    if "walk_min_ms" in user and "walk_max_ms" in user:
        if user["walk_min_ms"] > user["walk_max_ms"]:
            problems.append("walk_min_ms 比 walk_max_ms 还大，区间是空的")
    return problems

# ---------- 场景 1：用户只改了一项 ----------
user1 = {"walk_speed": 4.0}                # 只写了速度
merged1 = merge_config(DEFAULTS, user1)
print("场景 1：用户只写了 walk_speed = 4.0")
print("  合并后 walk_speed =", merged1["walk_speed"], "(来自用户)")
print("  合并后 idle_min_ms =", merged1["idle_min_ms"], "(来自默认值)")
# 下面用了一个小技巧：or 的左边如果是空列表（等于假），就显示右边的"无"。
print("  问题：", check_config(DEFAULTS, user1) or "无")

print()
# ---------- 场景 2：用户拼错了字段名，还把区间写反 ----------
user2 = {"walk_spped": 4.0, "walk_min_ms": 5000, "walk_max_ms": 1000}
print("场景 2：用户把 walk_speed 拼成了 walk_spped，还把区间写反了")
merged2 = merge_config(DEFAULTS, user2)
print("  合并后 walk_speed =", merged2["walk_speed"], "(退回默认值)")
print("  合并后 walk_min_ms =", merged2["walk_min_ms"], " walk_max_ms =", merged2["walk_max_ms"])
problems = check_config(DEFAULTS, user2)
print("  问题清单：")
for p in problems:
    print("    -", p)

print()
print("关键点：拼错的字段被静默忽略、退回默认值，程序照样能跑；")
print("但 check_config 会把它报出来，方便在界面上提醒用户。")
` },
            { t: 'callout', kind: 'tip', title: '容错和报错不冲突', text: '`merge_config` 负责**容错**（保证程序能跑），`check_config` 负责**报错**（告诉用户哪里写错了）。这两件事应该分开做：容错保证不崩，报错保证用户知道自己错在哪。只做前者用户会困惑"我改了怎么没效果"，只做后者用户会遇到"改错一个字符程序就打不开"。' },
            { t: 'h3', text: '配置存在哪' },
            { t: 'table', head: ['位置', '路径', '适合'], rows: [
              ['程序目录旁边', '`./pet_config.json`', '绿色免安装版、开发阶段'],
              ['用户目录', '`~/.config/desktoppet/config.json`', '正式发布（不污染安装目录）'],
              ['系统注册表 / 特殊目录', '`QStandardPaths`', '需要跟随系统规范的多平台发布'],
            ] },
            { t: 'p', text: '开发阶段直接用程序目录最方便——改完重启就能看效果，也容易手动编辑。正式发布时再换到用户目录，因为安装目录在 Windows 上默认是只读的。' },
          ],
        },
      ],
    },

    /* ==================================================================== */
    {
      id: 'c6',
      n: 6,
      title: '从骨架到作品',
      desc: '把"能跑"变成"好用"：物理、贴边、点击穿透、多只共存。每一项都不难，但都有具体的坑。',
      lessons: [
        {
          id: 'l6-1',
          title: '物理：重力与抛出',
          lead: '把下落从"瞬间切换状态"改成真正受重力影响，桌宠就有了重量感。顺便实现"甩出去"。',
          blocks: [
            { t: 'p', text: '骨架里的下落是简化版：松手后直接回 IDLE。完整版需要真实的垂直速度积分：' },
            { t: 'code', lang: 'python', file: 'physics.py', collapse: false, code: `
# 每 tick 做三件事：
#   1. 速度被重力加速
#   2. 位置被速度改变
#   3. 检查是否落地

self.vy += GRAVITY              # 重力加速度
self.y += self.vy               # 位置积分

floor = area.bottom() - self.height()
if self.y >= floor:
    self.y = floor
    if abs(self.vy) < BOUNCE_THRESHOLD:
        self.vy = 0             # 速度够小就停下，否则会永远微微弹动
        self.state = State.IDLE
    else:
        self.vy = -self.vy * BOUNCE   # 反弹，每次损失一点能量
` },
            { t: 'callout', kind: 'warn', title: '那个 BOUNCE_THRESHOLD 是必须的', text: '如果没有这个阈值，桌宠落地后会以极小的速度无限反弹——肉眼看到的是"在地上抖个不停"。物理模拟里这类"无限趋近但永不到达"的情况必须显式截断。' },
            { t: 'h3', text: '抛出：把鼠标速度给桌宠' },
            { t: 'p', text: '"甩出去"的手感来自松手瞬间的鼠标速度。做法是记录最近几次拖动的位置和时间，算出速度：' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
# 拖动时记录轨迹（只留最近 5 个采样点）
self._trail.append((time.time(), event.globalPosition().toPoint()))
if len(self._trail) > 5:
    self._trail.pop(0)

# 松手时用最早和最新的采样点算速度
def _release_velocity(self):
    if len(self._trail) < 2:
        return 0.0, 0.0
    t0, p0 = self._trail[0]
    t1, p1 = self._trail[-1]
    dt = t1 - t0
    if dt <= 0:
        return 0.0, 0.0
    return (p1.x() - p0.x()) / dt, (p1.y() - p0.y()) / dt
` },
            { t: 'p', text: '在页面里把重力积分跑一遍，看看不同参数的手感：' },
            { t: 'runner', title: '重力积分与反弹', split: true, code: `
# 这一节让桌宠"有重量"。所谓物理，其实就是三行：
#   1. 速度被重力加快一点
#   2. 位置被速度改变一点
#   3. 看看有没有碰到地面
# 重复这三行，就得到了下落和反弹。

GRAVITY = 0.9           # 每一步给下落速度加多少（越大越"重"）
BOUNCE = 0.55           # 撞地后保留多少速度（越小越"闷"，越大越"弹"）
STOP_THRESHOLD = 1.2    # 速度小到这个程度就当作停下，不再弹
FLOOR = 20              # 地面在哪个位置（y 越大越靠下）

def simulate(initial_vy, label):
    """模拟一次下落过程，把轨迹打印出来

    initial_vy 是初始的竖直速度：0 表示自由落体，
    负数表示一开始是往上抛的（这里的 y 越大越靠下，所以向上是负的）。
    """
    y = 0.0                  # 当前位置
    vy = float(initial_vy)   # 当前竖直速度
    bounce_count = 0         # 弹了几次
    ticks = 0                # 走了多少步
    trace = []               # 记录轨迹，最后打印出来

    while ticks < 200:       # 最多算 200 步，防止万一停不下来
        vy += GRAVITY        # 第 1 步：速度被重力加快
        y += vy              # 第 2 步：位置被速度改变
        ticks += 1

        if y >= FLOOR:       # 第 3 步：碰到地面了吗
            y = FLOOR        # 把位置钉在地面上，别陷进去
            # abs() 是取绝对值。速度很小的话，再弹也弹不起来，
            # 只会一直在原地微微抖动——所以要主动叫停。
            if abs(vy) < STOP_THRESHOLD:
                vy = 0.0
                trace.append((ticks, round(y, 1), 0.0))
                break
            vy = -vy * BOUNCE   # 变号（往上）并且损失一点能量
            bounce_count += 1

        # 下面这行只是"记录哪些步数值得打印"，跟物理无关，可以略过。
        if ticks <= 12 or (ticks % 6 == 0 and bounce_count > 0 and len(trace) < 22):
            trace.append((ticks, round(y, 1), round(vy, 2)))

    print(f"{label}  (初始速度 {initial_vy})")
    print("  步数    高度    速度")
    # trace 里每个元素是三个数，这里一次取出三个，分别装进 t / yv / vv。
    for t, yv, vv in trace[:18]:
        # 用一串 # 号把高度画成柱状图，这样一眼就能看出轨迹。
        bar = " " * int(max(0, yv)) + "#"
        print(f"  {t:4d}  {yv:6.1f}  {vv:6.2f}  {bar}")
    print(f"  -> 共反弹 {bounce_count} 次，{ticks} 步后静止")
    print()

simulate(0, "自由落体")      # 从静止开始往下掉
simulate(-12, "向上抛出")    # 一开始往上抛
` },
            { t: 'callout', kind: 'tip', title: '物理参数怎么调', text: '`GRAVITY` 决定"重量感"：0.5 像气球，0.9 正常，1.5 像石头。`BOUNCE` 决定"弹性"：0.3 沉闷，0.55 有生气，0.8 像皮球。两个一起调很容易调出"月球重力下拍皮球"的诡异效果——建议先把 `BOUNCE` 定在 0.5 左右，只调 `GRAVITY`。' },
          ],
        },
        {
          id: 'l6-2',
          title: '贴边、穿透与多只共存',
          lead: '三个"进阶但常用"的特性，每个都有一个关键 API。',
          blocks: [
            { t: 'h3', text: '一、贴边下滑（像 Shimeji 爬墙）' },
            { t: 'p', text: '状态机里加一个 `CLIMB` 状态，在左右边缘检测到桌宠面朝屏幕外时触发：' },
            { t: 'code', lang: 'python', file: 'climb.py', collapse: false, code: `
# 在 WALK 的移动函数里插入边缘检测
at_left_edge = self.x <= area.left() + 2
at_right_edge = self.x >= area.right() - self.width() - 2

if at_left_edge and self.facing < 0:
    self.brain.to_climb(direction=-1)      # 贴左墙往下滑
elif at_right_edge and self.facing > 0:
    self.brain.to_climb(direction=1)       # 贴右墙往下滑

# CLIMB 状态：只改 y，不改 x
def _climb_tick(self):
    self.y += CLIMB_SPEED
    if self.y >= floor:
        self.y = floor
        self.brain.to_idle()
` },
            { t: 'callout', kind: 'tip', title: 'Climb 让"边界"从限制变成玩法', text: '骨架里撞到边界只是掉头，这有点浪费。加上爬墙之后，屏幕边缘从"走不过去的地方"变成了"可以玩的地方"——桌宠会顺着屏幕边滑下去，这个行为是 Shimeji 最出名的特征之一。实现成本只有几十行。' },
            { t: 'h3', text: '二、点击穿透' },
            { t: 'p', text: '默认情况下，桌宠窗口的**整个矩形**都会拦截鼠标——即使那块区域是透明的。用户点桌面图标时点到桌宠旁边的透明区域，图标就没反应了。' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
# 用图片的 alpha 通道生成遮罩：只有不透明的像素才接收鼠标
def _update_mask(self):
    pixmap = self.animator.pixmap()
    if pixmap is None or pixmap.isNull():
        return
    # mask() 返回非透明区域的 QBitmap
    self.setMask(pixmap.mask())
` },
            { t: 'callout', kind: 'warn', title: 'setMask 有代价', text: '遮罩是按帧变化的，动画每换一帧都要重算一次 mask——这里有性能开销。优化做法是**缓存**：每种帧的 mask 只算一次存起来（一个动作几帧，总共几十个 mask，内存完全可接受）。别在 `paintEvent` 里现算。' },
            { t: 'h3', text: '三、多只桌宠共存' },
            { t: 'p', text: '想要"一群"桌宠，关键是把单只的实例管理抽出来。每只桌宠应该有自己的状态机、自己的随机种子、自己的位置：' },
            { t: 'runner', title: '多只桌宠互不干扰', split: true, code: `
# 想让桌宠各有各的脾气，关键只有一句：每一只都要有自己的数据。
# 如果几只共用同一份"随机数"，它们会几乎同步地走路和停下，
# 看起来像三胞胎齐步走，一眼就假。

# 这里要用到 Python 自带的随机数工具，所以先把它"取出来"备用。
import random

class Pet:
    """一只桌宠。每只都带自己的随机种子，所以行为互不相同。"""

    def __init__(self, name, seed_value, screen_width=50):
        self.name = name
        self.screen_width = screen_width
        self.state = "IDLE"
        self.facing = 1
        # 每只的出生位置也随机一点，别都从中间开始
        self.x = random.randint(0, screen_width)
        self.seed = seed_value        # ★ 每只自己的随机种子，这是关键

    def rand(self, lo, hi):
        """这只桌宠自己的随机数（用自己的种子，所以各不干扰）"""
        self.seed = (self.seed * 1103515245 + 12345) % 2147483648
        return lo + int((self.seed / 2147483648) * (hi - lo + 1))

    def tick(self):
        """走一小步。逻辑和第 4 章那只完全一样。"""
        if self.state == "IDLE" and self.rand(0, 100) < 30:
            self.state = "WALK"
            if self.rand(0, 1) == 1:
                self.facing *= -1
        elif self.state == "WALK":
            self.x += self.facing
            # 撞到边界，或者随机地"走累了"，都回到发呆。
            # 这里的 or 是"三个条件满足任意一个就成立"。
            if self.x <= 0 or self.x >= self.screen_width or self.rand(0, 100) < 25:
                # 把位置夹回屏幕内。max/min 连用就是"夹取"的另一种写法。
                self.x = max(0, min(self.screen_width, self.x))
                self.state = "IDLE"
        return self.x

# 列表里装了三只，每只给不同的种子。
pets = [
    Pet("阿蓝", 111),
    Pet("小绿", 2222),
    Pet("橘子", 33333),
]

print("三只桌宠，各自独立的随机种子 -> 行为不会同步")
print()
# 下面这一小段只是为了把表头排整齐，可以略过不看。
header = "步数"
for p in pets:
    pad = 8 - len(p.name)       # 名字不够 8 个字就补空格
    header += " " * pad + p.name
print(header)
print("-" * 34)

for t in range(14):
    row = ""
    for p in pets:              # 让每只都走一步
        p.tick()
        if p.facing > 0:
            mark = "->"
        else:
            mark = "<-"
        cell = str(p.x) + mark
        pad = 8 - len(cell)
        row += " " * pad + cell
    print(f"{t:4d}  {row}")

print()
print("每只用自己的种子，所以它们的决定互相独立。")
print("如果三只共用一个 random，它们会几乎同步地走路和停下——")
print("看起来就像三胞胎在齐步走，一眼假。")
` },
            { t: 'callout', kind: 'ok', title: '多只共存的三个要点', text: '一是**每只独立的随机源**（共享 random 会导致行为同步）；二是**实例管理**（用一个 `list` 存所有桌宠，统一 tick）；三是**性能**（每只一个窗口，10 只以上要开始考虑合并到同一个窗口里绘制，否则窗口句柄和重绘开销会很可观）。' },
            { t: 'h3', text: '打包发布' },
            { t: 'p', text: '最后一步是让没有 Python 的人也能用。PyInstaller 是最常用的方案：' },
            { t: 'code', lang: 'bash', file: '终端', collapse: false, code: `
pip install pyinstaller

# --add-data 把资源目录一起打进去（Windows 用分号，macOS/Linux 用冒号）
pyinstaller --noconsole --onefile \\
    --add-data "assets;assets" \\
    --name DesktopPet \\
    pet_core.py
` },
            { t: 'callout', kind: 'warn', title: '打包后资源路径会变', text: '打成单文件后，资源会被解压到一个临时目录。代码里用 `Path(__file__).parent` 找资源会**找不到**。正确做法是用 `sys._MEIPASS` 判断是否在打包环境：`base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))`。这个坑几乎每个打包过桌面程序的人都踩过。' },
          ],
        },
      ],
    },

    /* ==================================================================== */
    {
      id: 'c7',
      n: 7,
      title: '把它做得更好',
      desc: '四个会在真实项目里冒出来的问题，以及对应的解决思路。这些是"能跑"和"好用"之间的差距。',
      lessons: [
        {
          id: 'l7-1',
          title: '四个真实问题',
          lead: '动画不够顺、桌宠挡鼠标、不同电脑上大小不一、资源加载慢。这四个问题几乎每个桌宠项目都会遇到。',
          blocks: [
            { t: 'h3', text: '问题一：动画不够顺' },
            { t: 'p', text: '**症状**：动画看起来一顿一顿的，尤其是走路时。' },
            { t: 'p', text: '**排查顺序**：先看帧图本身。如果美术给的是 4 帧走路，那无论代码怎么优化都会顿——4 帧走完一个循环，每帧要显示 250ms，这是"卡"的根本原因。**走路动画至少需要 6~8 帧**，一般要求 8~12 帧。' },
            { t: 'table', head: ['动作', '最低帧数', '舒适帧数'], rows: [
              ['待机（呼吸）', '4', '6'],
              ['走路', '6', '8~12'],
              ['被拖拽', '2', '4'],
              ['下落', '2', '4'],
            ] },
            { t: 'p', text: '如果帧数够了还是顿，再看定时器精度。Qt 的 `QTimer` 默认精度不高，对动画来说要显式提高：' },
            { t: 'code', lang: 'python', file: 'pet_core.py', collapse: false, code: `
self._timer = QTimer(self)
self._timer.setTimerType(Qt.PreciseTimer)   # 用高精度定时器
self._timer.setInterval(16)                  # 约 60fps
` },
            { t: 'callout', kind: 'tip', title: '别追求 16ms 的定时器', text: '很多教程说"设成 16ms 就是 60fps"。实际上系统定时器做不到这么精确，而且渲染本身也要时间。更稳的思路是：**决策定时器用 16ms，动画帧号按真实时间算**（第 3 章讲过）。这样即使定时器抖动，动画速度依然准确。' },

            { t: 'h3', text: '问题二：桌宠挡住了鼠标' },
            { t: 'p', text: '**症状**：桌宠明明只占了屏幕一小块，但它周围一片区域都点不了图标。' },
            { t: 'p', text: '**原因**：窗口是矩形的，透明区域也会拦截鼠标。**解决**：`setMask()` 用图片的 alpha 通道做遮罩（第 6 章讲过）。如果用了 `setMask` 还是有穿透问题，检查是不是在动画换帧时忘了更新遮罩。' },

            { t: 'h3', text: '问题三：不同电脑上大小不一' },
            { t: 'p', text: '**症状**：在自己电脑上大小正常，在 4K 屏或笔记本上桌宠要么小得看不清，要么大得占半个屏幕。' },
            { t: 'p', text: '**原因**：高 DPI 缩放。系统会把界面按 150% 或 200% 放大，如果代码里的尺寸是写死的像素值，就会被一起放大。' },
            { t: 'code', lang: 'python', file: 'main.py', collapse: false, code: `
# 在创建 QApplication 之前设置（Qt6 默认已启用高DPI，这里显式声明意图）
QApplication.setHighDpiScaleFactorRoundingPolicy(
    Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
)

app = QApplication(sys.argv)

# 需要显式缩放的地方，用 devicePixelRatio 换算
ratio = app.primaryScreen().devicePixelRatio()
logical_size = int(128 / ratio) if ratio > 1 else 128
` },
            { t: 'callout', kind: 'warn', title: '高 DPI 没有"一次搞定"的答案', text: '不同 Qt 版本、不同平台的行为一直在变。务实做法是：**先让它在 100% 缩放下正确，然后在 150% 和 200% 下各测一遍，只修实际出问题的地方。** 不要为了理论上正确去写一堆换算代码——那些代码本身很容易引入新 bug。' },

            { t: 'h3', text: '问题四：资源加载慢、启动卡' },
            { t: 'p', text: '**症状**：双击图标后要等一两秒桌宠才出现。' },
            { t: 'p', text: '**原因**：启动时一次性加载了所有动作的所有帧。' },
            { t: 'p', text: '**解决**：**懒加载**。只加载当前需要的动作，其余在后台线程慢慢加。桌宠启动时只用得到 `idle`，其他动作等真正用到时再读——用户根本不会察觉。' },
            { t: 'runner', title: '懒加载 vs 全量加载', split: true, code: `
# 这一节解决一个很实际的问题：双击图标之后，为什么要干等一两秒？
#
# "懒加载"的意思就是：不着急用的东西，等真要用到的时候再去读。
# 下面用"每个动作有几帧、每帧要花多少时间"来模拟一下两种做法的差别。

# 字典：动作名 -> 这个动作有几帧
ASSETS = {
    "idle":  4,      # 待机
    "walk":  6,      # 走路
    "drag":  2,      # 被拖拽
    "fall":  2,      # 下落
    "climb": 8,      # 爬墙
    "sit":   5,      # 坐下
    "sleep": 6,      # 睡觉
}

LOAD_COST_PER_FRAME = 12   # 读一帧大概花多少毫秒（这是模拟值）

def total_cost(names):
    """算一算：加载 names 里这些动作，一共要花多少毫秒"""
    total = 0
    for n in names:                                  # 一个个动作地累加
        total += ASSETS[n] * LOAD_COST_PER_FRAME     # 帧数 × 每帧耗时
    return total

print("方案一：全量加载（启动时把所有动作都读进来）")
# ASSETS.keys() 是字典里所有的"名字"，list(...) 把它们装成一个列表。
all_names = list(ASSETS.keys())
# ", ".join(...) 的作用是：把列表里的东西用逗号连成一个字符串，方便打印。
print("  加载动作：", ", ".join(all_names))
print(f"  启动耗时：{total_cost(all_names)} 毫秒  <- 用户点完图标要干等这么久")
print()

print("方案二：懒加载（按需加载，启动时只读 idle）")
print(f"  启动加载：idle  ->  {total_cost(['idle'])} 毫秒")
print("  用户几乎感觉不到")
print()

print("之后每个动作第一次被用到时才去加载：")
loaded = ["idle"]
accumulated = total_cost(loaded)
for name in ["walk", "drag", "fall", "climb", "sit", "sleep"]:
    cost = ASSETS[name] * LOAD_COST_PER_FRAME
    accumulated += cost
    print(f"  第一次进入 {name:6s} 状态 +{cost:3d} 毫秒（这时已经过去很久了，察觉不到）")

print()
print(f"两种方案的总加载量完全相同（{accumulated} 毫秒），")
print("差别只在：这笔开销发生在什么时候。")
print("启动时的那 400 毫秒，用户会盯着屏幕看；")
print("运行中的那 400 毫秒分散在几分钟里，没人会察觉。")
` },
            { t: 'callout', kind: 'ok', title: '懒加载的通用原则', text: '**把开销从"用户等待"的时刻，挪到"用户不等待"的时刻。** 这个思路适用于所有桌面程序：启动时只加载首屏必需的东西，其余按需加载或在空闲时预热。桌宠的天然优势是——用户不会盯着它 100 毫秒。' },
          ],
        },
        {
          id: 'l7-2',
          title: '继续往前：还可以做什么',
          lead: '如果你已经做完了一只桌宠，这里是一些值得一试的方向，按实现难度排序。',
          blocks: [
            { t: 'p', text: '桌宠这个题材的好处是上限很高——它足够小，小到你能完全掌控；又足够开放，开放到可以一直加东西。下面按"性价比"排序。' },
            { t: 'grid', cols: 'two', items: [
              { icon: '🖱️', title: '交互动作', text: '摸头（单击有反应）、喂食（拖东西给它）、双击跳跃。每个动作加一段动画 + 一个状态迁移，成本很低但效果明显。' },
              { icon: '💬', title: '说话气泡', text: '定时或随机弹一个气泡说句话。用一个无边框的透明窗口叠在桌宠上方即可，注意要跟着桌宠移动。' },
              { icon: '🕐', title: '跟随时间变化', text: '晚上会打哈欠、周末更活跃、整点报时。让桌宠和真实世界产生联系，是"有生命感"的关键一步。' },
              { icon: '📊', title: '系统状态联动', text: 'CPU 高的时候它开始喘气、内存不足时它变红。用 psutil 读系统状态，把数值映射到行为上。' },
              { icon: '🎮', title: '行为脚本化', text: '把行为规则写成外部 JSON，让不懂代码的人也能改。这是从"程序"走向"平台"的一步，但要先设计好脚本格式。' },
              { icon: '🎨', title: '换肤系统', text: '把资源目录做成可替换的皮肤包。用户放一个文件夹进去就能换一只新的桌宠——这是让作品被传播的最有效手段。' },
            ] },
            { t: 'h3', text: '技术上的坑，越早知道越好' },
            { t: 'ul', items: [
              '**别在 `paintEvent` 里做计算。** 它每秒被调用几十次，里面放任何稍微重的逻辑都会导致掉帧。提前算好，绘制时只做 `drawPixmap`。',
              '**状态机要能处理"意外输入"。** 比如桌宠正在下落时用户又按下了鼠标——必须能从 `FALL` 直接转到 `DRAGGED`。每加一个状态，都要问"如果这时候用户拖它会怎样"。',
              '**给所有定时器留一个统一的开关。** 数据要能"暂停全局"，比一个一个停可靠得多。',
              '**日志比调试器好用。** 桌宠是长时间运行的程序，问题往往几十秒后才出现。把状态迁移打到日志里，比反复断点高效得多。',
            ] },
            { t: 'callout', kind: 'tip', title: '一个判断"该不该加这个功能"的标准', text: '问自己：**这个功能会让桌宠看起来更有生命，还是只是更复杂？** "跟随时间打哈欠"是前者——它让桌宠和世界产生联系。"支持 20 种动作"往往是后者——用户看不出区别，但你的代码复杂度翻倍了。' },
            { t: 'h3', text: '回顾：你一共写了多少行' },
            { t: 'table', head: ['部分', '大约行数', '说明'], rows: [
              ['透明窗口 + 鼠标交互 + 托盘', '约 200 行', '第 2、5 章'],
              ['切帧 + 动画播放器', '约 150 行', '第 3 章'],
              ['状态机 + 行为决策', '约 150 行', '第 4 章'],
              ['配置读写', '约 40 行', '第 5 章'],
              ['**合计（像样可用档）**', '**约 550 行**', '含注释约 800 行'],
              ['+ 物理与抛出', '+100 行', '第 6 章'],
              ['+ 贴边爬墙', '+120 行', '第 6 章'],
              ['+ 点击穿透', '+80 行', '第 6 章'],
              ['+ 多只共存', '+150 行', '第 6 章'],
            ] },
            { t: 'p', text: '这就是全部了。桌宠不需要任何高深技术——它需要的是把**透明窗口、帧动画、状态机**这三件小事都做对，然后耐心地调参数。' },
            { t: 'callout', kind: 'ok', title: '最后一句实话', text: '真正花时间的从来不是代码。一套 idle/walk/drag/fall 动作大约 14 帧，如果要 4 个方向就是 56 张手绘图——这占总工作量的六成以上。**先用色块把行为调舒服，再换美术资源**，是这个项目里最重要的一个决策。' },
          ],
        },
      ],
    },

  ],
};
