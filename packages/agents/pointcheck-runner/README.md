# pointcheck —— 挂在 Munk 里的 Android 点检执行链

一行点检表 = 一条 case。Munk 负责设备占用、复位、judge 判定、产物存储和页面；
本包负责**读表 → 现场规划一次 → 本地文字定位走位 → 本地判定 → 把证据写成 Munk judge 读得到的形状**。

**判定归属（定过的，不要改）**：最终结论由 Munk 的 LLM judge 出，`PointcheckRunnerRuntime` 返回的 `status` 是**执行状态**，不是点检结论。
但 judge **不是独立观测者**：`decision_trace.jsonl` 每行的 `result_summary` 会被原样切进 judge 的 prompt
（`packages/agents/judge-agent-runtime-local/src/munk_judge_local/evidence_builder_support.py:78-95`，只取最后 20 行、每行必须完整 JSON）。
由此一条铁律：`runner.py` 里 `result.reason` 的措辞必须和 `result.status` 一致——写"本地断言全部通过"配 `UNCERTAIN`，等于让 judge 读到假话。
回归：`tests/test_runner.py::test_model_uncertain_never_claims_local_assertions_passed`。
`pointcheck_local_report.json`（落 run 目录根）只用来对比两次跑的分歧。

三份文档的分工，别在两个地方写同一件事：本文 = **怎么跑**；[`ENVIRONMENT.md`](ENVIRONMENT.md) = **一台机器要装什么、什么不在仓里**；
仓库根 [`LOCAL_PATCHES.md`](../../LOCAL_PATCHES.md) = **上游补丁（含 file:line 判据）与已知缺陷 U1**。

## 交接五条（换电脑 / 新会话接手，先读这段）
1. **读的三份，按顺序**：本文（三条路和全部命令）→ `ENVIRONMENT.md` → `LOCAL_PATCHES.md`。
   **别把某台机器"已经装好了"当前提**：装环境那条链只认自己量的东西，缺 uv 直接抛，缺产物就重新取。
2. **不在仓里、必须问人的三样**：① 模型通道（可用的是 `qwen3-vl-plus`，OpenAI 兼容地址、以 `/compatible-mode/v1` 结尾；host 和 key 属账号，不进仓也不进日志）；
   ② profile 根的 `config/config.yaml` 那三行（两条 `post_run` / `agents.judge.tool_budget`）——
   **`tool_budget: 0` 是为省额度设的，不是选定的默认值**，正式用要回上游的 2。
3. **定过、不要自己改主意的规矩**：用法是"一张表跑完看报告"，第一次整表跑先用可跑子集且知道行数直接乘额度；
   落点是 WLAN 屏的行不走公网通道；判定严格按表里原文，对不上先改那一行而不是改代码；
   **不许为了省 token 做降级或多余操作**；任何上游改动登记进 `LOCAL_PATCHES.md`（原因 + 影响面）；
   能用单测验掉的事不花钱发模型请求，**付费那发由使用者自己点**。
4. **还悬着的**：整表报告还要不要补东西（每行 `budget`、`is_core_case` 传得进去；plan 级"验收标准"那一维不做，理由在 `LOCAL_PATCHES.md` 的"未改的上游事实"）；
   `src/pointcheck/config.example.json` 引用了一个内网文档 id，公网仓要不要脱敏；
   根 `README.md` 顶部指向本段，是长期留还是交付前撤掉；
   **打字类行仍缺真机那一发**：打字走设备句柄的自动化输入法（模拟器上中文写入实测通过），009 走完整 runner 循环还没跑过——那是付费的一发。

## 怎么跑

所有命令从仓库根起。**先激活虚拟环境**（系统 PATH 上的 python 没装 Munk 依赖，不激活就 `ModuleNotFoundError: No module named 'fastapi'`）：

```bash
source .venv/bin/activate            # bootstrap 建的机器用 dist/runtime-dev/bin 里那颗解释器
export PYTHONIOENCODING=utf-8        # Windows 控制台默认 GBK，不带这个中文整片变替换字符
```

PowerShell 是同样两件事，路径一样、只有语法不同：`. ./.venv/bin/activate.ps1` 与 `$env:PYTHONIOENCODING='utf-8'`。

### A. 主路径：Munk 自己的 web-ui（交付要演示的就是这条）

```bash
munk serve --port 16888              # 官方入口，我们的东西靠 entry point + 配置挂上去，没有第二个启动器
```

它是**前台进程**：终端关掉它就没了，表现是页面打不开 / 连接被拒。重跑一次即可，数据都在 profile 树里。
日志除了往终端写，还落 `<profile>/logs/serve.log`；重定向到文件时启动那几行是块缓冲的，判活请用 `/v1/devices` 返 200。

挂上去的五件事各有各的位置（细节与"怎么确认还在"在 `LOCAL_PATCHES.md` 的 P8–P10、P13）：

| 事 | 在哪 |
|---|---|
| 我们的执行器被看见 | `packages/agents/pointcheck-runner/pyproject.toml` 里登记的 `munk.runner.runtimes` entry point（包必须 editable 装进环境） |
| 选哪个执行器 | **写死在上游的调用点**（`src/munk/services/running/service.py:179` 传 `runtime_name="pointcheck"`）。不留配置键：这个分支只跑点检，两颗并存又不写配置时上游会抛 `RunnerRuntimeConflictError`，写死就没这个可能 |
| 两条 post-run 子操作的成本开关 | profile 配置 `local.post_run.knowledge_post_action` / `optimize_case` |
| 导入表、一句话生成表、配置自检三条路由 | `munk.local_api.routers` entry point，由 `create_local_api_app()` 扫描挂载 |
| 录屏 sidecar | **交付形态不建也不起**（P17：`build.yaml` 里没有 `recording:` 节，serve 的 `start_recording_bridge` 默认 `False`）。上游原版是"起，没有开关"。两条腿的 node 都由链路自己下，**不用把 node 挂进任何 PATH** |

`MUNK_POINTCHECK_PROVIDER=script` 在起服务之前设，可省掉我们规划那一发（回放 `src/pointcheck/fixtures/device_settings_script.json`）。
**它只关我们的通道**：Munk 的 judge 仍无条件跑，一行照样 ~3.6K token。它是临时验证用的，别当日常入口——脚本通道会把真跑变成回放。

```bash
# A2. 另开一个终端（先按上面激活环境），把一张点检表推成它的 plan（`--csv` 也吃 `.xlsx`）
#     整条写成一行：bash / PowerShell / cmd 原样粘贴，不用改续行符或分隔符
python packages/agents/pointcheck-runner/scripts/import_table_to_plan.py --csv packages/agents/pointcheck-runner/tables/settings.csv --app-id android-settings --package com.android.settings --create-app
```

打印里的 plan id 形如 `plan_20261206190221_5a683478`。表、plan、run 产物都落在 Munk 的 profile 根下，不在仓库里；
仓库 `.munk/pointcheck/` 只有我们这边的日志和截图。`--create-app` 只是命令行那条等价物：页面「新建 App」在 embed 模型取件到位后是通的（12-24 现测 `POST /v1/apps` 200、`DELETE /v1/apps/{id}` 200），但 `app_knowledge_content` 那个字段要的是 `AppKnowledgeImportDocument` 的 JSON 形状（`{schema_version, app_id, cards}`），塞自由文本会 422 `app_validation_failed`——页面只在知识框被改过才发它，所以正常建 App 碰不到。

**App 建好之后不必再开终端**：页面 `测试` → 「创建测试计划」→「导入」，直接选 `.xlsx` 或 `.csv`（P7）。
同一弹窗切「一句话生成」，写两三行描述让模型现写一张表（P7 追加，**这一发花额度**）——它只生成表，落库照走同一个
`PlanImportService.import_plan`，所以警告、编号、入口合法性、断类型判据和文件导入完全一致，没有第二条真相。
解析器不会静默：缺列、入口不合法、断言类型不认识、编号重复、尾部说明行都会出 `warnings`，弹窗念完才让跳转；
表头在前 10 行认不出来直接 422 `table_header_not_found`，编码不是 UTF-8/GBK 直接 422。xlsx 是零依赖自研读取（zip + ElementTree，不装 openpyxl），
所以 Excel 存成数字的 `001` 拿回来是 `1`、日期样式不还原、只读第一个 sheet、`.xls` 不支持。

```bash
# A4. 单行调试最可控的入口（wait=true 是默认，同步跑完才返回）
curl -sS -X POST http://127.0.0.1:16888/v1/run/case -H "Content-Type: application/json" --data-binary @run_case.json

# A5. 整表入口（和 Plan 页那个 Run Plan 按钮同一个 service）
curl -sS -X POST http://127.0.0.1:16888/v1/run/plan -H "Content-Type: application/json" --data-binary @run_plan.json
```

请求体写成文件（`run_case.json` / `run_plan.json`，随手指个路径即可，不进仓），是为了三个 shell 同一条命令：Windows PowerShell 5.1 会把 `-d '...}'` 里的双引号吃掉，服务端只收到 `{app_id:...}` 那种坏 JSON。

```json
{"app_id": "android-settings", "plan_id": "<A2 打印的>", "case_id": "004", "package": "com.android.settings"}
```

```json
{"app_id": "android-settings", "plan_id": "<A2 打印的>", "package": "com.android.settings"}
```

A5 不是"把 N 次 run_case 拼起来"：服务端顺序给每行建一个 `run_case` **子操作**在同一进程里执行，父进度带 `total_cases / completed_cases / current_case_id`。
**代价按行数乘**（数是 12-18 那次真整表跑的：每行 3,913–6,042 token、约 45 s，5 行合计 22,191 token / 12 次请求 / 3 分 42 秒；那次的耗时里含设备等待，而抓一屏现在实测 274–559 ms，**所以这两个数要重测才代表现在的价**）。
请求体另有 `fail_fast`（默认 `false`）；想中途止损只能取消父操作，而取消只在行与行之间被检查——当前那行会跑完并烧掉它的 token。
`plan_execution.json` 顶层带聚合 `token_usage`（`report.json` 不带）。

**跑完在页面上看两行数，别只看一行**（P11）：第一行 `判定结论` = 总结论 + 通过/失败/待确认/未判定四个桶；第二行 `执行进度` = 总数/已完成/执行失败，数的是流程走到哪。
**两者不等价**：一行"跑完了但判官说不符期望"只让 `已完成 +1`，`执行失败` 仍是 0。有判官结论的地方**只挂一颗胶囊**（`判定 · 失败`），不再并排挂"已成功"。

判活与自检（一个 token 都不发）：`GET /v1/devices` 返 200；`GET /v1/pointcheck/readiness?fmt=text` 返 JSON——返 HTML 就是路由没挂上，被 UI catch-all 吞了。
哪些配置改了要重启、哪些不用，readiness 逐项告诉你生效值和它的类别，别在文档里抄第二张表。

### B. 命令行单行：同一套执行链，不经 HTTP

```bash
python packages/agents/pointcheck-runner/scripts/run_case.py --app-id android-settings --plan-id smoke --case-id 001
```

这条路的 plan 读 `<repo>/.munk/assets/plans/android-settings/smoke.json`（**和 A 不是同一个存储**，本机有但 gitignore）。
换机器时按 `fixtures/munk_smoke/{app,case}_request.yaml` 重建，或者干脆走 A。价值：零 HTTP、复位由我们自己发，适合反复验证执行环。

### C. 单测：不碰设备、不花额度

```bash
uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q
uv run --project . python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py
```

跑的是上游那套 pytest 入口：根 `pyproject.toml:311` 的 `testpaths` 里有本包（P14 唯一的上游改动），包本身由根 dev 组装进根环境（P12③），所以不用 `PYTHONPATH=`、也不单开 runner。**框架只有 pytest 一个。**
119 条按被测模块分成 12 个文件，验的是**机制**——读表、规划校验、语义定位、断言提取、结论折叠、按页分组、设备层九个动作确实走句柄、产物形状、页面两条路由、配置自检、宿主交出来的运行参数——不代表模型质量，也不碰设备。
执行链只有真设备一条路：要看链路走通就按 A 跑一行。
**检查项是随补丁长出来的，别拿文档里的数当基线**——跑一次，脚本 `print` 的就是判据（最近一轮：verifier 全 PASS / 0 failure，单测 119 passed）。

### 读结果时的边界

1. **整表是主用法**，代价按行数乘；第一次跑整表先用**能跑通的子集**——换设备 / 换 ROM 后每行的落点要各验一次，打字类行（009）在 runner 循环里还没跑过，那一发是付费的。
2. **结论以它的 judge 为准**，但不是"我们的判定只是旁路"（顶部那段）；`pointcheck_local_report.json` 才只是对比用。
3. **对不上先改那一行，不是改代码**：表写得含糊就判得含糊，报告把匹配到的文字摊出来给你看依据。

## 目录

| 文件 | 干什么 |
|---|---|
| `model.py` | 契约与五态：`PASS / FAIL_PRODUCT / BLOCKED_ENVIRONMENT / UNCERTAIN / ERROR_AUTOMATION` |
| `table.py` | 读点检表（列名走别名），每行出一个 `Request` 和行文本指纹 |
| `xlsx.py` | 零依赖读 `.xlsx`（zip + ElementTree）；`table.py` 按 zip 头调它，看到 DTD 直接拒 |
| `plan.py` | 规划 prompt、解析模型 JSON、结构/能力/安全校验、带屏修正 prompt |
| `provider.py` | OpenAI 兼容通道（鉴权头可配）、脱敏诊断、脚本回放通道（`MUNK_POINTCHECK_PROVIDER=script`） |
| `backend.py` | 设备层：九种设备动作全走 Munk 那颗 `AndroidDevice` 句柄（抓屏 / 打字 / 点按 / 返回 / 滚动 / 屏幅 / 前台 / 起停 App / 截图），包内不起子进程；抓不到 XML 就报错 |
| `ui.py` | 控件树解析、语义定位、候选计数、从 `包名/Activity` 取前台包 |
| `runner.py` | 执行循环：规划 → 走位 → 中途修正 → 本地判定；按目标页分组接屏也在这里 |
| `check.py` | 断言只从表里那行原文提取；本地判不了才叫模型看图 |
| `munk_runtime.py` | Munk runner 插槽的实现：case → `Request`、把 `context.device` 那颗句柄交给 backend、写 judge 读得到的四类产物 |
| `table_plan.py` | 一行点检表 → Munk 的 case（`source_metadata` 带 entry / assert_type / fingerprint） |
| `nl_table.py` | 一两句话 → 表的数据行：只判形状，语义仍交给 `table.parse_rows` |
| `table_import_api.py` | 页面上那两条路由：选表导入、一句话生成——共用同一个 import service，无第二套落库 |
| `readiness_api.py` | `GET /v1/pointcheck/readiness` 的判据：逐项问上游运行期用的同一个 resolver |

## 三条不能松的规则

1. 走位失败（`ERROR_AUTOMATION`）才允许叫模型改步骤；判定失败（`FAIL_PRODUCT`）是结论，直接进报告。
2. 一屏上匹配到多个同名控件就不点，报出来。宁可黄，不能绿错。
3. 断言的预期值必须能在表里那行原文找到字面依据；找不到就标"需人工看"或"模型判"，不许自己编。

复位归属：挂在 Munk 上时**复位与冷启动都由 Munk 的 `start_state` 做**（unlock + `app_stop` + `app_start`），本包传 `reset_first=False`
（`munk_runtime.py:322`），只在表里的入口列指向**另一个 App** 时补一句 `app_start(那个包)` 起跳（`munk_runtime.py:319`）。
入口列只认包名：写动作名（`android.settings.XXX`）或 `包/Activity` 会被挡掉并警告，因为直达子页那一步靠的是自己发 `am start`，
包里不发它——要到哪一屏由「操作步骤」写清楚。12-24 用 0-token 探针在 emulator-5554 逐行验过的是**走位落点与屏面原话**（设置首页 → 网络和互联网 / 已连接的设备 / 显示和触控 / 提示音和振动 / 滚动到底的关于页），表里的期望值就抄的那一手；判定本身要跑 runner 才算。

跨屏归属：屏面只收目标包的节点（`backend.py` 的 `_nodes`），所以跳到外部登录 / 分享 / 支付那一屏时，"这行字不在"不成立。
`check.off_target` 问 `Frame.activity` 的包名段——那是 `dumpsys mCurrentFocus` 原样带回来的，**不从节点几何反推**——
认出"这一屏归别的包"就留 `UNCERTAIN` 给人，不给红。真要判跨包界面得先放开过滤，那是另一件事。

设备层的实测（12-24，0 token，emulator-5554，Android 16）：抓一屏 **274–559 ms**、一屏 39–74 个节点；中文能写进输入框，
靠句柄自带的自动化输入法 `com.github.uiautomator/.AdbKeyboard`，打完恢复原来的输入法；**手机上不用额外装任何东西**——
那个输入法 APK 和它的服务端，是 Munk 连安卓设备时本来就会起的。
回归：`tests/test_check.py`（别的包 → 黄、屏面是我们自己的或前台读不出来 → 不套这条、`com.a` 不算 `com.a.intelligence`）。

## 不进版本库

- `<repo>/.munk/pointcheck/`（Route B 的日志、截图、通道诊断）——上游 `.gitignore` 已忽略 `.munk/`。Route A 时我们的报告落 **Munk 的 run 目录根**（profile 树里）。
- 真实点检表（里面是 App 内部文案，截图像素里有附近 WLAN 名）；仓库内只放自造样例。
- 模型通道凭据：使用者在设置页填，落 profile 根的 `config/config.yaml`，不进仓库、不进离线包。`src/pointcheck/config.example.json` 只有形状，没有值。

## 已验证 / 仍是纸面

**单测（12-25 实跑）**：`119 passed in 1.60s`，走的是上游 pytest 入口。不碰设备、不发请求，证明的是机制，不是模型质量。

**发布链（12-28 实跑）**：`scripts/assemble_standalone_runtime.py` 在 mac 上 `--skip-sign --skip-notarize` 跑通，产出的 `dist/runtime-release` 树自包含（Python、node 编译前的界面 `dist`、`sidecars/android-adb`、模型都在树内），用树里的 `bin/munk` 起 `serve` 后界面、`/healthz`、三条 pointcheck 路由与设备列表都在。

**前端套件（12-29 现跑）**：`pnpm --dir apps/web-ui run test` 是 45 个文件 177 发，`type-check` 通过；设备页那发 5 条全过。既有失败两发在 `PlanDetailPage.spec.ts`（提交用例时多带一个 `setup: []`）与运行详情的 judge 标签——那两块源码与 `HEAD` 逐字相同，前端套件也不在这两道闸里。

**未验**：`order_for_reuse` 的分组逻辑有单测（`tests/test_runner.py`），**接屏在真机上未验，而且整表跑法里不生效**（每条子操作各自起设备会话，12-18 那发确实每行都从复位开始）；
换 App / 换 ROM 后文字定位是否够用；可逆写行的还原语义（分类定过，代码没有）；需要打字的行（009，缺真机那一发）；
`tool_budget: 2` 下复杂行能否靠补读屏翻案；**页面「一句话生成」的真模型那一发**（路由与弹窗已在脚本通道点通，真通道下的表质量与用量未验——要花额度，由你点）；
**Windows 那一侧的整条链**（本机没有 Windows，只做过静态核对）；**zip 解包到另一台机器再起服务**（打包用的是 macOS 自带 `ditto`，解包那一腿没走过）。
