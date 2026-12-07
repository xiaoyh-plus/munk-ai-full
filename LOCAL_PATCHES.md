# 本地改动登记（LOCAL PATCHES）

本仓库不是上游分支的延续，而是**钉在某个上游 tag 上的本地基线**。所有对上游源码的修改都在本文件登记，并同步导出为 `patches/` 下的 patch 序列。换基线时，本文件 + patch 序列就是全部需要重放的内容。

## 基线

| 项 | 值 |
|---|---|
| 上游仓库 | `chaxiu/munk-ai`（公开，Apache-2.0） |
| 基线 tag | `v0.34.1` |
| 基线 commit | `142a678ad8df8822b13a92e5a2a89da6c7244cb3` |
| 本地分支 | `pointcheck-local` |
| 获取方式 | `git clone --branch v0.34.1 https://ghfast.top/https://github.com/chaxiu/munk-ai.git` |
| 内容校验 | 全部文件的 git blob SHA-1 与 `api.github.com` 直接取到的文件树逐一比对，无差异 |

> **这份 clone 当初是用 `--depth 1` 取的，是个错误**，别再照抄：浅克隆推不到 GitHub（`remote unpack failed`）。
> 只读不改的机器上深不深无所谓，但只要要往 GitHub 推，就取全量（上游全量约 36 MB、36 个提交，很轻），
> 或者事后 `git fetch --unshallow`。详见 `packages/agents/pointcheck-runner/ENVIRONMENT.md` 的"换机器时的已知约束"。

基线之上的 `main` 只多 2 个提交，差异主体是把整个工程挪进 `munk-test/` 子目录的重命名，文件内容不变。所以本文档与代码中的路径一律**不带** `munk-test/` 前缀。

## 为什么不跟踪上游

明确决定：不考虑版本升级。基线固定，改动只落在本地。代价是本文件必须成为改动的完整记录，否则换基线时无法复原。

## 登记格式

每条改动一段，必须包含：动机、精确位置（文件 + 行号 + 所在函数）、改动内容、在新基线上如何判断是否仍然需要。

```
### P<n> <一句话标题>
- 状态：已改 / 未改（仅记录）
- 位置：path/to/file.py:123 函数名
- 症状/动机：
- 改动：
- 换基线时的判定方法：
```

导出 patch 序列（在 `pointcheck-local` 上，基线 tag 为 `v0.34.1`）：

```
git format-patch v0.34.1 -o patches/
```

## 改动清单

（尚无改动。以下为已确认、待按需实施的候选项。）

### P1 recording bridge 在 Windows 上退出时抛 AttributeError

- 状态：未改
- 位置：`src/munk/services/recording/bridge_manager.py:409`，`RecordingBridgeManager._terminate_process_group`
- 症状/动机：`os.killpg` 是 POSIX-only，Windows 上不存在该属性；except 子句只捕获 `ProcessLookupError`，所以 `shutdown()`（同文件 :176-188）在 Windows 上必然抛 `AttributeError`。`munk serve` 默认启动 recording bridge（`src/munk/adapters/local_api/app.py:54`、`app_lifespan.py:46-49`），因此每次退出都会踩。
- 改动（待定）：Windows 分支改用 `process.terminate()`，超时后用 `taskkill /F /T /PID <pid>` 兜底。注意 `_start_process`（:325）传的 `start_new_session=True` 在 Windows 上是空操作，子进程未被隔离，只 terminate 父进程会留下 node 子进程，所以必须带 `/T`。
- 换基线时的判定方法：grep `os.killpg` 与 `except ProcessLookupError`；若上游已加平台分支则本条作废。

### P2 摘掉官方 judge runtime 的 entry point 声明

- 状态：未改
- 位置：`packages/agents/judge-agent-runtime-local/pyproject.toml:22-23`
- 症状/动机：`resolve_judge_runtime_factory()` 在装有两个以上 judge runtime 且未显式传 `runtime_name` 时抛 `JudgeRuntimeConflictError`（`packages/agents/judge-agent-api/src/munk/judging/runtime.py:55-60`），而调用侧 `src/munk/services/judge_runtime.py:9-13` 永远不传名字。因此我们自己的确定性 judge runtime 无法与官方 `local` 并存，必须先让官方包不再注册 entry point。
- 改动：注释掉这两行 entry point 声明。包本身仍作为依赖安装，我们的 runtime 通过 `from munk_judge_local import build_judge_runtime_factory` 直接 import 并委托，探索型 case 仍走模型判定。
- 换基线时的判定方法：若上游已让调用侧支持从配置读取 judge runtime 名，则本条作废，改为配置选择。

### P3 `munk serve` 无条件启动 recording bridge

- 状态：上游未改，已绕开（2026-12-06 实测）。标题里的"无条件"只对 `munk serve` 这条 CLI 路径成立——`create_local_api_app()` 本来就有 `start_recording_bridge` 参数，我们直接调它并传 `False`，不需要动代码。
- 位置：`src/munk/adapters/local_api/app.py:54`（默认值 `start_recording_bridge: bool = True`）
- 症状/动机：`serve_local_api()`（`src/munk/adapters/local_api/server.py:9-23`）不透传该参数，CLI 也没有开关或环境变量。启动时 `app_lifespan.py:46-49` 直接 `bridge_manager.ensure_running()` 且无异常保护，node 侧产物不存在就抛 `RecordingBridgeError`，服务起不来。这对"只跑 Android 点检、不需要投屏"的场景是纯阻碍。
- 改动（已不需要）：直接调 `create_local_api_app(..., start_recording_bridge=False)` 即可绕开。若以后必须用 `munk serve` 这条 CLI，才需要把默认值改为读环境变量（例如 `MUNK_DISABLE_RECORDING_BRIDGE`），或在 `serve_local_api` 透传参数——改动面 1-3 行。
- 绕开后失去什么：只失去投屏/录制相关工作区（`sidecars/recording-bridge-local`），跑 case、judge、读 run 记录都不经过它。是否连带影响 `/v1/interactive/sessions` 的实时看屏**未实测**，只确认了点检链路不调用它。
- 前端实测补充（2026-12-06）："起服务不需要 node"成立，但"浏览器里有页面"需要先构建 web-ui：`npm install` 会因 `openapi-typescript@7.13.0` 的 peer 要求 `typescript ^5.x` 而撞上 `apps/web-ui/package.json:52` 的 `~6.0.0`（pnpm 对此只告警，npm 硬失败），需 `--legacy-peer-deps`；该冲突只影响契约生成脚本，`vue-tsc --build` 与 `vite build` 均通过（构建产物 `node_modules` 285 MB、`dist` 约 1.5 MB，两者已 gitignore）。
- 连带结论：P3 绕开后，跑 case → judge → 读记录这条链不需要 node；node 只在"让 web-ui 有页面"时用一次（见上一条实测补充）。`pnpm-workspace.yaml` 只列了三个互不引用的包，无 catalog、无任何 `workspace:` 协议用法，所以 npm 用 `--prefix` 逐个装完全等价，pnpm 并非必需；唯一代价是 `pnpm-lock.yaml`（lockfileVersion 9.0）npm 读不了，需要重新解析版本。web-ui 未构建时对应路由只返回 503 与构建提示（`src/munk/adapters/local_api/ui_routes.py:20-35`），不影响 Local API、runner 与 judge。运行期硬编码 `pnpm` 的位置共三处：`src/munk/runtime_distribution/build_env_assets.py:54`（仅构建 standalone runtime 时）、`src/munk/services/recording/bridge_manager.py:341`（dev 布局下启动录屏桥，P3 绕过）、`src/munk/services/ios/ios_device_bridge_manager.py:294`（iOS，Windows 用不到）。
- 换基线时的判定方法：grep `start_recording_bridge`，看 CLI 是否已暴露开关。

### P4 pyproject 的 license 分类器与 License.txt 矛盾

- 状态：未改（仅登记，属元数据，不影响运行）
- 位置：`pyproject.toml:22`
- 症状/动机：分类器写的是 `License :: OSI Approved :: GNU Affero General Public License v3`，而 `License.txt` 全文是 Apache-2.0，仓库内 AGPL 字样仅此一处。任何人接手时读到这一行都会得出"这是 AGPL，不能 internal 用"的错误结论——上一轮评估里 §18 的 P0 阻碍正来自这里。
- 改动（建议）：把该行替换为 `License :: OSI Approved :: Apache Software License`，或按 `License.txt` 补 `license = {text = "Apache-2.0"}`。
- 换基线时的判定方法：`grep -rn -i "agpl\|Affero" --include="*.toml" --include="*.md" --include="*.txt" .`，并核对 `License.txt` 首行。

### P5 web device runtime 的 playwright 顶层 import 连坐整条链

- 状态：已改（2026-12-06 实测生效）
- 位置：`packages/devices/device-runtime-web/src/munk_device_web/device.py`，模块顶层原 `from playwright.sync_api import sync_playwright`；新位置在 `_ensure_browser()`
- 症状/动机：`run case --platform android` 在 `runtime_start` 阶段调 `list_device_runtime_factories()`，它会 `load()` entry point group `munk.device.runtimes` 下的**全部** factory（android/ios/web），于是导入 web 模块 → 未装 playwright 就 `ModuleNotFoundError`，android 跑不起来。这是导入期连坐，与是否使用 web 无关。
- 改动：删掉顶层 import，改为在唯一使用处 `_ensure_browser()` 内延迟导入，附一行说明注释。验证：`list_device_runtime_factories()` 返回 `['android','ios','web']`，`resolve_device_runtime_factory(platform='android').runtime_id == 'android'`。
- **本条只解决导入期连坐，不解决构造期依赖**：perception 的 `onnxruntime` / `rapidocr` / `detect.onnx` 是 engine 构造期就要的，见"运行期依赖"一节。
- 换基线时的判定方法：grep `from playwright.sync_api import sync_playwright` 的行号是否在模块顶层；若上游已改成延迟导入或 entry point 按需加载则本条作废。

### P6 `case.budget` 接入运行参数（U1 的根治）

- 状态：已改（2026-12-06，零模型调用验证通过）
- 位置：
  - `packages/agents/runner-agent-api/src/munk/running/runtime_overrides.py:9` 新增 `apply_case_budget()`，并在 `runtime_overrides.py:10` 增 `from munk.testing.models import TestCase`（该包已声明依赖 `munk-shared-api`，见 `packages/agents/runner-agent-api/pyproject.toml:13`，不越层）
  - `packages/agents/runner-agent-api/src/munk/running/__init__.py:33` 与 `__all__` 导出
  - `src/munk/services/running/runtime_host.py:259` `build_run_start_params`
  - `packages/agents/runner-agent-runtime-local/src/munk_runner_local/context.py:489` 同名镜像函数
- 症状/动机：见 U1——表里写的预算在执行期无人读取，行成本由 config 的 30 步决定。
- 改动：`apply_case_budget(runtime, case)` 把 `CaseBudget.max_steps/max_seconds`（`shared-api/src/munk/testing/models.py:44-46`）当作最后一段 override 应用。两处 `build_run_start_params` 都改成"先 request.runtime_overrides，再 case.budget"。
- **优先级语义是 表 > config/CLI**（不是 CLI > 表）：`runtime_overrides` 是 config 与 CLI 合并后的扁平字典（`src/munk/runtime.py:186-212` 先铺 config 再用 flag 覆盖），到这一层已无法区分某个键来自 config 还是来自命令行；要保留"命令行压倒表"就必须在请求模型上多带一份"显式键集合"，改动面 4 个文件以上。点检表是每行成本的契约，让行自己封顶更符合用途；全局钳制请改表或改 config。
- 换基线时的判定方法：`grep -rn "apply_case_budget" src packages`；若上游已让 `budget` 参与 runtime 解析则本条作废。回归检查脚本：`packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py`（不打模型）。

### P7 judge 读屏工具轮可关闭（成本开关）

- 状态：已改（2026-12-06，零模型调用验证通过）
- 位置：`packages/agents/judge-agent-runtime-local/src/munk_judge_local/`
  - `tool_models.py:20` 新增 `DEFAULT_JUDGE_TOOL_BUDGET = 2`，`JudgeRunDeps.tool_budget` 默认值改用它
  - `agent.py:66` `PydanticAiJudgeAgent.__init__` 增 `tool_budget` 参数；`agent.py:84` 改为 `if self._tool_budget > 0: register_judge_tools(...)`；`judge()` 把预算传进 deps
  - `service.py:34` 由 `_resolve_judge_tool_budget(resolved_config.config)` 读配置
- **落位事故的实测记录（2026-12-06）**：上面这行第一次是插在 `class JudgeRuntimeService` 体内的，`def judge()` 因此变成嵌套函数，真机 run 报 `'JudgeRuntimeService' object has no attribute 'judge'`。现该helper 在类定义之前（模块级）。换基线重新打补丁时，务必 `python -c "import ast;..."` 或直接断言 `"judge" in vars(JudgeRuntimeService)`，别只看 diff。
  - `src/munk/config/schema.py:41` `AgentModelConfig` 增 `tool_budget: int | None = None`
- 症状/动机：上一条真机 run 的 judge 转录是 2 请求 2 响应：13,007 + 13,615 input，`cached_input_tokens` 全 0（百炼没有给回前缀缓存）。多出来的那一轮只新增 608 token 内容（tool 返回 1,587 字符），代价是把整段 prompt 连同一张 74,581 字节、与 runner 同一 sha256 的截图重发一遍——13,615 ≈ 单行 33,753 的 **40%**。judge 占单行 79%，这是唯一能把单价本身压下来的改动。
- 改动：给 judge 一个"读工具轮数"开关，`0` 表示只出一次模型请求。默认仍是 2，上游行为不变。我们的生效配置在 `%LOCALAPPDATA%\MunkAI\config\config.yaml` 的 `local.agents.judge.tool_budget: 0`（放 local 层，避免随 shared 层同步出去）。judge 首轮 prompt 已含 `[PRIMARY_EVIDENCE]` 摘要与终点截图，短行不需要再读一次。
- 代价（未测）：关掉后 judge 无法补读 `read_step_screen`/`read_step_screenshot`，复杂行的 inconclusive 比例可能上升。开回 2 只改一行配置。
- 换基线时的判定方法：`grep -rn "DEFAULT_JUDGE_TOOL_BUDGET" packages/agents/judge-agent-runtime-local`；若上游已把 tool_budget 放进 judge 配置段则本条作废。

## 运行期依赖（不是源码改动，但换机器必须重建）

实测跑通一条 android case 所需、且**不在 `uv.lock` 的 editable 安装里自动生效**的东西：

1. `pip install onnxruntime==1.23.2 rapidocr>=3.8.1` —— perception engine 构造期硬依赖（`provider.py:34` 的 `_required_path(assets.icon_model_path)` 之前先要 `import onnxruntime`；`ocr.py:17` 缺 rapidocr 直接抛）。版本取自 `packages/shared/perception-sdk-full/pyproject.toml:14-15`。
2. `detect.onnx`（77 MB）需构建期下载：`python packages/shared/perception-sdk-full/build_helpers.py prepare-icon-model`，落 `src/munk_perception_full/resources/models/detect/detect.onnx`（已 gitignore，`.gitignore:47`）。sha256 与 `config/build/runtime-version.json:29` 的 pin 一致（`29176508…4b24`），本机下载耗时 8m49s。**必须归到编译机下载、随离线包分发**，内网机器拿不到该域名。OCR 三个模型（`resources/vision-core/*.onnx`）随源码入库，无需下载。
3. **必须按 `uv.lock` 装，不能只按 pyproject 的 `>=` 下限装。** 本次先用 pip 直接解析，66 个包漂到最新 majors，其中 `pydantic-ai-slim` 1.89.1→2.79.0 删掉了 `Agent(output_retries=...)`（三处调用点：plan/review/runner runtime），表现为 `run failed: Agent.__init__() got an unexpected keyword argument 'output_retries'`。修法是 `pip install -c <由 uv.lock 生成的 constraints> -r <已装且漂移的包清单>`，对齐后 `pip check` 干净。生成好的两份文件在 `packages/agents/pointcheck-runner/env/munk-uv-lock.constraints.txt`（200 条）和同目录 `munk-align-drifted.txt`（36 条）。
4. 遥测默认关：`config/defaults.py:78-81` 的 `posthog_api_key=None`，门在 `telemetry/service.py:141`；不设 `MUNK_TELEMETRY_POSTHOG_API_KEY` 就不外发。

## 上游缺陷（不改上游，由我们的 launcher 兜住）

以下七条都是 2026-12-06/07/08 真机跑 `run case`、`run plan` 与挂我们自己的 runtime 时实测出来的。U1 已改为上游根治（见 P6），U2/U3 由 `packages/agents/pointcheck-runner/scripts/run_case.py` 与 `packages/agents/pointcheck-runner/src/pointcheck/backend.py` 承担。

### U1 `case.budget` 没有任何执行消费者

- 状态：**已根治，见 P6**；下面的 launcher 传 flag 兜法已删除（`run_case.py` 现在只在行未声明预算时才用 flag）。

- 实测：`run case` 的 runtime 参数只来自 `resolve_runtime_config()` + CLI flag（`src/munk/runtime.py:186-188`），`apply_runtime_overrides` 覆盖默认值。全仓 grep `budget.max_steps` 只有 `change_verification_service.py:342` 命中，而那里只是把它抄进另一个 `TestCase`，抄过去后同一条路径依然不读。
- 后果：case 里写 `max_steps: 3`，实际吃 config 的 30，一路跑到 step 4。
- 当时的兜法（已被 P6 取代）：launcher 读 plan JSON 里每条 case 的 budget，显式拼 `--max-steps/--max-seconds`。实测有效——`stop_reason` 从 `device_call_succeeded_but_no_effect_threshold_exceeded` 变成 `max_steps`，也正是这条实测证明"预算能生效"，才值得为它改上游。
- 附带结论：**步数预算是成本的第一杠杆**。同一条 case，30 步时 runner 10 次调用 / 92,827 input；限到 1-2 步后 runner 1-2 次 / 7-14K input。

### U2 Android 启动走 monkey，入口 Activity 不可控

- 实测链路：`start_state.py:229-230` 的复位是 `device.app_stop(entry_identity)` + `app_start(entry_identity)`；`device-runtime-android/device.py:194-195` 调 `uiautomator2.app_start(pkg, wait=True)` **不传 activity**，而 u2 在 `not activity` 时直接走 `monkey -p <pkg> -c android.intent.category.LAUNCHER 1`。
- `AppTarget.android.activity_name` 字段存在（`shared-api/src/munk/app/models.py:16`）但启动路径不读：`_derive_entry_identity()` 只返回 `package_name`（:66-67），全仓其余 `activity_name` 命中都是"观测当前页面"，与启动无关。**所以它是死字段，不是我们没用对。**
- 后果（**这条已证伪，2026-12-06 换设备复测**）：当时写的是"monkey / am start 会把 `com.android.settings` 重定向到上一条残留页面 `Settings$WifiSettingsActivity`"。实测 `Settings$WifiSettingsActivity` 就是这台平板设置 App 的**双栏首页本身**，不是残留页；`--activity-clear-task` 落点没有错。真正剩下的问题是活动窗口 dump 只含当前窗格，看不到另一栏——那是抓取面（见 U4），不是启动面。
- 我们的兜法（**2026-12-07 已收窄**）：`am start -n '<pkg>/<activity>' --activity-clear-task` 只在**我们自己那条 CLI**（`packages/agents/pointcheck-runner/scripts/run_case.py`）上保留；挂到 Munk 的 runner 上时复位归 Munk 的 `start_state`（unlock + app_reset），`munk_runtime` 传 `reset_first=False`，不再 force-stop/启动第二次。唯一还由我们补的是"入口直达"（表里声明了入口的行要 `am start -n` 到目标页，Munk 的复位做不到这个），并且它只在入口非空时发一条。回归断言：`test_reset_is_skipped_when_host_already_reset`。
- 设计结论：**点检表每行应带一个"入口 Activity"列做直达**，只读校验行的 runner 步数应为 1，而不是让它从 App 首页导航过去。

### U3 中文在 GBK 控制台整片变成替换字符

- 实测：run 产物（`result.json` / `case.json` / 我们自己的日志）都是正确 UTF-8，能读出"亮度""显示和亮度"；纯 stdout 回显时整片变 `""`。
- 我们的兜法：launcher 给子进程 `PYTHONIOENCODING=utf-8` 并把整段输出 tee 到 `.munk/pointcheck/logs/*.log`。
- 附带解决了 `run.log` 只有 197 字节（只含 `run_log=` 和 `boot_stage=` 两行，步骤轨迹是 console echo 不是 logging）：诊断改看我们自己的 log + `event_history` / `decision_trace.jsonl`。

### U4 uiautomator2 的 device server 独占 UiAutomation，全窗口 dump 被 SIGKILL

- 实测（2026-12-07，Lenovo TB335FC）：`AndroidDevice.connect()` 起 u2 后，设备上有 `app_process / com.wetest.uia2.Main` 在听 127.0.0.1:9008；此时 `adb shell uiautomator dump [--windows]` 返回 rc=137、一个字节都没有。杀掉该进程后同一条 dump 立刻成功（134,047 字节 XML）。Android 的 UiAutomation 全局只有一个槽位，两者不能同时要。
- 影响我们：**动作可以复用 Munk，抓取不行**——我们的判定依据是"全窗口 + 按目标包过滤"的 dump，而 `capture_observation_tree()` 走 u2 `dump_hierarchy()`（压缩、只含焦点窗口），换过去等于把分栏修复退回去。所以 `packages/agents/pointcheck-runner/src/pointcheck/munk_backend.py` 只从 Munk 的设备句柄取 serial，动作与抓取都走我们自己的 adb。
- **杀 server 的签名要按进程 cmdline，不能只写 `u2.jar`**：本机 cmdline 是 `com.wetest.uia2.Main`，不含 jar 字样；`pkill -f u2.jar` 返回 0 是杀到了它自己所在的 shell（假阳性）。现在 `backend.py` 按三种签名逐个 pkill，并以"下一轮 dump 是否拿到 XML"作为释放成功的唯一证据；`AndroidDevice.close()` 只置空 Python 句柄，设备端 server 仍活着，所以跑之前那次释放不算数，抓取路径里必须自愈。
- Munk 侧仍然白捡：设备选择与占用、解锁、跑前 force-stop 复位、产物目录、logcat 采集、judge 与页面。

### U5 `POST /v1/apps` 必建知识索引，缺 embedding 模型就 422

- 实测：新建 App 走 `app_routes.py` → `persist_knowledge_on_create` → `build_app_knowledge_index`（`src/munk/services/app_assets/service.py:111` 无条件执行），本机没有随包的 embedding 模型目录，接口返回 422。
- 后果：**不只是我们**——web-ui 的"新建 App"按钮同样点不动。我们的绕过办法是导入器直接写 `AppRegistry`/`AppProfile`（`packages/agents/pointcheck-runner/scripts/import_table_to_plan.py:ensure_app`），不经接口。
- 交付时要说明：要么补上模型目录，要么先用导入脚本建 App。换基线时的判定方法：grep `persist_knowledge_on_create`，看是否已有开关或降级路径。

### U6 v0.34.1 的 `run plan` 必挂：progress payload 缺 `phase`

- 实测（2026-12-08，本机 web-ui 点 Run Plan）：操作 `op_20261207184423_d6150c70` 约 **95 毫秒**就失败了，`error_code: runtime_error`，
  `error_message: invalid progress payload for operation kind 'run_plan' against 'RunPlanProgressPayload': phase: Field required`。
  那次 run 目录（`%LOCALAPPDATA%\MunkAI\runs\plan_run_20261208_024423_551202_267764dc`）**只有 `plan.json`**——没有 sub_run、没有截图、judge 没启动，所以**没有烧任何 token**。
- 断链位置（全是上游，我们一行没改）：
  - `src/munk/services/plan_execution_service.py:123/134/156` 用 `update_progress(total_cases=…, completed_cases=…, current_case_id=…, last_case_id=…)` 上报进度；
  - `src/munk/services/operations/tracker.py:168-174` 把它交给 `normalize_operation_progress_payload("run_plan", …)`；
  - `src/munk/services/operations/payload_normalization.py:89-100` 在无 `parent_operation_id` 时选中 `RunPlanProgressPayload`；
  - `src/munk/services/running/operation_payload_models.py:129-136` 的 `phase: str` 是**必填**，而上面那四个字段一个都不在模型里 → 校验失败。
- 关键证据：上游自己的构造器 `operation_payload_builders.py:85-104`（`build_run_plan_progress_payload`）**是有 `phase` 形参的**，但 `plan_execution_service` 这条路径没有走它，而是直接 kwargs 上调。所以这是"构造器与调用点脱节"，不是模型写错。
- 我们的兜法：**目前没有兜**。`run plan` 这条入口在 v0.34.1 上是坏的，与点检无关，任何人都跑不通。
  可行方案（按侵入性排序，尚未实施，等他定）：
  - 方案一：在我们的 launcher 里给 `PlanExecutionService._update_operation_progress` 打 monkey-patch，缺 `phase` 时补 `phase="running"`。0 上游行改动，和 runner 挂载同一手法。
  - 方案二：改上游那三行 kwargs，走 `build_run_plan_progress_payload(phase=…, …)`——需要登记新 patch，基线漂移时要复核。
  - 方案三：不修，交付时只用单条 case 入口（`POST /v1/run/case` 或 Route B 的 `run_case.py`），并在文档写明 Run Plan 按钮当前不可用。
- 换基线时的判定方法：grep `plan_execution_service.py` 里 `_update_operation_progress(` 的实参，看是否已出现 `phase=`。

### U7 `/v1/devices?platform=all` 在 Windows 上整片 500，前端多个页因此空白

- 实测：`GET /v1/devices`（不带 platform）返回 500；`GET /v1/devices?platform=android` 返回 `ok:true` 且能列出 `TB335FC (android)`。
- 原因：`src/munk/adapters/shared/device_queries.py:29-33` 的无 platform 分支会**遍历所有已注册设备工厂**，其中 iOS 工厂在 Windows 上会去起一个不存在的工具，异常没有被隔离，直接把整个请求带崩（和 U4 是同一类"一处失败全表失败"）。
- 前端影响面：`apps/web-ui/src/features/tests/pages/CaseDetailPage.vue:47` 用 `useDevicesQuery('all')` 填设备下拉框 → 下拉框空 → **Run Case 按钮永久置灰**；`home`、`runs`、`schedules` 三页同样用 `'all'`，所以设备计数/筛选也拿不到数据。Plan 页正常，因为它按 android 查。
- 当前可用绕法（不改代码）：请求时显式带 `platform=android`；页面上选 Android 而不是"全部"。
- 待选修法（尚未实施）：① 上游侧在 `device_queries.py` 的循环里 per-factory try/except；② 前端把 `'all'` 改成当前平台的明确值，需要 `npm run build` 重打 `dist`。

## 我们的代码在仓库里的位置（2026-12-07 迁入）

点检执行链不再是同级的另一个目录，而是本仓库里的一个子项目：`packages/agents/pointcheck-runner/`，
形状与 `packages/agents/runner-agent-runtime-local` 一致（`pyproject.toml` + `src/pointcheck/` + `tests/` + `scripts/`）。

```
packages/agents/pointcheck-runner/
├── pyproject.toml          name = munk-pointcheck-runner；有意不声明 runner entry point
├── README.md               怎么起、怎么测、表怎么填、哪些不进版本库
├── PLAN.md / ENVIRONMENT.md
├── src/pointcheck/         model table plan ui check runner backend provider report cli
│                           + munk_backend munk_runtime + fixtures/
├── tests/test_offline.py   71 条离线回归（含 MunkArtifactShapeTests）
├── scripts/                _bootstrap.py（仓库根与 sys.path 的唯一来源）+ 7 个入口脚本
├── env/                    uv.lock 生成的 constraints 与对齐清单（换机器重建用）
├── tables/                 模板与自造样例，不含真实点检表
└── fixtures/munk_smoke/    M0 阶段的 app/case request yaml
```

三条必须知道的约定：

- **包名以 `munk-` 开头是有意的**：`scripts/setup.{ps1,sh}` 按 `pyproject.toml` 里 `^name = "munk` 扫描本地包，这样它会被同一条 `pip install -e` 带上，不需要改脚本。
- **运行期靠 sys.path，不靠装包**：`scripts/_bootstrap.py` 把仓库 `src`、每个 `packages/*/*/src` 和本包的 `src` 塞进去，仓库根按"往上找同时有 `src/munk` 与 `packages` 的目录"确定，不写死层级。
- **产物一律落 `.munk/pointcheck/`**（日志、截图、诊断）：上游 `.gitignore:42` 已忽略 `.munk/`，所以没有为它改 gitignore。注意 API 进程自己的 run 产物落在 `%LOCALAPPDATA%\MunkAI\runs\`（它的工作根目录，不在仓库里）。

## 我们的 runner 挂载与证据契约（上游 0 行改动）

- 挂载：Munk 查执行器走 `resolve_runner_runtime_factory()`，它调的是**模块全局**的 `list_runner_runtime_factories()`（`packages/agents/runner-agent-api/src/munk/running/runtime.py`），而 `src/munk/services/running/service.py:177` 调 `create_runner_runtime()` 时不传 `runtime_name`。所以 launcher 里替换那个模块属性即可（`packages/agents/pointcheck-runner/scripts/serve_munk_api.py:register_runner_runtime`），既不碰上游，也不会像 P2 那样撞"两个 factory 并存"的冲突。`importlib.metadata.entry_points` 只认装包时登记的元数据，我们 sys.path 引导进来的包不会自己出现。
- 命名空间包：`sys.path` 必须是**字符串**条目。`src/munk/__init__.py` 用 `pkgutil.extend_path`，塞 `Path` 对象会让 `munk.running` 找不到（本机踩过）。
- 证据契约（真机实测，形状错了 judge 就当没有）：
  - `decision_trace.jsonl` 按行切证据、只取最后 20 行、每行必须是完整 JSON（`evidence_builder_support.py:78-91`）；行内 `result_summary` 才是给 judge 读的那句话，判定类记录要放最后。
  - `runner_history.json` 顶层是**数组**，元素字段 `step_index` / `action_type` / `outcome_summary`（同文件 :131-148）。
  - 屏面文字要写成 `observation/frames/step_NNNN.json`，字段 `tree_nodes[].{text,content_desc,resource_id,class_name}`，judge 会用它自己做 `focus_hits`（`evidence_builder_observation.py:36,160-181`）——这样它是按 case 原文匹配，而不是抄我们的结论。
  - 图集只认 `screenshots/raw|annotated`（`/artifacts/{id}/children` 返回 `image_directory`）；PNG 放进 `observation/frames` 页面上一条都看不到，该目录的 children 接口直接 unsupported。
  - 产物 id 在 run 记录里带 attempt 前缀（`attempt_0_decision_trace`），顶层 `decision_trace` 查不到。
- 回归检查：`packages/agents/pointcheck-runner/tests/test_offline.py` 的 `MunkArtifactShapeTests` 钉住上面三个形状（在 Munk venv 里跑；无 Munk 时自动 skip）。

## 环境前置条件

已在仓库内（2026-12-07 随点检包入库）：`packages/agents/pointcheck-runner/ENVIRONMENT.md` 是分级前置条件表，`packages/agents/pointcheck-runner/scripts/check_env.{ps1,sh}` 只读自检，`packages/agents/pointcheck-runner/scripts/setup.{ps1,sh}` 建 venv（默认落在仓库根的 `.venv`）并按扫描结果 `pip install -e` 全部本地包。换基线或换机器时以这三样为准，不要把某台机器已装的东西当前提。
扫描器只认 `pyproject.toml` 里 `^name = "munk`，我们的包名 `munk-pointcheck-runner` 因此会被自动带上；反过来，**根 `pyproject.toml` 的 dependencies 里没有我们**——那条列表是面向最终用户的 standalone runtime 安装路径（装到 site-packages 后由 entry point 发现），和我们的 sys.path 引导是两条路，加进去只会在装包机上 404。

## 已知不需要改的部分

- 覆盖率（含未覆盖验收标准）、报告模型（`src/munk/reporting/service.py`）、runs 页面、旧坐标点击防护（`pre_execute_guard`）、LLM 配置与设置页（`src/munk/config/`）均为上游已有能力，直接复用。
- Python 依赖可用 pip 安装：根 `pyproject.toml` 的 `[project].dependencies` 含 24 个 `munk-*` 本地包（仓库内共 25 个子项目，其中 `munk-recording-agent-api` 未被根包依赖），它们只由 `[tool.uv.sources]` 映射到 `packages/**`，在 PyPI 上全部 404（已核实），因此需要显式传 `-e` 路径列表；`setup` 脚本按扫描结果传入，不写死数量。所有子项目版本均为 0.1.0，恰好满足根包的 `>=0.1.0`。
- `packages/shared/perception-sdk-full` 用普通 setuptools，ONNX 模型（`resources/vision-core/*.onnx`）随源码入库，安装时不联网下载模型。
- 不安装 `uv`、不下载 PBS Python、不构建 standalone runtime。上游 `scripts/install.ps1` 是"下载预编译 standalone runtime"的安装器，不是源码开发引导脚本，与我们的路径无关。

