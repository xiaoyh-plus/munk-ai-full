# 本地改动登记（LOCAL PATCHES）

本仓库不是上游分支的延续，而是**钉在一个上游 tag 上的本地基线**。这份文件是改动的完整记录：换基线时，下面那些 file:line 判据 + 已提交的 diff 就是要重放的全部内容。

## 基线

| 项 | 值 |
|---|---|
| 上游仓库 | `chaxiu/munk-ai`（公开，Apache-2.0） |
| 基线 tag / commit | `v0.34.1` / `142a678ad8df8822b13a92e5a2a89da6c7244cb3` |
| 本地分支 | `pointcheck-local` |
| 上游现状 | 最新 release/tag 仍是 `v0.34.1`（2026-08-19）。`main`（`824d683`）只多两笔提交，主体是把工程整体挪进 `munk-test/`，`git diff 142a678:src 824d683:munk-test/src` 为空 |

所以本文与代码里的路径一律**不带** `munk-test/` 前缀。明确决定：**不跟踪上游、不考虑版本升级**，代价就是本文件必须完整。取仓库时**别用 `--depth 1`**（浅克隆推不到 GitHub，见 `packages/agents/pointcheck-runner/ENVIRONMENT.md`）。

## 改动面（2026-12-24 现量）

| 类别 | 数量 |
|---|---|
| 改上游**已有**文件（手写） | 51 个，+1078 / −209（P14 那两行 `pyproject.toml` 在里面） |
| 在上游目录里**新增**文件 | 5 个，全在 `apps/web-ui/`（`uiProfile.ts`、`useDeviceDiscoveryQuery.ts`、两条 mutation、一条 spec） |
| 契约产物重新生成 | 2 个（`apps/web-ui/openapi/local-api.json`、`src/shared/contracts/generated/local-api.ts`；78 paths = 上游 75 + 我们的 3 条 pointcheck） |
| 我们自己的子项目 | `packages/agents/pointcheck-runner/`：源码 15 个 `.py`、单测 12 个文件、脚本 8 个 |
| 删掉上游文件 | 0 |

复核口径（这三条就是本文数字的来源，别拿本文当基线）：

```bash
git diff --numstat v0.34.1 --diff-filter=M -- . ':(exclude)packages/agents/pointcheck-runner' \
  ':(exclude)apps/web-ui/openapi' ':(exclude)apps/web-ui/src/shared/contracts/generated' ':(exclude)uv.lock'
uv run --project . python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py   # 176 PASS / 8 INFO / 0 failure（12-24 现跑；INFO 是只读观测项——本机配置、产物新旧、已删的东西在不在，不计失败）
uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q       # 118 passed
```

下面每条只写**现在的形状**：位置、为什么、换基线怎么判。条目里的测试数与耗时是**它落地那天的数**。**编号按现存条目的顺序连续排（16 条 = P1–P16），撤条目后重排**，所以同一个号只在这份台账与 `packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py` 的标签里成对出现，改号两处一起改；新条目接在末尾，下一个可用号是 **P17**。

## 补丁

### P1 `case.budget` 接进运行参数

- 位置：`packages/agents/runner-agent-api/src/munk/running/runtime_overrides.py:74` 新增 `apply_case_budget()`（`running/__init__.py` 导出）；两处 `build_run_start_params` 各加一次调用——`src/munk/services/running/runtime_host.py:260`、`packages/agents/runner-agent-runtime-local/src/munk_runner_local/context.py:490`。
- 为什么：基线上 `run case` 的 runtime 参数只来自 `resolve_runtime_config()` + CLI flag，表里写的 `max_steps` 没有任何执行消费者。步数预算是成本的第一杠杆：同一条 case，30 步时 92,827 input，限到 1–2 步后 7–14K。
- 形状：**优先级是 表 > config/CLI**，不是 CLI > 表。`runtime_overrides` 到这一层已是 config 与 CLI 合并后的扁平字典（`src/munk/runtime.py:186-212`），无法区分某个键来自哪里；要保住"命令行压倒表"得在请求模型上多带一份显式键集合，改动面 4 个文件以上。点检表是每行成本的契约，让行自己封顶更符合用途。
- 判据：`grep -rn "apply_case_budget" src packages`；上游若已让 `budget` 参与 runtime 解析则本条作废。

### P2 judge 的读屏工具轮做成可关（成本开关）

- 位置：`packages/agents/judge-agent-runtime-local/src/munk_judge_local/`——`tool_models.py:22` 新增 `DEFAULT_JUDGE_TOOL_BUDGET = 2` 并作 `JudgeRunDeps.tool_budget` 默认值，`agent.py:66/85` 加 `tool_budget` 形参并把注册改成 `if self._tool_budget > 0`，`service.py:29` 新增 `_resolve_judge_tool_budget()` 从配置读；配置字段 `src/munk/config/schema.py:45` `AgentModelConfig.tool_budget: int | None`。
- 为什么：基线那发真机 run 里 judge 的第二轮只新增 608 token 内容，代价是把整段 prompt 连同同一张截图重发一遍（13,615 ≈ 单行 33,753 的 40%）。`tool_budget: 0` 后单价约 **5.9×**、整发耗时约 **1.7×**（12-17 模拟器实测：004/005/006 各 3,899–4,051 token / 22–25 s，对照 12-10 那次 budget=2 的同表单行 23,829 tok / 40.07 s，`judge_tool_calls.json` 全为 `[]`）。这四行里没有一行是"读不到屏"造成的 inconclusive。
- 生效方式：profile 配置 `local.agents.judge.tool_budget: 0`，**不进仓**；默认仍是上游的 2。**这是为省额度设的，不是选定的默认值**，正式用要回 2。复杂行（多屏对比、要回看中间帧）仍未测。
- ⚠️ 重打时那个 helper 必须放在 `class JudgeRuntimeService` **之前**：插进类体里 `judge()` 就成了嵌套函数，真机报 `'JudgeRuntimeService' object has no attribute 'judge'`（只看 diff 看不出来）。
- 判据：`grep -rn "DEFAULT_JUDGE_TOOL_BUDGET" packages/agents/judge-agent-runtime-local`。

### P3 设备发现按工厂做故障隔离

- 位置：`src/munk/adapters/shared/device_queries.py:44` 新增 `discover_devices()`（逐工厂 `try/except` + `_logger.warning`）、`:23` `list_devices_payload(None)` 回 `discovery_failures`；`payload_models_device.py:21/28` 新增 `DeviceDiscoveryFailureData{runtime,message}` 与 `DeviceListData.discovery_failures`；`payload_models.py` 再导出。
- 为什么：基线上不带 platform 的分支会遍历所有已注册设备工厂，iOS 工厂缺 sidecar 产物时抛异常且没被隔离，直接把整个 `/v1/devices` 带崩成 500。首页 / 运行记录 / 运行详情 / 定时任务 / 设备五页因此整片空白，Case 详情页的 Run 按钮永久置灰。
- 形状：`items` 只放真设备、失败另列——**不降级成一条 "unavailable" 设备**，那样它会出现在下拉里、能被选中，然后 run 报一个和真因无关的错。显式带 platform 的路径语义不变（单工厂、失败仍抛：要 iOS 就该看见 iOS 为什么没有）；`list_discovered_devices()` 保持原签名，所以 `count_connected_devices()` 与设备解析不受影响。新增响应字段对两个 MCP handler 与前端向后兼容。**动了上游 Python，必须重启 `munk serve`。**
- 判据：`grep -n "def discover_devices" src/munk/adapters/shared/device_queries.py`；新基线上还要确认失败平台是"被吞"还是"被报告"。

### P4 设备页把失败的平台念出来（P3 的前端半边）

- 位置：`apps/web-ui/src/shared/api/recording.ts:295-332`（`DeviceDiscoveryFailure` / `DeviceDiscoveryResult` / `listDeviceDiscovery`，`listDevices` 改成薄封装）、新文件 `features/devices/queries/useDeviceDiscoveryQuery.ts`、`features/devices/pages/DevicesPage.vue`（失败卡；平台名走既有 `devices.filters.*`，原因直接用上游原文）、两份 locale 的 `devices.discoveryFailed`、`__tests__/DevicesPage.spec.ts`。
- 形状：queryKey 走 `['devices','discovery',platform]`，与 `useDevicesQuery` 的 `['devices','list',platform]` 分开，避免两种数据形状撞同一个缓存键；其余 8 处调用方不动。**不重生成 openapi 快照**——为多一个可选字段重生成会把无关漂移扫进 diff，且 `listDevices` 本来就用内联类型。
- 未做：其它页面的下拉仍不解释"为什么少了一个平台"。
- 判据：`grep -n "discovery_failures" apps/web-ui/src/shared/api/recording.ts`。

### P5 `run_plan` 的进度上报补必填的 `phase`

- 位置：`src/munk/services/plan_execution_service.py:123`、`:134`、`:156` 三处 `_update_operation_progress(...)` 各加一个 `phase="running"`。**只有这三行**，模型和构造器都没动。
- 为什么：基线上整表入口 `POST /v1/run/plan` 约 95 ms 报 `phase: Field required`，run 目录只落 `plan.json`。点检的用法本来就是"一张表跑完看报告"，这个入口坏着整套东西就没法交付。
- 为什么不是别的写法：`_validated_subset_model_dump`（`payload_normalization.py:249-253`）只校验核心那半、非模型字段原样保留，所以四个计数字段从来不是问题，唯一缺的就是 `phase`；**不能**改用上游的 `build_run_plan_progress_payload`（它只认 `current_child_*` 词汇、内部 `model_dump(exclude_none=True)`，走它反而把前端要读的 `total_cases` / `completed_cases` 丢掉）。值取 `"running"` 是抄上游自己的用法。读侧不需要动，**不用重生成契约**。残留一处：父操作收尾不写终态 phase（停在 `running` 而 `status=succeeded`），前端不读，暂不修。
- 验证：12-17 空 plan 0-token 端到端（`op_20261217104246_284b6635` succeeded、`token_usage: null`）；12-18 真表 5 行（`op_20261218051341_5ae2fdda`，5 条子操作各自落 5 张截图，children 全为 0）。
- 判据：`grep -n "_update_operation_progress(" src/munk/services/plan_execution_service.py` 看是否已带 `phase=`。**上游没有这条修复，必须自维护。**

### P6 web-ui 入口收敛（写死在源码里）

- 位置：新文件 `apps/web-ui/src/shared/lib/uiProfile.ts:3`（`POINTCHECK_HIDDEN_ENTRIES = ['schedules','recording','apps','cloud','ai-plan-creation']` + `isEntryPointShown`）；接四个消费点——`app/shell/navigation.ts:36`（侧边栏本来就 100% 由路由表的 `meta.sidebar` 派生，所以 `routes.ts` 一字未动，隐藏靠 feature 名而不是路由标志）、`features/home/pages/HomePage.vue:166/175`、`features/devices/pages/DevicesPage.vue:190`、`features/tests/components/TestsShellActions.vue:40`。放 `shared/lib` 是因为 `features/*` 不能反向依赖 `app/*`。
- 为什么写死、不用构建开关：**构建期开关的效果只有在每台机器每次构建都记得带那个变量时才存在**——同一份仓、同一个 commit，不带 env 重建出来就是上游全量菜单，操作者只会理解成"这个改动没生效"。写死之后"clone → build → 起服务"就是交付形态，没有第二步真相。
- 代价（本条新增的上游测试改动）：`app/__tests__/AppShell.spec.ts` 三条 + `features/home/__tests__/HomePage.spec.ts` 两条原来钉的是"录屏/定时/新建入口在"，现在极性被翻——它们钉的是**交付形态**，恢复全量菜单要一并翻回去。
- 影响面：只藏入口，路由与页面都在（直连 `/recording` 仍渲染工作台）；已落库的 schedule 照旧被后端执行；`RunPlansPage.vue:204` 那个「Enable schedule」复选框**没藏**（同页三条用例依赖它），所以勾上仍能建出侧边栏看不见的 schedule；顶部下拉标题仍是 `tests.createTitle`，展开后只剩「导入」。恢复全量菜单**只有一个办法**：改那个集合 + 翻回断言。
- 重建页面（`dist` 不进仓，每台机器自己 build，**不带任何环境变量**；node/pnpm 用链路自己下的那颗，见 P13）：
  `export PATH="$PWD/dist/runtime-dev/sidecars/node/bin:$PATH"` → 仓库根 `pnpm install --frozen-lockfile` → `pnpm --dir apps/web-ui run build-only`。
- 判据：`grep -n "isEntryPointShown" apps/web-ui/src/app/shell/navigation.ts`。页面这块的判据在 `verify_upstream_patches.py::check_ui_entry_profile_is_hardcoded()`（13 条），不在文档。

### P7 页面「导入」吃点检表，还能只说一句话

- **上游前端**（本条真正的上游改动）：`features/tests/components/ImportPlanDialog.vue`——`accept` 加 `.csv`/`.xlsx`（原来只有 `.json`，浏览器层面就选不到表）、`:113` `TABLE_FILE_RE` 按扩展名分流（表走 `readAsDataURL` 拿 base64，**不在前端 parse、不校验 `cases[]`**）、有警告时停在弹窗念完再让跳转（第二次点主按钮只跳转，不会导出第二个 plan）；`shared/api/tests.ts:90` 一个 `postPointcheck()` 供两条 POST 复用（**后端 `warnings` 与错误 message 是唯一文案来源，前端不再抄一份**）；新增 `features/tests/queries/useTableImportMutation.ts`、`useTableFromWordsMutation.ts`；locale 加 `tests.import.*`。JSON 分支的校验与提交体一字未改。
- **我们包里**（不算上游改动）：`src/pointcheck/table.py`（`locate_header` 在前 10 行里认表头，上面的行按标题跳过并警告）、`xlsx.py`（零依赖 zip + ElementTree，按 zip 头认，看到 DTD 直接拒）、`table_plan.py`（CLI 与页面共用一份 `to_case`，免得两份漂移）、`table_import_api.py`（`POST /v1/pointcheck/plans:import-table`、`POST /v1/pointcheck/plans:from-words`）、`nl_table.py`（prompt 带 canonical 表头 + 仓里现成表两份锚点，写死"「入口」只在给过 Android 动作名或 包名/.Activity 时才填，**绝不自己编一个入口**"）。**落库只走上游 `PlanImportService.import_plan`，没有第二套校验和存储**；生成物只落到"表"这一层，所以表格式仍是唯一真相，改完能下载回来人工修再导（带 BOM，Excel 直接开）。
- 兜底（12-18 用 12 种畸形表打真路由逐条验过）：编码不认识（含改名的 `.xls`）→ 422 `table_encoding_unsupported`；认不出表头 → 422 `table_header_not_found`；空表 / >4 MB / 坏 zip → `table_not_readable`、`table_empty`；App 不存在 → 404；缺列、入口不合法、断言类型不认识、编号重复、尾部说明行 → **200 + `warnings[]`**，plan 照建。落库是原子的（上游先全量校验再 `save`），不会"导了一半"；plan_id 每次重新生成，不覆盖旧 plan。
- 边界：xlsx 日期与数字样式不还原（Excel 把 `001` 存成数字就只能拿回 `1`，已用 fixture 钉成回归）、只读第一个 sheet、`.xls` 不支持；「一句话生成」**要花额度**（脚本通道 `MUNK_POINTCHECK_PROVIDER=script` 可零成本看形状，但那台 serve 会把真跑变成回放，别当日常入口）。
- 判据：`grep -n "plans:import-table" apps/web-ui/src/features/tests/components/ImportPlanDialog.vue`；若上游自己支持表格导入或 importer 透传了验收标准（见撤销表"验收标准那一维"），本条与之合并。

### P8 runner runtime 改由配置选名

- 位置：`src/munk/config/schema.py:62`（`RunnerRuntimeConfig{runtime_name}`）、`resolve.py:195`（`resolve_runner_runtime_name`）、`config/__init__.py`（导出）、`src/munk/services/running/service.py:180`（`create_runner_runtime(..., runtime_name=…)`）；`packages/agents/pointcheck-runner/pyproject.toml` 声明 `munk.runner.runtimes` 的 `pointcheck`。
- 为什么：两个 runner runtime 并存时 `resolve_runner_runtime_factory()` 支持按名字取（`runner-agent-api/src/munk/running/runtime.py:41`），**只有调用侧**永远不传，于是直接抛 `RunnerRuntimeConflictError`。缺的只是 1 行传参 + 一个配置字段，不需要在运行期替换模块全局。
- 形状：**刻意不给默认值**——不写这条配置就是"没选"，由上游抛冲突、原文列清 available，比在我们侧猜一个默认诚实；`runtime_name=None` 时其余调用方行为逐字不变。**改过 pyproject 的 entry point 必须重装这个包**（元数据是装包时烤进 dist-info 的，本机第一次就漏了这步）。
- 判据：`grep -n "runtime_name" src/munk/services/running/service.py`；上游若自己从配置读或加了 `--runner`，撤掉这三处，只留 pyproject 的声明和配置那行。

### P9 两条 post-run 子操作做成配置开关

- 位置：`src/munk/config/schema.py:66`（`PostRunChildOperationsConfig{knowledge_post_action=True, optimize_case=True}`）、`resolve.py:209`（`resolve_post_run_child_config` + `ResolvedPostRunChildConfig`）、`src/munk/services/running/post_run_child_operations.py:26`（`run_case_completion_hooks` 加 `resolved_config` 参数并过门）、`src/munk/services/running/operation_service.py:63/255` 把已持有的 `resolved_config` 传进去。
- 为什么：上游默认这两条都开着，行不 passed 就自动追子操作。实测代价 **18,189 input**（12-08）与 **32,870 input**（12-09）——那两轮 runner 和 judge 都是 **0 请求**，钱全花在这条子操作上（两次都崩在半路，embed 模型补齐后没重测，所以这个量级只能当下限）。更糟的是**卡片内容是错的**：那次把失败归因成"iOS device bridge build output missing / Device discovery repeatedly fails for 'ios'"，workaround 写"跑 Android 用例前先补齐所有 sidecar"，即把 **P3 那条例行 warning 当成了因果**（真实原因是当时那条 `adb shell uiautomator dump` 通道等不到 idle，该通道已随 P16 删掉）——这种内容进了知识库会污染 plan 侧召回。用户 12-10 定的是"**这个功能要留，但先关掉，等 AI 通道稳了再打开**"——所以要的是一条**开关**，不是删能力。
- 形状：默认 True（= 上游行为，不写配置什么都不变）；门加在 `run_case_completion_hooks` 是因为单行和 plan 的子 case 都汇到这一个函数、且两处都拿得到 `resolved_config`——一个门覆盖两条入口。上游**本来没有**这道门（`OptimizeCasePolicy.should_trigger` 只看 judge 写的 `needs_optimization`）。判定、产物、时间线、页面全在 hooks 之前落盘，关门不动它们；`resolved_config` 是可选参数，第三方调用方不破；两个键互不影响。本机 profile 两条都设 `false`。
- 开回来：把 `local.post_run.knowledge_post_action` 设 `true` 并重启 serve（另一个键独立），**且装环境的取件链要跑到**——读写两侧都吃那颗 embed 模型（`agent-base/src/munk/app_knowledge/build_service.py:153-159` 校验模型目录，`services/knowledge/loader.py:23-33` 只在**零卡片**时才走 document-backed），没有"只用读、不碰写"的中间态；模型怎么取、落哪见"运行期依赖"第 2 条。刻意**保留**的是能力：plan 召回、卡片 review/approval 流水与整页 UI 一直在，关掉的只有"自动写卡"。开回来还会看到一处已知的难看：那条子操作 `request_json` 的 `case_title` 填的是 judge 那句 summary，不是用例标题。
- 判据：`grep -n "resolve_post_run_child_config" src/munk/services/running/post_run_child_operations.py`；上游若自己加了开关，换官方键并撤掉我们那三处（含两处 `resolved_config=` 传参）。

### P10 Local API 加扩展点 `munk.local_api.routers`

- 位置：`src/munk/adapters/local_api/app.py:36/41`（`LOCAL_API_ROUTER_ENTRY_POINT_GROUP` + `include_plugin_routers()`）、`:147`（`create_local_api_app` 里调用）；我们的包在该组挂两条：`pointcheck_table` → `pointcheck.table_import_api:build_table_import_router`、`pointcheck_readiness` → `pointcheck.readiness_api:build_readiness_router`。
- 为什么：P7 那条路由原先靠我们自己的 serve 脚本 `include_router`，官方入口没这条。上游给 judge/runner/device/plan 都有 entry point 组，唯独 Local API 没有挂载点——所以补一个**通用**扩展点，而不是把点检硬编码进 `create_local_api_app()` 的 import 表。
- 形状：**顺序有意义**——必须赶在 `build_ui_router()` 的 `/{path:path}` catch-all 之前，否则 `/v1/...` 被前端兜底吞成 200 HTML，那条路静默哑掉。每个插件单独 `try/except`，坏插件只让它自己那条路不通，连 `_logger.warning` 都不让它掀翻整个 app；返回挂载名字列表。没有插件声明时行为逐字同从前。这是刻意的通用化（多一个第三方可挂路由的入口），不是点检专用。
- 判据：`grep -n "LOCAL_API_ROUTER_ENTRY_POINT_GROUP" src/munk/adapters/local_api/app.py`；上游若自己加了插件路由机制，改用官方组名。

### P11 plan 的**判定结论**在页面上看得见

- 位置（只读侧）：`src/munk/adapters/shared/payload_models_operation.py:193-196` 四个可选（默认 0）字段 `verdict_passed/failed/inconclusive/absent_children`；`src/munk/services/operations/query_service.py:325` `_verdict_counts()`，两条读路径都补——自己拼聚合的走 `**` 展开，父记录存了快照的用 `model_copy(update=…)` 按**现查**的子记录覆盖。前端：`features/runs/components/RunParentDetailView.vue:189/205`（`verdict-panel` + `execution-line`）、`pages/RunDetailPage.vue`、`pages/RunsPage.vue`、`shared/api/operations.ts:8` 内联那四个键（沿用 P4 的做法，不为可选字段重生成快照）、locale 加 `runDetail.batch.verdictPanel.*` / `execution.*` / `runs.axes.verdict`。
- 为什么：基线那一排计数全数的是"流程走到哪"（`failed_children = sum(status=="failed")`），而 `status` 是执行结果、不是判官结论。本机那条真记录显示**失败数 0、已完成 8**，看着像全过，实际 8 行里 2 行判失败、1 行待确认。用户原话："我一直都不知道 plan 的结论是什么"、"已成功和失败的 label 同时显示感觉很突兀"。
- 形状：判定与执行分成两行；四桶之和恒等于子记录数（既不是 passed/failed/inconclusive 的都归 absent）；**总结论那条数据本来就有**（`plan_execution_service.py:322-332` 用每行 verdict 汇总出 plan 的 `status`，再由 `command_helpers.py:87-92` 映射成父操作的 `verification_verdict`），这次只是读出来，没改判定口径。同一条记录上**只挂一颗胶囊**：有 `verification_verdict` 就只显示 `判定 · 失败`，没结论的（还在跑、已取消）才回落显示执行状态——口径抄上游自己的 `RunSummaryPanel.vue:59-64`，不是我们发明的；`verification_verdict` 在取消时恒为 None，所以"已取消"仍出得来。不需要迁移，历史 run 立刻有分桶；新字段带默认值，第三方不传也构得出来。
- 判据：`grep -n "verdict_passed_children" src/munk/adapters/shared/payload_models_operation.py`；页面判据在 `check_plan_verdict_buckets()`（18 条）。哪天官方把"有 verdict 只报 verdict"推广到列表和头部，就删掉我们那三处 `v-if` 与前缀。

### P12 装环境收敛到上游那两条命令（Python = uv 唯一）

- 位置：`scripts/bootstrap_standalone_dev.py`、`scripts/assemble_standalone_runtime.py`、`scripts/runtime_release/assembly.py`（删掉链路开头那步 `ensure_pnpm_available()` + `pnpm run generate:contracts` 与 `_install_playwright_browser()`，改成装好 munk 之后调 `generate_local_api_openapi(runtime_python=…)`）；`src/munk/runtime_distribution/`：`assembly_common.py:36` `DEV_RUNTIME_ROOT`、`:283` `generate_local_api_openapi()`，`build_env.py:130` `PBS_MIRROR_BASE_URL`，`build_env_android.py:27/171` `PLATFORM_TOOLS_MIRROR_BASE_URL` + `download_first_available`，`build_env_downloads.py:68` `download_first_available()`，`registry.py:161` 加 `pointcheck` FeatureSpec（`enabled_by_default=True`）。
- 最终口径一句话：**Python 侧与上游同构**——uv 是硬前置，版本唯一来源是根 `uv.lock`（`uv lock --check` → `uv export --locked` → `uv pip install --python`），链路里既没有"自己下 uv"也没有 pip 兜底；缺 uv 就是第一句 `missing 'uv' executable`，装 uv 发生在链路**之外**（`python3 -m pip install --user uv`）。`install_strategies.py` 与 baseline **逐字相同**。
- 镜像当第一源的理由：**另一台机器实测官方源十几 KB/s 而它并不报错**——上游的 curl 没有 `--max-time`／`--speed-limit`，"慢"永远不会变成异常，把官方源当第一源等于让安装等一小时。换顺序不碰正确性（sha256 与解压后的 `Pkg.Revision` 仍由上游校验）。**顺序写死在源码里，没有开关、没有参数、没有环境变量。**
- 契约那句为什么不抄 root `package.json` 的 `uv run --project . python …`：根 `.venv` 只按根 `pyproject.toml` 那 17 个 `munk-*` 依赖装，里面没有 `munk-recording-agent-api` 也没有 `munk-pointcheck-runner`，而 `src/munk/adapters/local_api/recording_routes.py` 在 import 期就 `from munk.recording import …`（实测从根环境跑就是 `ModuleNotFoundError`）；就算 import 过得去，少装 pointcheck 的那台机器还会**静默**少掉 3 条路由。所以改成用装齐 27 个包的那颗 runtime python。
- 影响面：改过任何 `pyproject.toml` 必须先 `uv run --project . python scripts/update_uv_locks.py`，否则 `uv lock --check` 直接失败（上游原有行为）——**而 `v0.34.1` 签入时就已经不满足这条**（根包写 `0.34.1`、锁里钉 `0.34.0`），新机器不先 relock 必在 bootstrap 第一句抛。`playwright` 这个 pip 包仍在依赖图里（`munk` → `munk-device-web-runtime` → `playwright==1.59.0`，删了 `uv pip check` 就红），删掉的只是"setup 时下载 Chromium"。交付口径只剩一条安装命令 + 它旁边的 `dist/runtime-dev/bin/munk serve`，**命令里没有任何要操作者背的参数或环境变量**；入口不能是裸 `python3 scripts/…`（那三个脚本 import 期就要 pydantic，本机 `/usr/bin/python3` 各实测一次全挂；上游文档还写着裸 `python3`，那三处不改，换基线时别当成冲突）。
- 同时删掉我们那套平行入口：`scripts/setup.{sh,ps1}`、`scripts/fetch_runtime_assets.py`、`config/android-platform-tools-cn.json`、`env/*.txt`、`config/build/locked-requirements.txt`、`scripts/regenerate_locked_requirements.py` 与那批钉住它们的取件用例——同一件事被算了两遍就是第二份真相（版本、校验和、镜像顺序各有一份）。
- 实跑：12-22 夜这台 Mac 端到端跑通（`Checked 141 packages / All installed packages are compatible`、`pip list` 里 27 个 munk 包的位置列全是仓库路径、契约 78 条、`apps/web-ui/dist` 与两个 sidecar 齐、adb 是钉的 37.0.0、`detect.onnx` 在位、启动器写出且 `munk serve --help` 默认端口就是 16888）。最后一次增量重跑 1m51s；**完整一遍的分段耗时没单独计时**。**仍未实跑**：发布链路打包、Windows 侧。
- 判据：`grep -rn "^def probe_uv" src/munk/runtime_distribution` 应**零命中**（Python 侧不该有第二条路）；`grep -rn "ensure_uv_available" src scripts` 应还剩定义加调用点（那就是上游口径）。

### P13 Node 侧回到 pnpm 唯一：pnpm 由项目自己下的那颗 node 提供

- 位置：`src/munk/runtime_distribution/build_env_assets.py:88` 新增 `activate_bundled_pnpm(*, node_dir)`（用 bundled node 当显式解释器跑 corepack `enable pnpm --install-directory <node>/bin`，env 里 `COREPACK_HOME=<node>/corepack`、`COREPACK_ENABLE_DOWNLOAD_PROMPT=0`、registry 按镜像先官方兜；成功后 `os.environ.update(env)` 把 `<node>/bin` 前插进本进程 PATH，上游那句 `shutil.which("pnpm")` 才命中项目内这一颗），`:139` 在 `install_bundled_node_runtime` 末尾调它；`:29` `NODE_MIRROR_BASE_URL`；`:311` 补回 TS 类型腿（`pnpm --dir apps/web-ui run generate:local-api-types`，位置在 workspace install 之后、web build 之前——build 含 type-check，顺序反了就红；这条 P12 早就登记过但代码里一直没有调用点，实测 `local-api.ts` 停在 12-08）；`build_env.py:402/426` 把上游那句 `ensure_pnpm_available` 注回 assets / ios 两个模块，`ensure_scrcpy_server_binary(pnpm_bin)` 签名回上游；`scripts/bootstrap_standalone_dev.py` 与 `scripts/runtime_release/assembly.py` 各加一次"两条腿之前先装 node"（补上游的顺序缺口：`ensure_pnpm_available` 在 prepare 阶段就被调，而装 node 原本只在 copy 阶段）。
- 为什么：给 Node 留 npm 那条路的理由是"npm 是 node 自带的，强制 pnpm 会把机器挡在门外"。这句错在**它以为 node 来自机器**——上游本来就把 node 当运行期产物自己下（v0.34.1 就有），而 node 官方发行自带 corepack。既然 node 是我们放的，pnpm 就能是我们放的，"要操作者再装一个工具"这个前提根本不存在。留着 npm 那条反而一直制造第二种产物形状（npm 树 vs pnpm store）和一次真实的类型漂移（见文末「appium 钉版」那条）。
- 删掉的：`probe_pnpm()`、`ensure_npm_available()`、各函数里的 `use_pnpm` 形参与 npm 分支、`--legacy-peer-deps`、npm 版 `*_source_assets_ready` / `*_fingerprint` 分叉；三份 `package-lock.json`（`apps/web-ui` + 两个 sidecar）删掉并进 `.gitignore`——链路只认 `pnpm-lock.yaml`，npm 那份锁没有读者。`build_env_ios_bridge.py` 退回上游、diff 归零。
- 实跑（0 token、不碰设备）：装一颗临时 runtime 后 `shutil.which("pnpm")` = `<scratch>/sidecars/node/bin/pnpm`（跑之前本机 `which pnpm` 是 `None`）、`pnpm --version` 10.18.3 = 根 `packageManager`、`node --version` v24.4.1、包体在 `<node>/corepack/v1/pnpm/10.18.3` 而 `~/.cache/node/corepack` 时间戳没动 → **shim 与包体都留在项目自己那颗 node 里**；同一次进程内真跑完录屏那条腿（`Scope: all 4 workspace projects / Lockfile is up to date`、契约 mtime 从 12-08 刷新、三条 `/v1/pointcheck/*` 进 TS、页面与两个 sidecar 重出、`fetch-scrcpy-server 3.3.3` 走完）。撞出来一处真错：`activate_bundled_pnpm` 里那行三元括号写歪成 `"bin" / "node"`（两个字符串相除，一调就 `TypeError`）——**串钉抓不到，只有实跑炸得出来**。**仍未实跑**：发布链的 store 软链重写、iOS 桥的 `pnpm -r build`、Windows 侧。
- 判据：`grep -rn "def probe_pnpm\|def ensure_npm_available\|use_pnpm" src/` 应保持**零命中**；`git diff v0.34.1 -- src/munk/runtime_distribution/build_env_ios_bridge.py` 应为空。

### P14 单测接进上游的 pytest 入口，"完全不接手机跑整张表"那条方案整条删掉

- 位置（改上游只有两行）：根 `pyproject.toml:280` 与 `:306`——`[tool.pytest.ini_options]` 的 `pythonpath` / `testpaths` 各加本包一条。跑法用上游本来就有的 `test` extra（`pyproject.toml:68`，没改它）：`uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q` → 108 条 / 12 个文件，**框架只有 pytest 一个**；无 `conftest.py`、无 helpers 模块（全仓实测如此），每个文件自足、只 import 被测包、文件名跟着被测模块。`pointcheck` 不在 `uv.lock` 里，所以 `pythonpath` 那一行是必需项而不是便利。
- 内容：那条方案连同它的执行面一起删——假设备、自己出的报告与命令行入口、三份 demo 夹具、那份 1407 行的回归；执行链从此只有 Munk + 真设备。**代价记账**：响应不是 JSON 后的重试、修正次数封顶、"接不上屏复位重跑"、"宿主已复位时不重复 force-stop"这四条要设备才有分支可走，现在没有用例钉着，依据只剩代码与 12-18 真机那一发。真机路径在用的 `run_rows` / `order_for_reuse` / `ScriptedProvider` 都留着。
- 判据：`git diff --numstat v0.34.1 -- pyproject.toml` 应为 `2 0`；`ls packages/agents/pointcheck-runner/src/pointcheck/cli.py` 应 No such file；verifier 的 `RETIRED_ENTRY_PATHS` / `RETIRED_ENTRY_POINTS` 已把被删的那几个名字纳管——包内任何源码或文档再指着它们就红。聚合跑全仓时另有一处**上游自己的**收集错误（`packages/agents/judge-agent-runtime-local/tests/test_service.py:18`，根 `tests/` 不在本机），别算进我们头上。

### P15 录屏起桥用链路自己下的那颗 node/pnpm

- 位置：`src/munk/services/recording/bridge_manager.py:142` `provisioned_node_paths()`（先按当前 `sidecars_root` 的父目录找，再按 `DEV_RUNTIME_ROOT` 找，解析复用上游已有的 `resolve_recording_runtime_asset_paths()`，**不新增第二套路径知识**）、`:129` `_development_pnpm_bin()`（有那颗用 `<node>/bin/pnpm`，Windows `pnpm.cmd`，没有才退回 `shutil_which`）、`:355` `_start_process()` 把那颗的 bin 顶进子进程 `PATH` 并 `env.setdefault("COREPACK_HOME", <node>/corepack)`。**distribution 那段一个字没动**；`src/munk/cli.py`、`adapters/cli/serve_command.py`、`adapters/local_api/server.py`、`src/munk/config/*` 全部退回上游、diff 归零，改动只剩这个文件约 30 行 + `runtime_distribution` 里那个常量。
- 为什么：交付不能靠宿主机装了什么。本机实测宿主 PATH 上有 node（v22.23.5）、**没有 pnpm**，而上游 dev 那条 `_build_command` 只按进程 PATH 找两者，缺一就抛 `missing local Node.js or pnpm executable for recording bridge`。
- 形状：bundled 的 `bin/pnpm` 是 corepack 的 shim，头一行 `#!/usr/bin/env node`——不顶 PATH 它和它拉起的 fastify 都会漂回宿主那颗；不设 `COREPACK_HOME` 它会退回宿主 `~/.cache/node/corepack` 并联网抓默认 registry，**所以这两项不是可选项**。serve 恢复上游的无条件自启（录屏本身是懒启动的，"起不起桥"与"能不能录"是两件事）。唯一保留的宿主依赖是"从没跑过 bootstrap 的开发机"，那种场合仍按上游从 PATH 找，行为与上游一致。报错不用改前端：两处都找不到那颗时那句原文经 `_error_response` 塞进 503 的 `message`，而 `translateErrorCode` 原样回显。**`DEV_RUNTIME_ROOT` 提成常量并经 `__init__.py` 导出**，bootstrap 的 `DEFAULT_RUNTIME_ROOT` 和这里引用同一符号——写死两处就是第二份真相。
- 实测（三层，0 token）：stub 层钉 bundled 优先 / argv 前后缀逐字仍是上游那句 / PATH 兜底 / 两处都没有时报上游那句 / 两个 COREPACK 变量都在 / distribution 全归上游；真起桥用 `PATH=/usr/bin:/bin:/usr/sbin:/sbin` 起跑（宿主 node 与 pnpm 都看不见）→ 命令第一项是 `dist/runtime-dev/sidecars/node/bin/pnpm`、`lsof` 显示那颗是 `dist/runtime-dev/sidecars/node/bin/node` v24.4.1、`/healthz` 200 且 token 对上、`shutdown()` 后 16900 空；官方启动器起的 serve **自己就把桥拉起来了**。**未验**：页面点"录制"那一发（归用户）；Windows 那条 `pnpm.cmd` 拼法只做了静态核对。
- 判据：`grep -n "provisioned_node_paths\|_development_pnpm_bin" src/munk/services/recording/bridge_manager.py`；`grep -rn "recording_bridge" src/munk` 应保持零命中。

### P16 设备动作全走上游那个 uiautomator2 句柄

- 位置（**上游一个字没动**，"与上游的 diff"那一列不变）：`src/pointcheck/backend.py` 的 `DeviceBackend` 只剩句柄调用——`_hierarchy()` 调 `device.capture_observation_tree()`、`type_text()` 调 `device.input_text()`、`tap()` 调 `click()`、`back()` 调 `press("back")`、`scroll()` 先读 `window_size()` 再调 `scroll()`、`current_activity()` 读 `app_current().surface_identity`、`launch()` / `reset()` 调 `app_start()` / `app_stop()`、`screenshot()` 把 `screenshot_bgr()` 那颗 ndarray 用 `cv2.imwrite` 落进产物目录（抄上游 `loop_step_planning.py:95` 自己的写法）。`munk_runtime.py:305` 把 `context.device` 原样交给 backend。删掉的：整层 adb（`adb_path` / `_run` / `screen_size` / `launch_entry`）、`munk_backend.py` 这个中转文件、多变体轮询、`--windows` 依赖、杀设备端 server 的自愈段（含那次 sleep）、`TEXT_SAFE` 白名单、按窗口几何反推覆盖那套。
- 为什么：全仓只留一条设备通道。旧那条每帧要付 idle 等待（实测单轮 12.1 s、两轮 × 两变体 + 0.6 s 释放 ≈ **每帧多 50 s**，见"永不 idle"那条事实）；句柄这条实测同一屏 **274–559 ms**。中文打字旧那条在 AOSP-16 上必 `rc=255`；句柄这条走 u2 自带的自动化输入法（`com.github.uiautomator/.AdbKeyboard`），**设备上不多装任何东西**——那个 APK 和它的 server 是 Munk 连安卓设备时本来就起的，旧通道是去抢它的 UiAutomation 槽位，新通道是用它。
- 形状（四处不是便利，是判据）：
  1. **抓不到必须响**：上游 `capture_observation_tree()` 拿不到时返回 `None` 而不抛，所以这里要看到 `<node` 才算数。空树会被断言读成"这一行字不在屏上"，而 `PLAN.md:51` 的规矩是"没真正测到的行不进通过率分母"——把抓取失败伪装成产品结论，比跑不起来更坏。
  2. **句柄抛什么都不往上抛原样**：`_call()` 把任何异常收成一种 `DeviceError`，runner 只认这一种执行失败。
  3. **"这一屏归谁"问设备，不从节点几何反推**：屏面只收目标包的节点，整屏属于别的包时过滤后剩什么是运气，任何"这行字不在"的结论都不成立。`check.off_target()` 取 `Frame.activity` 里那段包名（`app_current()` 给的 `包/Activity`），认出去就是 `UNCERTAIN`（`layer="path"`，工具层），不给 `FAIL_PRODUCT`。比对包名前缀也不行——`com.a` 不是 `com.a.intelligence`，`foreground_package()` 只认斜杠前那一段。
  4. **起停只到 App 一级**：复位与被测 App 的冷启动是上游 `start_state.py:229` 在做（`app_stop` + `app_start`，`table_plan.py:37` 给每行都写 `mode: reset`），本包传 `reset_first=False`，只在入口列指向**另一个包**时补一句 `app_start(那个包)`（`munk_runtime.py:319`）。表里的入口列因此只剩包名：动作名和 `包/Activity` 那种直达子页要靠 `am start`，包里不发它（见撤销表"入口列的直达写法"）。代价是样例表从"和首页布局无关"变成"绑这一台 ROM 的走位"，`tables/settings.csv` 十行按 12-24 在 emulator-5554 逐屏抄的原话重写。
- 实测（0 token，emulator-5554，Android 16，简体中文）：句柄层跑通 启动 → 抓屏 → 点按 → 返回 → 回 HOME；同一批探针把设置首页 →「网络和互联网」→ 网络条目、→「已连接的设备」、→「显示和触控」、→「提示音和振动」、滚动到底 →「关于模拟设备」的每一屏原话抄了下来（帧耗时 274–559 ms，39–74 节点），新表的期望值就是这批字。**判定与 runner 循环这轮没重跑**——上一轮四行（001/003/007/008）验的是旧通道的落点与判定，入口收窄之后要重跑。单测 **118 条 / 12 个文件**，`tests/test_backend.py` 钉住抓取失败的三种形状都报错、九种动作逐字交给句柄、截图写出的是 PNG、整层 import 不到 `subprocess`。
- 判据：`grep -rn "adb shell uiautomator dump\|_free_ui_automation\|UI_AUTOMATION_SERVER_PATTERNS\|parse_windows\|TEXT_SAFE\|open_backend\|AdbBackend\|launch_entry\|--activity-clear-task" packages/agents/pointcheck-runner` 应保持**零命中**；`grep -n "self.device\." packages/agents/pointcheck-runner/src/pointcheck/backend.py` 九种动作都在；`grep -rn "foreign_packages\|outermost_package_areas\|OVERLAY_RATIO" packages/agents/pointcheck-runner` 零命中（几何反推那套不留第二份真相）；`git diff --numstat v0.34.1 -- packages/devices` 应为**空**（serial 那行退回上游，见撤销表）。
- 跨包的屏留给人：设置搜索页属 `com.google.android.settings.intelligence`，外部登录 / 分享 / 支付都是这个形状——过滤后 0 节点，`off_target` 认出来以后该行留 `UNCERTAIN`。真要判跨包界面得先放开 `_nodes` 的过滤，那是另一件事。

### 仓库根 `README.md`（唯一被改的上游文档）

顶部 4 行引用块（指向包内 `README.md` / `ENVIRONMENT.md` 与本文件）+ "Build Locally" 那两条命令改成 `uv run --project . python …` 并补一句为什么。判据：`head -8 README.md | grep -c pointcheck-runner` 非 0 且 `grep -c "uv run --project . python scripts" README.md` 非 0。换基线时几乎不会冲突，但会被 `git checkout` 掉，重建方式就是重抄那几行。

## 未改的上游事实（只登记，不在 diff 里）

- **Windows 退出崩**：`bridge_manager.py` 的 `_terminate_process_group` 用 POSIX-only 的 `os.killpg`（except 只捕 `ProcessLookupError`），而 serve 默认起录屏桥，所以 Windows 上每次退出都会 `AttributeError`。`git show v0.34.1:src/munk/services/recording/bridge_manager.py` 里 killpg 就在 409/410 行——**tag 自带，我们这段没动**（该文件相对 baseline 只有 dev 分支那几行，见 P15）。真要修：Windows 分支用 `process.terminate()` + `taskkill /F /T /PID`（`start_new_session=True` 在 Windows 是空操作，不带 `/T` 会留下 node 子进程）。
- **judge runtime 不支持按名选**：`resolve_judge_runtime_factory()` 在装有两个以上 judge runtime 且未传名字时抛冲突，而调用侧 `src/munk/services/judge_runtime.py:9-13` 永远不传。我们没注册第二个 judge runtime（P8 只管 runner），所以今天不触发；**要挂自定义 judge 时这是第一道墙**。`packages/agents/judge-agent-api` 与 `judge-agent-runtime-local/pyproject.toml` 相对 baseline diff 为空。
- **license 元数据自相矛盾**：根 `pyproject.toml:22` 的分类器写 AGPL v3，而 `License.txt` 全文是 Apache-2.0（仓库内 AGPL 字样仅此一处）。任何人接手都会得出"这是 AGPL，不能 internal 用"的错误结论。建议改成 `Apache Software License`。根 `pyproject.toml` 与 `License.txt` 相对 baseline **diff 为空**（上游侧只有 `.gitignore` +2：一条 `package-lock.json` 通吃三处落点，加一行为什么）。

## 撤销掉的事项

登记过、现在**没有代码**。编号按现存条目重排，这些不再占号，所以整张表按事项指。留下的唯一用途是"什么条件下重新打"。

| 事项 | 当时是什么 | 现在靠什么 | 什么条件下重新打 |
|---|---|---|---|
| 三条从未落地的登记 | 曾被当成三条待打的补丁记过 | 复核 diff 后发现**上游一行没改、我们也没改**，属"未改的事实" → 见上一节 | 真要动它们时按新形状另起条目 |
| 录屏自启开关 | `--disable-recording-bridge` + `local.recording_bridge.autostart`，只在起服务时读一次 | serve 按上游无条件自启，起桥认链路自己下的那颗 → **P15** | 上游自己加自启开关时用官方的 |
| playwright 延迟 import | web device runtime 把 `from playwright.sync_api import sync_playwright` 延迟到 `_ensure_browser()` | `playwright==1.59.0` 就在 `uv.lock` 的依赖图里，bootstrap 一次装齐，触发前提没了 | **若上游把 playwright 挪成可选 extra**：`run case --platform android` 会 `load()` 该 group 下全部 factory，未装的顶层 import 连坐 android |
| 设备下拉按平台查 | Case 详情页设备下拉改按当前 app 的平台查 | **P3** 接口侧按工厂隔离后，不带 platform 的 `/v1/devices` 本身就能填上下拉（实测 200，Run Case 可点） | — |
| post-run 开关封在 launcher 里 | 两条 post-run 子操作先关在我们 serve launcher 的进程内 | 同一个开关搬到上游配置层 → **P9** | — |
| 验收标准那一维 | 曾按上游缺陷登记，并给它预留过一个补丁号 | 用户 12-24 定：**点检表没有"哪几行共同验一条需求"这一维，暂时不做** → 条目撤下、不占号 | 表里加了"验收标准"列、往 `/v1/plans:import` 送 `acceptance_criteria` / `acceptance_criteria_indices` 时重开——importer 不报错也不落库（`import_service.py:53-94` 建 plan 时不读那个键，`_normalize_cases` 的白名单里没有它），必须先透传或绕过 importer 直接 `PlanStore.save` |
| 子操作落到另一棵存储树 | 曾按上游缺陷登记并考虑过自己钉 `MUNK_HOME` | 官方 `munk serve` 起进程时自己 `apply_default_home(PROFILE)`，我们只剩这一颗入口 → 事实并到"产物落点"那条，不再占 U 号 | 换掉官方入口（例如直接用 `create_local_api_app()` 起服务）时重开 |
| 录屏桥的 npm 兜底 | dev 分支拼 `node node_modules/fastify-cli/cli.js start …` | **P13** + **P15**（pnpm 由 bundled node 的 corepack 提供） | — |
| node 位置做成配置 | `MUNK_NODE_BIN` 与 `local.recording_bridge.node_bin` 两层查找 | node 装在哪是链路自己的产物，两种布局都不读宿主 PATH → **P15** | 先确认 PATH 这条路**真的**走不通，且优先复用上游已有的键名风格，别再造第三个 |
| appium 钉版 | iOS sidecar 把 `appium-xcuitest-driver` 从 `^11.11.1` 钉成 `11.11.1`（成对改 `pnpm-lock.yaml` 的 `specifier`） | 漂移的成因是 npm 那条腿不看 `pnpm-lock.yaml`（caret 解析到 11.17.7，`RequestConnectionOptions` 里 `platformVersion` 换成 `remoteXPCFacade`，`tsc` 报 TS2353）；P13 之后链路只走 pnpm，实跑报 `Lockfile is up to date` | 若又引入第二条包管理器路 |
| check_env 里的系统 python 判定 | `check_env.{sh,ps1}` 判系统 python 版本（本机 3.9.6 曾被判"必需项未满足"、exit 1，而同一时刻 bootstrap 刚跑通） | 那两个脚本随下一行「只读自检脚本」一起删了。留下的结论：**系统 python 是哪一版不参与任何判定**，它在这条链上唯一职责是 `python3 -m pip install --user uv`（uv 是 Rust 静态二进制，wheel 不挑解释器） | — |
| 只读自检脚本 | 删掉我们那对 `check_env`，配置生效入口收敛到服务端 readiness | 已执行并实跑：verifier 里换成两条反向钉（脚本名进 `RETIRED_ENTRY_PATHS` / `RETIRED_ENTRY_POINTS`），"删干净"这件事自己有判据 | **别抄回来**：只要判据在服务端有一份，客户端那份就只会过期 |
| 自研的 adb 抓取通道 | `adb shell uiautomator dump` 多变体轮询（含 `--windows`）+ 杀设备端 server 自愈 + 按窗口边界判覆盖 | 观测与打字复用上游那个 uiautomator2 句柄 → **P16** | **若某台设备的句柄拿不到树而 `uiautomator dump` 拿得到**：先量出是哪一侧的问题再决定，别默认"再加一条通道" |
| 入口列的直达写法 | 表里入口列填 `android.settings.DISPLAY_SETTINGS` 或 `com.android.settings/.SubSettings`，我们发 `am start -a/-n … --activity-clear-task` 跳到子页 | 入口列只剩包名、起跳只剩 `app_start` → **P16**；子页由操作步骤点进去 | 某台设备上从首页走位到不了那一屏（ROM 布局对不上）时——先量出失败的具体那一屏，再决定补 `am start` 还是换入口形态 |
| `AndroidDevice.info()` 补 serial | `device.py:55` 改成 `info.get("serial") or getattr(self._device, "serial", None)`（真实 uiautomator2 的 `info` 里没有 `serial` 这个键） | 该文件相对 baseline **diff 归零**。这条没有读者：`AndroidDevice.info()` 全仓零调用（`grep -rn "\.info()" src packages` 无命中），设备选择归 Munk（`connect(device_ref)` 收 CLI `--device-ref/--serial` 或页面选中的那台），我们不再自己按 serial 起句柄 → **P16** | 要在 run 记录里写"实际跑的哪台"（M2 的产物维度）时——从传进来的那颗句柄读，别给上游的 `info()` 补键 |

## 运行期依赖（不是源码改动，但换机器必须重建）

1. **Python 环境**：只认 `uv run --project . python scripts/bootstrap_standalone_dev.py`。它建的是 `dist/runtime-dev` 那份 PBS 内嵌 Python。**不要手工建 `.venv`**（本机现在这份是 P12 之前建的，能跑但不是交付路径）。
2. **`detect.onnx`（77 MB）与 `onnxruntime` / `rapidocr`**：取件在 bootstrap 里（`prepare_project_build_artifacts` → `build_helpers.py prepare-icon-model`），落 `packages/shared/perception-sdk-full/src/munk_perception_full/resources/models/detect/detect.onnx`（gitignore）。缺了 run 死在 context prepare 报 `NO_SUCHFILE`。发布口径：**归编译机下载、随离线包分发**，内网机器拿不到该域名。OCR 三个模型随源码入库。同一条取件腿还带 **知识 embed 模型 `nomic-embed-text-v1.5`**（`runtime-version.json` 的 `knowledge_embed_model`，上游 `prepare_knowledge_embed_model()` 验 sha256，落 `packages/shared/knowledge-runtime-local/src/munk_knowledge_local/resources/models/`，同样 gitignore；本机 12-24 在位，`onnx/model_int8.onnx` 137,296,292 字节，`encode_documents` 现测出 `(2, 768)`）。`POST /v1/apps` 建知识索引要吃它，缺了 `build_service.py:153-159` 抛 `knowledge embedding model directory not found` 并被路由翻成 422——12-08 那发撞过，取件链跑通后不再成立。
3. **必须按 lock 装，不能只按 pyproject 下限**：曾按 pip 直接解析过一次，66 个包漂到最新 majors，`pydantic-ai-slim` 1.89.1→2.79.0 删掉了 `Agent(output_retries=...)`（plan / review / runner 三处调用点），表现为 `run failed: Agent.__init__() got an unexpected keyword argument 'output_retries'`。
4. **adb**：Munk 的设备列表只认 `<repo>/android-adb/<os>/platform-tools/adb`，那条查找**不回退 PATH**（`resolver.py:163-167`）但**先读 `MUNK_ADB_PATH` / `ADBUTILS_ADB_PATH`**。所以**别设那个变量、别建软链**："这台下载太慢，先用本机 SDK 的 adb"一旦留在环境里，取到位的钉版（37.0.0）就永远轮不到，而表面上一切正常——那台 Windows 机器上真实发生过。**取件成功 ≠ 生效**，这件事文件在不在是量不出来的：怀疑被盖过就查起 serve 那个进程的环境 `ps eww <pid>`，别改代码。两个镜像源都不通时的兜底不是设变量：把归档放进 `dist/runtime-build/downloads/`（文件名照 `runtime-version.json` 里 URL 的末段）再跑一次，上游照样校验 sha256 与 `Pkg.Revision`。我们的包不发 adb（P16），adb 这条只剩 Munk 的设备 runtime 和 uiautomator2 在用：u2 → adbutils 先读 `ADBUTILS_ADB_PATH`、没有才 `which adb`（`adbutils/_utils.py:91-96`），而上游在连设备之前会 `export_adb_env()` 把解析结果同时写进那两个变量（`src/munk/paths.py:48-53`；run 路径 `runtime_host.py:117`）。**所以同一个坑盖两段**：`MUNK_ADB_PATH` 一旦被人在 shell 里设过，钉版在设备列表和句柄两侧都轮不到。`munk doctor --fix` 只装 Playwright Chromium、adb 那行**只报不修**。
5. **`apps/web-ui/dist` 与两个 sidecar 的产物**（`node_modules`、`dist`、`server.bin`）：bootstrap 建，见 P13。**`fetch-scrcpy-server 3.3.3` 那一步必须真跑到**——`ensureServerBinary` 只做 `fs.access`、`bridge_manager.py` 的 pre-flight 只查文件在不在，两处都不会补下载。GitHub release asset 本机可达；拿不动时才用 `MUNK_SCRCPY_SERVER_BINARY` 手动指路径。
6. **profile 根的 `config/config.yaml`**（macOS `~/Library/Application Support/MunkAI/`、Windows `%LOCALAPPDATA%\MunkAI\`）：模型通道（base_url / model / api_key，**属账号，永不进仓也不进日志**）之外还要 `local.runner_runtime.runtime_name: pointcheck`（P8，少了每行都撞冲突）、`local.post_run.knowledge_post_action: false` + `optimize_case: false`（P9）、`local.agents.judge.tool_budget: 0`（P2）。**生效值只由那个服务进程自己报**：`curl "http://127.0.0.1:16888/v1/pointcheck/readiness?fmt=text"`（P10 挂的只读路由，5 项，判据在 `src/pointcheck/readiness_api.py`；它量不出 `MUNK_ADB_PATH` 盖过钉版，那一维看进程环境）。这几条不是都要重启才生效——`runner_runtime` / `post_run` / `agents.judge` 每次运行现读，改上游 Python 源码才要重启；**不用背这张表，readiness 会逐项告诉你生效值和它是哪一类**。分层只影响**同步**：`SHARED_TOP_LEVEL` 不含前两个键，`sanitize_shared_for_sync` 会把它们剔掉（P2 的 `agents` 是 shared 键、会随团队配置同步）。旧机器 profile 里若还留着 `recording_bridge: autostart: false` 那行，它是被忽略的死值（`MunkConfig` 不声明未知键也不报错），要人自己删——**我们不动别人的机器**。
7. 遥测默认关：`config/defaults.py:78-81` 的 `posthog_api_key=None`，不设 `MUNK_TELEMETRY_POSTHOG_API_KEY` 就不外发。官方入口另有一处行为差别：**MCP 默认开着**（不要就 `munk serve --disable-mcp`）。

## 上游缺陷（没改上游的，由我们的执行链或配置兜住）

- **U1 Windows 控制台把中文打成乱码**
  - 现象：那台机器上跑，控制台里的中文整片变成 ``；Mac 的终端是 UTF-8，不咬。
  - 谁的：分两半。GBK 代码页吃掉中文是 Windows + Python 写 stdout 的行为，不算上游代码错。上游真正的毛病是**步骤轨迹只 `print`、不走 logging**——控制台一崩这段诊断就没了，它的 `run.log` 只有 197 字节就是这么来的。
  - 影响面：只伤诊断，不伤产物。`result.json` 里"亮度""显示和亮度"读得出来（正确 UTF-8）。
  - 兜法：`scripts/run_case.py:134` 给子进程 `PYTHONIOENCODING=utf-8`，并把整段输出 tee 到 `.munk/pointcheck/logs/*.log`。要读步骤轨迹看我们自己的 log + `event_history` / `decision_trace.jsonl`，别看控制台。

## 我们的代码在仓库里的位置

`packages/agents/pointcheck-runner/`，形状与 `packages/agents/runner-agent-runtime-local` 一致（`pyproject.toml` + `src/pointcheck/` + `tests/` + `scripts/` + `tables/` + `fixtures/`）。模块表、三条路线与全部命令在包内 `README.md`，换机器的前置条件在 `ENVIRONMENT.md`，本文件只登记上游侧的改动与缺陷——同一件事不在两处写。三条约定：

- **包名以 `munk-` 开头是有意的**：上游的 workspace 扫描（`config/build/build.yaml` 的段 + `flatten_workspace_projects`）与 `registry.FEATURE_SPECS` 都按包名登记，P12 加了 FeatureSpec 之后 `munk-pointcheck-runner` 才和其余本地包一样被 bootstrap editable 装上（实测 `dist/runtime-dev/python/lib/python3.10/site-packages` 里 27 个 `__editable__*`：根包 + `packages/*/*/` 下 26 个）。反过来，**根 `pyproject.toml` 的 dependencies 里没有我们**——那条列表面向从 PyPI 装 runtime 的路径，我们不在 PyPI 上，加进去只会在装包机上 404。
- **装包与 `sys.path` 两条路都在用，分工不同**：官方 `munk serve` 只认装包登记的 entry point 元数据（P8 的 runner、P10 的两条路由都靠它，`importlib.metadata.entry_points` 不看 sys.path），所以改过 `pyproject.toml` 必须重装一次本包才生效；`scripts/_bootstrap.py` 把仓库 `src`、每个 `packages/*/*/src` 和本包的 `src` 塞进 sys.path，服务的是我们自己的命令行脚本（仓库根按"往上找同时有 `src/munk` 与 `packages` 的目录"确定，不写死层级）。**命名空间包**：`sys.path` 必须是**字符串**条目（`src/munk/__init__.py` 用 `pkgutil.extend_path`，塞 `Path` 对象会让 `munk.running` 找不到，本机踩过）。
- **产物一律落 `.munk/pointcheck/`**（日志、截图、诊断），上游 `.gitignore:42` 已忽略 `.munk/`，没有为它改 gitignore；挂在 Munk 上时 run 产物落 profile 根的 `runs/`——官方 `munk serve` 起进程时 `apply_default_home(StorageMode.PROFILE)` 把 `MUNK_HOME` 钉在 profile 根，派生的子操作只继承环境，于是父子看同一棵数据树（判据：`verify_upstream_patches.py` 的 `serve home:` / `serve seam:` 四条）。**用库形态 `create_local_api_app()` 直接起进程时那条对齐不会发生**，产物会漂到 `<repo>/.munk` 并报"plan 不存在"——我们只剩官方入口，只有测试脚本走库形态。所以那批 run 产物**不在仓库里**。

证据契约（形状错了 judge 就当没有，真机实测）：`decision_trace.jsonl` 按行切证据、只取最后 20 行、每行必须是完整 JSON，行内 `result_summary` 才是给 judge 读的那句话 → **所以"本地判定只是旁路"这句话不成立**：judge 有最终署名权，但它不是独立观测者，我们的断言文字会朝我们的结论倾斜，`runner.py` 里 `result.reason` 的措辞必须和 `result.status` 一致（回归：`packages/agents/pointcheck-runner/tests/test_runner.py::test_model_uncertain_never_claims_local_assertions_passed`）。其余形状：`runner_history.json` 顶层是**数组**，元素字段 `step_index` / `action_type` / `outcome_summary`；屏面文字写成 `observation/frames/step_NNNN.json` 的 `tree_nodes[].{text,content_desc,resource_id,class_name}`（judge 会自己按 case 原文做 `focus_hits`，而不是抄我们的结论）；图集只认 `screenshots/raw|annotated`（PNG 放 `observation/frames` 页面上一条都看不到）；产物 id 带 attempt 前缀（`attempt_0_decision_trace`）。回归：`packages/agents/pointcheck-runner/tests/test_munk_runtime.py`。

## 设备侧的观测与注入通道（ROM / EMM 策略，不是代码缺陷）

| 设备 | 直接发 `adb shell input`（旧通道，**P16 之后不再走它**） | 截图 / 控件树（走设备句柄） |
| --- | --- | --- |
| PAX M9200（`2870000262`） | 拒：`INJECT_EVENTS` SecurityException，rc=255 | 截图可用；控件树走设备句柄这条**没在这台量过** |
| Redmi `2312DRAABC` | 拒：MIUI 要先开「开发者选项 → USB 调试（安全设置）」 | 截图可用（它的关于页含"认证型号"，68 节点）；控件树这条通道**没在这台量过** |
| PAX A960（`1180245619`，PayDroid 14，720x1600） | 可用：`keyevent 4` 真把 Settings 退回 launcher | 截图可用；EMM 策略可动（12-09 当天从"全废"变"通"），不是固件永久限制；控件树按 12-23 的决定不在上面测 |
| **本机 Android 模拟器**（`emulator-5554`，Android 16 / SDK 36，`zh-Hans-CN`） | 可用：`keyevent 4` 1.21 s，`screencap` 1.80 s 出真 PNG | **可用且快**：控件树走设备句柄，四帧 274–559 ms、39–74 节点，关于页不再受 idle 约束（12-23 实测，见 P16） |

- **"永不 idle"是 `adb shell uiautomator dump` 那条命令自己的约束**（它等 idle 才出图，且没有跳过参数——未知参数被当路径静默忽略；动画缩放归零在 M9200 上实测无效），不是设备的属性。Android 16 模拟器在 `Settings$MyDeviceInfoActivity` 上失败签名与两台 PAX 机逐字一致：`ERROR: could not get idle state.`，`dumpsys activity top` 里两个可见、零尺寸、无限动画的 `ProgressBar`。**现通道不经过那条命令**（P16），所以 007 / 008 不再需要跳过——曾登记过"这两行跑不了"，随通道切换作废。
- **AOSP-16 的 `adb shell input text` 打不进中文**（12-17 命令级复现，同机同 emulator：ASCII rc=0，中文 **rc=255** + `InputShellCommand.sendText:393` NPE）。**这是 ROM 侧的实现洞**，不是我们的 adb 写法，也不是上游缺陷。`type_text` 现在**不走那条命令**，改走设备句柄的自动化输入法（u2 自带的 `com.github.uiautomator/.AdbKeyboard`，与 Munk 本来就起的那个 server 同一个 APK），12-23 实测中文写入并在原始树回显、打完 `default_input_method` 还原成 LatinIME。`CAPABILITIES` 里的 `type` 声明仍保留，但今天它后面是一条真通路；**未验**：真机那一发（打字类行走完整 runner 循环）。不要靠改期望值绕过打字行——009 的期望值本身没问题。
- **模拟器必须是简体中文**：en-US 时屏面是 `Wi‑Fi`（中间 U+2011 非断字符）、`Brightness`、`Media volume`，表里的中文断言目标一条都不命中。
- **一个会把人带偏的现象**：复位期间 monkey 挂住那一分多钟里屏幕会落进 PAX 屏保，此时 `mCurrentFocus` 是 `com.paxsz.screensaver/…DreamActivity` 而 `topResumedActivity` 已是 settings；我们 `backend.py` 的 `ACTIVITY_QUERIES` 把 `mCurrentFocus` 放第一条，所以那种时刻 `current_activity()` 报的是屏保——**判断"有没有进到目标页"要信 `topResumedActivity`**。另外关于页**首帧可能是空白的**（`am start` 后立刻拿图只拿到水印），`runner._settle()` 要连续两帧签名相同才算落定，所以真跑时那一屏通常已画完；手工脚本抢在 settle 之前截图就会踩到。
- 换设备后先做三件零 token 的事：`adb devices`、`adb exec-out screencap -p > /tmp/x.png`、`uv run --project . python packages/agents/pointcheck-runner/scripts/check_reset.py --serial <那台>`（它起真句柄、抓每一屏并打印落在哪个 activity）；再加一条只读预检——逐行看目标页的实际文案（007 的期望值"型号"在 A960 的中文关于页上根本不出现，页面写的是"设备名称 A960"，属表迁就 ROM 措辞，改期望值 0 token）。12-09 那次逐行预检的结论：第一个 green 应从 **003 或 006** 里挑。
