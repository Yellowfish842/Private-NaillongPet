# KNOWN_ISSUES · 已知坑清单

> **每次 AI 会话开始动手前必读；每修好一个 bug 在此追加一条。**
> 目的：把「修过一次的坑」固化成所有后续会话的记忆，避免同一类问题在
> 不同迭代被反复踩。每条格式：症状 → 根因 → 修法 → 防复发（谁锁着）。
> 行为契约的完整清单见 `nailongpet/dialogue/tests/TESTMAP.md`。

## 1. 首轮 ChatError 无脑降级重发，把一切失败变成双发请求（2026-11-30 已修）

- **症状**：5xx 预期共 2 次请求实际 3 次；400 未知原因预期 1 次实际 2 次；
  HTML 错误页被判成功（done=True）。`test_failure_matrix` 三条红灯亮了约两周。
- **根因**：`ai_client.run()` 的 `except ChatError` 降级分支（本意：个别网关
  不支持 tools 参数时去掉 tools 重发）无条件对所有首轮失败生效；`38d804c`
  把本地工具改为恒注入后 `use_tools` 恒为 True，任何 5xx/400/HTML 失败都会
  额外重发一次。叠加 MockLLM「rounds 耗尽返回空 200」的掩盖，多打的请求
  悄悄"成功"。
- **修法**：降级重发只在错误文本指向工具/函数调用（tool/function/工具/函数）
  时触发；其余错误立即上报。协议层本就负责「400 点名 tools/reasoning_effort
  → 剔键重发」（`http.py _OPTIONAL_BODY_KEYS`）。
- **防复发**：`test_failure_matrix` 的 500/400/HTML 三条锁请求次数与失败语义；
  改 `ai_client.run()` 任何 continue/retry 分支前先看 TESTMAP。

## 2. 教训：新行为落地时，旧锁测试必须同一提交跑一遍（2026-11-28 流程坑）

`38d804c`（联网开关只摘 web 三件套）改变请求次数行为时没跑
`test_failure_matrix`，红灯一直潜伏到 11-30 才被发现。之后所有 AI 会话
都只跑了自己改动相关的局部测试。**这就是 AGENTS.md 增加「回归闸门」的直接
原因**：全量跑一遍才 3 分钟，比修一次潜伏 bug 便宜得多。

## 3. MockLLM rounds 耗尽返回空 200（测试基建特性，容易掩盖多请求）

`tests/mock_llm.py` 按请求顺序消费 `rounds`，耗尽后返回**空 200 SSE**。
客户端多打请求不会炸，而是"悄悄成功"。写失败路径用例：尾部放一个
「不应该到达」的回答 + 显式 `assertEqual(len(srv.requests), N)`。

## 4. SSE 注释/元字段行必须跳过，不能当非流式数据报错（已修）

`: ping`、`event:`、`id:` 是 SSE 合法行（OpenRouter 等会发）。曾把它们当
「非流式数据」报错，表现为**回答生成到一半突然卡住/失败**。锁：
`test_sse_comments_tolerated`。解析新字段时保持 `_handle_line` 的跳过清单。

## 5. `_stream_round` 流结束必须 `return`，否则无限重发（已修）

`while True` 重试循环内若流 EOF 但服务端没发 `[DONE]`，生成器回到循环头
**无限重新发起请求**（表现为「生成到一半卡住不动」+ token 狂烧）。三个
收尾点现在统一走 `_finish_events(acc)` 后 `return`。动收尾逻辑必跑
`test_drop_midstream_yields_partial`。

## 6. macOS 系统代理会掐断校园网 API（已修，改动别倒退）

requests 会自动吃 macOS 系统代理（Clash 等），校园网/境内 API 的 TLS 被
代理节点掐断 → 「连不上服务器」而浏览器直连正常。修法：**仅连接类异常**
（ConnectionError 族，含 ConnectTimeout/SSLError/ProxyError）降级
`NO_PROXY` 直连重试；读超时/5xx 不换代理（无意义）。注意 ConnectTimeout
同时是 Timeout 与 ConnectionError 的子类——**except 顺序不能调换**，否则
直连降级失效。

## 7. temperature ≥ 1.9 长回复中段出多语言乱码（已缓解）

实测 deepseek-flash 网关：高随机度下长回复采样漂移，输出日/韩/俄/阿混杂
乱码。`_safe_temperature` 已夹到 [0, 1.0]，UI 上限 1.3。换网关/改采样参数
后需重验。

## 8. 新增配置键必须进 DEFAULT_CONFIG（已修案例：头像每次启动重弹）

`user_avatar`/`user_profile_ready` 曾只写不落 DEFAULT_CONFIG → 保存不下来，
每次启动重弹选头像（dc7b7c9）。**加配置键三件套**：DEFAULT_CONFIG 默认值 +
迁移链兼容 + `test_config_migration` 补样例。

## 9. 全量测试统一入口是 run_tests.sh，不要直接 `unittest discover` 顶层目录

对话测试逐个 import 时需要 QApplication，某些模块 import 期即建 QWidget，
顶层目录 discover 全量导入会报 `QWidget: Cannot create a QWidget without
QApplication`。`run_tests.sh` 按模块循环跑，天然规避；新写测试请保持
「import 期不建 widget，setUpClass 里建」的现有约定。

## 10. CapsLock 兜底：一次按键多个事件要去重（已修案例）

macOS 上 CapsLock 一次按压会来多个事件，兜底补切逻辑必须去重 + 400ms 延迟
判定（3fc465d、30b8c73），且 macOS 26 移除了 SetFlagsState 要判空。
动 `capslock_fallback.py` 注意这两个历史约束。

## 11. test_multiround_e2e 在 import 期抢建 QCoreApplication，毒死同进程后续模块（2026-11-30 已修）

- **症状**：`test_serious_mode + test_failure_matrix + test_compaction +
  test_quality_continuation + test_session_export + test_persona_cards`
  组合跑 15 个类全部 setUpClass 报错
  `'QCoreApplication' object has no attribute 'setQuitOnLastWindowClosed'`；
  任意单跑全绿。
- **根因**：`test_quality_continuation` 顶部 `from test_multiround_e2e import
  run_client`，而该模块在 **import 期**执行
  `app = QCoreApplication.instance() or QCoreApplication([])`——Qt 全局单例被
  QCoreApplication 抢占后，后续模块 setUpClass 的
  `QApplication.instance() or QApplication([])` 拿到的是 QCoreApplication
  （它没有 setQuitOnLastWindowClosed），且 `or` 分支永远不会 new QApplication。
- **修法**：`test_multiround_e2e` 改为惰性 `_ensure_app()`（run_client 内首
  次调用才建，且优先复用已有实例）。**import 期不碰 Qt 单例**是与第 9 条同源
  的纪律。
- **防复发**：新测试模块禁止在 import 期 new Q*Application；需要 app 一律放
  setUpClass 或惰性函数里。

## 12. WorkBuddy 沙箱跑回归的两类环境噪音（不是项目 bug，别追着修）

在 WorkBuddy agent 的受限 shell 里跑 `run_tests.sh` 可能出现：
- timetable `test_service`/`test_sources` 大面积
  `FileExistsError: mkdir .../data/imports`——沙箱注入的
  `sitecustomize.py`（`/Applications/WorkBuddy.app/.../shim/`）broker 掉
  `Path.mkdir` 且不透传 `exist_ok`。**验证方法**：`python3 -S` 跳过 shim 即
  全绿；`run_tests.sh` 已内置自动检测 + 降级到 `-S`。
- 网络类用例拿到代理编造的「HTTP 502 upstream connect failed」而不是拒连/
  超时——沙箱注入 `HTTP_PROXY=http://127.0.0.1:<port>`。已修锁：
  `test_aiimport.test_network_error_is_friendly` 内
  `mock.patch.dict(os.environ, {}, clear=True)` 清空代理环境再打 port 9。
- 偶发：个别对话用例在闸门里失败、重跑即过（同样疑为代理/broker 噪音）。
  重跑一次确认，两次都红才当回归处理。

## 13. 思考模式 × 自检轮：解说混进正文会顶掉答案（2026-11-30 已修）

- **症状**（开思考模式时的潜在行为）：认真模式自检轮若把「我核对了
  …」这类过程解说漏进正文（思考与正文分不开的门关、或内联 think
  泄漏），且没写【修正稿】标记，`parse_review_reply` 旧规则 4 会把它
  当成修正稿整段替换——用户看到的最终回答变成一段检查过程描述。
- **根因**：自检轮的替换判定只认「显式标记 / 通过词」两类白名单，
  过程解说两头都不沾就落入兜底「视作修正稿」。思考模式上线
  （4854078，默认 medium）后此类漏出概率变大；另外自检轮继承用户
  `reasoning_effort`，复核本不需要思考，思考还可能吃光自检轮
  max_tokens（本环节没有主循环的吃额度安全网）→ 自检静默失效。
- **修法**：① 自检轮固定 `reasoning_effort="none"`；② 自检轮思考流
  前插「自检过程的思考」分隔，与主回合思考在展示上分开；③
  `parse_review_reply` 新增规则 4：≤300 字且含解说措辞（我核对/经
  核实/检查结果…）且无标记 → 保留草稿。超长无标记回复仍按旧行为
  视作修正稿（旧锁 `test_long_reply_without_marker_is_fixed` 不动）。
- **防复发**：`test_verify` 新增 4 条锁（narration 两条、自检轮关思考
  一条、思考分隔一条），TESTMAP「其他关键锁」已登记。

## 14. 无边框窗口拖边框/标题栏大量抖动（2026-11-30 起，12-01 终修）

- **症状**：AI 对话窗口拖动边框改大小、拖动标题栏移动窗口都出现高频
  抖动，空闲和生成中都抖（用户 2026-11-30 反馈，两种拖动、两种时机
  都复现）。
- **根因**：为了让 CapsLock 中英切换生效，`apply_macos_native_titled`
  把 `FramelessWindowHint` 窗口的 NSWindow 掩码原生改回
  Titled|Resizable|FullSizeContentView（9f25db9），于是**同一扇窗口同时
  有两套几何账本**：
  1. 移动——`TitleBar` 自算偏移量，每个鼠标事件 Qt 侧 `move()` 一次，
     而系统按 Titled 窗口维护自己的 frame 并 KVO 回灌，两边互相纠偏；
     偏移量还只在按下时算一次，被屏幕边界钳住时误差逐帧累积 → 回弹/抖。
  2. 缩放——原生 live resize 每 1px 回灌一次 Resize，而顶层窗口是
     `WA_TranslucentBackground` + QPainter 自绘圆角背景板 + 整屏气泡文档，
     每帧重排+重绘整窗跟不上合成节拍 → 内容滞后于窗口框，表现为抖动。
- **修法**（都在 `ui_kit.py`）：
  ① `TitleBar.mousePressEvent` 优先 `windowHandle().startSystemMove()`
     （macOS 走 `performWindowDragWithEvent:`、Windows 走系统移动循环），
     由窗口服务器搬窗口，Qt 不再逐事件 `move()`；后端不支持才退回自算
     偏移，且**每帧按窗口实际落点重新基线**（钳住时不积累误差）。
  ② `_WindowPolisher` 加缩放重绘闸门：连续 Resize（≥2 次）期间
     `setUpdatesEnabled(False)`，最后一次 Resize 160ms 后恢复并整体
     `update()` 一次；背景板几何照常每帧跟随，恢复重绘后首帧即正确。
     单次 Resize（show/布局）不触发闸门，避免误伤首帧绘制。
- **防复发**：`test_drag_border_jitter`（11 条锁，见下文各节）。动
  `ui_kit.py` 的 `TitleBar` / `_WindowPolisher` / `apply_macos_native_titled`
  / `apply_*_style` 必跑该模块（TESTMAP 已登记）。
- **附带教训**：给无边框窗口做拖动/缩放，先问「谁拥有这扇窗的几何」——
  Qt 自算和系统原生只能留一个，混用必然抖。
- **跟进实验（失败，已回滚）**：缩放闸门生效后用户反馈「拖动很卡」。
  真机量化（线程采样光标 vs NSWindow.frame）：空闲拖动跟随本身正常
  （~35-60Hz、滞后数 px、零反转），推测卡顿源是手势期间主线程整窗
  重绘与拖动互相纠缠，遂把闸门推广到 Move（0f30b4d）——结果真机
  立刻反馈「拖动剧烈抖动」：**半透明顶层窗口的「移动」不能照抄缩放
  的冻结策略**。live resize 期间系统按快照缩放过渡（冻结观感=顺滑），
  而窗口被窗口服务器搬动时内容呈现必须持续；冻结 + 160ms 静默收尾
  重绘在断续拖动下形成冻结↔重绘循环，观感即「剧烈抖动」。回滚后
  锁 `test_move_burst_does_not_gate_repaint` 反向钉死：**连续 Move
  期间不得 setUpdatesEnabled(False)**。「拖动卡」仍是未结案的低优先级
  观感问题（跟随数据客观正常），后续实验候选：拖动会话期间暂停桌宠
  30fps 帧循环/光标闪烁等旁路重绘（不动聊天窗自身重绘，不会致抖）。
- **终局结论（2026-12-01，透明×Titled 改造「组合致抖」）**：回滚移动
  闸门后用户仍反馈「还是会抖」→ 说明 startSystemMove 本身在真机就抖，
  前两轮全部改动都在错误的层面（拖动方式）打转。改用受控对比实验
  （同进程多个测试窗，用户实机逐个拖）：
  - 拖动方式实验：A=系统接管 startSystemMove / B=Qt 逐事件增量 move /
    C=Qt 8ms 限速合并 move —— **全抖，窗口位置本身来回跳/回弹**，
    排除「拖动方式」因素。
  - 渲染栈二分实验：P=半透明+原生Titled改造 / Q=半透明+纯无边框 /
    R=不透明+原生Titled改造 / S=不透明+纯无边框 —— **只有 P（=现状）
    抖**，Q/R/S 全顺滑 ⇒ 元凶是 `WA_TranslucentBackground` 与
    `apply_macos_native_titled` 的**组合**（单独任一都顺）。推测机制：
    macOS 26 非整数 HiDPI 缩放（2560×1664→逻辑 1470）下，半透明
    Titled 窗口被拖动时每帧阴影/主题框布局重算与 Qt 几何互相纠偏。
  - **终修**：macOS 真机 GUI 会话（`_macos_native_gui()` 判定，排除
    offscreen/minimal）上，`apply_nailong_style`/`apply_chat_style` 的
    顶层窗口改为 `WA_TranslucentBackground=False` + `_RootBackdrop
    (radius=0)`（直角全幅铺满，圆角与阴影交给 macOS 11+ Titled 窗口
    的系统绘制），即实验里顺滑的 R 组；Titled 改造保留（CapsLock 中英
    切换不能丢）。非 macOS/离屏仍是半透明+自绘 12px 圆角旧路径。
  - 新锁 `OpaqueMacOSWindowTests`（3 条）：monkeypatch
    `_macos_native_gui` 为 True 时两个 apply 入口都必须「不透明 +
    radius 0」；为 False 时保持「透明 + radius 12」；offscreen 默认
    判 False（防测试环境串扰）。**日后若有人为「更好看的圆角」把顶层
    窗口的透明属性加回来，必须先重跑本实验矩阵。**
  - 教训：**主观抖动类反馈，合成事件测不出来（live_jitter 零反转 vs
    用户人手剧烈抖），用户就是唯一有效的测量仪**——与其猜机制，不如
    搭 A/B 对比窗让用户逐个拖，一轮实验顶十轮盲改。
- **跟进（2026-12-01 上午，「不透明后反而更抖」）**：终修上线后用户
  反馈抖动**更剧烈**。合成拖动探针（probe_move_resize.py）证伪了
  「移动回灌 Resize → 缩放闸门误冻结」假说（纯移动零 Resize、闸门
  零触发）。对照实验 harness 找出生产代码漏掉的两个 R 组隐含条件：
  ① 实验脚本全局 `NSWindow.setAllowsAutomaticWindowTabbing_(False)`
     ——半透明窗口没有可画 tab 栏的标题栏区域，从未触发 AppKit 的
     **自动窗口分组（tabbing）**评估；窗口一旦不透明+Titled，拖动
     会话中系统持续做 tab 停靠评估/弹簧装载，位置被来回拽，且只有
     真实人手拖动（有悬停/变速）才触发，合成事件测不出；
  ② 实验 R 窗把 `#chatRoot` 样式覆盖成**纯色平角**，生产根控件还
     留着 `border-radius: 12px`——不透明窗口的 stylesheet 圆角会让
     Qt 按非矩形窗口维护遮罩/不透明区，变相回到逐帧纠偏。
  **补齐**：`apply_macos_native_titled` 进入时全局
  `_disable_window_tabbing()` + 逐窗 `setTabbingMode_(Disallowed)`；
  `apply_nailong_style`/`apply_chat_style` macOS 分支追加
  `QWidget#chatRoot/#nailongRoot { border-radius: 0px; }` 覆盖。
  新增锁 3 条（tabbing 开关两向 + 平角覆盖样式两向 + 子控件防
  NameError），共 14 条。教训：**A/B 实验的 harness 也是实验装置
  的一部分——搬结论回生产时，harness 里每一行全局设置都要对账。**
- **终局根因（2026-12-01 下午，双侧取证实锤，e23f478）**：补齐以上
  后用户反馈「刚开始还好，之后越来越抖」——累积性症状指向主线程
  拥塞。进程内探针（`NP_TL_DIAG=1`，TitleBar press/move 全记录 →
  /tmp/np_titlebar.log）+ 外部观察者（3ms 采样窗口边界与光标）对账，
  抓到真凶：
  - **Qt 5.15 cocoa 的 `QWindow::startSystemMove()` 真机恒返回 False**
    （QCocoaWindow 要求 `[NSApp currentEvent]` 恰为按下/拖拽事件，Qt5
    分发到 QWidget 时常已不满足，Qt 6 才用缓存事件修复）。此前所有
    「系统接管」设计从未生效，拖动一直走 fallback：**主线程逐事件
    `self.move()`**。
  - 聊天窗每次 move 触发整文档布局：拖动中光标-窗口滞后恒定 ~265px、
    窗口路径超出光标路径 ~25%（过冲来回纠偏），积压随拖动时长增长
    →「越来越抖」。
  - **为什么历次实验没暴露**：harness 测试窗内容只有一个 QLabel，
    move() 同步即时返回，fallback 也顺滑——P/Q/R/S 的「透明×Titled
    组合」结论很可能只是同一根因在不同内容重量下的表象。**对照实验
    必须带上真实内容的负载维度**。
  - **修法**：`TitleBar._start_system_move` 两级接管——Qt
    `startSystemMove` 失败后用 pyobjc 调
    `NSWindow.performWindowDragWithEvent_(NSApp.currentEvent)`（阻塞至
    松手；Qt6 cocoa 官方实现的同一原生机制，Electron/VS Code 自定义
    标题栏标准做法）。离屏平台必须守卫跳过（winId 非真 NSView，objc
    调用段错误）。不透明+平角样式+关 tabbing 保留。
  - 新增锁 2 条（Qt 不支持→必须尝试原生接管；离屏守卫），共 16 条。
  - 诊断工具沉淀：外部采样注意 ctypes 取 CGPoint 恒返回 (0,0)，
    要用 `Quartz.CGEventCreate(None)` + `CGEventGetLocation`。
- **收尾（2026-12-01 晚）**：首版原生接管上线后用户仍反馈「还是抖」，
  日志显示 `native-drag skip ev=34`——**`[NSApp currentEvent]` 在 Qt
  分发到 QWidget 时同样已不是本次按下事件**（Qt 内部转发也慢半拍，
  这与 startSystemMove 失败同源）。修法：`NSEvent
  addLocalMonitorForEventsMatchingMask_handler_` 装 AppKit 分发层的
  本地监视器，缓存最近的左键按下/拖拽 NSEvent；`_native_perform_
  window_drag` 在 currentEvent 类型不符时改用 1s 内的缓存事件。真机
  验证：`native-drag go (use-cached)` 出现、fallback `move-fb` 零次、
  用户确认「不抖了」。监视器随 apply_macos_native_titled（每次 Show）
  幂等安装；不拦截事件，对 Qt 分发零影响。
- **2026-12-04 后续简化**：课堂展示版已改为 Qt 原生标题栏，`TitleBar`、
  原生拖动监视器和重绘闸门等无边框旧路径已无生产调用，全部删除；旧的
  `test_drag_border_jitter` 随之移除。当前锁改为 `test_simple_ui`：
  窗口不得启用无边框，`apply_*_style` 只清空样式，缩放/移动后重绘保持开启。

## 15. AI 回复生成期间上下滚动消息区明显卡顿（2026-11-30 已修）

- **症状**：AI 对话窗口流式回复正在生成时，用滚轮上下滚动消息区出现
  肉眼可见的掉帧/卡顿（用户 2026-11-30 反馈）。生成结束后滚动正常。
- **根因**（三处叠加，都在流式整泡重画这条唯一上屏路径上）：
  1. **尾部每帧整段重渲染**：增量渲染只按「空行 / 闭合围栏」定稿前缀，
     长段落**内部**没有空行 → 每一帧都把整个不断变长的尾段重新过一遍
     Markdown/公式（实测 ~34ms/帧）。段落越长越卡。
  2. **重画撞滚动帧**：每帧 `removeSelectedText + insertHtml` 整泡改写
     让 `QTextDocument` 的行布局缓存作废，滚动帧要重建布局，与重画帧
     冲突即掉帧。
  3. **撤销栈内存**：消息文档默认开撤销栈，每帧整泡改写压入一份整段
     快照，长对话纯浪费内存、拖慢改写。
- **修法**：
  ① `render_mixin._stream_safe_boundary` 重写为**逐行定稿状态机**
     （`_stream_advance_state`）：只要行尾不落在列表/表格/引用/标题/
     未闭合围栏/展示公式（含行内 `$$`/`\[` 定界符逐字符统计净开放数）
     内部，就允许在该换行后定稿——长段落逐行定稿，尾部只剩当前生长行，
     渲染量从「整段」降到「一行」。实证：连续纯文本分块渲染
     (`<div>A</div><div>B</div>`) 与整段渲染 (`<div>A<br>B</div>`) 的
     `toPlainText` 与 `blockBoundingRect` 版式逐字一致，故定稿安全。
  ② `window_mixin._build_view` 给 viewport 装事件过滤器，滚轮事件 →
     `_on_view_wheel` 置 `_user_scrolling=True` 并起 260ms 单发定时器；
     `_rewrite_pending_bubble` 在 `_user_scrolling` 期间**直接跳过**
     （脏标记保留），停滚到点由流式定时器保活轮询补画。重画体
     `setUpdatesEnabled(False)` + `beginEditBlock/endEditBlock` 把
     remove+insert 合并成一帧一次布局。
  ③ `_build_view` 里 `document().setUndoRedoEnabled(False)`（聊天 UI 无
     撤销语义），输入框不受影响。
- **附带修出一个真死循环（重要）**：逐行定稿后 `render_mixin` 会把每个
  中间前缀（含裸 `#`）喂给 `_md_html`。`markdown_render._md_html` 主循环的
  「普通文本行」分支，遇到首行 `startswith("#")` 却**不匹配标题正则**
  （标题要求 `#{1,6}\s+`）的行——裸 `#`、`#hashtag`、`#1`、`#######`——
  收集 `while` 第一次迭代即 `break` 且**不推进 `i`**，外层 `while i<n`
  永不前进 → **无限循环**。流式生成标题时首 token 必是裸 `#`，真机即整窗
  卡死。修法：收集循环 `break` 条件加 `para and` 前置守卫，保证至少消费
  一行。
- **防复发**：
  - `test_stream_scroll`（10 条：逐行定稿增量==全量、增量==整段 toPlainText、
    边界不切围栏/公式、reset 清缓存、滚轮标记/暂停期间文档零改写+脏标记
    保留、flush 保活、完成收尾不受暂停影响、消息文档关撤销栈、重画不累积
    undoAvailable）。
  - `test_markdown_render.test_hash_like_lines_do_not_hang`（alarm 兜底，
    回退成死循环即快速失败）。
  - `test_bubbles_tokens.test_safe_boundary_only_at_safe_line_ends` 更新为
    新签名契约（含 `$$\nx\n$$\ntail` 瞬时 0 / 补一行后 13 的真实边界）。
- **附带教训**：
  1. 流式渲染的「增量」必须做到**只重渲染新增部分**，否则长回复下每帧
     成本随长度线性增长，UI 必然卡。
  2. 逐字符喂渲染器做增量时，渲染器**每个中间态都必须能自洽处理**——
     裸 `#` 这种「半个标题」的瞬时态正是死循环温床。
  3. 滚动掉帧的常见根因是「滚动期间仍在改写文档让布局缓存反复作废」，
     优先让「用户主动操作」期间暂停后台改写。


## 16. 思考过程展示升级：步骤注释 + 可折叠区块（2026-12-01 需求变更）

- **背景**（用户要求，非 bug）：旧展示中步骤行只是生硬状态文案
  （「正在搜索: xx」），思考全文完成后永久沉淀成回答上方的灰色大段，
  既看不懂每步在干什么，也没法收起。
- **新行为**：① 每条工具步骤行经 `send_mixin._annotate_step` 加
  「工具 + 做了什么」前缀（🔍 联网搜索 / 📖 打开网页 / 🐍 运行 Python…，
  内置步骤行用 STEP_THINKING/STEP_ORGANIZE/STEP_SELF_CHECK 常量）；
  ② 步骤+思考全文合并为一个「思考过程（共 N 步）」区块，标题行是
  `think:stream` / `think:<消息id>` 锚点，点击展开/收起
  （`window_mixin._on_anchor_clicked` → `render_mixin._toggle_thinking`）；
  ③ 流式中默认展开（过程透明），完成后默认收起成一行；④ 步骤列表随
  assistant 消息落历史（`_plain_messages` 保留 `steps`，上限 40 条），
  重开会话仍可展开回看。展开态只记在视图消息上，不写回落盘历史。
- **防复发**：`test_serious_mode.StepsBubbleTests` 3 条锁（HTML 渲染与
  锚点、流式全过程+完成收起+点击展开收起、步骤落盘与重开展开）；
  `test_stop_continue_avatar`「换头像保思考」锁改为按关键词匹配新行格式。
  改动 `_bubble_html` 的 steps/reasoning 渲染或 `_annotate_step` 前缀
  格式时，这几条锁会同声。

## 17. 工具轮被 length 截断后重试，气泡出现重复开头（2026-12-03 已修）

- **症状**：认真模式/联网查询里，模型常先吐一句「好的，我来查一下。」再
  发工具调用；若这一轮工具参数 JSON 被 `max_tokens` 截断（`finish_reason
  == "length"`），`run()` 会原样重发本轮。重发后模型往往把同一句开头
  又说一遍，气泡里就出现「好的，我来查一下。好的，我来查一下……」重复。
- **根因**：截断轮的半截正文此时已进 `chunks` 并通过 `sig_delta` 流到 UI，
  但 `run()` 重试分支只 `continue`，没把这段"被丢弃草稿"从累计里剪掉，
  UI 累计区也没回滚。
- **修法**：截断轮重试前，若 `round_text` 非空，按 `round_text` 的段数把
  `chunks` 尾部弹出，并发新增的 `sig_reset(str)` 信号携带回滚后的累计正文；
  `send_mixin._on_reset` 把 `_full_reply` 重置为 `_stream_seed + text` 后
  整泡重画。与自检修正的 `sig_replace` 区分：截断回滚不追加「自检」步骤行。
- **防复发**：`test_quality_continuation.ToolTruncationRetryTests
  .test_truncation_retry_rolls_back_partial_text` 锁「截断轮带正文 → 恰好
  发一次 `sig_reset("")`、最终 done 不含重复开头」。改 `run()` 截断重试分支
  或 `_on_reset` 语义时注意 `sig_reset` 只在有半截正文时发、且不含种子。

## 18. 前情纪要（compaction）仍带默认人设语气（2026-12-03 已修）

- **症状**：`_make_memo` 注释写明"纪要生成不扮演角色"，但生成的前情纪要
  里仍冒出「嗷、嘿嘿、零食汉堡」这类默认奶龙口癖，污染后续上下文。
- **根因**：`build_system_prompt` 对「persona_enabled=True + 空
  persona_prompt」会回落 `DEFAULT_PERSONA`。`_make_memo` 只清了
  `persona_prompt=""`，没关 `persona_enabled`，于是回落逻辑把默认人设
  又塞了回来。
- **修法**：`_make_memo` 里同步设 `cfg["persona_enabled"] = False`。
- **防复发**：`test_persona_models_dnd.MemoPersonaTests
  .test_make_memo_disables_persona` 用假 ChatClient 捕获 system prompt，
  断言不含「最爱零食和汉堡」「扮演并始终保持」（这两个串是默认人设独有，
  FIXED_IDENTITY 与 DEFAULT_PERSONA 共享前 12 字，别拿前缀做断言）。
  新增"后台静默请求"（纪要/标题/标签类）时，务必一并关 persona_enabled。

## 19. 搜索摘要自带换行/编号列表，污染续号与来源提取（2026-12-03 已修）

- **症状**：认真模式多轮搜索后，回答里的 [n] 引用偶尔对不上来源链接区；
  气泡来源里冒出「1. 岳王庙」这类根本不是网页标题的条目。
- **根因**：博查等 provider 的 AI 摘要常含换行，甚至正文里就是
  「1. xx\n2. yy」列表。`_format_results` 原样拼进结果文本后，
  `tools._renumber_results` 的 `(?m)^\d+\.\s` 把摘要内部的行也当成
  结果行重编号（全局续号计数器错位），`_extract_sources` 也可能把
  「N. 标题（url）」样式的摘要行误提成来源。
- **修法**：`_format_results` 里 title/snippet 统一 `re.sub(r"\s+", " ",
  …)` 折成单行——结果文本恒为「每条 = 一行编号行 + 一行摘要行」。
- **防复发**：`test_bing_degraded.MultiLineSnippetTests` 用带换行编号
  摘要的 items 走 格式化→续号→提源 全链，锁「编号不漂移、来源恰为 2 条」。
  新增搜索 provider 时必须复用 `_format_results`，别绕开折行。

## 20. serious_max_tokens 运行时兜底 2048 ≠ 配置默认 4096（2026-12-03 已修）

- **症状**：配置缺 `serious_max_tokens` 键时（老配置/手工删键），认真
  模式长回答被掐短；设置界面明明显示 4096。
- **根因**：三处默认值各写一份且不同步——ai_config.DEFAULT_CONFIG=4096、
  设置页显示兜底 4096、`ai_client.run()` 运行时兜底 2048。
- **修法**：运行时兜底改 4096 并注释「必须与 DEFAULT_CONFIG/显示层一致」。
- **防复发**：`test_serious_mode.SeriousClientTests
  .test_serious_preset_fallback_matches_config_defaults` 断言运行时兜底
  直接取 `ai_config.DEFAULT_CONFIG` 的值。给认真模式加新预设参数时，
  兜底值一律从 DEFAULT_CONFIG 读，别再手抄字面量。

## 21. 质量提升：system prompt 注入「当前日期」行（2026-12-03）

- **动机**：模型不知道今天是几号，「今天星期几/明天的安排/最近的新闻」
  要么瞎猜、要么浪费一轮 get_current_time 工具调用；联网搜索关键词里
  写的日期也可能错。
- **做法**：`ai_client.build_system_prompt` 末尾统一追加「当前日期：
  YYYY年M月D日 星期X…」段落（认真/闲聊都加）；日期可经
  `config["_today"]` 注入供测试固定。具体时刻/教学周仍走工具。
- **防复发**：`test_serious_mode.DateHintPromptTests` 两条锁（固定日期
  两模式都带、缺省=真实今天）。改 prompt 组装顺序时注意日期行恒在最后，
  后台静默请求（纪要/标题）带上它无碍。

## 22. calculator 函数参数错抛 TypeError 逃出处理器，模型收到误导性提示（2026-12-03 已修）

- **症状**：模型写 `sum(1,2)`、`pow(2)`、`min()`、`sqrt(1,2)` 这类函数
  参数个数/类型不对的表达式时，气泡过程里工具返回的是「参数无效：
  calculator 需要 expression 表达式」，而明明 expression 是给了的，模型
  被带偏去反复补 expression 而不是改写函数调用。
- **根因**：`_tool_calculator` 只捕获 `(ValueError, ZeroDivisionError,
  OverflowError, SyntaxError)`；`_CALC_FUNCS[...](*operands)` 对参数不符
  的调用抛 `TypeError`，逃逸到 `ai_client._exec_tool` 的兜底 `except`，
  于是返回该工具的通用 `invalid_msg`。
- **修法**：把 `TypeError` 纳入 `_tool_calculator` 的 except 元组，统一
  给出「无法计算，请用 Python 语法改写」的可执行提示。
- **防复发**：`test_local_tools.CalculatorToolTests
  .test_wrong_arity_function_gets_calc_hint_not_invalid_param` 锁 `sum(1,2)`/
  `pow(2)`/`min()`/`sqrt(1,2)` 四条均返回「无法计算」且不含「参数无效」。
  给 calculator 加新函数时，参数校验失败一律走同一句改写提示。

## 23. 行内 `$` 成对货币被当数学吞掉，回答数字前丢美元符（2026-12-03 已修）

- **症状**：回答里出现「I have $5 and he has $10 total」这类**同一句
  两个货币金额**时，气泡渲染成「I have 5 and he has 10 total」——两个
  `$` 被当成一对数学定界符，中间的「 and he has 」被塞进 <code> 斜体区，
  美元符静默消失，语义被改写。
- **根因**：`markdown_render._md_inline` 的单 `$` 分支只要找到第二个
  `$` 就无条件当数学 span，没有 MathJax 管线（`math_render._looks_like_math`）
  已有的货币歧义消解：opener 后紧跟空白、closer 前紧跟空白、closer 后
  紧跟数字、span 内容是纯数字，任一条成立都该按货币放过。失败分支还是
  `plain.append(s[i:]); break`，一个坏 opener 把整行剩余全按纯文本吐，
  吞掉后面真正的公式。
- **修法**：`_md_inline` 单 `$` 分支补齐与 `_looks_like_math` 同口径的
  `_is_currency_span` 判定 + opener/closer 邻接检查；span 不成立时只
  前进一个字符（`plain.append(s[i]); i += 1`），不吞整行。
- **防复发**：`test_markdown_render.CurrencyDollarTests` 四条——成对货币
  保留 `$`、货币后文跨段的公式照常渲染（`<sup>` 出现且 `$` 计数不丢）、
  真数学不受影响、行尾货币不吞。改 `$` 解析口径时须与
  `math_render._looks_like_math` 同步，两处规则必须一致。

## 24. 行内代码里的图片 markdown 被渲染成图/链接（2026-12-03 已修）

- **症状**：回答里用反引号展示图片语法（如「用 `![描述](https://a.com/x.png)`
  插入图片」），本该原样显示在 <code> 里，实际却直接渲染成了 `<a>`/`<img>`，
  教程类回答没法向用户展示语法本身。
- **根因**：`markdown_render._ImgTokens.tokenize` 对整行做
  `_IMG_MD_RE.sub`，先于行内代码 span 处理，完全不管图片语法是否处在
  反引号区间内（围栏代码块有独立通道所以没暴露）。
- **修法**：tokenize 改为按 `_CODE_SPAN_RE`（`` `+…`+ ``）分段，只对
  span **之外**的片段做图片替换，span 内原样保留、随代码高亮走
  `_md_inline` 的 code 分支。
- **防复发**：`test_markdown_render.InlineCodeImageTests` 三条——行内
  代码里的图片保持字面量、代码外的图片照常出 `<img>`、围栏代码块里的
  图片经占位还原后仍是原始 markdown 文本。给 tokenize 加新语法识别时
  先过 `_CODE_SPAN_RE` 分段，别整行直 substitute。

## 25. `_finish_reply` 保存聊天记录未包 try，磁盘异常直接 abort 进程（2026-12-03 已修）

- **症状**：U 盘拔出/磁盘满/权限变更时回答完成瞬间整个桌宠进程消失，
  没有任何提示。
- **根因**：`send_mixin._finish_reply`（Qt 槽）里裸调 `_history_save`；
  PyQt5 ≥5.5 槽函数内未捕获异常走 qFatal abort——不是「报错继续」而是
  **进程直接没了**（同文件其它保存点如 `_continue_terminated` 都包了
  try，唯独正常完成这条主路径漏了）。
- **修法**：`_history_save(self._history)` 包 `except OSError`，状态栏
  提示「保存聊天记录失败：%s」，UI 流程（按钮复位、气泡定稿）不受影响。
- **防复发**：`test_stop_continue_avatar.FinishSaveErrorTests
  .test_oserror_in_history_save_keeps_window_alive` patch `_history_save`
  抛 OSError，断言槽调用不抛、内容仍落历史、状态栏有提示、按钮复原。
  在 Qt 槽里新增任何磁盘/网络 IO，一律自带 try，别让异常逃逸到槽外。

## 26. 生成中点旧气泡「思考过程」整页重画，流式续写区被破坏（2026-12-03 已修）

- **症状**：回答还在流式生成时点开上一条消息的「思考过程」，当前气泡
  内容瞬间变空或只剩历史内容，后续增量写到错位处，收尾时
  removeSelectedText 还可能删掉别的消息。
- **根因**：`_toggle_thinking → _render_native_history` 无条件整页重画，
  但流式中的 pending 消息在视图历史里没有 `streaming` 快照，重画即丢掉
  续流区，且 `_stream_bubble_start/_end`（UTF-16 坐标）全部失效。同类
  入口 `_redraw_for_images` 早就有 `self._stream_start is not None` 守卫，
  `_toggle_thinking` 系遗漏。
- **修法**：`_toggle_thinking` 取到消息后加守卫：流式进行中直接状态栏
  提示「回答还在生成中，生成完成后就可以展开回看啦」并返回（不做「生成
  中也能展开」——气泡重画时 uuid 重生成，展开状态 key 会失效，最低风险
  是先让路）。当前正在生成的气泡自己那个 think 按钮不受影响。
- **防复发**：`test_stop_continue_avatar.ThinkingToggleDuringStreamTests`
  锁「生成中点旧气泡：`_stream_bubble_start` 不动 + 有提示 + 收尾文档
  同时含旧消息与新内容」。新增任何调 `_render_native_history()` 的点击
  入口，必须先过 `_stream_start` 守卫。

## 27. 删除消息后前情纪要 covers 错位，被跨过的消息永久不进上下文（2026-12-03 已修）

- **症状**：生成过前情纪要的会话里删掉一条消息（或点重试/继续），之后
  模型「忘记」了某几条明明还显示在聊天记录里的内容，怎么追问都想不起来。
- **根因**：compaction 的 memo 是 `{"text", "covers"}`，`covers` 按**条数**
  记录纪要已覆盖到历史第几条。`_delete_reply_pair`/`_retry_failed`/
  `_continue_terminated` 都会删消息，列表一收缩，`covers` 指向的位置就
  往前错位——被跨过的那几条既不在纪要文本里、又不进发送窗口，对模型
  来说永久消失。
- **修法**：`sessions_mixin` 新增 `_drop_session_memo()`（置
  `session["memo"]=None`，下次压缩重算），三条改历史的路径在
  `_session_sync()` 前统一调用。宁可多花一次纪要生成，不能让消息失联。
- **防复发**：`test_stop_continue_avatar.MemoInvalidatedOnHistoryEditTests`
  三条——delete/retry/continue 后均断言 `_session["memo"] is None`。
  今后任何再删/插历史消息的新功能，改 `_history` 结构就必须作废 memo。

## 28. max_tokens/serious_max_tokens/max_tool_rounds 坏值让每轮「网络异常」永不自愈（2026-12-03 已修）

- **症状**：配置 json 被手工改坏（`"max_tokens": "Lots"` 之类）后，
  每次发消息都报「网络异常：…」，看起来像断网，重启、换网络都没用，
  用户完全无从下手。
- **根因**：`http._stream_round` 组 body 时 `int(cfg.get("max_tokens",
  1024))` 直接 int()，坏值抛 ValueError；异常沿 `run()` 的全局
  `except Exception` 被归成「网络异常：%s」——报错名不副实，且请求根本没
  发出去。connect/read timeout 早已用 `_int_cfg` 容错（方案八），数字
  配置键没跟上同一口径。
- **修法**：`max_tokens`、`serious_max_tokens`（ai_client 认真预设）、
  `max_tool_rounds` 全部改走 `_int_cfg(cfg, key, 默认, 1)`，坏值回退默认、
  不低于下限，请求照常发出。
- **防复发**：`test_failure_matrix.BadNumericConfigTests` 三条——闲聊
  body 落 1024、认真预设落 4096、工具轮数坏值不炸循环。新增数字配置键
  读取一律 `_int_cfg`，禁止裸 `int(cfg.get(...))`。

## 29. 附件文件在拖入后被删除/移走，extract_text 抛 OSError 带走整个进程（2026-12-03 已修）

- **症状**：把文件拖进聊天窗后、点发送前，文件被删/改名/移走（网盘
  同步占位、清理软件动过都可能），点「发送」整个桌宠直接消失，连报错
  气泡都没有。
- **根因**：`send()`（Qt 槽）里 `extract_text(p)` 对文本类/.ipynb/PDF
  兜底路径直调 `read_bytes`，OSError 一路逃出槽函数——PyQt5 ≥5.5 槽内
  未捕获异常 = qFatal abort（同 #25 的机制，这次在文件提取侧）。
- **修法**：`extract_text` 定死契约「任何失败返回 (None, 人话说明)」：
  外层包 `except OSError` 返回「文件读取失败：…」，消息照发、附件走
  failed 列表提示；顺带堵 `.ipynb` 顶层是 list/数字时 `data.get` 的
  AttributeError。
- **防复发**：`test_attachments_sessions.FileExtractTests
  .test_missing_file_returns_note_not_raise` 对 txt/md/pdf/ipynb 四种
  后缀逐一断言不抛且 note 含「读取失败」。在 Qt 槽里新增文件 IO 一律
  自带 try（项目铁律，见 #25）。

## 30. .ipynb 提取不截断，大输出笔记本整本灌进上下文（2026-12-03 已修）

- **症状**：附件拖入带大量输出的 notebook（几百 KB 很常见），模型回答
  变慢、其它历史被挤掉，token 用量暴涨。
- **根因**：其它提取路径出口都过 `_clip`（MAX_FILE_CHARS=24000），唯独
  `_extract_ipynb` 直接 `return "\n\n".join(parts), ""` 漏了。
- **修法**：出口改 `return _clip(...)`，与其它格式同口径。
- **防复发**：`test_attachments_sessions.FileExtractTests
  .test_ipynb_long_output_is_clipped` 造 70KB 输出断言截到
  MAX_FILE_CHARS 且 note 含「截断」。新增文件类型提取器时出口必须
  过 `_clip`。

## 31. 原生拖放桥多文件 promise 拖放只投第一个附件（2026-12-03 已修）

- **症状**：macOS 26 Finder 一次拖多个文件进聊天窗（现代 promise 拖放
  路径），只有一两个附件进了输入框，其余静默丢失，无任何提示。
- **根因**：`dnd_bridge.perform` 的 `deliver` 用 `delivered[0]` 做一次性
  闸门（最初为「direct 与 promise 二选一」设计）。但多文件 promise
  拖放时每个 `NSFilePromiseReceiver` 的 reader **各自异步回调、一次只给
  一个路径**——第一批之后的 2..N 个全被闸门吞掉。
- **修法**：提取 `_make_deliver(cb)` 聚合闭包：按路径 `seen` 去重、逐批
  转发（宿主 `_add_attachments` 是追加语义，多次调用安全）；
  `delivered[0]` 仅保留「本次是否至少投递成功」供 perform 返回值。
- **防复发**：`test_persona_models_dnd.DndBridgeTests
  .test_make_deliver_forwards_every_promise_batch /
  test_make_deliver_dedupes_across_batches` 锁「三批各一个全转发」与
  「direct+promise 重叠只投新增」。改 perform 投递链时别再引入一次性闸门。

## 32. 无后缀原图设头像时 `.jpg` 兜底被运算符优先级吞掉（2026-12-03 已修）

- **症状**：把没有扩展名的图片文件设为头像，配置目录里存出
  `user_avatar`（无扩展名）；跨应用查看/复用该文件时认不出类型。
- **根因**：`avatar.set_user_avatar` 里 `"user_avatar" + src.suffix.lower()
  or ".jpg"`——`+` 优先级高于 `or`，表达式恒等于拼接结果（恒真字符串），
  `.jpg` 兜底永远不生效。
- **修法**：加括号 `("user_avatar" + (src.suffix.lower() or ".jpg"))`。
- **防复发**：`test_persona_models_dnd.AvatarResourceTests
  .test_set_user_avatar_falls_back_to_jpg_ext` 用无后缀源文件断言落盘
  后缀 == ".jpg"。「拼接 or 兜底」一律加括号。

## 33. max_tokens 坏值让设置页（BrainDialog）构造即崩，#28 的显示侧同款（2026-12-03 已修）

- **症状**：配置里 `max_tokens` 被改坏（字符串/空/None）后，点「我的
  智能大脑」设置页直接打不开；从会话入口打开「这个奶龙的大脑」时
  （Qt 槽内构造对话框）异常逃逸可 qFatal abort 整个进程。
- **根因**：`login_dialog._load_values` 里 `int(cfg.get("max_tokens",
  1024))` 与 brain 分支 `int(brain.get("max_tokens", ...))` 无容错——
  同函数对 temperature 特意包了 try（注释「配置里可能残留旧值」），
  max_tokens 漏了；该函数在 `BrainDialog.__init__` 里执行，崩在构造期。
- **修法**：两处 `int()` 都包 `(TypeError, ValueError)` 回退 1024，与
  temperature 及协议层 `_int_cfg`（#28）同口径。
- **防复发**：`test_persona_models_dnd.PersonaSwitchTests
  .test_bad_max_tokens_config_does_not_break_dialog` 用 "Lots"/None/""
  三种坏值 + 会话 brain 坏值断言对话框可构造、控件落默认 1024。
  在 `_load_values` 新增数值型配置回填时必须带 try 回退。

## 34. 扫描件 PDF 附件「只读得到标题」；兜底正则遇位图流卡死几十秒（2026-12-03 已修）

- **症状**：拖入拍照/扫描的讲义 PDF（如 Problem4_continued.pdf），模型
  只看到页眉「Problem 4 continued 1 / 1」，正文（整页扫描图）全丢，
  奶龙答非所问；无 pypdf 环境下载扫描件走兜底路径时，提取能卡几十秒
  （send() 在 Qt 槽里同步调用 → UI 冻结），还常混入乱码。
- **根因**：三处叠加。①扫描页只有页眉/页码带文字层，正文全在图片里，
  旧 `_extract_pdf` 没有任何图片通道，pypdf 抽到的页眉被当成「全文」
  返回；②pypdf 分支整段一个 try，任意一页 `extract_text()` 抛异常会把
  已抽好的前 N-1 页**全部扔掉**再降级正则兜底；③兜底路径的 TJ 正则
  `(?:[^\[\]]|\\.)*` 两分支交叠，对图像数据里「[+成串反斜杠」灾难性
  回溯（实测 36 个反斜杠 4.4s，真实位图流按分钟计），且位图流随机撞
  出的 `Tj` 字节被当文本操作符抠出乱码。
- **修法**：`file_extract.py` 四处：①新增系统 Vision（Live Text）OCR 通
  道——文本稀疏页（<200 字）把内嵌 JPEG/PNG 大图交 `VNRecognizeText
  Request` 识别补齐正文；Vision 用 `objc.loadBundle`（scan_classes=
  True，False 不注入类名）动态加载系统框架，零新依赖，缺环即安静降级；
  ②pypdf 逐页独立 try，坏一页跳一页，note 如实报「N 页解析失败」；
  ③兜底先 `BT` 门（文本操作符只会出现在 BT..ET 里）跳过位图流，TJ 数
  组改线性 `\[[^\[\]]*\]`；zlib 解压失败不再整条流跳过，按原文续解；
  ④正文是 CID 十六进制串（`<4E2D…> Tj`）时如实提示「需安装 pypdf」而
  非误报扫描件；累计字符超 MAX_FILE_CHARS 提前停，超大 PDF 不刷全表。
- **防复发**：`test_attachments_sessions.FileExtractTests` 五把锁：
  `test_pdf_one_bad_page_keeps_other_pages`（坏页不连坐）、
  `test_pdf_scanned_page_ocr_merged`（稀疏页 OCR 文本并入且 note 标注）、
  `test_image_only_pdf_hint_matches_ocr_capability`（无字 PDF 的提示随
  OCR 能力变化）、`test_fallback_skips_image_streams_fast`（44 个反斜杠
  的假图像流 5s 内跑完——旧正则在此要 ~20 分钟）、
  `test_fallback_cid_hex_reports_pypdf_hint`。注意：Vision 进程内首次
  OCR 有系统级冷启动（预热后单页 0.1-0.3s），别把 OCR 挪回主线程高频
  路径；`_vision_ocr`/`_vision_available` 任何失败都必须返回 None 不抛。

## 35. macOS 双击 .app 打不开：Finder 启动器绕过项目 .venv（2026-12-04 已修）

- **症状**：双击“奶龙桌宠.app”弹出“找不到包含 PyQt5、QtWebEngine 和
  requests 的 Python”；终端里直接用项目 `.venv` 又能启动。`launcher.log`
  显示 `/opt/homebrew/bin/python3`（3.14）没有 PyQt5，而 App 从不检查
  已经存在的 `nailongpet/.venv`。
- **根因**：`.app/Contents/MacOS/NailongPet` 复制了一套解释器查找逻辑，
  只扫描全局 Python 直接 import 依赖；`启动奶龙.command` / `launch.py` 里的
  `.venv` 优先规则没有被 App 使用。该脚本还残留了另一位用户的绝对路径兜底，
  项目移动后无法自愈。进一步实测：macOS 26 的 LaunchServices 不会让
  shell-script `.app` 读取同处桌面的项目文件，也不会给它弹“文件与文件夹”
  授权框；改脚本后旧 TCC 授权失效，表现为 `/bin/sh`、`pyvenv.cfg` 或
  `launch.py` 统统 `Operation not permitted`。
- **修法**：App 入口改为原生 Objective-C 启动器
  （`desktop/macos_launcher.m` + `build_macos_launcher.sh`）：先用一次显式
  文件读取触发 macOS 的桌面文件夹授权，再优先用项目 `.venv`（缺失时用任意
  Python 3）调用 `launch.py`。依赖判断、自动创建/补齐 `.venv` 仍由
  `launch.py` 负责（`--no-bootstrap` 可关闭），`run_tests.sh` 默认也优先用
  该 `.venv`。`Info.plist` 补桌面/文稿目录用途说明，供系统授权框展示。
- **防复发**：`nailongpet/tests/test_launch.py` 锁六条——原生启动器必须调用
  项目的 `launch.py`、不得含硬编码用户目录、bundle 内可执行文件必须是
  Mach-O、项目解释器必须偏好 `.venv`、自动引导只接受
  PyQt5 有 wheel 的 3.9-3.13、缺 `.venv` 时必须先创建再装依赖。实际
  `.app --selftest` 还验证了完整启动链
  （退出码 0，菜单路由/课表/资料面板均创建成功）。

## 36. Python 3.9 回归：SimpleNamespace 里的 staticmethod 不可调用（2026-12-04 已修）

- **症状**：全量闸门在 Python 3.9 的项目环境里，`test_copy_retry_totals`
  8 条、`test_persona_models_dnd` 6 条报
  `TypeError: 'staticmethod' object is not callable`；生产请求逻辑本身正常。
- **根因**：测试替身用 `SimpleNamespace(post=staticmethod(fn))` 注入请求函数。
  Python 3.9 的 `staticmethod` 对象在模块/普通对象属性上不会自动解包，也不可
  调用；较新解释器的行为掩盖了这个写法问题。
- **修法**：`SimpleNamespace` 直接挂函数（`post=post` / `get=fake_get`），
  去掉无意义的 `staticmethod` 包装。
- **防复发**：上述两个模块现已纳入 Python 3.9 全量闸门并通过；测试替身直接
  放可调用函数，不依赖解释器对描述符的差异。

## 课表模块：导入通道是**故意删掉**的，别当 bug 修回来

- **症状**：面板工具栏只有「＋课程 / ＋课节 / 学期 / 导出 / 刷新」，没有「导入」；
  `timetable/aiimport.py`、`textract.py`、`campus*.py`、`htmlgrade.py`、`ics.py`、
  `sources.py` 都不存在，`TimetableService` 也没有 `import_json / import_ics /
  sync_canvas / detect`。
- **原因**：2026-12-04 用户明确要求"把课表部分接入 canvas 与 ai 识图功能去掉，
  改成纯手动添加课节与时间"（随后确认连 i西湖抓取、ICS/JSON 导入一并删除）。
  课表从此零联网、零账号、零文件依赖，只有 SQLite + 手动增删改。
- **修法（若将来要恢复）**：从 git 历史里找回 `5bbd…`/`e1ed3ba` 时代的
  `timetable/` 目录，并按当时的 `gui_check.py` 恢复对应自检段；
  恢复时记得同步补 `data/imports/`、`.gitignore` 与 requirements。
- **锁**：`tests/test_service.py` 只保留手动路径用例（33 个），
  `tests/test_app_routing.py` 锁住 `auto_attach=False` 的路由；
  `tools/gui_check.py` 的 [12] 用 `save_settings(periods=...)` 而不是导入来改作息。

## 37. 仓库精简：删除未引用的旧骨架、探针和重复入口（2026-12-04）

- **背景**：课程项目按四人分工保留 `dialogue/`、`NailongPet_Materials/`、
  `NailongPet_Timetable/`、`desktop/`、`canvas/` 等目录，但根目录和若干
  子目录仍残留早期原型。
- **删除项**：根目录 `pet_core.py`、5 个 `dnd_*.py` 拖放探针、动画占位
  标记文件；未被代码引用的 `ai_idle_*`、`idle_sheet_procedural*`、
  `idle_sheet_before_origin_main.png` 备份素材；旧界面截图；资料库重复的
  `materials/integrate.py` 与嵌套依赖清单；课表重复的 `run_all.py` /
  `run_all.bat` 整套启动器。
- **保留原则**：统一入口始终是 `nailongpet/app.py` 与 `nailongpet/launch.py`；
  四个分工目录及其独立面板/测试入口保留。`timetable` 仍可用
  `python -m timetable.panel` 单独调试，资料库仍可用
  `python -m materials.panel` 单独调试。
- **顺带简化**：课表去掉已失效的 `--source`、`initial_source`、导入结果类、
  空导入代码段和重复数据源缓存字段；桌面入口去掉临时诊断文件写入；清理
  生产代码与测试中的未使用导入/局部变量。网页自检改为使用
  `sys.executable`，不再依赖系统里恰好存在 `python` 命令；打包脚本在
  macOS/Linux 使用系统 `zip`，Windows 继续使用 PowerShell。
- **验证**：最终以 `./run_tests.sh` 全量回归为准。后续若需要旧原型，从 Git
  历史恢复，不要把旧副本重新放回仓库根目录。

## 38. 第二轮代码精简：删除无调用的兼容状态与辅助函数（2026-12-04）

- **删除项**：`ui_kit.py` 中仅供旧无边框窗口使用的 `TitleBar`、原生拖动
  监视器和重绘闸门；聊天窗口若干从未读取的流式状态字段；未调用的
  `_session_title_of`、`_update_streaming_bubble`、`_remove_pending_bubble`、
  `_clear_pending_images`、`_callback_for`、`_xml_text`。
- **资料库/课表**：删除未调用的 `open_material`、`reindex_all`、`is_busy`、
  `week_overview`、`empty_reason`、`parse_weekday`、`Term.from_dict`、
  `Store.touch` 等辅助入口；保留面板实际使用的打开、搜索、导出、增删改和
  独立调试入口。
- **课表入口**：`timetable.integrate` 不再复制一套桌宠探测、菜单包装和
  命令行启动逻辑，只保留统一入口实际使用的 `TimetableIntegration` 面板
  生命周期；旧的 `tools/integration_check.py` 一并删除。独立面板仍走
  `python -m timetable.panel`，统一应用仍走 `nailongpet/app.py`。
- **成品化**：删除与桌宠运行无关的 `desktop-pet-site/` 教学网页及其 Node
  测试链；所有模块内的 `run_*.bat` 和重复启动脚本删除，根目录只保留
  `启动奶龙.bat` 与 `启动奶龙.command`。成品 zip 由运行所需源码、素材、
  依赖清单和说明组成，不包含测试、工具、缓存或日志。
- **聊天装配**：`chat_window.py` 不再复制导入几十个 common/markdown 名字；
  旧脚本和测试仍可通过模块兼容层读取 common 工具函数、注入临时存储路径和
  假 `ChatClient`。
- **验证**：删除后对话、课表、资料库、Canvas、桌宠和启动链全量测试通过。
