# TESTMAP · 对话模块行为锁地图

> 干什么用的：改代码之前先查这张表——**你要动的文件，哪些行为被哪个测试锁着**。
> AI 助手改 `ai_parts/http.py`、`ai_client.py` 这类共享协议层时**必读**：
> 请求次数、重试次数、降级条件都是被断言锁死的契约，改行为必须同一提交
> 更新锁并注明原因（见根目录 AGENTS.md「回归闸门」）。
>
> 运行方式（不需要 pytest）：
>
> ```bash
> # 单模块
> QT_QPA_PLATFORM=offscreen python3 -m unittest \
>     nailongpet.dialogue.tests.test_failure_matrix -v
> # 全量（推荐，任何提交前必跑）
> ./run_tests.sh            # 仓库根目录
> ./run_tests.sh failure    # 只跑名字含关键字的模块
> ```

## 一、高危文件 → 必跑测试

| 改动涉及 | 必跑测试 | 原因 |
| --- | --- | --- |
| `ai_parts/http.py`（SSE 协议/重试/代理） | `failure_matrix` `quality_continuation` `copy_retry_totals` `multiround_e2e` | 请求次数与失败语义是全链路的根 |
| `ai_client.py`（主循环/工具循环/自检） | 上行 4 个 + `verify` `tool_registry` `serious_mode` | 任何 continue/retry 分支都会改变请求数 |
| `ai_config.py`（配置/迁移/人设） | `config_migration` `bubbles_tokens` `persona_cards` | 迁移链 v1→v7 逐版本有特征样例 |
| `ai_parts/websearch.py` | `bing_degraded` `read_webpage` `imgfetch` | |
| `ai_parts/local_tools.py` | `local_tools` `run_files` | |
| `ai_parts/tools.py` | `tool_registry` `multiround_e2e` | |
| `ai_parts/verify.py` | `verify` `quality_continuation` | |
| `chat_window.py` / `chat_parts/*` | `sessions` `attachments_sessions` `serious_mode` `image_preview` `bubbles_tokens` `stream_scroll` | 流式增量渲染/整泡重画/滚轮暂停在 `render_mixin.py`+`window_mixin.py`（见 KNOWN_ISSUES #15） |
| `ui_kit.py`（TitleBar 拖动 / `_WindowPolisher` 重绘闸门 / 原生 Titled 掩码） | `drag_border_jitter` | 无边框窗口的几何只有一个主人：系统接管后 Qt 不得再搬窗；缩放中整窗重绘必须被闸门压住（见 KNOWN_ISSUES #14） |
| `compaction.py` | `compaction` | |
| `markdown_render.py` / `math_render.py` | `markdown_render` `math_render` | 纯函数，跑得快，没有借口；`_md_html` 主循环对「# 开头却非标题」的行必须保证推进 i（裸 `#` 死循环锁，见 KNOWN_ISSUES #15 附带） |
| `dnd_bridge.py`（原生拖放桥） | `persona_models_dnd` | `perform` 投递链：promise 多文件逐批转发、去重，别引入一次性闸门（见 KNOWN_ISSUES #31）；ObjC 回调全程 try/except，异常=qFatal |
| `file_extract.py`（附件文本提取） | `attachments_sessions` | 契约「任何失败返回 (None, 说明) 绝不抛」——在 send() 槽内被调用；所有提取器出口过 `_clip`（见 KNOWN_ISSUES #29/#30） |
| `login_dialog.py`（BrainDialog 设置页） | `persona_models_dnd` | 构造期 `_load_values` 数值回填必须容错（坏配置崩在构造期，见 KNOWN_ISSUES #33）；认真模式锁定/人设三态在 `login_parts/*_mixin.py` |

改完**任意**对话文件，最省事的正确姿势：`./run_tests.sh dialogue`（全量对话模块）。

## 二、核心不变量清单（谁锁了什么）

### 协议层（test_failure_matrix，21 条）
| 不变量 | 断言位置 |
| --- | --- |
| HTTP 5xx：静默重试恰好一次（共 2 次请求），仍失败报错 | `test_http_500_retries_then_fails` |
| HTTP 400 且错误文本点名 `reasoning_effort` → 剔键重发成功 | `test_http_400_named_optional_key_dropped_and_retried` |
| HTTP 400 未知原因 → **只发 1 次**、立即报错不瞎重试 | `test_http_400_unknown_body_fails` |
| HTML 错误页（网关挂了/门户劫持）→ 判失败，报「流式」 | `test_raw_html_body_rejected` |
| 「不带 tools 降级重发」只在错误文本指向工具/函数时触发 | `test_http_400_unknown_body_fails`（反例锁；见 KNOWN_ISSUES #1） |
| SSE 注释行 `: ping`/`event:`/`id:` 必须跳过而不是报错 | `test_sse_comments_tolerated` |
| 半途断流（无 [DONE]）：拿到多少算多少，不挂死不重发 | `test_drop_midstream_yields_partial` |
| 401 报人话并含 "401" | `test_http_401_humanized` |
| 工具碎片缺 index → 按 0 拼接 | `test_tool_fragment_without_index` |
| 同参重复工具调用 → tool 结果加【提醒】前缀 | `test_repeat_same_args_tool_gets_reminder` |
| 端到端：气泡/状态行/用时/历史/按钮复位 | `WindowE2ETests` 全部 |

### 质量修复（test_quality_continuation）
| 不变量 | |
| --- | --- |
| `finish_reason=length` → 自动续写，最多 `MAX_CONTINUATIONS=3` 段 | |
| 只思考没正文被截断 → max_tokens 加倍重试 ≤2 次 | |
| 工具额度用尽 → 注入一次性收尾指令（BUDGET_WRAPUP_*） | |
| 工具轮被 length 截断且已流半截正文 → 重试前发 `sig_reset(回滚正文)`，气泡不重复开头（2026-12-03，KNOWN_ISSUES #17） | `test_truncation_retry_rolls_back_partial_text` |

### 其他关键锁
| 不变量 | 测试 |
| --- | --- |
| 配置迁移链每个历史版本 → 当前 v7，幂等、坏数据兜底 | `config_migration` |
| 自检轮：仅【修正稿】标记才替换草稿；自检稿被截断保留草稿 | `verify` |
| 自检轮固定 `reasoning_effort="none"`（关思考），主回合仍透传用户配置 | `verify` `test_review_round_config_disables_thinking` |
| 自检轮的思考流前插入「自检过程的思考」分隔，与主回合思考区分 | `verify` `test_review_reasoning_separator` |
| 检查解说混进正文（≤300 字含解说措辞、无标记）→ 保留草稿不替换 | `verify` `test_narration_without_marker_keeps_draft` |
| 认真模式来源精选：只留回答真正用到的链接 | `serious_mode` |
| 图片语法 `![n](url)` 不被误当 [n] 引用（来源精选 tier1 判定，KNOWN_ISSUES）| `serious_mode` `SourceFilterTests.test_image_markdown_is_not_a_citation` |
| calculator 对参数类型/个数错的函数抛 TypeError 也在处理器内转「无法计算」，不落通用 invalid_msg（KNOWN_ISSUES #22）| `local_tools` `CalculatorToolTests.test_wrong_arity_function_gets_calc_hint_not_invalid_param` |
| 思考过程区块：工具步骤行带「工具+做了什么」注释；生成中默认展开、完成后默认收起；`think:` 锚点点击展开/收起；步骤随历史落盘、重开仍可展开（2026-12-01） | `serious_mode` `StepsBubbleTests`（`test_bubble_html_renders_steps_and_reasoning` `test_status_and_reasoning_flow_into_pending_bubble` `test_completed_steps_persist_and_toggle`） |
| usage 统计跨轮累计、会话 token 累计 | `bubbles_tokens` `copy_retry_totals` |
| compaction 纯函数：超阈值压缩、不丢最近消息 | `compaction` |
| 前情纪要生成关闭 persona_enabled（否则回落默认人设，纪要带卖萌语气，KNOWN_ISSUES #18） | `persona_models_dnd` `MemoPersonaTests` |
| 搜索摘要含换行/内部编号 → `_format_results` 折成单行，续号与来源提取不漂移（KNOWN_ISSUES #19） | `bing_degraded` `MultiLineSnippetTests` |
| 认真模式 serious_* 缺键时运行时兜底 == DEFAULT_CONFIG 值（显示与实际一致，KNOWN_ISSUES #20） | `serious_mode` `SeriousClientTests.test_serious_preset_fallback_matches_config_defaults` |
| system prompt 末尾恒带「当前日期」行，相对日期/时效搜索有依据（KNOWN_ISSUES #21） | `serious_mode` `DateHintPromptTests` |
| 数字配置键坏值（`max_tokens`/`serious_max_tokens`/`max_tool_rounds` 非数字/None）→ `_int_cfg` 回退默认值（1024/4096/10），请求照常发出，不报「网络异常」永不自愈（KNOWN_ISSUES #28） | `failure_matrix` `BadNumericConfigTests` |
| 成对 `$` 货币（`$5 和 $10`）不被当数学吞掉美元符；判定口径与 `math_render._looks_like_math` 一致（opener/closer 邻接 + 纯数字 + closer 后接数字）（KNOWN_ISSUES #23） | `markdown_render` `CurrencyDollarTests` |
| 行内代码 `![描述](url)` 保持字面量进 `<code>`，代码外图片照常渲染，围栏内图片占位还原不丢（KNOWN_ISSUES #24） | `markdown_render` `InlineCodeImageTests` |
| 回答收尾 `_finish_reply`：`_history_save` 抛 OSError 被槽内捕获，进程不 abort、状态栏提示、按钮复原（KNOWN_ISSUES #25） | `stop_continue_avatar` `FinishSaveErrorTests` |
| 流式生成中点**旧**气泡「思考过程」被 `_stream_start` 守卫拦下（提示稍后），`_render_native_history` 不得破坏续流区；当前气泡自己的展开不受限（KNOWN_ISSUES #26） | `stop_continue_avatar` `ThinkingToggleDuringStreamTests` |
| 删除/重试/继续三条改历史路径必须先 `_drop_session_memo()` 作废前情纪要（covers 按条数计，列表一收缩即错位，被跨过消息对模型永久失联）（KNOWN_ISSUES #27） | `stop_continue_avatar` `MemoInvalidatedOnHistoryEditTests` |
| `extract_text` 契约「任何失败返回 (None, 人话说明) 绝不抛」——文件拖入后被删/移走不得带走 send() 槽（KNOWN_ISSUES #29） | `attachments_sessions` `FileExtractTests.test_missing_file_returns_note_not_raise` |
| 所有文件提取器出口恒过 `_clip(MAX_FILE_CHARS)`，.ipynb 大输出不得整本灌上下文（KNOWN_ISSUES #30） | `attachments_sessions` `FileExtractTests.test_ipynb_long_output_is_clipped` |
| 原生拖放桥 `_make_deliver` 逐批转发 promise 路径（多文件拖放不得只投第一个）、跨批按路径去重（KNOWN_ISSUES #31） | `persona_models_dnd` `DndBridgeTests.test_make_deliver_forwards_every_promise_batch` |
| 头像落盘文件名「拼接 or 兜底」必须加括号：无后缀原图存成 `user_avatar.jpg`（KNOWN_ISSUES #32） | `persona_models_dnd` `AvatarResourceTests.test_set_user_avatar_falls_back_to_jpg_ext` |
| BrainDialog 构造期数值配置回填全部容错：`max_tokens` 坏值不得让设置页打不开/构造崩（KNOWN_ISSUES #33，与 #28 同族显示侧） | `persona_models_dnd` `PersonaSwitchTests.test_bad_max_tokens_config_does_not_break_dialog` |
| PDF 扫描页走系统 Vision OCR 补正文（稀疏文本页+内嵌大图），OCR 助手任何失败返回 None 不抛；pypdf 逐页独立 try 坏页不连坐；兜底正则线性匹配+BT 门（旧写法灾难性回溯卡死 Qt 槽）；CID hex 无 pypdf 时如实提示（KNOWN_ISSUES #34） | `attachments_sessions` `FileExtractTests.test_pdf_one_bad_page_keeps_other_pages` `test_pdf_scanned_page_ocr_merged` `test_fallback_skips_image_streams_fast` 等 5 锁 |
| 划词讲解：selection_reader 探针失败/后端炸/全空白一律 None 不抛（采样线程每 0.6s 调）；选区缓存空白不覆盖、单字符不覆盖；点「讲解划词」→ 浮动卡片 + ChatClient 以独立 history=[] 和讲解 prompt 启动；无选区不弹卡片只写状态栏；连点先 cancel 前一个 client；采样器是 **daemon threading.Thread 不是 QThread**（测试不关窗是常态，QThread 退出时未停会崩在解释器收尾）且随 closeEvent 收干净；卡片**屏幕居中**弹出而非跟鼠标（用户指定「像对话页面一样」，跟鼠标会挂出屏外） | `selection_explain`（全文件 12 锁，含 `test_card_centers_on_screen_not_mouse`） |
| 划词讲解·Electron/剪贴板（2026-12-03 豆包&DeepSeek Harness 实测）：CFBoolean 参数**必须 ctypes in_dll(kCFBooleanTrue)**——NSNumber.numberWithBool_ 被 pyobjc 桥成 Python bool，没有 __c_void_p__，旧写法被 try 吞掉等于开关从未发出；Chromium AX 树静置会拆，focused 读不到时**每轮补发**开关（AXManualAccessibility+AXEnhancedUserInterface）且本轮直接放弃（生效有亚秒延迟）；豆包两开关全拒（-25205）→ 剪贴板 changeCount 作「准选区」兜底源（只在变化时交一次，空白丢弃） | `selection_explain` `test_enable_ax_manual_reaches_syscall`（无 pyobjc 解释器自动 skip）`test_clipboard_new_text_only_on_change` `test_sampler_falls_back_to_clipboard` |

| 头顶讲解按钮（2026-12-03 用户拍板）：按钮钉头顶随窗口移动（installEventFilter 捕 QEvent.Move，拖拽/行走同路）；按下三级取词 缓存→现场AX→剪贴板；无选区=说话气泡占位+摸头动画TODO；有选区=头顶**背景透明**气泡流式讲解、尾巴偏移仍指回头顶；气泡开着再按=收起并 cancel 请求；两个采样器（聊天窗+头顶）**必须各持私有 clipboard tracker**——changeCount 差分谁先看谁吃掉，共享会让一边永远接不到 ⌘C；shutdown 幂等且停线程，PetWindow.quit_app/closeEvent 双路收摊 | `nailongpet/tests/test_head_explain`（全文件 12 锁） |

### 流式渲染与滚动（test_stream_scroll，10 条 / markdown_render 1 条）

| 不变量 | 断言位置 |
| --- | --- |
| 逐行定稿：任意素材逐字喂入的定稿前缀 == 整段一次性扫描的边界 | `test_stream_boundary_incremental_matches_full` |
| 增量渲染上屏文本（toPlainText）== 整段渲染（渲染器等价，前缀只渲一次） | `test_incremental_body_html_identical_for_all_samples` |
| 定稿边界恒落在行尾换行后，绝不切进围栏/展示公式/表格/列表内部 | `test_boundary_never_splits_fences_math_tables` |
| 定稿缓存随 `_reset_stream_pending` 清空（换会话/重画历史不残留旧前缀） | `test_reset_clears_finalization_cache` |
| 滚轮活跃标记 `_user_scrolling` + 停滚 260ms 定时器复位 | `test_wheel_marks_scrolling_and_pause_expires` |
| 滚动期间整泡重画跳过、文档零改写、脏标记保留；停滚后 flush 补画不丢内容 | `test_rewrite_skipped_while_scrolling_then_catches_up` |
| 滚动期间 flush 让流式定时器保活轮询（不丢后续增量） | `test_flush_keeps_timer_alive_while_scrolling` |
| 完成收尾 `_replace_pending_bubble` 不受滚动暂停影响（最终内容必上屏） | `test_finish_replaces_even_while_scrolling` |
| 消息文档撤销栈关闭（长会话不积压整段快照），输入框仍保留撤销 | `test_message_document_undo_disabled` |
| 撤销栈关闭后连续整泡重画不累积撤销数据（`isUndoAvailable` 恒 False） | `test_rewrite_undo_stack_not_grown` |
| `_md_html` 遇「# 开头却非标题」的行（裸 `#`/`#hashtag`/`#1`）不得死循环 | `markdown_render` `test_hash_like_lines_do_not_hang` |

## 三、MockLLM 使用陷阱（写新测试必读）

`tests/mock_llm.py` 按**请求顺序**消费 `rounds` 脚本，**耗尽后返回空 200**——
客户端多打一次请求不会报错，而是"悄悄成功"。这正是 2026-11 三个红灯被
掩盖两周的原因之一。所以：

1. 锁请求次数必须显式 `assertEqual(len(srv.requests), N)`；
2. 失败路径用例，`rounds` 尾部故意放一个「不应该到达」的回答，
   被消费了就会在 `text` 断言上现形；
3. 需要精确控制第 N 次请求的行为时，给每个回合单独放 `{"status": ...}`
   而不是依赖全局 `status=`（全局值会对**所有**请求生效，会掩盖重试逻辑变化）。
