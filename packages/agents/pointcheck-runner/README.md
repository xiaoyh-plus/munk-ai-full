# pointcheck —— 挂在 Munk 里的 Android 点检执行链

一行点检表 = 一条 case。Munk 负责设备占用、复位、judge 判定、产物存储和页面；
本包负责**读表 → 现场规划一次 → 本地文字定位走位 → 本地判定 → 把证据写成 Munk judge 读得到的形状**（最后一步不是"旁路存档"，见下一段）。

判定归属（定过的，不要改）：最终结论由 Munk 的 LLM judge 出，`PointcheckRunnerRuntime` 返回的 `status` 是**执行状态**，不是点检结论。
但**"本地判定只是旁路"这句话 2026-12-17 已被证否**：`decision_trace.jsonl` 每行的 `result_summary` 会被 judge 原样切进 prompt
（`packages/agents/judge-agent-runtime-local/src/munk_judge_local/evidence_builder_support.py:78-95`，只取最后 20 行、每行必须完整 JSON）。
所以真实关系是：**judge 有署名权，但它不是独立观测者**，我们的断言文字会朝我们的结论倾斜。
由此一条铁律：`runner.py` 里 `result.reason` 的措辞必须和 `result.status` 一致——写一句"本地断言全部通过"配 `UNCERTAIN`，等于让 judge 读到假话。
回归：`tests/test_offline.py::test_model_uncertain_reason_does_not_claim_local_assertions_passed`。
`pointcheck_local_report.json`（落 run 目录根，`munk_runtime.py:250-252`）仍然只用来对比两次跑的分歧。

## 现在怎么实验这套系统（2026-12-17 现状）

下面三条路都从仓库根目录起（`munk-ai-full/`），命令里的路径都是相对仓库根的。
**先激活虚拟环境**：`python` 必须指仓库 `.venv` 里那个解释器，系统 PATH 上的 Python 没装 Munk 的依赖，
不激活就直接 `ModuleNotFoundError: No module named 'fastapi'`（本机实测）。
所有命令统一带 `PYTHONIOENCODING=utf-8`（Windows 控制台默认 GBK，中文子进程输出会崩）。

```powershell
.\.venv\Scripts\Activate.ps1        # 每个新终端都要来一次，激活后 python 就是 .venv 的
$env:PYTHONIOENCODING = "utf-8"
```

**macOS / Linux 上同一套东西**（2026-12-17 这台就是这么跑的，路径与参数完全一致，只是换 shell）：

```bash
source .venv/bin/activate                       # 激活后 python 就是仓库 .venv 的
export PYTHONIOENCODING=utf-8                   # 非必需（mac 终端是 UTF-8），带着图个一致
export MUNK_ADB_PATH="$HOME/Library/Android/sdk/platform-tools/adb"
python packages/agents/pointcheck-runner/scripts/serve_munk_api.py --port 16888
curl -s -X POST http://127.0.0.1:16888/v1/run/case -H 'Content-Type: application/json' \
  -d '{"app_id":"android-settings","plan_id":"<A2 打印的>","case_id":"004","package":"com.android.settings"}'
```

两个只有 Mac 才有的差别：① profile 根是 `~/Library/Application Support/MunkAI/`（config、plans、runs 都在那，不在仓库里）；
② `serve_munk_api.py` 的启动横幅在重定向到文件时看不到——stdout 是块缓冲，不是补丁没挂上，用 `/v1/devices` 返 200 + `git status` 干净来判活。
`MUNK_ADB_PATH` **在 macOS 上同样要设**：开发态布局找的是 `android-adb/macos/platform-tools/adb`（`src/munk/runtime_distribution/resolver.py:157`），仓里没带这份工具，不设它自己的设备发现照旧报错。本机实值是 `export MUNK_ADB_PATH="$HOME/Library/Android/sdk/platform-tools/adb"`（Android Studio 那份）。我们执行链的走位用 PATH 上的 adb，不设也能跑——那是另一回事，见下面"为什么要设"。

### 交接五条（换电脑 / 新会话接手时，先读这段）

1. **现状一句话**：**同一张表里已有 3 行端到端拿到 `passed`（004 亮度 / 005 深色 / 006 媒体音量），外加 1 行按规则该留给人的 `inconclusive`（010 排版错位）**，
   设备是本机 Android 16 模拟器 `emulator-5554`（2026-12-17，judge `tool_budget: 0`，单行 judge 3.9K–4.1K token、整发 22–25 s）。
   执行链整体住在仓库 `packages/agents/pointcheck-runner/`。
   已知的跑不了的两档：**007/008**（关于页永不 idle，12-09 定为"跳过/换设备"）；**009**（AOSP-16 的 `input text` 打不进中文，见 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"）。
   web-ui 侧：Run Plan 仍必挂（U6 未修，不烧 token），Run Case 已由 P9 接口侧根治能点；**单行最可控的入口仍是 `POST /v1/run/case`（A4）**。
2. **读的三份，按顺序**：本节（三条路和全部命令）→ 同目录 `ENVIRONMENT.md` 的"换机器时的已知约束"和"换机器后能不能接着做"
   → 仓库根 `LOCAL_PATCHES.md`（P1–P14 补丁、U1–U9 缺陷，每条带 file:line 证据）。
   **别把某台机器"已经装好了"当前提**，一切以 `check_env.ps1`（macOS/Linux 用 `check_env.sh`）的自检结果为准。
3. **不在仓里、必须问人的三样**：① 模型通道（实测可用的是 `qwen3-vl-plus`，走 OpenAI 兼容地址、
   以 `/compatible-mode/v1` 结尾；具体 host 和 key 属于账号，不进仓也不进日志）；② 新机器要把自己的公钥
   重新加到 GitHub 才推得动；③ Munk profile 根的 `config/config.yaml` 里 `local.agents.judge.tool_budget: 0`
   （Windows `%LOCALAPPDATA%\MunkAI\`、macOS `~/Library/Application Support/MunkAI/`）是**为省额度设的，不是选定的默认值**，
   正式用要回上游的 2；12-17 的实测代价是"judge 不再补读屏"，短行未见质量损失，复杂行仍未测（P7）。
4. **他定过、不要自己改主意的规矩**：一次只跑一行，绝不点整表；落点是 WLAN 屏的行不走公网通道；
   判定严格按表里原文，对不上先改那一行而不是改代码；最终结论归 Munk 的 judge，**但本地断言的文字会进 judge 的 prompt，所以它的措辞必须自洽**（见顶部判定归属）；
   **不许为了省 token 做降级或多余操作**；任何上游改动都要登记进 `LOCAL_PATCHES.md`（原因 + 影响面）；
   能用离线回归（Route C）验掉的事，不要花钱发模型请求。
5. **还悬着的决定，摆给他选，别替他定**：
   - U6（run plan 必挂）改不改：我们 launcher 里 monkey-patch / 改上游那三行 kwargs / 不修只用单行入口；
   - 表里"入口"列已废弃，但 `src/pointcheck/munk_runtime.py:320` 那条 `backend.launch_entry(...)` 还要不要留；
   - `src/pointcheck/config.example.json` 里引用了一个内网交接文档的 id，公网仓要不要脱敏；
   - 根 `README.md` 顶部指向我们这段，是长期留还是交付前撤掉；
   - **要不要给规划器摘掉 `type` 能力**：AOSP-16 打不进中文（009），要么声明里去掉 `type`，要么上 uiautomator2 输入通道——12-17 定的是"先不修，等 u2"（任务 #24），但**声明与设备能力的错配还留在那儿**，下一台非 AOSP-16 的机器上行为会不一样。
   - 已结的：U7（`platform=all` 设备接口 500）由 P9 接口侧根治，P8 那个前端绕法 12-09 已回退；两处 npm 锁（`apps/web-ui` 与 `sidecars/recording-bridge-local`）都已入库，前端走 npm。

### 0. 一次性前置（换机器才需要重复）

```powershell
# 只读自检：缺必需项会 FAIL 并非零退出
$env:PYTHONIOENCODING = "utf-8"
powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\check_env.ps1

# 先看计划再建环境（venv 落在仓库根 .venv，可整套删掉重来）
powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\setup.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\setup.ps1

# 浏览器那条路的页面是静态产物，且 dist 被上游 gitignore 了，所以要自己建一次
# 跳过这步不报错，只是 http://127.0.0.1:16888/ 返回 503 的 JSON（需要 Node ≥ 20）
cd apps\web-ui ; npm install ; npm run build ; cd ..\..
```

分级前置条件与换机器已知约束在 [`ENVIRONMENT.md`](ENVIRONMENT.md)。

### A. 主路径：走 Munk 自己的 web-ui（交付要演示的就是这条）

```powershell
# A1. 起 Munk 的 Local API + web-ui，并把我们的执行器挂上（上游 0 行改动）
$env:PYTHONIOENCODING = "utf-8"
$env:MUNK_ADB_PATH = (cmd /c where adb).Split("`n")[0]   # 见下面"为什么要设这个"
python packages/agents/pointcheck-runner/scripts/serve_munk_api.py --port 16888
```

**为什么要设 `MUNK_ADB_PATH`**：Munk 自己的设备发现读的是 `resolve_runtime_layout().adb_path`，开发态布局下它
指向仓库内 `android-adb/windows/platform-tools/adb.exe`（我们没带这份平台工具，`src/munk/runtime_distribution/resolver.py`）。
不设的话 `/v1/devices?platform=android` 直接 500（`[WinError 2] 系统找不到指定的文件`，实测）。
注意这只影响**它**的设备列表——我们执行链的走位用的是 PATH 上的 adb，不设也能跑。

启动日志里必须有这两行，否则挂载没生效：`sys.path entries added: N (repo=…munk-ai-full)` 和
`MUNK_RUNNER=pointcheck：执行器=pointcheck（官方 local 本次不暴露）`。想整份退回官方执行器做对照，
在起服务之前 `$env:MUNK_RUNNER = "local"`。想省掉我们规划那一发，起服务之前 `$env:MUNK_POINTCHECK_PROVIDER = "script"`。

下面三行是**成本开关**的当前状态（默认全关，见 `LOCAL_PATCHES.md` 的 P11/P12），起服务时都会打出来：

```
已关闭：非 passed 行不再自动追加 knowledge_post_action 子操作
子操作根目录已对齐：MUNK_HOME=…（父进程本来就用这一根）
已关闭：judge 建议优化也不再自动追加 optimize_case 子操作
```

- `$env:MUNK_KNOWLEDGE_POST_ACTION = "1"` 开回"失败行自动长知识卡片"。**开之前**要先补 `nomic-embed-text-v1.5`
  （91 MB，见 `LOCAL_PATCHES.md` 的"运行期依赖"），否则它会烧完一轮 token 再报缺模型（U8）。
- `$env:MUNK_OPTIMIZE_POST_ACTION = "1"` 开回"judge 认为该优化时自动追一条 `optimize_case`"。根目录已经对齐，
  开回来子进程找得到 plan，也就是**真会按每条失败行烧一发请求**（U9/P12）。
- `MUNK_HOME` 我们只在没设的时候才填 profile 根；外部显式设了就一直沿用外部的值。

设备页可以选"全部"了：`src/munk/adapters/shared/device_queries.py` 的无 platform 分支原来会被单个坏掉的
发现工厂连坐（本机没有 iOS 工具链 → 整片 `device_discovery_failed` 500），现已按工厂做故障隔离，失败的平台
落在响应的 `data.discovery_failures` 里（P9）。**改完上游源码要重启服务才生效**。设备页会把这个字段念出来
（P10：`useDeviceDiscoveryQuery` + 工具栏下方一条提示），其它页面的下拉框仍然不解释"为什么少了一个平台"。

```powershell
# A2. 另开一个终端，把一张点检表推成它的 plan（表没有就先用模板）
python packages/agents/pointcheck-runner/scripts/import_table_to_plan.py `
  --csv packages/agents/pointcheck-runner/tables/settings.csv `
  --app-id android-settings --package com.android.settings --create-app
```

打印里的 plan id 形如 `plan_20261206190221_5a683478`。**这条路的表、plan、run 产物都落在
`%LOCALAPPDATA%\MunkAI\` 下（它自己的 work root），不在仓库里**，仓库 `.munk/pointcheck/` 只有我们这边的日志和截图。

3. 浏览器开 `http://127.0.0.1:16888/`：先在设置页把模型通道填好（base_url / model / api_key，
   落 `%LOCALAPPDATA%\MunkAI\config\config.yaml`，不进仓库）；然后选中这个 app 的 plan，**只跑一行 case**。
   跑完看三处：结论（它的 judge 出的 `passed / failed / incomplete`）、证据面板（judge 引用的屏幕文字）、
   产物图集（截图必须落 `screenshots/raw` 才会出现在这里）。

   ⚠️ **v0.34.1 的这两个按钮在基线上都有问题，详情在仓库根 `LOCAL_PATCHES.md` 的 U6/U7**：
   - **Run Plan** 必挂：约 95 ms 报 `phase: Field required`，run 目录只落 `plan.json`，**不烧 token**。仍未修（U6 悬着）。
   - **Run Case**（用例详情页）按钮曾经永久置灰：那个页面用 `platform=all` 查设备，本机没有 iOS 工具链，接口整片 500，
     下拉框是空的。现在由接口侧按工厂隔离解决（P9）；页面侧曾改按当前 app 的平台查（P8），P9 验通后已回退。
   命令行 `POST /v1/run/case`（见下面 A4）仍是可控性最好的单行入口；Plan 页本身能正常打开、看得到设备。
   **今天真正卡住真机 run 的不是按钮，是设备侧的注入/抓取策略**，对照表和复测命令在 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"。

4. 设了 `MUNK_POINTCHECK_PROVIDER=script` 就**省掉我们规划那一次调用**（回放 `src/pointcheck/fixtures/device_settings_script.json`，我们的执行链不发模型请求）。
   注意这只关我们的通道：Munk 的 judge 仍无条件跑，一行照样 ~3.6K token（实测 3,655）。
   judge 那个开关在它自己的配置里（`agents.judge.tool_budget`），不在本包。

```powershell
# A4. 今天可用的单行入口：直接 POST /v1/run/case（wait=true 是默认，同步跑完才返回）
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:16888/v1/run/case" `
  -ContentType "application/json" `
  -Body '{"app_id":"android-settings","plan_id":"plan_20261206190221_5a683478","case_id":"001","package":"com.android.settings"}' |
  ConvertTo-Json -Depth 10
```

`plan_id` 用 A2 打印出来的那个（本机的 `plan_20261206190221_5a683478` 里只有一行 `001`）；路由与请求体字段见
`src/munk/adapters/local_api/operation_routes.py:127` 和 `src/munk/adapters/shared/machine_requests.py:55`。
这条走的是和 web-ui 完全同一个 service、同一套产物目录，只是绕开了 U6/U7 那两个坏按钮。

### B. 命令行单行：同一套执行链的对照，跑法与 A 一致但不经 HTTP

```powershell
python packages/agents/pointcheck-runner/scripts/run_case.py --app-id android-settings --plan-id smoke --case-id 001
```

这条路的 plan 读的是 `<repo>/.munk/assets/plans/android-settings/smoke.json`（**和 A 那条不是同一个存储**）。
本机有这份文件但它在 gitignore 里，换机器时得用 `fixtures/munk_smoke/{app,case}_request.yaml` 按 Munk 自己的
app/case 命令重建，或者干脆走 A。它的价值是零 HTTP、复位由我们自己发，适合反复验证执行环。

### C. 完全不接手机、不花额度：整表离线回归

```powershell
# 假设备 + 脚本喂的模型响应，跑通"读表 → 规划校验 → 走位 → 断言 → 五态 → 报告"整链
$env:PYTHONPATH = "packages/agents/pointcheck-runner/src"; $env:PYTHONIOENCODING = "utf-8"
python -m pointcheck.cli demo                        # 六行 demo，报告落 out/demo/report.html
python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py   # 上游 P1/P5/P6/P7/P11/P12/P14 还在不在，25 项（0 failure，2026-12-17 实跑）
cd packages/agents/pointcheck-runner
python -m unittest discover -s tests -t tests        # 74 条
```

C 里的"模型调用 N 次"是脚本命中次数，不是真实请求，额度不动。
**2026-12-17 在这台 macOS 上三条都实跑过**：`demo` 六行出 `out/demo/report.html`、`verify_upstream_patches.py` 25 项 0 failure、`unittest` 74 条全绿（bash 版命令同 README 顶部那段，把 `powershell` 块换成 `source .venv/bin/activate`）。

### 读结果时的四条边界

1. **一次只跑一行**，不要点整表 plan：judge 无条件跑，行数直接乘额度。
2. **落点是 WLAN 页的行不要走公网通道**——那一屏可见文字里有十几个周边 Wi-Fi 名。演示优先用显示/声音那几行。
3. **结论以它的 judge 为准**，但**不是"我们的判定只是旁路"**：`decision_trace.jsonl` 的 `result_summary` 会进 judge 的 prompt（顶部那段），
   `pointcheck_local_report.json` 才只是对比用（trace 只有最后 20 行且按整行 JSON 解析）。
4. **对不上先改那一行，不是改代码**：判定严格按表里原文，表写得含糊就判得含糊，把匹配到的文字摊在报告里让你看到依据。

## 目录

| 文件 | 干什么 |
|---|---|
| `model.py` | 契约与五态：`PASS / FAIL_PRODUCT / BLOCKED_ENVIRONMENT / UNCERTAIN / ERROR_AUTOMATION` |
| `table.py` | 读点检表（列名走别名），每行出一个 `Request` 和行文本指纹 |
| `plan.py` | 规划 prompt、解析模型 JSON、结构/能力/安全校验、带屏修正 prompt |
| `provider.py` | OpenAI 兼容通道（鉴权头可配）、脱敏诊断、离线脚本通道 |
| `backend.py` | 设备层：`AdbBackend`（真机，含 UiAutomation 占用自愈）与 `FakeBackend`（假屏幕） |
| `ui.py` | uiautomator 树解析、语义定位、候选计数 |
| `runner.py` | 执行循环：规划 → 走位 → 中途修正 → 本地判定；按目标页分组接屏也在这里 |
| `check.py` | 断言只从表里那行原文提取；本地判不了才叫模型看图 |
| `report.py` | 脱离 Munk 时自己出 `report.json` + 单文件 `report.html`（对照基线用） |
| `cli.py` | 脱离 Munk 跑整张表的命令行入口，零 token 回归用 |
| `munk_backend.py` | 从 Munk 的设备句柄只取 serial，其余走我们的 adb（原因见 `backend.py` 抓取路径） |
| `munk_runtime.py` | Munk runner 插槽的实现：case → `Request`、执行、写 judge 读得到的四类产物 |

## 三条不能松的规则

1. 走位失败（`ERROR_AUTOMATION`）才允许叫模型改步骤；判定失败（`FAIL_PRODUCT`）是结论，直接进报告。
2. 一屏上匹配到多个同名控件就不点，报出来。宁可黄，不能绿错。
3. 断言的预期值必须能在表里那行原文找到字面依据；找不到就标"需人工看"或"模型判"，不许自己编。

复位归属：挂在 Munk 上时**复位由 Munk 的 `start_state` 做**（unlock + app_reset），本包传
`reset_first=False`，只在表里声明了入口时补一条 `am start -n` 直达目标页。脱离 Munk 的
`cli.py` 那条路才自己做复位。回归断言：`test_reset_is_skipped_when_host_already_reset`。

## 不进版本库

- `<repo>/.munk/pointcheck/`（Route B/C 的日志、截图、模型通道诊断，`scripts/_bootstrap.py:32`）——上游 `.gitignore` 已忽略 `.munk/`。
  Route A 挂在 Munk 上时我们的 `pointcheck_local_report.json` 落 **Munk 的 run 目录根**（profile 树里，同样不在仓），`_bootstrap` 那条路只是没被走到。
- 真实点检表：里面是 App 内部文案；截图像素里有附近 WLAN 名。仓库内只放自造样例。
- 模型通道凭据：由使用者在 Munk 的设置页里填，落 profile 根的 `config/config.yaml`
  （Windows `%LOCALAPPDATA%\MunkAI\`、macOS `~/Library/Application Support/MunkAI/`），
  不进仓库、不进离线包。`src/pointcheck/config.example.json` 只有形状，没有值。

## 已验证 / 仍是纸面

已在本机真机验过（2026-12-17，emulator-5554 / Android 16 / zh-Hans，`tool_budget: 0`）：
**同一个 plan 里三行端到端 `passed`（004 亮度 / 005 深色 / 006 媒体音量，整行 3.9K–4.1K token、22–25 s）+ 一行 `inconclusive`（010 主观排版行，6.0K / 32.6 s）**；
真实模型产出的规划（不再是脚本回放）；`judge_result.reason` 里既看得到它自己按 `screen_frame` 节点匹配出的原文（"两个『亮度』文本节点（n17、n20）"），
也看得到它直接复述我们的断言（"本地断言已确认 exists(亮度) 通过"）——**倾斜是真的，"judge 独立"这句作废**；
截图进图集、证据进证据面板、`pointcheck_local_report.json` 落 run 目录根的产物形状；
表里改一行措辞（006 的期望值）就让同一条 run 由红转绿，且不动代码；P11/P12 两个开关在真实非 passed 行上确实没追子操作。

未验证：真实多行连续跑的稳定性（`order_for_reuse` 接屏在真机上还没验过）；整表耗时；
换 App / 换 ROM 后文字定位是否照样够用；可逆写行的还原语义（分类定过，代码没有）；
需要打字的行（009 已实测死在 AOSP-16 的 `input text`，等 uiautomator2 输入通道）；
budget=2 下复杂行是否真能靠补读屏翻案；**`_fold` 那句 reason 修好后在真机上还没重跑过一条模型计分行**（010 那发跑在修复之前，当时 sidecar 里仍是 `UNCERTAIN` + "本地断言全部通过"，只有离线用例覆盖新分支）。
