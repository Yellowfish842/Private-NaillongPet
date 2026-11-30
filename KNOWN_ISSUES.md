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

## 14. 无边框窗口拖边框/标题栏大量抖动（2026-11-30 已修）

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
- **防复发**：`test_drag_border_jitter`（6 条锁：系统接管、接管后 Qt
  不得再搬窗、不支持时退回自算、钳制下位置单调无反转且回拖立即生效、
  单次 resize 不关重绘、连续 resize 关重绘并在松手后恢复）。动
  `ui_kit.py` 的 `TitleBar` / `_WindowPolisher` / `apply_macos_native_titled`
  必跑该模块（TESTMAP 已登记）。
- **附带教训**：给无边框窗口做拖动/缩放，先问「谁拥有这扇窗的几何」——
  Qt 自算和系统原生只能留一个，混用必然抖。

