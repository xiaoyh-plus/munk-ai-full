# 本地改动登记（LOCAL PATCHES）

这份文件只登记**现在还生效**的上游改动：改之前用户看到什么、改完变成什么、代码落在哪、换基线时怎么确认它还在。被撤掉的写法不进这份文件——git log 是它们的记录处。

编号是条目的 id，**发出去不回收**：现存 16 条，下一个可用号是 **P21**。同一个号只在这份台账与 `packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py` 的标签里成对出现，改号两处一起改。条目里的测试数与耗时是**它落地那天的数**。

## 基线

| 项 | 值 |
|---|---|
| 上游仓库 | `chaxiu/munk-ai`（公开，Apache-2.0） |
| 基线 tag / commit | `v0.34.1` / `142a678ad8df8822b13a92e5a2a89da6c7244cb3` |
| 本地分支 | `pointcheck-local` |
| 上游现状 | 最新 release/tag 仍是 `v0.34.1`（2026-08-19）。`main`（`824d683`）只多两笔提交，主体是把工程整体挪进 `munk-test/`，`git diff 142a678:src 824d683:munk-test/src` 为空 |

所以本文与代码里的路径一律**不带** `munk-test/` 前缀。明确决定：**不跟踪上游、不考虑版本升级**，代价就是本文件必须完整。取仓库时**别用 `--depth 1`**（浅克隆推不到 GitHub，见 `packages/agents/pointcheck-runner/ENVIRONMENT.md`）。

## 改动面（2026-12-29 现量）

| 类别 | 数量 |
|---|---|
| 改上游**已有**文件（手写） | 55 个，+1486 / −282（P14 那行 `pyproject.toml` 在里面，P12③ 的 dev 组、P17 摘掉的两颗设备 runtime、P20 预置数据那一步、P6 藏设置页 iOS 桥那一栏都落在同一批文件里） |
| 在上游目录里**新增**文件 | 5 个，全在 `apps/web-ui/`（`uiProfile.ts`、`useDeviceDiscoveryQuery.ts`、两条 mutation、一条 spec） |
| 契约产物重新生成 | 2 个（`apps/web-ui/openapi/local-api.json` +632/−58、`src/shared/contracts/generated/local-api.ts` +438/−58）——由上游自己那条 `pnpm -w run generate:contracts` 刷，脚本与生成器我们都没改；快照因此带得上 3 条 pointcheck 路由与 4 个判定分桶字段（前者靠 P12③ 把本包登记进根 dev 组）。**那 58 行减号不是我们的接口**：全是 422 那句 `"description"` 从 `"Unprocessable Content"` 变成 `"Unprocessable Entity"`——这句话是 FastAPI 拿 `http.HTTPStatus(422).phrase` 填的，**由生成用的那颗 python 决定**（本机 3.10 与 3.9 实测都出 `Entity`；`Content` 那侧来自 CPython 后来的措辞变更，本机没有那颗解释器，没实测）。fastapi 两边同为 `uv.lock` 钉的 `0.136.1`，不是版本差。**后果**：在这颗 3.10 上跑这条命令一定会连那 58 行一起改掉，跑完 `check:contracts` 才自洽 |
| 我们自己的子项目 | `packages/agents/pointcheck-runner/`：源码 15 个 `.py`、单测 12 个文件、脚本 8 个、预置数据 `seed/` 3 份（在 `src` 外面，不进 wheel） |
| 删掉上游文件 | 0 |

复核口径（这三条就是本文数字的来源，别拿本文当基线）：

```bash
git diff --numstat v0.34.1 --diff-filter=M -- . ':(exclude)packages/agents/pointcheck-runner' \
  ':(exclude)apps/web-ui/openapi' ':(exclude)apps/web-ui/src/shared/contracts/generated' ':(exclude)uv.lock'
uv run --project . python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py   # 225 PASS / 10 INFO / 0 failure（12-29 现跑；INFO 是只读观测项——本机配置、产物新旧、已删的东西在不在，不计失败）
uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q       # 119 passed
```

## 补丁

### 一、让"一张表跑完、出一份看得懂的报告"这条链通到底

#### P5　点"跑整张表"不再 95 ms 就报错

- **现象**：基线上整表入口 `POST /v1/run/plan` 约 95 ms 报 `phase: Field required`，run 目录只落一个 `plan.json`。点检的用法本来就是"一张表跑完看报告"，这个入口坏着整套东西就没法交付。
- **改完**：三处进度上报各补一个必填的 `phase="running"`——**只有这三行**，模型和构造器都没动。读侧不需要动，**不用重生成契约**。
- 为什么只是 `phase`：`_validated_subset_model_dump`（`payload_normalization.py:249-253`）只校验核心那半、非模型字段原样保留，所以四个计数字段从来不是问题。也**不能**改用上游的 `build_run_plan_progress_payload`——它只认 `current_child_*` 词汇、内部 `model_dump(exclude_none=True)`，走它反而把前端要读的 `total_cases` / `completed_cases` 丢掉。值取 `"running"` 是抄上游自己的用法。
- **落点**：`src/munk/services/plan_execution_service.py:123`、`:134`、`:156`。
- **判据**：`grep -n "_update_operation_progress(" src/munk/services/plan_execution_service.py` 看是否已带 `phase=`。**上游没有这条修复，必须自维护。**
- 残留与实跑：父操作收尾不写终态 phase（停在 `running` 而 `status=succeeded`），前端不读。12-17 空 plan 0-token 端到端（`op_20261217104246_284b6635` succeeded、`token_usage: null`）；12-18 真表 5 行（`op_20261218051341_5ae2fdda`，5 条子操作各自落 5 张截图，children 全为 0）。

#### P8　用哪颗 runner 写死在上游的调用点

- **现象**：仓里同时有 `local` 和 `pointcheck` 两颗 runner runtime 时，每次 run 直接抛 `RunnerRuntimeConflictError`。上游的解析函数**支持**按名字取（`packages/agents/runner-agent-api/src/munk/running/runtime.py:41`），缺的只是调用侧永远不传那个参数。
- **改完**：`src/munk/services/running/service.py:179` 传一个常量 `runtime_name="pointcheck"`——**上游侧就这一行**；本包在 `munk.runner.runtimes` 组声明那颗（`packages/agents/pointcheck-runner/pyproject.toml:22`）。不在运行期替换模块全局。
- **为什么写死而不留配置键**：这个分支只交付 Android 点检，"选错执行器"没有用户；留一个键就等于给换机器的人多留一项必须手填、漏了每行都撞冲突的东西。`MunkConfig` 里没有 `runner_runtime` 这个键。
- **代价（只这一条）**：想在这个 fork 上改用上游那颗执行器，只能改这一行源码。反正我们的 runtime 碰到非 Android 直接判失败（`src/pointcheck/munk_runtime.py:300`），这个开关本来也跑不出结果。
- **判据**：`verify_upstream_patches.py` 的 P8 那组（八条）——两颗 runtime 都还登记着、**不传名字时上游仍抛冲突**（这条变红 = 上游自己加了默认，我们这行就该撤）、假名字报"未找到"而不是静默换人、调用点拿的是常量 `"pointcheck"`、`config/schema.py` 与 `config/resolve.py` 里搜不到 `runner_runtime`。
- 改过 `pyproject.toml` 的 entry point **必须重装这个包**（元数据是装包时烤进 dist-info 的，本机第一次就漏了这步）。

#### P10　给 Local API 补一个通用的路由挂载点

- **现象**：点检那两条路由原先只靠我们自己的 serve 脚本 `include_router` 才在，官方 `munk serve` 起的服务里 `/v1/pointcheck/*` 打不到。
- **改完**：上游给 judge / runner / device / plan 都有 entry point 组，唯独 Local API 没有挂载点，所以补一个**通用**扩展点 `munk.local_api.routers`，我们的包在该组挂两条（`pointcheck_table` → `pointcheck.table_import_api:build_table_import_router`、`pointcheck_readiness` → `pointcheck.readiness_api:build_readiness_router`）。不把点检硬编码进 `create_local_api_app()` 的 import 表——这是刻意的通用化，不是点检专用。
- **两处不是便利，是判据**：**顺序**必须赶在 `build_ui_router()` 的 `/{path:path}` catch-all 之前，否则 `/v1/...` 被前端兜底吞成 200 HTML、那条路静默哑掉；**每个插件单独 `try/except`**，坏插件只让它自己那条路不通，连 `_logger.warning` 都不让它掀翻整个 app。没有插件声明时行为逐字同从前。
- **落点**：`src/munk/adapters/local_api/app.py:36/41`（常量 + `include_plugin_routers()`）、`:147`（`create_local_api_app` 里调用）。
- **判据**：`grep -n "LOCAL_API_ROUTER_ENTRY_POINT_GROUP" src/munk/adapters/local_api/app.py`；上游若自己加了插件路由机制，改用官方组名。

#### P7　页面的「导入」直接吃点检表，还能只说一句话

- **现象**：页面「导入」的文件框只收 `.json`，浏览器层面就选不到 `.xlsx` / `.csv`；要把一张点检表变成一次可跑的计划，只能先在命令行跑脚本。
- **改完**：弹窗按扩展名分流——表走 `readAsDataURL` 拿 base64 交给后端（**不在前端 parse、不校验 `cases[]`**），JSON 分支的校验与提交体一字未改。两条路由由本包接：`POST /v1/pointcheck/plans:import-table`（选表导入）、`POST /v1/pointcheck/plans:from-words`（一句话生成）。**落库只走上游的 `PlanImportService.import_plan`，没有第二套校验和存储**；生成物只落到"表"这一层，所以表格式仍是唯一真相，改完能下载回来人工修再导（带 BOM，Excel 直接开）。有警告时停在弹窗念完再让跳转（第二次点主按钮只跳转，不会导出第二个 plan）；**后端 `warnings` 与错误 message 是唯一文案来源，前端不再抄一份**。
- **兜底**（12-18 用 12 种畸形表打真路由逐条验过）：编码不认识（含改名的 `.xls`）→ 422 `table_encoding_unsupported`；认不出表头 → 422 `table_header_not_found`；空表 / >4 MB / 坏 zip → `table_not_readable`、`table_empty`；App 不存在 → 404；缺列、入口不合法、断言类型不认识、编号重复、尾部说明行 → **200 + `warnings[]`**，plan 照建。落库是原子的（上游先全量校验再 `save`），不会"导了一半"；plan_id 每次重新生成，不覆盖旧 plan。
- **边界**：xlsx 的日期与数字样式不还原（Excel 把 `001` 存成数字就只能拿回 `1`，已用 fixture 钉成回归）、只读第一个 sheet、`.xls` 不支持；「一句话生成」**要花额度**（脚本通道 `MUNK_POINTCHECK_PROVIDER=script` 可零成本看形状，但那台 serve 会把真跑变成回放，别当日常入口）。
- **落点**：上游侧 `apps/web-ui/src/features/tests/components/ImportPlanDialog.vue`（`accept` + `:113` `TABLE_FILE_RE` 分流 + 停在弹窗）、`shared/api/tests.ts:90`（一个 `postPointcheck()` 供两条 POST 复用）、新文件 `queries/useTableImportMutation.ts` 与 `useTableFromWordsMutation.ts`、locale 的 `tests.import.*`；包内 `table.py`（`locate_header` 在前 10 行里认表头，上面的行按标题跳过并警告）、`xlsx.py`（零依赖 zip + ElementTree，按 zip 头认，看到 DTD 直接拒）、`table_plan.py`（命令行与页面共用一份 `to_case`）、`table_import_api.py`、`nl_table.py`（prompt 带 canonical 表头 + 仓里现成表两份锚点，写死"「入口」只在给过包名时才填，**绝不自己编一个入口**"）。
- **判据**：`grep -n "plans:import-table" apps/web-ui/src/features/tests/components/ImportPlanDialog.vue`；上游若自己支持表格导入，本条与之合并。

#### P11　plan 的**判定结论**在页面上看得见

- **现象**：基线那一排计数数的是"流程走到哪"（`failed_children = sum(status=="failed")`），而 `status` 是执行结果、不是判官结论。本机那条真记录显示**失败数 0、已完成 8**，看着像全过，实际 8 行里 2 行判失败、1 行待确认。用户原话："我一直都不知道 plan 的结论是什么"、"已成功和失败的 label 同时显示感觉很突兀"。
- **改完**：读侧多四个可选分桶字段（`verdict_passed/failed/inconclusive/absent_children`，默认 0，**之和恒等于子记录数**——既不是 passed/failed/inconclusive 的都归 absent），页面把判定和执行分成两行。同一条记录上**只挂一颗胶囊**：有 `verification_verdict` 就只显示 `判定 · 失败`，没结论的（还在跑、已取消）才回落显示执行状态——口径抄上游自己的 `RunSummaryPanel.vue:59-64`，不是我们发明的；`verification_verdict` 在取消时恒为 None，所以"已取消"仍出得来。
- 判定口径没改：那条数据本来就有（`plan_execution_service.py:322-332` 用每行 verdict 汇总出 plan 的 `status`，再由 `command_helpers.py:87-92` 映射成父操作的 `verification_verdict`），这次只是读出来。不需要迁移，历史 run 立刻有分桶；新字段带默认值，第三方不传也构得出来。
- **落点**：`src/munk/adapters/shared/payload_models_operation.py:193-196`、`src/munk/services/operations/query_service.py:325`（`_verdict_counts()`，两条读路径都补——自己拼聚合的走 `**` 展开，父记录存了快照的用 `model_copy(update=…)` 按**现查**的子记录覆盖）；前端 `features/runs/components/RunParentDetailView.vue:189/205`（`verdict-panel` + `execution-line`）、`pages/RunDetailPage.vue`、`pages/RunsPage.vue`、`shared/api/operations.ts:8` 内联那四个键、locale 的 `runDetail.batch.verdictPanel.*` / `execution.*` / `runs.axes.verdict`。
- **判据**：`grep -n "verdict_passed_children" src/munk/adapters/shared/payload_models_operation.py`；页面判据在 `check_plan_verdict_buckets()`（18 条）。哪天官方把"有 verdict 只报 verdict"推广到列表和头部，就删掉我们那三处 `v-if` 与前缀。

### 二、一行点检花多少额度，由谁定

#### P1　设置页那格 `max_steps` 真的走到跑的这一行

- **现象**：配置里那一整排运行参数（20 格）有三条入口两套行为。`munk run case/plan` 会把配置合进请求（`src/munk/runtime.py:162`），跑整张表在 `plan_execution_service.py:221-235` 自己按"行 budget > 请求 override > 配置"合过；**页面跑单行**走 `POST /v1/run/case`，body 里根本没有 `runtime_overrides` 这个键（`src/munk/adapters/shared/machine_requests.py:64`，页面自己那条用例 `apps/web-ui/src/features/tests/__tests__/CaseDetailPage.spec.ts:400` 钉着就那五项），于是参数停在 `RunnerRuntimeParams` 的类默认（`src/munk/services/models.py:49`）。第二层是接缝本身：`RunnerRuntimeContext` 不带运行参数，宿主在 `src/munk/services/running/runtime_host.py:98` 算完只抄进一条进度事件（`:106-115`），同仓的 `local` runtime 靠包内重算一份才吃到（`packages/agents/runner-agent-runtime-local/src/munk_runner_local/context.py:482` → `:185` 的 `SimpleMonitor`），从 entry point 挂进来的那颗够不着。合起来的后果：**设置页改成 5、页面跑单行仍按 30 走**；而且这个洞平时看不见，因为保存时代码默认被整份烤进配置文件（`profile_config_service.py:244`），文件里那个 30 恰好等于类默认。
- **改完（两刀，缺一不可）**：一刀在宿主打底——`build_run_start_params` 先垫 `build_runtime_overrides_from_config(resolve_runtime_config(resolved_config.config))`，再按原样盖 `request.runtime_overrides`；**顺序是判据**，反了配置就压过行里写的 budget。没写配置时数值逐字同从前（`resolve.py:190` 铺的就是同一批代码默认）。二刀把算好的那份交出接缝——`RunnerRuntimeContext` 加一个带默认值的 `runtime` 字典，桥按白名单键投影（`runtime_override_keys()`，20 键对 20 字段），宿主调用点把 `params.runtime` 递过去。我们侧从此读它：**行 budget > 交出来的参数 > `Options` 自己的默认**，顺带把 `settle_timeout` / `settle_interval` 也接上——这两格设置页一直白填。
- **刻意不动**：`local` 那份第二拷贝保持上游原样。P8 之后我们不跑它，替它再补一遍只是多三行 diff；代价写明白——哪天切回 `local`，页面跑单行那条路上配置仍不生效，那是上游自己的洞，不是我们欠的。字段类型用 `munk.running.models` 自己那个 `RuntimeOverrideValue`（`:19`），**不引** `RunnerRuntimeParams`：它住在核心包，api 包对它只有 TYPE_CHECKING 引用，真 import 会把依赖方向倒过来。时间上限没有对应闸门（`Options` 没这个字段），这次不新增。
- **落点**：`src/munk/services/running/runtime_host.py:262-264`（打底，顺序钉子）、`:191`（交出参数）；`src/munk/services/running/runtime_bridge.py:42/52`（投影）；`packages/agents/runner-agent-api/src/munk/running/models.py:162`（字段，`:3` 是 `field` 的 import）；我们侧 `packages/agents/pointcheck-runner/src/pointcheck/munk_runtime.py:324-329`。
- **判据**：`check_runtime_params_reach_runtime()`（8 条，12-25 现跑全绿）——配置进得了参数、请求 override 仍压过配置、没写配置时类默认不动、接缝带得上那 20 键、字段带默认值所以既有构造点一个不破、AST 钉住打底在请求 override 之前、我们侧读接缝且 `or 40` 不在、`local` 那份拷贝没被我们顺手改掉。单测 `tests/test_munk_runtime.py::test_step_cap_reads_the_params_the_host_hands_over` 走真 `run()`（脚本通道，零 token）钉同一优先级。上游若自己把参数交进 context，撤二刀只留一刀；上游若把三条入口的合并收进一处，一刀也撤。
- 这三处都是 Python 内部结构，不进路由，**契约产物不用重出**。

#### P2　跑一行自动追出去的两处花费做成开关，先关掉

- **现象**：judge 的第二轮读屏只新增 608 token 内容，代价是把整段 prompt 连同同一张截图重发一遍（13,615 ≈ 单行 33,753 的 40%）。跑完自动追的两条子操作（写知识卡片、优化用例）上游默认全开，实测代价 **18,189 input**（12-08）与 **32,870 input**（12-09）——那两轮 runner 和 judge 都是 **0 请求**，钱全花在子操作上（两次都崩在半路，量级只能当下限）。更糟的是**卡片内容是错的**：那次把失败归因成"iOS device bridge build output missing / Device discovery repeatedly fails for 'ios'"，workaround 写"跑 Android 用例前先补齐所有 sidecar"——即把 P3 那条例行 warning 当成了真实因果。这种内容进了知识库会污染 plan 侧召回。
- **改完**：三个配置键，默认值全等于上游行为，不写配置什么都不变。`local.agents.judge.tool_budget` 从配置读，工具注册改成 `if self._tool_budget > 0`；`local.post_run.knowledge_post_action` / `optimize_case` 的门加在 `run_case_completion_hooks`——单行和 plan 的子 case 都汇到这一个函数、且两处都拿得到 `resolved_config`，**一个门覆盖两条入口**。判定、产物、时间线、页面全在 hooks 之前落盘，关门不动它们；`resolved_config` 是可选参数，第三方调用方不破；三个键互不影响。上游本来没有 post_run 这道门（`OptimizeCasePolicy.should_trigger` 只看 judge 写的 `needs_optimization`）。
- **省下的量**（12-17 模拟器实测）：`tool_budget: 0` 后单价约 **5.9×**、整发耗时约 **1.7×**——004/005/006 各 3,899–4,051 token / 22–25 s，对照 12-10 那次 `budget=2` 的同表单行 23,829 tok / 40.07 s，`judge_tool_calls.json` 全为 `[]`，这四行里没有一行是"读不到屏"造成的 inconclusive。
- **要的是开关，不是删能力**（用户 12-10 定）：plan 召回、卡片 review/approval 流水与整页 UI 一直在，关掉的只有"自动写卡""自动优化用例"和那轮额外读屏。**`tool_budget: 0` 是为省额度设的，不是选定的默认值**，正式用要回 2；复杂行（多屏对比、要回看中间帧）仍未测。开回来 `knowledge_post_action: true` 要重启 serve，且取件链得跑到——读写两侧都吃那颗 embed 模型（`build_service.py:153-159` 校验目录，`loader.py:23-33` 只在**零卡片**时才走 document-backed），没有"只用读、不碰写"的中间态。开回来还会看到一处已知难看：那条子操作 `request_json` 的 `case_title` 填的是 judge 那句 summary，不是用例标题。**三个键都只写进 profile 的 `config.yaml`，不进仓。**
- **改了哪些文件**：judge 侧 `packages/agents/judge-agent-runtime-local/src/munk_judge_local/tool_models.py:22`（`DEFAULT_JUDGE_TOOL_BUDGET = 2`，并作 `JudgeRunDeps.tool_budget` 默认值）、`agent.py:66/85`、`service.py:29`（`_resolve_judge_tool_budget()`）；post_run 侧 `src/munk/services/running/post_run_child_operations.py:26`、`operation_service.py:63/255`；配置字段 `src/munk/config/schema.py:45`（`AgentModelConfig.tool_budget: int | None`）与 `:62`（`PostRunChildOperationsConfig{knowledge_post_action=True, optimize_case=True}`）、`resolve.py:201`（`resolve_post_run_child_config`）。重打时那个 budget helper 必须放在 `class JudgeRuntimeService` **之前**——插进类体里 `judge()` 就成了嵌套函数，真机报 `object has no attribute 'judge'`，只看 diff 看不出来。
- **怎么确认还在**：`verify_upstream_patches.py` 的 `check_judge_tool_budget()` 与 `check_post_run_child_switches()`（后者 7 条）。手量两条：`grep -rn "DEFAULT_JUDGE_TOOL_BUDGET" packages/agents/judge-agent-runtime-local`；`grep -n "resolve_post_run_child_config" src/munk/services/running/post_run_child_operations.py`。上游若自己加了开关，换官方键名并撤掉我们那几处（含两处 `resolved_config=` 传参）。

### 三、设备页：平台这一栏按装了什么说话

#### P3　一个平台没装好时，设备页不再整片空白

- **现象**：基线上不带 platform 的 `/v1/devices` 会遍历所有已注册的设备工厂。iOS 工厂在缺 `xcrun` 或缺 sidecar 产物时抛异常且没被隔离，整个接口直接 500——首页 / 运行记录 / 运行详情 / 定时任务 / 设备五页同时整片空白，Case 详情页的 Run 按钮永久置灰。看着像"服务没起来"，实际是一个平台的探测失败没被隔离。
- **改完**：探测逐个工厂 `try/except` + `_logger.warning`，失败的平台**另列**成一个响应字段，设备列表照常返回；设备页把"少了哪个平台、为什么"念出来（平台名走既有 `devices.filters.*`，原因直接用上游原文）。
- **不降级成一条 "unavailable" 设备**——那样它会出现在下拉里、能被选中，然后 run 报一个和真因无关的错。显式带 platform 的路径语义不变（单工厂、失败仍抛：要 iOS 就该看见 iOS 为什么没有）；`list_discovered_devices()` 保持原签名，所以 `count_connected_devices()` 与设备解析不受影响；新增响应字段对两个 MCP handler 与前端向后兼容。
- **落点**：后端 `src/munk/adapters/shared/device_queries.py:44`（新增 `discover_devices()`）、`:23`/`:28`（`list_devices_payload(None)` 回 `discovery_failures`）、`payload_models_device.py:21/28`（`DeviceDiscoveryFailureData{runtime,message}` 与 `DeviceListData.discovery_failures`）、`payload_models.py` 再导出；前端 `apps/web-ui/src/shared/api/recording.ts:295-332`（`DeviceDiscoveryFailure` / `DeviceDiscoveryResult` / `listDeviceDiscovery`，`listDevices` 改成薄封装）、新文件 `features/devices/queries/useDeviceDiscoveryQuery.ts`、`features/devices/pages/DevicesPage.vue:145`（失败卡）、两份 locale 的 `devices.discoveryFailed`、`__tests__/DevicesPage.spec.ts`。
- queryKey 走 `['devices','discovery',platform]`，与 `useDevicesQuery` 的 `['devices','list',platform]` 分开，避免两种数据形状撞同一个缓存键；其余 8 处调用方不动。
- **判据**：`grep -n "def discover_devices" src/munk/adapters/shared/device_queries.py`、`grep -n "discovery_failures" apps/web-ui/src/shared/api/recording.ts`；新基线上还要确认失败平台是"被吞"还是"被报告"。
- 未做：其它页面的下拉仍不解释"为什么少了一个平台"。

#### P18　那排平台 tab 按"装了哪几颗设备 runtime"渲染，只剩一档就整栏不出现

- **为什么**：P17 把 iOS / Web 两颗设备 runtime 请出交付形态后，`/v1/devices` 的 items 里确实只剩 android，可那排 tab 是前端写死的四项（`all / android / ios / web`）——产物上仍点得出 iOS、Web 两栏空列表；只剩 android 时"全部"和"Android"两个按钮指向同一份列表。
- **改完**：`DeviceListData` 多一个 `platforms` 字段，值来自 `list_device_runtime_factories()` 各 factory 的 `supported_platforms`，也就是 entry point 组 `munk.device.runtimes` 注册了什么——**平台集合只有一处来源，前端不再抄一份常量**。前端按它渲染 tab，平台数 ≤ 1 时整栏不渲染，`selectedPlatform` 停在 `all` 就是全列。装了但这一轮探测失败的平台仍占一档，配合 P3 那张失败卡说清"它在、只是没列出设备"。
- **落点**：后端 `src/munk/adapters/shared/payload_models_device.py:29`（字段）、`device_queries.py:38-43`（新函数 `installed_platforms()`）与 `:23-35`（两条 return 都填）；`/v1/devices` 的 `response_model=SuccessResponse[DeviceListData]` 自动把它带出，两份契约快照因此各多 7 / 2 行。前端 `apps/web-ui/src/shared/api/recording.ts:303/315/330`（`DeviceDiscoveryResult.platforms`、响应形状、`data.platforms ?? []`）、`features/devices/pages/DevicesPage.vue:64-70`（`platformOptions` 改成读 payload 的 computed，`platformLabels` 留着做名字映射）与 `:125` 的 `v-if`。
- **不动**：卡片上那行 `android / real_device` 是设备属性，不是筛选器；`apps/web-ui/src/features/apps/form.ts:3` 的 `AppPlatform = 'android' | 'ios' | 'web'` 是用例建模的取值域，与"这台机器驱动得了哪几颗"是两件事；i18n 的 `devices.filters.ios/web` 两条仍被 `platformLabels` 引用。
- **判据**：`verify_upstream_patches.py::check_device_platform_filter()`——拿桩工厂真跑 `list_devices_payload()` 两条路径（带与不带 platform），认 `payload.platforms == ["android"]`；再钉后端函数里没有平台字面量、前端两处写死项已删、`installed.length <= 1` 与 `v-if` 在位、两份快照带得上 `platforms`。P3 那两个桩工厂因此补了 `supported_platforms`（协议本来就有，缺了 `installed_platforms()` 会在自检里打穿）。`__tests__/DevicesPage.spec.ts` 从 3 发到 5 发：新增"只装两档时栏里没有第三档"与"只剩一档时整栏消失"。

### 四、装环境不赌宿主机上装了什么

#### P12　取件镜像排第一、本包进 feature 注册表与根 dev 组（uv 那套是上游自己的）

- **① 下载改成镜像先、官方兜底**：新函数 `download_first_available()`，PBS 与 platform-tools 两处取件走它。**顺序写死在源码里，没有开关**。
- **② `registry.py:157` 登记 `pointcheck` FeatureSpec**（默认开、editable）——本包因此和其余本地包一样被 bootstrap 装上。
- **③ 本包登记进根 `pyproject.toml` 的 `[dependency-groups] dev`**（`:91-95`，配一条 `[tool.uv.sources]` 指本地路径）：`uv run --project .` 默认装 dev 组，所以上游那条 `generate:contracts` 用的根环境看得见本包，刷出来的快照带得上那 3 条路由。**不进 `[project].dependencies`**——那半会烤进 wheel 元数据，而我们不在 PyPI 上。
- **改了哪些文件**：`src/munk/runtime_distribution/` 的 `build_env_downloads.py:68`、`build_env.py:138/195/222`、`build_env_android.py:27/171`、`registry.py:157`；`scripts/bootstrap_standalone_dev.py`、`scripts/assemble_standalone_runtime.py`、`scripts/runtime_release/assembly.py`；根 `pyproject.toml` 的 dev 组与那条 source（另有 P14 的一行在同一文件）、根 `uv.lock` 跟着重解。
- **怎么确认还在**：`verify_upstream_patches.py::check_uv_is_the_only_resolver()`。手量三条：`grep -rn --include='*.py' "^def probe_uv" src/munk/runtime_distribution` 应**零命中**——命中就是我们又在 uv 旁边长了第二条解析路（uv 那条本身是上游的形状，不进本条登记）；`grep -rn "generate_local_api_openapi" scripts src` 也应**零命中**——刷新契约归上游自己那两条（根 `package.json:12-13` 的 `generate:contracts` / `check:contracts`，走 `uv run --project .`），**建环境和发布链都不替人跑它**，`v0.34.1` 就是如此；`uv run --project . python -c "import pointcheck"` 应成功——它一红，`generate:contracts` 就会**静默**刷出少 3 条路由的快照。
- **实跑**（0 token、不碰设备）：`pnpm -w run generate:contracts` 由根环境跑通，两份快照重出（JSON +625/−58、TS +436/−58），`pnpm -w run check:contracts` 两条都报 up to date，`pnpm --dir apps/web-ui run type-check` 通过。

#### P13　pnpm 不靠机器上装，由链路自己下的那颗 node 给

**为什么改**：上游在自己的环境配置链路里会自己安装一份 bundle node，且使用 pnpm 作为 node 的依赖管理，但是它使用的pnpm 却是到 PATH 上找一个 pnpm，找不到就报错让操作者自己装。既然自己安装了 node，完全可以通过它去安装 pnpm，不依靠宿主机。

**上游为什么自己下载 node**：为了让打包出去的东西能跑。发布形态里这颗 node 是随产物走的，起录屏桥、起 iOS 桥都直接用它，用户机器上不装 node 也行。

**怎么改**：node 下载解压完之后，紧接着用它自己带的 npm 装一次 pnpm（下文的 `<node>` 就是这颗 node 解出来的那个目录）。npm 在这条链上只出现这一次，装依赖仍然只有 pnpm 一条腿。

```bash
<node>/bin/node <node>/lib/node_modules/npm/bin/npm-cli.js install --global \
  --prefix <node> --cache <node>/npm-cache --registry https://registry.npmmirror.com \
  --no-audit --no-fund --no-update-notifier pnpm@10.18.3
```

那三个参数各管一件事，而且必须写在命令里、不能靠默认：`--prefix` 决定装到哪，pnpm 因此落在 `<node>/bin/pnpm`（Windows 是 `<node>\pnpm.cmd`）；`--cache` 让下载缓存落在项目里，装完这个目录就删掉，不留进产物；`--registry` 决定去哪儿取，先 npmmirror、这一趟失败再换官方，和 node / PBS / adb 同一套次序。npm 的默认是 cache 写 `~/.npm`，而 prefix 和 registry 会被操作者自己的 `~/.npmrc` 改掉。后面那三个 `--no-` 去掉审计、fund、版本更新检查这三次请求，它们和装出来的东西无关。

装完确认 `<node>/bin/pnpm` 真的在，再把 `<node>/bin` 放到本进程 PATH 的第一位。上游查 pnpm 只有 `build_env_assets.py:64` 那句 `shutil.which("pnpm")`，PATH 指对了它自己就命中项目内这一颗，它一个字不用改。

pnpm 的版本号是源码里的一个常量（`PNPM_RUNTIME_VERSION = "10.18.3"`，取上游发布 workflow `release.yml:152` 用的同一个数），没有开关也不读环境变量，并且不给它加检查：装依赖那两条命令都带 `--frozen-lockfile`，版本吃不下仓库这份 `lockfileVersion: '9.0'` 就会在装依赖那一步报错，不会悄悄换掉一棵 `node_modules`。

还有一处顺序要修：上游是先检查 pnpm、后下载 node，检查那步依赖后面才装的东西，所以 bootstrap 和 assembly 各加一次调用，把下载 node 提到那两步之前。

**改了哪些文件**：`build_env_assets.py:27/:90/:158/:340` +69/−3、`services/recording/bridge_manager.py:128/:141/:344/:378` +41/−4、`runtime_distribution/__init__.py` 两行导出 +2/0（P17 在同一文件又加了两行）、`scripts/bootstrap_standalone_dev.py:148`、`scripts/runtime_release/assembly.py:383`（后两个文件里还有 P12 与 P17 的改动；`build_env_assets.py:340` 那段在 P17 后被抽进 `_build_ui_dist`，录制和界面共用）。

**由哪个检查钉着**：`check_uv_is_the_only_resolver()`（与 P12 共用）、`check_recording_bridge_command()`、`check_recording_bridge_autostart_is_gone()`。

#### P19　剩下三条下载腿也按镜像先、官方兜，并把"兜不住"的两处修成真兜得住

**为什么改**：P12① 只覆盖 PBS、platform-tools、node、以及"用 npm 装 pnpm"那一发。装环境真正花时间的三条还在官方源上——PyPI 的整条依赖闭包（四条 `uv` 命令一个 index 参数都不带）、`pnpm install --frozen-lockfile` 拉的那棵 `node_modules`（registry 只给了装 pnpm 那颗小包）、以及 `downloads.munk.sh` 的模型。前两条这次关掉；模型那条不换：它只有上游自己一颗 host，第三方镜像不存在，加假兜底等于多写一条永远走不通的路。

**还有两处"看着有兜底、其实没有"**：`download_first_available()` 的兜底只在抛异常时触发，而 curl 不带任何超时，镜像**慢而不断**就一直卡在第一颗；`activate_bundled_pnpm()` 的换源循环只 `except RuntimeError`，而 `run_command` 走的是 `subprocess.run(check=True)`，抛的是 `subprocess.CalledProcessError`——那颗 `except` 一个字都接不到，npmmirror 一挂就是整条腿失败。

**怎么改**：

- 新函数 `run_package_command()`：同一条命令按镜像 index、官方 index 各跑一次（TUNA 先、`pypi.org` 兜），并给每次带上 `PIP_INDEX_URL`——`python -m build` 的隔离环境用 pip，不吃 uv 的 index 旗标。**不做"两颗 index 并列"**：实测 uv 在一颗 index 连不上时直接失败退出，不会改投另一颗，而且并列写法里显式 `--index` 会排在 `--default-index` 前面，等于官方优先。
- 新函数 `install_locked_node_dependencies()`：`pnpm install --frozen-lockfile` 带 `--registry` 与 `npm_config_registry` 两处（后者防操作者的 `~/.npmrc` 盖掉默认），镜像 registry 先、官方兜。
- curl 加 `--connect-timeout 15` / `--speed-limit 16384` / `--speed-time 30`，urllib 两条腿加 `timeout=30`；`except` 补上 `subprocess.CalledProcessError` 与 `OSError`。
- 次序、阈值全部是源码常量，没有开关。iOS 桥那条 `pnpm install` 不动（交付形态里 iOS 已关）。

**改了哪些文件**：`build_env_downloads.py`（新增 `run_package_command()` 与四颗常量、curl argv、两处 urlopen timeout）、`build_env.py:567/:591`、`install_strategies.py:80`、`scripts/bootstrap_standalone_dev.py:298`、`build_env_assets.py`（新增 `install_locked_node_dependencies()`、两处调用点、`activate_bundled_pnpm` 的 except）。

**由哪个检查钉着**：`check_package_index_mirror_order()`（六条：curl 旗标、urllib 两处 timeout、index 次序、四条 uv 腿的归口、pnpm registry 次序、except 覆盖面）。实测两条留在这里而不是文档里：镜像先这条能装上（TUNA 答的 simple index 与 wheel URL 都是它），把镜像位换成死 host 时官方兜底确实装上。

### 五、交付形态与测试入口

#### P6　菜单收敛：写死在源码里，不用构建开关

- **现象**：交付给人看的应该是点检这一套，而上游默认菜单里定时任务、录屏、云、AI 建案全在，设置页里还有一栏 iOS 桥的 sudo 启动。
- **改完**：`uiProfile.ts` 里一个隐藏集合 + `isEntryPointShown()`，接五个消费点。**写死而不是构建开关**：构建期开关的效果只有在每台机器每次构建都记得带那个变量时才存在——同一份仓、同一个 commit，不带 env 重建出来就是上游全量菜单，操作者只会理解成"这个改动没生效"。写死之后"clone → build → 起服务"就是交付形态，没有第二步真相。
- **影响面**：只藏入口，路由与页面都在（直连 `/recording` 仍渲染工作台）；已落库的 schedule 照旧被后端执行；`RunPlansPage.vue:204` 那个「Enable schedule」复选框**没藏**（同页三条用例依赖它），所以勾上仍能建出侧边栏看不见的 schedule；顶部下拉标题仍是 `tests.createTitle`，展开后只剩「导入」。
- **代价**：`app/__tests__/AppShell.spec.ts` 三条 + `features/home/__tests__/HomePage.spec.ts` 两条原来钉的是"录屏/定时/新建入口在"，现在极性被翻——它们钉的是**交付形态**。恢复全量菜单**只有一个办法**：改那个集合 + 翻回断言。
- **`apps` 不在隐藏集**：App 登记是点检那条导入链的前置——`table_import_api` 要非空 `app_id`（`packages/agents/pointcheck-runner/src/pointcheck/table_import_api.py:58`），`ImportPlanDialog.vue:30/74` 在零 App 时把导入按钮禁用。所以界面里必须留一条建 App 的路。
- **落点**：新文件 `apps/web-ui/src/shared/lib/uiProfile.ts:3`（`POINTCHECK_HIDDEN_ENTRIES = ['schedules','recording','cloud','ai-plan-creation','ios-bridge']`）；`app/shell/navigation.ts:36`（侧边栏本来就 100% 由路由表的 `meta.sidebar` 派生，所以 `routes.ts` 一字未动，隐藏靠 feature 名而不是路由标志）、`features/home/pages/HomePage.vue:166/175`、`features/devices/pages/DevicesPage.vue:190`、`features/tests/components/TestsShellActions.vue:40`、`features/settings/pages/SettingsPage.vue:244`（iOS 桥那一栏 `v-if`）与 `:89`（同一颗 `showIosBridgeSection` 罩住必填校验）。放 `shared/lib` 是因为 `features/*` 不能反向依赖 `app/*`。
- **`ios-bridge` 这一项是 12-29 补的**：`ios_bridge.sudo_enabled` 全仓只有一个读者——`src/munk/services/ios/ios_device_bridge_manager.py:312` 那颗 sidecar 的启动参数，而 P17 之后交付形态不装 `munk-device-ios-runtime`，那颗 manager 没人构造。**藏的是栏，不是数据**：表单值仍由 `GET /v1/settings/config` 填、仍原样进 `PUT` 的 `ios_bridge`，所以装过 iOS 那几颗包的机器不会因为看不见这一栏就被清空。必填校验必须跟着这颗开关走，否则 `sudo_enabled=true` 而密码未配的存量配置会让保存按钮灰在一个看不见的框上。
- **判据**：`grep -n "isEntryPointShown" apps/web-ui/src/app/shell/navigation.ts`；页面这块的判据在 `verify_upstream_patches.py::check_ui_entry_profile_is_hardcoded()`（17 条，含"`apps` 不在隐藏集"、五个消费点、`SettingsPage.spec.ts` 里「iOS Bridge」断言的是不在），不在文档。
- 重建页面（`dist` 不进仓，每台机器自己 build，**不带任何环境变量**；node/pnpm 用链路自己下的那颗，见 P13）：`export PATH="$PWD/dist/runtime-dev/sidecars/node/bin:$PATH"` → 仓库根 `pnpm install --frozen-lockfile` → `pnpm --dir apps/web-ui run build-only`。用 `dist/runtime-dev/bin/munk serve` 起的那台读的是产物树里那份副本，所以 build 完还要 `rsync -a --delete apps/web-ui/dist/ dist/runtime-dev/resources/core/recording-ui/`（`ui_routes.py:13-17` 按 layout 模式二选一）。

#### P17　交付形态只装 Android 点检用得上的那几颗包

**为什么改**：上游把"装不装录屏 runtime""编不编前端""下不下 node"三件事绑在 `config/build/build.yaml` 同一个 `recording:` 节上，而 iOS / Web 两颗设备 runtime 写死在 `CORE_PACKAGE_SPECS` 里根本没有开关。后果是这套只跑 Android 的交付背着 202 MB 的 node、playwright 一整棵树和两颗用不上的设备 runtime（产物 zip 原本 2.1 GB）。

**背景**：`recording` 这个 feature 上游本来就默认关（`registry.py:28` 那句 `enabled_by_default: bool = False`），`build.yaml` 里那个节才把它打开；一旦关掉，全仓**没有任何地方**再跑 `pnpm --dir apps/web-ui run build`，也没有地方把 `dist` 拷进产物——serve 的首页和非 `/v1` 路径都读 `resources/core/recording-ui`，于是缺的不是录制页，是整张界面。`v0.34.1` 的 CI 也印证这根绳：`release.yml:149/181` 只 `pnpm install`，编译留给打包。

**怎么改**：

- **包清单**（`registry.py`）：`munk-recording-agent-api` 从 recording feature 挪进 core——主包 12 个文件模块级 import `munk.recording`，少它 `munk serve` 在 import 阶段就起不来；`recording` feature 因此只剩 `munk-recording-agent-runtime-local` 那颗。两颗设备 runtime 离开 core，各自包成一个 feature（`ios` / `web`，`config_section="device"` 与 `ios_runtime_path` / `web_runtime_path` 两个键沿用上游自己的命名）。
- **根 `pyproject.toml`**：那两颗的依赖行与 `[tool.uv.sources]` 行各删两条，`uv.lock` 跟着重解。
- **前端那一腿**（`build_env_assets.py`）：新增 `prepare_ui_source_assets` / `copy_ui_runtime_assets` / `ui_runtime_asset_relpaths` 与 `_build_ui_dist`，`prepare_recording_source_assets` 和 `copy_recording_runtime_assets` 改成调它们，前端仍只有一处实现、不留第二份 copytree。`assembly_common.py` 新增 `prepare_ui_runtime_assets()`：node 只进 `node_build_root`，界面目录进 `runtime_root`，且**拷贝的条件跟编译的条件同源**——重编过就一定拷进树，否则运行时指纹没变的那一轮会把旧界面留在树里。两个入口脚本在录制关闭时各补一次调用——发布链指 `DEFAULT_UI_NODE_BUILD_ROOT`（`dist/runtime-dev`，编译用的 node 因此不进产物树），开发链指 dev 树自己。
- **manifest**：web 指纹改成无条件计算，`_write_release_manifest_for_target` 多收一份 `ui_assets`，界面 relpath 取 `(recording_assets if recording_assets is not None else ui_assets)["recording_ui_relpath"]`。键名 `recording_ui_relpath` / `recording_web_dist` 与环境变量 `RECORDING_WEB_DIR` 都不改——它们被前端的构建脚本和 serve 的读路径一起指着，改名是另一件事。
- **起服务**（`app.py:75`）：`create_local_api_app` 的 `start_recording_bridge` 默认从 `True` 改 `False`。lifespan 启动期走 `context.get_recording_service().bridge_manager`，那颗 service 构造时 `resolve_recording_runtime()` 找不到 entry point 就抛 `RecordingRuntimeUnavailableError`，uvicorn 报 `Application startup failed` 整个进程退出——不是"录制用不了"，是服务根本起不来。

**改了哪些文件**：`src/munk/runtime_distribution/` 的 `registry.py` +32/−19、`build_env_assets.py` +106/−17、`build_env.py` +36/0、`assembly_common.py` +42/0、`__init__.py` +2/0；`src/munk/adapters/local_api/app.py` +2/−1；`scripts/runtime_release/assembly.py` +26/−4、`scripts/bootstrap_standalone_dev.py` +16/−3；`config/build/build.yaml` 与 `build.no-review.yaml` 各删那 6 行 `recording:`；根 `pyproject.toml` −4、根 `uv.lock` −149。产物：zip 375 MB、树 817 MB、`sidecars/` 只剩 `android-adb`、`resources/core/recording-ui/index.html` 在位。

**由哪个检查钉着**：`verify_upstream_patches.py::check_release_delivery_switches()`（15 条 PASS + 3 条 INFO，INFO 只读产物树）。判据一律问解析器——`registry.CORE_PACKAGE_SPECS` / `FEATURE_SPECS_BY_NAME` 加 `resolve_workspace_sections` / `flatten_workspace_projects`，**不自己写那份 YAML 的解析**（自写一份就会和上游那颗 loader 漂）。

#### P20　setup 预置一颗 App 与一份三行 plan，开发机装完就选到能跑的用例

**为什么改**：setup 跑完界面里是空的——要先建 App、再导一次表才有可选的用例。而"从页面建 App"这条路自己就撞：`POST /v1/apps` 建 App 必定跑一次知识嵌入（`src/munk/app_assets/service.py:111`），嵌入模型没落进 profile home 就是 422。

**怎么改**：`packages/agents/pointcheck-runner/seed/` 放三份生成好的数据——`apps/android-settings/app.yaml` + `introduction.md`、`plans/android-settings/plan_pointcheck_demo.json`（用例取 `tables/settings.csv` 的 004 / 005 / 006 三行，plan_id 写死以便重复）。bootstrap 在写 launcher 之前把它们拷进 serve 自己用的那颗 assets root（`munk.paths.assets_root()`，即 profile home 下的 `assets/`），**已存在就跳过**，没有开关。不写那份 sqlite 索引（plan 列表按磁盘文件自愈重建，`src/munk/planning/index_store.py:439`），不发请求（因此不吃嵌入模型）。

**只落 dev**：发布链没有这一步（客户那台是 unzip → serve），`seed/` 在包根 `src` 外面，setuptools 打不进 wheel，数据也进不了产物。

**改了哪些文件**：`scripts/bootstrap_standalone_dev.py`——`import shutil`、`from munk.paths import assets_root`、`POINTCHECK_SEED_DIR`、新函数 `_seed_pointcheck_demo()` 与 `main()` 里那一行调用。包内新增 `seed/` 三份文件。

**由哪个检查钉着**：`check_demo_seed_data_is_valid()`（6 条，逐字走上游的 `AppProfile`、`RequirementPlan`、`validate_case_for_runner`，再与表本身对一次防滑移）与 `check_demo_seed_is_wired_into_bootstrap()`（6 条：`main` 调了这一步、落点问那颗解析器、幂等且无开关、不发请求、两条发布链都不带、`seed/` 进不了 wheel）。

#### P14　单测

接进上游本来就有的 pytest 入口——根 `pyproject.toml:311` 的 `[tool.pytest.ini_options] testpaths` **加一条**（这就是本条唯一的上游改动，一行），跑法用现成的 `test` extra（`pyproject.toml:68`）：`uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q`。119 条按被测模块拆成 12 个自足文件，每个文件只 import 被测包、文件名跟着被测模块。包内没有第二套执行面：`src/pointcheck/` 不含 `cli.py` / `report.py`，测试里没有假设备后端和 demo 夹具——跑一行只有 Munk + 真设备，产物由上游出。
- **判据**：`git diff --numstat v0.34.1 -- pyproject.toml` 应为 `7 4`（本条 1 行 + P12③ 的 6 行，减号那 4 行是 P17 摘掉的两颗设备 runtime）；`ls packages/agents/pointcheck-runner/src/pointcheck/cli.py` 应 No such file；verifier 的 `RETIRED_ENTRY_PATHS` / `RETIRED_ENTRY_POINTS` 已把被删的那几个名字纳管——包内任何源码或文档再指着它们就红。

### 仓库根 `README.md`（唯一被改的上游文档）

顶部 4 行引用块（指向包内 `README.md` / `ENVIRONMENT.md` 与本文件）+ "Build Locally" 那两条命令改成 `uv run --project . python …` 并补一句为什么。判据：`head -8 README.md | grep -c pointcheck-runner` 非 0 且 `grep -c "uv run --project . python scripts" README.md` 非 0。换基线时几乎不会冲突，但会被 `git checkout` 掉，重建方式就是重抄那几行。

## 未改的上游事实（只登记，不在 diff 里）

- **`uv lock --check` 在 baseline 上就不满足**：`v0.34.1` 签入时根包写 `0.34.1`、锁里钉 `0.34.0`。所以改过任何 `pyproject.toml`（包括刚 clone 没改）都要先 `uv run --project . python scripts/update_uv_locks.py`，否则 bootstrap 第一句就抛。这是上游自带的，不是我们引入的。
- **上游文档写着裸 `python3 scripts/…`**：那三个脚本 import 期就要 pydantic，本机 `/usr/bin/python3` 各实测一次全挂。我们用 `uv run --project . python …`，但 `CONTRIBUTING.md`、`scripts/README.md`、`packages/shared/perception-sdk-full/README.md` 里那几处**不改**（上游文档我们只动仓库根 `README.md`），换基线时别把它当成冲突。

- **iOS 设备工厂在所有平台都注册，探测异常不吞**：`v0.34.1` 里 `munk-device-ios-runtime` 在 `CORE_PACKAGE_SPECS`（那份 `registry.py:47`）里，而 `FeatureSpec`（同文件 `:25`）**没有 OS 字段**，所以 Windows 上照样注册 iOS 工厂；它的探测要 `xcrun simctl`（`packages/devices/device-runtime-ios/src/munk_device_ios/discovery.py:117-122`，`swallow_errors=False`，`_run_json_command:174-189` 把 `FileNotFoundError` 原样抛）和 sidecar 产物（`src/munk/services/ios/ios_device_bridge_manager.py:112-115`）。**P17 之后交付产物里没装那颗包**，工厂连 entry point 都没有，这一发在交付形态里根本不会出现；P3 那层隔离留的是"装了但探测不了"那种（换机器时把 ios feature 开回来就会遇到）。
- **Windows 退出崩**：`bridge_manager.py` 的 `_terminate_process_group` 用 POSIX-only 的 `os.killpg`（except 只捕 `ProcessLookupError`），而 serve 默认起录屏桥，所以 Windows 上每次退出都会 `AttributeError`。`git show v0.34.1:src/munk/services/recording/bridge_manager.py` 里 killpg 就在 409/410 行——**tag 自带，我们这段没动**（该文件相对 baseline 只有 dev 分支那几行，见 P13）。**P17 之后交付形态走不到这一发**：启动期不再建桥（`start_recording_bridge` 默认 `False`），收尾 `if context.recording_service is not None` 那句也就跳过；iOS 桥那颗同理，`shutdown()` 在 `_process is None` 时直接返回（`ios_device_bridge_manager.py:139-142`）。真要修：Windows 分支用 `process.terminate()` + `taskkill /F /T /PID`（`start_new_session=True` 在 Windows 是空操作，不带 `/T` 会留下 node 子进程）。
- **judge runtime 不支持按名选**：`resolve_judge_runtime_factory()` 在装有两个以上 judge runtime 且未传名字时抛冲突，而调用侧 `src/munk/services/judge_runtime.py:9-13` 永远不传。我们没注册第二个 judge runtime（P8 只管 runner），所以今天不触发；**要挂自定义 judge 时这是第一道墙**。`packages/agents/judge-agent-api` 与 `judge-agent-runtime-local/pyproject.toml` 相对 baseline diff 为空。
- **`run case --platform android` 会 `load()` 该 group 下全部 factory**，未装的顶层 import 连坐 android——所以装了 web runtime 的形态里 `playwright==1.59.0` 必须在依赖图里（`munk_device_web/device.py:16` 顶层 import 它，不做延迟）。**P17 把 `web` feature 关掉后 playwright 整棵不在锁里**（`grep -c 'name = "playwright"' uv.lock` 现在 0 命中），这条连坐跟着消失；把 `web` 开回来就得重解锁、重新带上它。
- **点检表没有"哪几行共同验一条需求"这一维**（用户 12-24 定：不做）。往 `/v1/plans:import` 送 `acceptance_criteria` 时 importer **不报错也不落库**——`import_service.py:53-94` 建 plan 时不读那个键，`_normalize_cases` 的白名单里没有它。真要做，先让 importer 透传，或绕过它直接 `PlanStore.save`。
- **license 元数据自相矛盾**：根 `pyproject.toml:22` 的分类器写 AGPL v3，而 `License.txt` 全文是 Apache-2.0（仓库内 AGPL 字样仅此一处）。任何人接手都会得出"这是 AGPL，不能 internal 用"的错误结论。建议改成 `Apache Software License`。`License.txt` 相对 baseline **diff 为空**；根 `pyproject.toml` 相对 baseline 只有 7 行（P12③ 的 dev 组 + P14 的那条 `testpaths`），**没有一行碰过 license 元数据**（上游侧只有 `.gitignore` +2：一条 `package-lock.json` 通吃三处目录，加一行为什么）。

## 运行期依赖（不是源码改动，但换机器必须重建）

1. **Python 环境**：宿主机唯一要装的是 `uv`，装法走系统自己的方式（brew / curl / PowerShell，命令在仓库根 `README.md` 的 Build Locally 块），**不经过 Python**——这台机器不必预装 Python，缺解释器时 uv 自己下受管 CPython。环境只认 `uv run --project . python scripts/bootstrap_standalone_dev.py`，它建的是 `dist/runtime-dev` 那份 PBS 内嵌 Python。**不要手工建 `.venv`**（本机现在那份能跑，但不是交付路径）。
2. **`detect.onnx`（77 MB）与 `onnxruntime` / `rapidocr`**：取件在 bootstrap 里（`prepare_project_build_artifacts` → `build_helpers.py prepare-icon-model`），落 `packages/shared/perception-sdk-full/src/munk_perception_full/resources/models/detect/detect.onnx`（gitignore）。缺了 run 死在 context prepare 报 `NO_SUCHFILE`。发布口径：**归编译机下载、随离线包分发**，内网机器拿不到该域名。OCR 三个模型随源码入库。同一条取件腿还带 **知识 embed 模型 `nomic-embed-text-v1.5`**（`runtime-version.json` 的 `knowledge_embed_model`，上游 `prepare_knowledge_embed_model()` 验 sha256，落 `packages/shared/knowledge-runtime-local/src/munk_knowledge_local/resources/models/`，同样 gitignore；本机 12-24 在位，`onnx/model_int8.onnx` 137,296,292 字节，`encode_documents` 现测出 `(2, 768)`）。`POST /v1/apps` 建知识索引要吃它，缺了 `build_service.py:153-159` 抛 `knowledge embedding model directory not found` 并被路由翻成 422。
3. **必须按 lock 装，不能只按 pyproject 下限**：按 pip 直接解析会漂——实测 66 个包漂到最新 majors，`pydantic-ai-slim` 1.89.1→2.79.0 删掉了 `Agent(output_retries=...)`（plan / review / runner 三处调用点），表现为 `run failed: Agent.__init__() got an unexpected keyword argument 'output_retries'`。
4. **adb**：Munk 的设备列表只认 `<repo>/android-adb/<os>/platform-tools/adb`，那条查找**不回退 PATH**（`resolver.py:163-167`）但**先读 `MUNK_ADB_PATH` / `ADBUTILS_ADB_PATH`**。所以**别设那个变量、别建软链**："这台下载太慢，先用本机 SDK 的 adb"一旦留在环境里，取到位的钉版（37.0.0）就永远轮不到，而表面上一切正常——那台 Windows 机器上真实发生过。**取件成功 ≠ 生效**，这件事文件在不在是量不出来的：怀疑被盖过就查起 serve 那个进程的环境 `ps eww <pid>`，别改代码。两个镜像源都不通时的兜底不是设变量：把归档放进 `dist/runtime-build/downloads/`（文件名照 `runtime-version.json` 里 URL 的末段）再跑一次，上游照样校验 sha256 与 `Pkg.Revision`。我们的包不发 adb，adb 这条只剩 Munk 的设备 runtime 和 uiautomator2 在用：u2 → adbutils 先读 `ADBUTILS_ADB_PATH`、没有才 `which adb`（`adbutils/_utils.py:91-96`），而上游在连设备之前会 `export_adb_env()` 把解析结果同时写进那两个变量（`src/munk/paths.py:48-53`；run 路径 `runtime_host.py:117`）。**所以同一个坑盖两段**：`MUNK_ADB_PATH` 一旦被人在 shell 里设过，钉版在设备列表和句柄两侧都轮不到。`munk doctor --fix` 只装 Playwright Chromium、adb 那行**只报不修**。
5. **`apps/web-ui/dist` 与两个 sidecar 的产物**（`node_modules`、`dist`、`server.bin`）：bootstrap 建，见 P13。**交付形态只建界面那一份**（`resources/core/recording-ui`，由 P17 那条 UI 腿编译，node 落 `dist/runtime-dev` 不进产物），两个 bridge 的 sidecar 在录制和 iOS 都关掉后不再产生。**`fetch-scrcpy-server 3.3.3` 那一步只在把 `recording` 开回来时才必须真跑到**——`ensureServerBinary` 只做 `fs.access`、`bridge_manager.py` 的 pre-flight 只查文件在不在，两处都不会补下载。GitHub release asset 本机可达；拿不动时才用 `MUNK_SCRCPY_SERVER_BINARY` 手动指路径。
6. **profile 根的 `config/config.yaml`**（macOS `~/Library/Application Support/MunkAI/`、Windows `%LOCALAPPDATA%\MunkAI\`）：模型通道（base_url / model / api_key，**属账号，永不进仓也不进日志**）之外还要 `local.post_run.knowledge_post_action: false` + `optimize_case: false` + `local.agents.judge.tool_budget: 0`（都在 P2）。**用哪颗 runner 不在这张表里**——写死在源码，见 P8。**生效值只由那个服务进程自己报**：`curl "http://127.0.0.1:16888/v1/pointcheck/readiness?fmt=text"`（P10 挂的只读路由，4 项，判据在 `src/pointcheck/readiness_api.py`；它量不出 `MUNK_ADB_PATH` 盖过钉版，那一维看进程环境）。这几条不是都要重启才生效——`post_run` / `agents.judge` 每次运行现读，改上游 Python 源码才要重启；**不用背这张表，readiness 会逐项告诉你生效值和它是哪一类**。分层只影响**同步**：`SHARED_TOP_LEVEL` 不含 `post_run`，`sanitize_shared_for_sync` 会把它剔掉（P2 的 `agents` 是 shared 键、会随团队配置同步）。旧机器 profile 里若还留着 `runner_runtime:` 或 `recording_bridge: autostart: false` 那几行，它们都是被忽略的死值（`MunkConfig` 不声明未知键也不报错），要人自己删——**我们不动别人的机器**。
7. 遥测默认关：`config/defaults.py:78-81` 的 `posthog_api_key=None`，不设 `MUNK_TELEMETRY_POSTHOG_API_KEY` 就不外发。官方入口另有一处行为差别：**MCP 默认开着**（不要就 `munk serve --disable-mcp`）。

## 上游缺陷（没改上游的，由我们的执行链或配置兜住）

- **U1 Windows 控制台把中文打成乱码**
  - 现象：那台机器上跑，控制台里的中文整片变成 ``；Mac 的终端是 UTF-8，不咬。
  - 谁的：分两半。GBK 代码页吃掉中文是 Windows + Python 写 stdout 的行为，不算上游代码错。上游真正的毛病是**步骤轨迹只 `print`、不走 logging**——控制台一崩这段诊断就没了，它的 `run.log` 只有 197 字节就是这么来的。
  - 影响面：只伤诊断，不伤产物。`result.json` 里"亮度""显示和亮度"读得出来（正确 UTF-8）。
  - 兜法：`scripts/run_case.py:134` 给子进程 `PYTHONIOENCODING=utf-8`，并把整段输出 tee 到 `.munk/pointcheck/logs/*.log`。要读步骤轨迹看我们自己的 log + `event_history` / `decision_trace.jsonl`，别看控制台。

## 我们的代码在仓库里的位置

`packages/agents/pointcheck-runner/`，形状与 `packages/agents/runner-agent-runtime-local` 一致（`pyproject.toml` + `src/pointcheck/` + `tests/` + `scripts/` + `tables/` + `fixtures/`）。模块表、三条路线与全部命令在包内 `README.md`，换机器的前置条件在 `ENVIRONMENT.md`，本文件只登记上游侧的改动与缺陷——同一件事不在两处写。三条约定：

- **包名以 `munk-` 开头是有意的**：上游的 workspace 扫描（`config/build/build.yaml` 的段 + `flatten_workspace_projects`）与 `registry.FEATURE_SPECS` 都按包名登记，P12 加了 FeatureSpec 之后 `munk-pointcheck-runner` 才和其余本地包一样被 bootstrap editable 装上（实测 `dist/runtime-dev/python/lib/python3.10/site-packages` 里 27 个 `__editable__*`：根包 + `packages/*/*/` 下 26 个）。根 `pyproject.toml` 里我们只出现在 **`[dependency-groups] dev`**（P12③，让上游那条 `generate:contracts` 用的根环境看得见本包），**`[project].dependencies` 里没有我们**——那半会烤进 wheel 元数据，面向从 PyPI 装 runtime 的路径，我们不在 PyPI 上，加进去只会在装包机上 404。
- **装包与 `sys.path` 两条路都在用，分工不同**：官方 `munk serve` 只认装包登记的 entry point 元数据（P8 的 runner、P10 的两条路由都靠它，`importlib.metadata.entry_points` 不看 sys.path），所以改过 `pyproject.toml` 必须重装一次本包才生效；`scripts/_bootstrap.py` 把仓库 `src`、每个 `packages/*/*/src` 和本包的 `src` 塞进 sys.path，服务的是我们自己的命令行脚本（仓库根按"往上找同时有 `src/munk` 与 `packages` 的目录"确定，不写死层级）。**命名空间包**：`sys.path` 必须是**字符串**条目（`src/munk/__init__.py` 用 `pkgutil.extend_path`，塞 `Path` 对象会让 `munk.running` 找不到，本机踩过）。
- **产物一律落 `.munk/pointcheck/`**（日志、截图、诊断），上游 `.gitignore:42` 已忽略 `.munk/`，没有为它改 gitignore；挂在 Munk 上时 run 产物落 profile 根的 `runs/`——官方 `munk serve` 起进程时 `apply_default_home(StorageMode.PROFILE)` 把 `MUNK_HOME` 钉在 profile 根，派生的子操作只继承环境，于是父子看同一棵数据树（判据：`verify_upstream_patches.py` 的 `serve home:` / `serve seam:` 四条）。**用库形态 `create_local_api_app()` 直接起进程时那条对齐不会发生**，产物会漂到 `<repo>/.munk` 并报"plan 不存在"——我们只剩官方入口，只有测试脚本走库形态。所以那批 run 产物**不在仓库里**。

证据契约（形状错了 judge 就当没有，真机实测）：`decision_trace.jsonl` 按行切证据、只取最后 20 行、每行必须是完整 JSON，行内 `result_summary` 才是给 judge 读的那句话 → **所以"本地判定只是旁路"这句话不成立**：judge 有最终署名权，但它不是独立观测者，我们的断言文字会朝我们的结论倾斜，`runner.py` 里 `result.reason` 的措辞必须和 `result.status` 一致（回归：`packages/agents/pointcheck-runner/tests/test_runner.py::test_model_uncertain_never_claims_local_assertions_passed`）。其余形状：`runner_history.json` 顶层是**数组**，元素字段 `step_index` / `action_type` / `outcome_summary`；屏面文字写成 `observation/frames/step_NNNN.json` 的 `tree_nodes[].{text,content_desc,resource_id,class_name}`（judge 会自己按 case 原文做 `focus_hits`，而不是抄我们的结论）；图集只认 `screenshots/raw|annotated`（PNG 放 `observation/frames` 页面上一条都看不到）；产物 id 带 attempt 前缀（`attempt_0_decision_trace`）。回归：`packages/agents/pointcheck-runner/tests/test_munk_runtime.py`。
