/* ============================================================================
 * exercises.js —— 练习题与自动判题用例
 * ----------------------------------------------------------------------------
 * 判题方式：把你写的代码和下面的 tests 拼接成一段完整程序一起执行，
 * 逐项调用你的函数并比对返回值。所以 starter 里必须保留题目要求的函数名。
 *
 * tests 里每一项：
 *   name    给学员看的检查项名称
 *   call    调用表达式（可以用多个参数、字面量）
 *   expect  期望的 Python 表达式（会被求值后与结果比对）
 *
 * ⚠ 所有 call / expect 都必须是教学解释器能执行的语法。
 * ==========================================================================*/

window.EXERCISES = [

  /* ====================================================================== */
  /* 第 1 章：概念                                                          */
  /* ====================================================================== */
  {
    id: 'e1-1',
    chapter: 'c1',
    title: '把行为拆成状态名字',
    brief: '给状态起名字，是写行为逻辑的第一步。',
    blocks: [
      { t: 'p', text: '桌宠的每个时刻都应该属于一个明确的状态。写一个函数，把「是否被拖拽」「是否撞到边界」「走动时长是否用完」这三个信号翻译成下一步的状态名。' },
      { t: 'p', text: '规则：' },
      { t: 'ul', items: [
        '正在被拖拽 → 返回 `"DRAGGED"`',
        '没被拖拽但撞到边界 → 返回 `"IDLE"`（撞墙后先发会儿呆）',
        '边走边到时间了 → 返回 `"IDLE"`',
        '其他情况保持不变，返回传进来的当前状态',
      ] },
    ],
    hints: [
      { title: '判断顺序', text: '拖拽的优先级最高——不管其他信号是什么，只要用户正按着鼠标，状态就必须是 `DRAGGED`。所以它应该排在最前面。' },
      { title: '三个信号的关系', text: '撞边界和时长用完都只在「正在走路」时才有意义，但按上面的规则直接判断也可以——写出来的行为是一样的。' },
    ],
    starter: `
def next_state(current, dragging, hit_edge, walk_timeout):
    """根据信号决定下一步的状态名

    current      当前状态名，如 "IDLE" / "WALK"
    dragging     是否正在被拖拽
    hit_edge     是否撞到了屏幕边界
    walk_timeout 走动时长是否用完
    """
    # 在这里写你的代码
    return current
`,
    solution: `
def next_state(current, dragging, hit_edge, walk_timeout):
    if dragging:
        return "DRAGGED"
    if hit_edge:
        return "IDLE"
    if walk_timeout:
        return "IDLE"
    return current
`,
    tests: [
      { name: '拖拽优先级最高', call: 'next_state("WALK", True, False, False)', expect: '"DRAGGED"' },
      { name: '拖拽时忽略撞墙', call: 'next_state("WALK", True, True, True)', expect: '"DRAGGED"' },
      { name: '撞到边界回到发呆', call: 'next_state("WALK", False, True, False)', expect: '"IDLE"' },
      { name: '走累了回到发呆', call: 'next_state("WALK", False, False, True)', expect: '"IDLE"' },
      { name: '没有信号时保持原状', call: 'next_state("WALK", False, False, False)', expect: '"WALK"' },
      { name: '发呆时没信号也保持发呆', call: 'next_state("IDLE", False, False, False)', expect: '"IDLE"' },
    ],
  },

  {
    id: 'e1-2',
    chapter: 'c1',
    title: '估算工作量的行数账',
    brief: '把「要做多少事」变成可计算的数字。',
    blocks: [
      { t: 'p', text: '写一个函数统计一套桌宠动画一共有多少帧。给它一个字典（动作名 → 帧数）和一个动作名列表，返回这些动作的帧数总和。' },
      { t: 'p', text: '例如 `{"idle": 4, "walk": 6}` 和 `["idle", "walk"]` 应该返回 `10`。' },
    ],
    hints: [
      { title: '遍历列表累加', text: '用一个变量从 0 开始，`for` 循环遍历动作名列表，每次把 `frames[name]` 加进去。' },
      { title: '不存在的动作怎么办', text: '用 `if name in frames` 先判断一下。如果字典里没有这个动作，就跳过它——不要让它报错。' },
    ],
    starter: `
def total_frames(frames, names):
    """统计 names 里这些动作的帧数总和

    frames  字典，形如 {"idle": 4, "walk": 6}
    names   动作名列表，形如 ["idle", "walk"]
    """
    # 在这里写你的代码
    return 0
`,
    solution: `
def total_frames(frames, names):
    total = 0
    for name in names:
        if name in frames:
            total += frames[name]
    return total
`,
    tests: [
      { name: '两个动作相加', call: 'total_frames({"idle": 4, "walk": 6}, ["idle", "walk"])', expect: '10' },
      { name: '单个动作', call: 'total_frames({"idle": 4, "walk": 6}, ["walk"])', expect: '6' },
      { name: '空列表返回 0', call: 'total_frames({"idle": 4}, [])', expect: '0' },
      { name: '重复动作要重复计算', call: 'total_frames({"idle": 4}, ["idle", "idle"])', expect: '8' },
      { name: '跳过不存在的动作', call: 'total_frames({"idle": 4}, ["idle", "fly"])', expect: '4' },
      { name: '四个动作', call: 'total_frames({"idle": 4, "walk": 6, "drag": 2, "fall": 2}, ["idle", "walk", "drag", "fall"])', expect: '14' },
    ],
  },

  /* ====================================================================== */
  /* 第 2 章：窗口与边界                                                    */
  /* ====================================================================== */
  {
    id: 'e2-1',
    chapter: 'c2',
    title: '实现 clamp 夹取函数',
    brief: '桌宠里最常用的工具函数，先把它写对。',
    blocks: [
      { t: 'p', text: '实现 `clamp(value, low, high)`：把 `value` 限制在 `[low, high]` 区间内。小于 `low` 就返回 `low`，大于 `high` 就返回 `high`，否则原样返回。' },
      { t: 'p', text: '这个函数在桌宠里到处都要用：限制坐标、限制体力值、限制帧号、限制透明度。' },
    ],
    hints: [
      { title: '直接翻译规则', text: '用两个 `if`：一个判断小于下界，一个判断大于上界。都不满足就 `return value`。' },
      { title: '顺序有讲究吗', text: '没有。但注意 `low > high` 这种非法输入不用特殊处理——真实项目里由调用方保证。' },
    ],
    starter: `
def clamp(value, low, high):
    """把 value 夹进 [low, high] 区间"""
    # 在这里写你的代码
    return value
`,
    solution: `
def clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return high
    return value
`,
    tests: [
      { name: '区间内原样返回', call: 'clamp(5, 0, 10)', expect: '5' },
      { name: '小于下界取下界', call: 'clamp(-3, 0, 10)', expect: '0' },
      { name: '大于上界取上界', call: 'clamp(99, 0, 10)', expect: '10' },
      { name: '正好等于下界', call: 'clamp(0, 0, 10)', expect: '0' },
      { name: '正好等于上界', call: 'clamp(10, 0, 10)', expect: '10' },
      { name: '负区间也能用', call: 'clamp(-5, -10, -1)', expect: '-5' },
      { name: '浮点数', call: 'clamp(2.5, 3.0, 8.0)', expect: '3.0' },
    ],
  },

  {
    id: 'e2-2',
    chapter: 'c2',
    title: '把桌宠拉回屏幕内',
    brief: '防止桌宠被拖出屏幕后永久失联。',
    blocks: [
      { t: 'p', text: '实现 `clamp_to_screen(x, y, screen_w, screen_h, pet_w, pet_h, taskbar)`，返回收拢后的 `(x, y)` 元组。' },
      { t: 'p', text: '规则：' },
      { t: 'ul', items: [
        '`x` 的范围是 `0` 到 `screen_w - pet_w`（右下角要减掉自身尺寸，否则桌宠会露出一半在屏幕外）',
        '`y` 的范围是 `0` 到 `screen_h - taskbar - pet_h`（还要减掉任务栏高度）',
      ] },
      { t: 'callout', kind: 'tip', text: '可以直接用你上一题写的 `clamp`。在 Python 里，函数定义在前面的可以被后面的调用——把 `clamp` 也写在这个文件里就行。' },
    ],
    hints: [
      { title: '为什么减自身尺寸', text: '窗口的坐标是左上角。如果 `x` 等于屏幕宽度，整个窗口就都在屏幕外面了。所以最大 `x` 是 `屏幕宽 - 桌宠宽`。' },
      { title: '返回元组', text: '`return x, y` 就是返回一个元组。判题时用的 `==` 能正确比较元组。' },
    ],
    starter: `
def clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return high
    return value


def clamp_to_screen(x, y, screen_w, screen_h, pet_w, pet_h, taskbar):
    """把桌宠坐标收拢回屏幕内，返回 (x, y)"""
    # 在这里写你的代码
    return x, y
`,
    solution: `
def clamp(value, low, high):
    if value < low:
        return low
    if value > high:
        return high
    return value


def clamp_to_screen(x, y, screen_w, screen_h, pet_w, pet_h, taskbar):
    max_x = screen_w - pet_w
    max_y = screen_h - taskbar - pet_h
    return clamp(x, 0, max_x), clamp(y, 0, max_y)
`,
    tests: [
      { name: '完全在屏幕内不动', call: 'clamp_to_screen(100, 200, 800, 600, 64, 64, 40)', expect: '(100, 200)' },
      { name: '左边越界拉回 0', call: 'clamp_to_screen(-50, 200, 800, 600, 64, 64, 40)', expect: '(0, 200)' },
      { name: '右边越界拉回右上角', call: 'clamp_to_screen(900, 200, 800, 600, 64, 64, 40)', expect: '(736, 200)' },
      { name: '下边越界要减任务栏', call: 'clamp_to_screen(100, 9999, 800, 600, 64, 64, 40)', expect: '(100, 496)' },
      { name: '上边越界拉回 0', call: 'clamp_to_screen(100, -80, 800, 600, 64, 64, 40)', expect: '(100, 0)' },
      { name: '右下角同时越界', call: 'clamp_to_screen(2000, 2000, 800, 600, 64, 64, 40)', expect: '(736, 496)' },
      { name: '没有任务栏时', call: 'clamp_to_screen(100, 9999, 800, 600, 64, 64, 0)', expect: '(100, 536)' },
    ],
  },

  {
    id: 'e2-3',
    chapter: 'c2',
    title: '拖动偏移量：别让窗口飞出去',
    brief: '用真实的数字体验一下为什么必须用全局坐标。',
    blocks: [
      { t: 'p', text: '拖动窗口时，按下瞬间要记住「鼠标在窗口内的哪一点」，之后每次移动都用这个偏移量算出新位置。' },
      { t: 'p', text: '实现三个函数：' },
      { t: 'ul', items: [
        '`press_offset(mouse_x, mouse_y, win_x, win_y)` → 返回偏移量 `(dx, dy)`',
        '`drag_move(mouse_x, mouse_y, dx, dy)` → 返回窗口新位置 `(x, y)`',
      ] },
      { t: 'p', text: '其中所有坐标都是**屏幕全局坐标**。' },
      { t: 'callout', kind: 'warn', title: '为什么这里值得专门练一题', text: '如果按下时用的是「鼠标在窗口内的坐标」（也就是 `mouse - win`），移动时却用「鼠标全局坐标」直接当窗口位置，窗口就会以两倍速度飞出去。把两个坐标系分清楚，这个 bug 就永远不会出现。' },
    ],
    hints: [
      { title: '偏移量的含义', text: '`press_offset` 返回的是「鼠标位置 - 窗口左上角」。这个差值是固定的——只要用户没松手，鼠标和窗口的相对位置就不该变。' },
      { title: '反推窗口位置', text: '`drag_move` 就是逆向运算：窗口新位置 = 鼠标新位置 - 偏移量。' },
    ],
    starter: `
def press_offset(mouse_x, mouse_y, win_x, win_y):
    """按下瞬间记录：鼠标相对于窗口左上角的偏移"""
    # 在这里写你的代码
    return 0, 0


def drag_move(mouse_x, mouse_y, dx, dy):
    """拖动时算窗口应该在哪"""
    # 在这里写你的代码
    return mouse_x, mouse_y
`,
    solution: `
def press_offset(mouse_x, mouse_y, win_x, win_y):
    return mouse_x - win_x, mouse_y - win_y


def drag_move(mouse_x, mouse_y, dx, dy):
    return mouse_x - dx, mouse_y - dy
`,
    tests: [
      { name: '偏移量计算', call: 'press_offset(500, 300, 400, 250)', expect: '(100, 50)' },
      { name: '偏移量为零的情况', call: 'press_offset(10, 20, 10, 20)', expect: '(0, 0)' },
      { name: '鼠标在窗口左上方（负偏移）', call: 'press_offset(100, 100, 150, 180)', expect: '(-50, -80)' },
      { name: '拖动时窗口跟随', call: 'drag_move(600, 400, 100, 50)', expect: '(500, 350)' },
      { name: '鼠标没动窗口也不动', call: 'drag_move(500, 300, 100, 50)', expect: '(400, 250)' },
      {
        name: '完整一轮：按下再移动，相对位置不变',
        call: 'drag_move(700, 500, press_offset(500, 300, 400, 250)[0], press_offset(500, 300, 400, 250)[1])',
        expect: '(600, 450)',
      },
    ],
  },

  /* ====================================================================== */
  /* 第 3 章：帧动画                                                        */
  /* ====================================================================== */
  {
    id: 'e3-1',
    chapter: 'c3',
    title: '从图片宽度算出帧数',
    brief: '别把帧数写死在代码里。',
    blocks: [
      { t: 'p', text: '实现 `frame_count(sheet_width, frame_w)`：用整除算出这张横排图有几帧。至少要返回 1（防止算出 0 帧导致后面除零）。' },
      { t: 'p', text: '再实现 `frame_rect(sheet_width, frame_w, frame_h, index)`，返回第 `index` 帧的裁剪矩形 `(x, y, w, h)`。索引越界时要自动绕回（取模）。' },
    ],
    hints: [
      { title: '整除', text: '在 Python 里 `//` 是整除，会向下取整。`128 * 6 // 128` 等于 `6`。' },
      { title: '越界绕回', text: '`index % count`。比如 6 帧的图传 `index=7`，`7 % 6` 等于 `1`。即使传负数也能绕回正确位置。' },
    ],
    starter: `
def frame_count(sheet_width, frame_w):
    """算出横排图有几帧，至少为 1"""
    # 在这里写你的代码
    return 1


def frame_rect(sheet_width, frame_w, frame_h, index):
    """返回第 index 帧的裁剪矩形 (x, y, w, h)，越界自动绕回"""
    # 在这里写你的代码
    return 0, 0, frame_w, frame_h
`,
    solution: `
def frame_count(sheet_width, frame_w):
    return max(1, sheet_width // frame_w)


def frame_rect(sheet_width, frame_w, frame_h, index):
    total = frame_count(sheet_width, frame_w)
    i = index % total
    return i * frame_w, 0, frame_w, frame_h
`,
    tests: [
      { name: '4 帧的图', call: 'frame_count(512, 128)', expect: '4' },
      { name: '6 帧的图', call: 'frame_count(768, 128)', expect: '6' },
      { name: '宽度不够一帧时返回 1', call: 'frame_count(50, 128)', expect: '1' },
      { name: '正好一帧', call: 'frame_count(128, 128)', expect: '1' },
      { name: '第 0 帧的矩形', call: 'frame_rect(512, 128, 128, 0)', expect: '(0, 0, 128, 128)' },
      { name: '第 2 帧的矩形', call: 'frame_rect(512, 128, 128, 2)', expect: '(256, 0, 128, 128)' },
      { name: '最后一帧', call: 'frame_rect(512, 128, 128, 3)', expect: '(384, 0, 128, 128)' },
      { name: '越界绕回第 0 帧', call: 'frame_rect(512, 128, 128, 4)', expect: '(0, 0, 128, 128)' },
      { name: '越界绕回第 1 帧', call: 'frame_rect(512, 128, 128, 5)', expect: '(128, 0, 128, 128)' },
      { name: '帧高不影响 x', call: 'frame_rect(512, 128, 64, 1)', expect: '(128, 0, 128, 64)' },
    ],
  },

  {
    id: 'e3-2',
    chapter: 'c3',
    title: '按真实时间算帧号',
    brief: '动画速度不能取决于机器性能。',
    blocks: [
      { t: 'p', text: '实现 `frame_by_time(elapsed, fps, frames)`：给定已经过去的秒数，算出当前应该显示第几帧（循环播放）。' },
      { t: 'p', text: '`fps <= 0` 时返回 `0`，别让除法出问题。' },
      { t: 'callout', kind: 'warn', text: '如果这里算错了，症状是「在不同电脑上动画速度不一样」——一台快一台慢。这是所有固定帧率动画的经典 bug。' },
    ],
    hints: [
      { title: '三步', text: '第一步：`elapsed * fps` 得到「已经过去了多少帧的时间」。第二步：`int()` 取整得到帧号。第三步：`% frames` 绕回循环。' },
      { title: '为什么要取整', text: '`elapsed * fps` 会得到小数，比如 2.7。帧号只能是整数，所以用 `int()` 向下取整得到 2——意思是「第 2 帧还没播完」。' },
    ],
    starter: `
def frame_by_time(elapsed, fps, frames):
    """按真实时间算帧号（循环播放）"""
    # 在这里写你的代码
    return 0
`,
    solution: `
def frame_by_time(elapsed, fps, frames):
    if fps <= 0:
        return 0
    return int(elapsed * fps) % frames
`,
    tests: [
      { name: '起点是第 0 帧', call: 'frame_by_time(0, 8, 4)', expect: '0' },
      { name: '0.1 秒（8fps 时不足一帧）', call: 'frame_by_time(0.1, 8, 4)', expect: '0' },
      { name: '0.125 秒正好一帧', call: 'frame_by_time(0.125, 8, 4)', expect: '1' },
      { name: '0.25 秒是第 2 帧', call: 'frame_by_time(0.25, 8, 4)', expect: '2' },
      { name: '0.5 秒绕回第 0 帧', call: 'frame_by_time(0.5, 8, 4)', expect: '0' },
      { name: 'fps 为 0 时返回 0', call: 'frame_by_time(1.0, 0, 4)', expect: '0' },
      { name: '10fps 两帧的图', call: 'frame_by_time(0.35, 10, 2)', expect: '1' },
      { name: '高帧率也不出错', call: 'frame_by_time(1.0, 1000, 8)', expect: '0' },
    ],
  },

  {
    id: 'e3-3',
    chapter: 'c3',
    title: '三种播放模式',
    brief: 'loop / once / pingpong，注意乒乓模式的周期。',
    blocks: [
      { t: 'p', text: '实现 `frame_index(elapsed, fps, frames, mode)`，支持三种模式：' },
      { t: 'ul', items: [
        '`"loop"`：循环播放，播完回到第 0 帧',
        '`"once"`：只播一次，播完停在最后一帧',
        '`"pingpong"`：来回播放，周期是 `2 * frames - 2`',
      ] },
      { t: 'callout', kind: 'pit', title: '最容易错的一处', text: 'pingpong 的周期**不是** `2 * frames`，而是 `2 * frames - 2`。因为首帧和末帧在来回的过程中各只出现一次。用错的话动画会在端点停两拍，看起来"顿一下"——这个 bug 很难查，因为逻辑看起来完全正常。' },
            ],
    hints: [
      { title: 'pingpong 的推导', text: '4 帧时的序列是 `0 1 2 3 2 1`，然后重复。一共 6 步，`2*4-2 = 6`。取模后得到 `k`，如果 `k` 小于 4 就直接用它；否则用 `6 - k` 折回来（`k=4` 得 2，`k=5` 得 1）。' },
      { title: 'once 的边界', text: '用 `min(idx, frames - 1)` 就能把帧号钉在最后一帧上。' },
    ],
    starter: `
def frame_index(elapsed, fps, frames, mode):
    """算出 elapsed 秒时应该显示第几帧"""
    if fps <= 0:
        return 0
    idx = int(elapsed * fps)

    if mode == "loop":
        # 在这里写你的代码
        return 0

    if mode == "once":
        # 在这里写你的代码
        return 0

    if mode == "pingpong":
        # 在这里写你的代码
        return 0

    return 0
`,
    solution: `
def frame_index(elapsed, fps, frames, mode):
    if fps <= 0:
        return 0
    idx = int(elapsed * fps)

    if mode == "loop":
        return idx % frames

    if mode == "once":
        return min(idx, frames - 1)

    if mode == "pingpong":
        period = 2 * frames - 2
        if period <= 0:
            return 0
        k = idx % period
        if k < frames:
            return k
        return period - k

    return 0
`,
    tests: [
      { name: 'loop 从头开始', call: 'frame_index(0, 4, 4, "loop")', expect: '0' },
      { name: 'loop 正常推进', call: 'frame_index(0.5, 4, 4, "loop")', expect: '2' },
      { name: 'loop 循环绕回', call: 'frame_index(1.0, 4, 4, "loop")', expect: '0' },
      { name: 'once 停在最后一帧', call: 'frame_index(1.0, 4, 4, "once")', expect: '3' },
      { name: 'once 很久之后还是最后一帧', call: 'frame_index(100.0, 4, 4, "once")', expect: '3' },
      { name: 'pingpong 起始', call: 'frame_index(0, 4, 4, "pingpong")', expect: '0' },
      { name: 'pingpong 到端点', call: 'frame_index(0.75, 4, 4, "pingpong")', expect: '3' },
      { name: 'pingpong 折返第 2 帧', call: 'frame_index(1.0, 4, 4, "pingpong")', expect: '2' },
      { name: 'pingpong 折返第 1 帧', call: 'frame_index(1.25, 4, 4, "pingpong")', expect: '1' },
      { name: 'pingpong 一个周期后回到起点', call: 'frame_index(1.5, 4, 4, "pingpong")', expect: '0' },
      { name: '未知模式返回 0', call: 'frame_index(1.0, 4, 4, "unknown")', expect: '0' },
    ],
  },

  /* ====================================================================== */
  /* 第 4 章：状态机与行为                                                  */
  /* ====================================================================== */
  {
    id: 'e4-1',
    chapter: 'c4',
    title: '带朝向的走路',
    brief: '位置更新要同时处理朝向和边界。',
    blocks: [
      { t: 'p', text: '实现 `walk_step(x, facing, speed, max_x)`，返回 `(new_x, new_facing)`。' },
      { t: 'p', text: '规则：' },
      { t: 'ul', items: [
        '`facing` 是 `1`（朝右）或 `-1`（朝左），每一步移动 `speed * facing`',
        '如果新的 `x` 小于 0：钉在 0，朝向改成 1',
        '如果新的 `x` 大于 `max_x`：钉在 `max_x`，朝向改成 -1',
        '其他情况：位置更新，朝向不变',
      ] },
      { t: 'callout', kind: 'warn', text: '注意顺序：**先算出新位置，再判断是否越界**。如果先判断再移动，会在边界上多走一步。' },
    ],
    hints: [
      { title: '别忘了朝向要一起返回', text: '返回值是元组 `(new_x, new_facing)`。撞墙时朝向取反，没撞墙时保持原样。' },
      { title: '为什么是"钉在"边界', text: '如果只改朝向不钉住位置，桌宠会一点点挪到屏幕外面。撞墙时位置必须精确地设成边界值。' },
    ],
    starter: `
def walk_step(x, facing, speed, max_x):
    """走一步，返回 (新位置, 新朝向)"""
    # 在这里写你的代码
    return x, facing
`,
    solution: `
def walk_step(x, facing, speed, max_x):
    new_x = x + speed * facing
    if new_x <= 0:
        return 0, 1
    if new_x >= max_x:
        return max_x, -1
    return new_x, facing
`,
    tests: [
      { name: '朝右正常走', call: 'walk_step(10, 1, 3, 100)', expect: '(13, 1)' },
      { name: '朝左正常走', call: 'walk_step(10, -1, 3, 100)', expect: '(7, -1)' },
      { name: '撞到左边界掉头', call: 'walk_step(2, -1, 5, 100)', expect: '(0, 1)' },
      { name: '撞到右边界掉头', call: 'walk_step(98, 1, 5, 100)', expect: '(100, -1)' },
      { name: '正好停在左边界', call: 'walk_step(3, -1, 3, 100)', expect: '(0, 1)' },
      { name: '正好停在右边界', call: 'walk_step(97, 1, 3, 100)', expect: '(100, -1)' },
      { name: '浮点速度也可以', call: 'walk_step(10, 1, 2.5, 100)', expect: '(12.5, 1)' },
      { name: '原地不动（速度为 0）', call: 'walk_step(50, 1, 0, 100)', expect: '(50, 1)' },
    ],
  },

  {
    id: 'e4-2',
    chapter: 'c4',
    title: '在区间里取随机时长',
    brief: '让桌宠看起来"有想法"的最便宜手段。',
    blocks: [
      { t: 'p', text: '实现 `random_duration(lo, hi, roll)`。`roll` 是一个 `0.0 ~ 1.0` 之间的随机数（把它当成参数传进来，这样结果可预测、可判题）。' },
      { t: 'p', text: '返回 `lo` 到 `hi` 之间的一个整数（含两端）。要求 `roll = 0.0` 时返回 `lo`，`roll` 接近 `1.0` 时返回 `hi`。' },
      { t: 'p', text: '如果 `hi < lo`（用户把配置写反了），要返回 `lo` 而不是报错——桌宠宁可行为单一，也不能崩。' },
    ],
    hints: [
      { title: '核心一行', text: '`lo + int(roll * (hi - lo + 1))`。加 1 是为了让 `hi` 也能被取到（闭区间）。' },
      { title: '偷懒时的兜底', text: '如果 `roll` 是 `1.0`，`int(1.0 * (hi - lo + 1))` 会等于 `hi - lo + 1`，结果超出上界。用 `min` 兜一下，或者判断 `hi < lo` 时直接返回 `lo`。' },
    ],
    starter: `
def random_duration(lo, hi, roll):
    """用给定的 roll(0~1) 在 [lo, hi] 里取一个整数时长"""
    # 在这里写你的代码
    return lo
`,
    solution: `
def random_duration(lo, hi, roll):
    if hi < lo:
        return lo
    span = hi - lo + 1
    value = lo + int(roll * span)
    if value > hi:
        return hi
    return value
`,
    tests: [
      { name: 'roll=0 取下界', call: 'random_duration(1000, 2000, 0.0)', expect: '1000' },
      { name: 'roll=1.0 取上界', call: 'random_duration(1000, 2000, 1.0)', expect: '2000' },
      { name: 'roll=0.5 取中间附近', call: 'random_duration(1000, 2000, 0.5)', expect: '1500' },
      { name: '上下界相等时只有一个答案', call: 'random_duration(500, 500, 0.7)', expect: '500' },
      { name: '区间写反时返回下界', call: 'random_duration(2000, 1000, 0.5)', expect: '2000' },
      { name: 'roll=0.999 落在区间内', call: '1000 <= random_duration(1000, 2000, 0.999) <= 2000', expect: 'True' },
      { name: '窄区间', call: 'random_duration(10, 11, 0.5)', expect: '11' },
      { name: '零起点', call: 'random_duration(0, 10, 0.0)', expect: '0' },
    ],
  },

  {
    id: 'e4-3',
    chapter: 'c4',
    title: '按权重挑选下一个动作',
    brief: '比"均匀随机"更像有生命的做法。',
    blocks: [
      { t: 'p', text: '桌宠的行为不该等概率——它应该大部分时间在发呆，偶尔走一走。实现 `pick_action(roll, weights)`，`weights` 形如 `[("IDLE", 60), ("WALK", 30), ("SIT", 10)]`（数字是权重，总和不一定等于 100）。' },
      { t: 'p', text: '返回被选中的动作名。`roll` 是 `0.0 ~ 1.0` 的随机数。' },
      { t: 'p', text: '边界情况：`weights` 为空时返回 `"IDLE"`；所有权重之和不大于 0 时也返回 `"IDLE"`。' },
    ],
    hints: [
      { title: '思路', text: '先把所有权重加起来得到总量，把 `roll` 映射到 `0 ~ 总量` 上，然后从头累加，累加值第一次超过这个数时就选中当前动作。' },
      { title: '权重是相对值', text: '`[("A", 6), ("B", 3), ("C", 1)]` 和 `[("A", 60), ("B", 30), ("C", 10)]` 选出来的概率完全一样。所以不用要求用户把权重凑成 100。' },
    ],
    starter: `
def pick_action(roll, weights):
    """按权重挑一个动作名

    weights  形如 [("IDLE", 60), ("WALK", 30), ("SIT", 10)]
    """
    # 在这里写你的代码
    return "IDLE"
`,
    solution: `
def pick_action(roll, weights):
    if len(weights) == 0:
        return "IDLE"

    total = 0
    for item in weights:
        total += item[1]

    if total <= 0:
        return "IDLE"

    target = roll * total
    accumulated = 0
    for item in weights:
        accumulated += item[1]
        if target < accumulated:
            return item[0]

    return weights[len(weights) - 1][0]
`,
    tests: [
      { name: 'roll=0 选第一个', call: 'pick_action(0.0, [("IDLE", 60), ("WALK", 30), ("SIT", 10)])', expect: '"IDLE"' },
      { name: 'roll=0.5 落在第一段', call: 'pick_action(0.5, [("IDLE", 60), ("WALK", 30), ("SIT", 10)])', expect: '"IDLE"' },
      { name: 'roll=0.65 落在第二段', call: 'pick_action(0.65, [("IDLE", 60), ("WALK", 30), ("SIT", 10)])', expect: '"WALK"' },
      { name: 'roll=0.95 落在第三段', call: 'pick_action(0.95, [("IDLE", 60), ("WALK", 30), ("SIT", 10)])', expect: '"SIT"' },
      { name: 'roll=1.0 不越界，取最后一个', call: 'pick_action(1.0, [("A", 1), ("B", 1)])', expect: '"B"' },
      { name: '空权重返回 IDLE', call: 'pick_action(0.5, [])', expect: '"IDLE"' },
      { name: '权重全为 0 返回 IDLE', call: 'pick_action(0.5, [("A", 0), ("B", 0)])', expect: '"IDLE"' },
      { name: '单项权重总是它', call: 'pick_action(0.99, [("ONLY", 5)])', expect: '"ONLY"' },
      { name: '等比权重等价', call: 'pick_action(0.3, [("A", 1), ("B", 1), ("C", 1)])', expect: '"A"' },
    ],
  },

  /* ====================================================================== */
  /* 第 5 章：交互与配置                                                    */
  /* ====================================================================== */
  {
    id: 'e5-1',
    chapter: 'c5',
    title: '合并用户配置',
    brief: '用户只改了一部分时，其余字段要退回默认值。',
    blocks: [
      { t: 'p', text: '实现 `merge_config(defaults, user)`，返回合并后的新字典：' },
      { t: 'ul', items: [
        '`user` 里有的字段，用用户的',
        '`user` 里没有的字段，用 `defaults` 里的',
        '`user` 里有但 `defaults` 里没有的字段（多半是拼错了），**不要**放进结果里',
      ] },
      { t: 'callout', kind: 'tip', text: '这个函数要返回**新字典**，不要修改传进来的任何一个。这样调用方可以放心地把 `defaults` 复用成"出厂设置"。' },
    ],
    hints: [
      { title: '遍历谁', text: '遍历 `defaults` 的键，而不是 `user` 的键——这样"用户多写的字段"自然就被忽略了。' },
      { title: '怎么遍历字典的键', text: '`for key in defaults:` 直接遍历就是键。也可以用 `defaults.keys()`，效果一样。' },
    ],
    starter: `
def merge_config(defaults, user):
    """把用户配置合并到默认配置上，返回新字典"""
    # 在这里写你的代码
    return defaults
`,
    solution: `
def merge_config(defaults, user):
    result = {}
    for key in defaults:
        if key in user:
            result[key] = user[key]
        else:
            result[key] = defaults[key]
    return result
`,
    tests: [
      { name: '用户覆盖一个字段', call: 'merge_config({"a": 1, "b": 2}, {"a": 9})', expect: '{"a": 9, "b": 2}' },
      { name: '用户没写任何字段', call: 'merge_config({"a": 1, "b": 2}, {})', expect: '{"a": 1, "b": 2}' },
      { name: '用户覆盖全部字段', call: 'merge_config({"a": 1}, {"a": 5})', expect: '{"a": 5}' },
      { name: '拼错的字段被忽略', call: 'merge_config({"speed": 2}, {"sped": 9})', expect: '{"speed": 2}' },
      { name: '拼错的字段和正确字段混在一起', call: 'merge_config({"speed": 2, "margin": 40}, {"speed": 3, "margn": 5})', expect: '{"speed": 3, "margin": 40}' },
      { name: '空默认值', call: 'merge_config({}, {"a": 1})', expect: '{}' },
      { name: '不修改原字典', call: 'merge_config({"a": 1}, {"a": 9})["a"] + 0', expect: '9' },
    ],
  },

  {
    id: 'e5-2',
    chapter: 'c5',
    title: '配置体检',
    brief: '容错保证不崩，报错保证用户知道哪里错了。',
    blocks: [
      { t: 'p', text: '实现 `check_config(defaults, user)`，返回问题描述列表（没有问题就返回空列表）。检查三类问题：' },
      { t: 'ul', items: [
        '`user` 里有 `defaults` 不认识的字段 → `"未知字段 xxx"`',
        '数值型字段是负数 → `"xxx 不能是负数"`',
        '`walk_min_ms` 大于 `walk_max_ms` → `"走路时长区间写反了"`',
      ] },
      { t: 'p', text: '注意第一条里的字段名要用**实际的字段名**替换 `xxx`。判题时只看列表长度和是否为列表，所以措辞可以自由发挥。' },
    ],
    hints: [
      { title: '返回值类型', text: '返回的是列表，即使只有一个问题也要用列表包起来。没有问题就返回 `[]`。' },
      { title: '判断"是不是数值"', text: '用 `isinstance(value, int)` 判断。注意布尔值在 Python 里也是 int 的子类，不过这个题目里不用考虑那么细。' },
      { title: '区间写反只在两个字段都存在时才有意义', text: '所以判断前先检查 `"walk_min_ms" in user and "walk_max_ms" in user`。' },
    ],
    starter: `
def check_config(defaults, user):
    """返回用户配置里的问题清单（字符串列表）"""
    problems = []
    # 在这里写你的代码
    return problems
`,
    solution: `
def check_config(defaults, user):
    problems = []

    for key in user:
        if key not in defaults:
            problems.append("未知字段 " + key)

    for key in user:
        value = user[key]
        if isinstance(value, int) and isinstance(defaults.get(key, 0), int):
            if value < 0:
                problems.append(key + " 不能是负数")

    if "walk_min_ms" in user and "walk_max_ms" in user:
        if user["walk_min_ms"] > user["walk_max_ms"]:
            problems.append("走路时长区间写反了")

    return problems
`,
    tests: [
      { name: '完全没有问题', call: 'len(check_config({"a": 1}, {"a": 2}))', expect: '0' },
      { name: '空用户配置', call: 'len(check_config({"a": 1}, {}))', expect: '0' },
      { name: '未知字段报告一条', call: 'len(check_config({"a": 1}, {"b": 2}))', expect: '1' },
      { name: '两个未知字段报告两条', call: 'len(check_config({"a": 1}, {"b": 2, "c": 3}))', expect: '2' },
      { name: '负数被检出', call: 'len(check_config({"speed": 1}, {"speed": -5}))', expect: '1' },
      { name: '未知字段和负数一起报', call: 'len(check_config({"speed": 1}, {"speed": -5, "zzz": 1}))', expect: '2' },
      { name: '正常值不报', call: 'len(check_config({"speed": 1}, {"speed": 5}))', expect: '0' },
      {
        name: '区间写反被检出',
        call: 'len(check_config({"walk_min_ms": 1, "walk_max_ms": 2}, {"walk_min_ms": 5000, "walk_max_ms": 1000}))',
        expect: '1',
      },
      {
        name: '区间正常不报',
        call: 'len(check_config({"walk_min_ms": 1, "walk_max_ms": 2}, {"walk_min_ms": 1000, "walk_max_ms": 5000}))',
        expect: '0',
      },
      {
        name: '只写了一个区间字段时不报',
        call: 'len(check_config({"walk_min_ms": 1, "walk_max_ms": 2}, {"walk_min_ms": 9000}))',
        expect: '0',
      },
    ],
  },

  /* ====================================================================== */
  /* 第 6 章：物理与进阶                                                    */
  /* ====================================================================== */
  {
    id: 'e6-1',
    chapter: 'c6',
    title: '重力积分一步',
    brief: '速度被重力加速，位置被速度改变。',
    blocks: [
      { t: 'p', text: '实现 `gravity_step(y, vy, gravity, floor)`，返回 `(new_y, new_vy)`。' },
      { t: 'p', text: '顺序很重要：' },
      { t: 'ol', items: [
        '速度加上重力：`vy = vy + gravity`',
        '位置加上新速度：`y = y + vy`',
        '如果 `y` 到了或超过 `floor`：把 `y` 钉在 `floor`，`vy` 归零',
      ] },
      { t: 'callout', kind: 'warn', text: '注意第 1 步和第 2 步的顺序：**先加速、再移动**。如果先移动再加速，落地时间会差一帧——在快速下落时能看出来。' },
    ],
    hints: [
      { title: '落地后的处理', text: '这一题先不管反弹，落地就停下（`vy = 0`）。反弹留到下一题。' },
      { title: '为什么 y 要钉住', text: '不钉住的话，`y` 会继续被加上速度而超过地面，看起来像陷进地里。' },
    ],
    starter: `
def gravity_step(y, vy, gravity, floor):
    """做一步重力积分，返回 (新 y, 新 vy)"""
    # 在这里写你的代码
    return y, vy
`,
    solution: `
def gravity_step(y, vy, gravity, floor):
    vy = vy + gravity
    y = y + vy
    if y >= floor:
        return floor, 0
    return y, vy
`,
    tests: [
      { name: '第一步加速下落', call: 'gravity_step(0, 0, 1, 100)', expect: '(1, 1)' },
      { name: '第二步更快', call: 'gravity_step(1, 1, 1, 100)', expect: '(3, 2)' },
      { name: '第三步', call: 'gravity_step(3, 2, 1, 100)', expect: '(6, 3)' },
      { name: '落到地面停下', call: 'gravity_step(98, 5, 1, 100)', expect: '(100, 0)' },
      { name: '正好落在地面', call: 'gravity_step(95, 5, 1, 100)', expect: '(100, 0)' },
      { name: '超出地面也被钉住', call: 'gravity_step(99, 50, 1, 100)', expect: '(100, 0)' },
      { name: '向上抛时 y 会减小', call: 'gravity_step(50, -10, 1, 100)', expect: '(41, -9)' },
      { name: '地面为 0 的边界', call: 'gravity_step(0, 0, 1, 0)', expect: '(0, 0)' },
    ],
  },

  {
    id: 'e6-2',
    chapter: 'c6',
    title: '带反弹和静止阈值',
    brief: '没有阈值，桌宠会在地上抖个不停。',
    blocks: [
      { t: 'p', text: '实现 `bounce_step(y, vy, gravity, floor, bounce, threshold)`，返回 `(new_y, new_vy)`。' },
      { t: 'p', text: '规则：' },
      { t: 'ol', items: [
        '先做重力积分（同上一题）',
        '如果 `y >= floor`：把 `y` 钉在 `floor`',
        '此时如果速度的绝对值**小于等于** `threshold`：直接停下（`vy = 0`）',
        '否则反弹：`vy` 变成 `-vy * bounce`',
      ] },
      { t: 'callout', kind: 'pit', title: 'threshold 不是可选项', text: '没有这个阈值，桌宠每次落地都会反弹一点点高度，永远弹下去，肉眼看到的是"在地上抖"。物理模拟里凡是有"逐渐衰减"的地方，都要显式给一个停止条件。' },
    ],
    hints: [
      { title: '什么时候判断阈值', text: '在把 `y` 钉到 `floor` 之后判断，用的是**落地那一刻的速度**。注意规则里写的是"小于等于"，用 `<` 会让正好等于阈值的速度继续弹。' },
      { title: 'abs 是什么', text: '`abs(v)` 取绝对值。Python 内建函数，直接能用。' },
      { title: '反弹时速度变号', text: '下落时 `vy` 是正的，反弹后应该向上（负的），所以要乘 `-1`；同时乘以 `bounce` 损失能量。' },
    ],
    starter: `
def bounce_step(y, vy, gravity, floor, bounce, threshold):
    """带反弹的重力积分，返回 (新 y, 新 vy)"""
    # 在这里写你的代码
    return y, vy
`,
    solution: `
def bounce_step(y, vy, gravity, floor, bounce, threshold):
    vy = vy + gravity
    y = y + vy
    if y >= floor:
        y = floor
        if abs(vy) <= threshold:
            return y, 0
        return y, -vy * bounce
    return y, vy
`,
    tests: [
      { name: '下落中正常积分', call: 'bounce_step(0, 0, 1, 100, 0.5, 2)', expect: '(1, 1)' },
      { name: '落地且速度大：反弹', call: 'bounce_step(98, 10, 1, 100, 0.5, 2)', expect: '(100, -5.5)' },
      { name: '落地且速度小：停下', call: 'bounce_step(99, 1, 1, 100, 0.5, 5)', expect: '(100, 0)' },
      { name: '速度正好等于阈值：停下', call: 'bounce_step(98, 2, 1, 100, 0.5, 3)', expect: '(100, 0)' },
      { name: '速度刚超过阈值：反弹', call: 'bounce_step(98, 2, 1, 100, 0.5, 2)', expect: '(100, -1.5)' },
      { name: '反弹系数为 0：立刻停', call: 'bounce_step(98, 10, 1, 100, 0.0, 2)', expect: '(100, 0)' },
      { name: '反弹系数为 1：等速弹回', call: 'bounce_step(98, 10, 1, 100, 1.0, 2)', expect: '(100, -11)' },
      { name: '向上抛未落地', call: 'bounce_step(50, -10, 1, 100, 0.5, 2)', expect: '(41, -9)' },
      { name: '超大幅度越界也被钉住', call: 'bounce_step(90, 100, 1, 100, 0.5, 2)', expect: '(100, -50.5)' },
    ],
  },

  {
    id: 'e6-3',
    chapter: 'c6',
    title: '用拖动速度决定抛出',
    brief: '甩出去的手感，来自松手那一刻的鼠标速度。',
    blocks: [
      { t: 'p', text: '记录拖动轨迹上的两个采样点 `(t0, x0, y0)` 和 `(t1, x1, y1)`，算出速度。实现 `release_velocity(t0, x0, y0, t1, x1, y1)`，返回 `(vx, vy)`。' },
      { t: 'p', text: '边界情况：`t1 <= t0`（时间没往前走）时返回 `(0, 0)`，不要让它除零。' },
      { t: 'p', text: '速度的单位是「像素 / 秒」。如果采样点的时间单位是毫秒，记得先换算——不过这一题统一用秒。' },
    ],
    hints: [
      { title: '速度就是位移除以时间', text: '`vx = (x1 - x0) / (t1 - t0)`，`vy` 同理。' },
      { title: '为什么要判断时间差', text: '两次采样可能落在同一毫秒里，此时 `t1 - t0` 是 0，除法会直接报错。真实的桌宠代码里这个判断必须有。' },
    ],
    starter: `
def release_velocity(t0, x0, y0, t1, x1, y1):
    """根据两个采样点算松手速度，返回 (vx, vy)"""
    # 在这里写你的代码
    return 0.0, 0.0
`,
    solution: `
def release_velocity(t0, x0, y0, t1, x1, y1):
    dt = t1 - t0
    if dt <= 0:
        return 0.0, 0.0
    return (x1 - x0) / dt, (y1 - y0) / dt
`,
    tests: [
      { name: '向右匀速拖动', call: 'release_velocity(0.0, 0.0, 0.0, 1.0, 100.0, 0.0)', expect: '(100.0, 0.0)' },
      { name: '向右下拖动', call: 'release_velocity(0.0, 0.0, 0.0, 0.5, 50.0, 25.0)', expect: '(100.0, 50.0)' },
      { name: '向左拖动是负速度', call: 'release_velocity(0.0, 100.0, 0.0, 1.0, 0.0, 0.0)', expect: '(-100.0, 0.0)' },
      { name: '时间没前进时返回零', call: 'release_velocity(1.0, 0.0, 0.0, 1.0, 999.0, 999.0)', expect: '(0.0, 0.0)' },
      { name: '时间倒退也返回零', call: 'release_velocity(2.0, 0.0, 0.0, 1.0, 50.0, 50.0)', expect: '(0.0, 0.0)' },
      { name: '慢速拖动的速度也小', call: 'release_velocity(0.0, 0.0, 0.0, 2.0, 10.0, 0.0)', expect: '(5.0, 0.0)' },
      { name: '没动过就是零速度', call: 'release_velocity(0.0, 30.0, 30.0, 1.0, 30.0, 30.0)', expect: '(0.0, 0.0)' },
    ],
  },

  /* ====================================================================== */
  /* 第 7 章：综合                                                          */
  /* ====================================================================== */
  {
    id: 'e7-1',
    chapter: 'c7',
    title: '一次完整的 tick',
    brief: '把前面学的全部串起来：状态、移动、朝向、边界。',
    blocks: [
      { t: 'p', text: '实现 `tick_pet(state, x, facing, speed, max_x)`，跑一个完整的行为周期，返回 `(new_state, new_x, new_facing)`。' },
      { t: 'p', text: '规则：' },
      { t: 'ul', items: [
        '`state` 是 `"IDLE"`：原地不动，但切换到 `"WALK"`（状态变、位置不变）',
        '`state` 是 `"WALK"`：走一步（用你写过的移动规则），如果撞到边界则状态变回 `"IDLE"`',
        '`state` 是 `"DRAGGED"`：什么都不变（位置由鼠标决定）',
      ] },
      { t: 'callout', kind: 'tip', text: '这一题就是把前面几题拼起来。如果你前面写对了，这里只需要一个 `if / elif / else`。' },
    ],
    hints: [
      { title: '先写 WALK 分支', text: '因为最复杂。算新位置，判断是否越界，越界了就把状态设成 `IDLE`。' },
      { title: '"DRAGGED 什么都不变"', text: '直接 `return state, x, facing` 就行。' },
    ],
    starter: `
def tick_pet(state, x, facing, speed, max_x):
    """跑一个行为周期，返回 (新状态, 新位置, 新朝向)"""
    # 在这里写你的代码
    return state, x, facing
`,
    solution: `
def tick_pet(state, x, facing, speed, max_x):
    if state == "IDLE":
        return "WALK", x, facing

    if state == "WALK":
        new_x = x + speed * facing
        if new_x < 0:
            return "IDLE", 0, 1
        if new_x > max_x:
            return "IDLE", max_x, -1
        return "WALK", new_x, facing

    if state == "DRAGGED":
        return state, x, facing

    return state, x, facing
`,
    tests: [
      { name: '发呆切换到走路，位置不变', call: 'tick_pet("IDLE", 50, 1, 3, 100)', expect: '("WALK", 50, 1)' },
      { name: '走路正常前进', call: 'tick_pet("WALK", 50, 1, 3, 100)', expect: '("WALK", 53, 1)' },
      { name: '走路向左', call: 'tick_pet("WALK", 50, -1, 3, 100)', expect: '("WALK", 47, -1)' },
      { name: '撞左边界回发呆', call: 'tick_pet("WALK", 2, -1, 5, 100)', expect: '("IDLE", 0, 1)' },
      { name: '撞右边界回发呆', call: 'tick_pet("WALK", 98, 1, 5, 100)', expect: '("IDLE", 100, -1)' },
      { name: '拖拽状态完全不变', call: 'tick_pet("DRAGGED", 33, -1, 3, 100)', expect: '("DRAGGED", 33, -1)' },
      { name: '从发呆到走路后下一步会动', call: 'tick_pet(tick_pet("IDLE", 50, 1, 3, 100)[0], tick_pet("IDLE", 50, 1, 3, 100)[1], 1, 3, 100)', expect: '("WALK", 53, 1)' },
      { name: '未知状态原样返回', call: 'tick_pet("FLYING", 10, 1, 3, 100)', expect: '("FLYING", 10, 1)' },
    ],
  },

  {
    id: 'e7-2',
    chapter: 'c7',
    title: '写一个能跑一段时间的桌宠',
    brief: '综合题：用类把状态、位置、行为全部封起来。',
    blocks: [
      { t: 'p', text: '实现 `Pet` 类：' },
      { t: 'ul', items: [
        '`__init__(self, name, screen_width)`：保存名字、屏幕宽度；`x` 初始为屏幕宽度的一半（整除）；`facing` 初始为 `1`；`steps` 初始为 `0`',
        '`walk(self)`：走一步（每次移动 2 像素乘以朝向，撞边界则钉住并掉头），`steps` 加 1，返回新的 `x`',
        '`__str__(self)`：返回形如 `"阿蓝 -> x=10 steps=3"` 的字符串（朝左时箭头是 `<-`）',
      ] },
      { t: 'p', text: '`__str__` 的格式要求：名字 + 一个空格 + 箭头 + 一个空格 + `x=` + 位置 + 一个空格 + `steps=` + 步数。' },
    ],
    hints: [
      { title: '__str__ 里怎么拼字符串', text: '用 f-string 最方便：`f"{self.name} {arrow} x={self.x} steps={self.steps}"`。' },
      { title: '箭头', text: '先算 `arrow = "->"` 或 `arrow = "<-"` 取决于 `self.facing`，再放进 f-string。' },
      { title: '整除', text: '初始位置用 `screen_width // 2`。' },
    ],
    starter: `
class Pet:
    """一只会走路的桌宠"""

    def __init__(self, name, screen_width):
        # 在这里写你的代码
        pass

    def walk(self):
        # 在这里写你的代码
        return self.x

    def __str__(self):
        # 在这里写你的代码
        return ""
`,
    solution: `
class Pet:
    def __init__(self, name, screen_width):
        self.name = name
        self.screen_width = screen_width
        self.x = screen_width // 2
        self.facing = 1
        self.steps = 0

    def walk(self):
        self.x += 2 * self.facing
        if self.x <= 0:
            self.x = 0
            self.facing = 1
        elif self.x >= self.screen_width:
            self.x = self.screen_width
            self.facing = -1
        self.steps += 1
        return self.x

    def __str__(self):
        arrow = "->"
        if self.facing < 0:
            arrow = "<-"
        return f"{self.name} {arrow} x={self.x} steps={self.steps}"
`,
    tests: [
      { name: '初始位置在屏幕中间', call: 'Pet("阿蓝", 20).x', expect: '10' },
      { name: '初始朝向是 1', call: 'Pet("阿蓝", 20).facing', expect: '1' },
      { name: '初始步数是 0', call: 'Pet("阿蓝", 20).steps', expect: '0' },
      { name: '走一步', call: 'Pet("阿蓝", 20).walk()', expect: '12' },
      { name: '走两步后的位置', call: '_p_2.x', expect: '14' },
      { name: '步数会累加', call: '_p_2.steps', expect: '2' },
      { name: '再走一步继续前进', call: '_p_2.walk()', expect: '16' },
      { name: '撞墙掉头后往回走', call: '_edge.walk()', expect: '18' },
      { name: '撞右边界后掉头（setup 已走一步）', call: '_edge.facing', expect: '-1' },
      { name: '撞边界也算走了步', call: '_edge.steps', expect: '4' },
      { name: '__str__ 朝右时的格式', call: 'str(Pet("旺财", 20))', expect: '"旺财 -> x=10 steps=0"' },
      { name: '__str__ 走两步后', call: 'str(_p_2)', expect: '"阿蓝 -> x=14 steps=2"' },
      { name: '__str__ 撞墙后变成朝左', call: 'str(_edge)', expect: '"旺财 <- x=20 steps=4"' },
    ],
    // 状态推进统一放在 setup 里，每个测试项都从同一份初始状态开始
    // （判题时每项检查是独立运行的，测试项之间不会互相看到对方的副作用）。
    setup: `
_p_2 = Pet("阿蓝", 20)
_p_2.walk()
_p_2.walk()

_edge = Pet("旺财", 20)
_edge.x = 19
_edge.steps = 3
_edge.walk()
`,
  },

];
