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

P1–P23 见下面逐条（P22 加了当天又撤销，条目仍留在原位占号，别拿它去做别的改动）。**（2026-12-18 订正）**这里原先写"尚无改动，以下为候选项"，是从建文件那天留下来的错话——P1 起就都落进源码了；`patches/` 那条导出命令也一直没跑过，本文件是目前唯一完整的改动记录。

### P1 recording bridge 在 Windows 上退出时抛 AttributeError

- 状态：未改
- 位置：`src/munk/services/recording/bridge_manager.py:409`，`RecordingBridgeManager._terminate_process_group`
- 症状/动机：`os.killpg` 是 POSIX-only，Windows 上不存在该属性；except 子句只捕获 `ProcessLookupError`，所以 `shutdown()`（同文件 :176-188）在 Windows 上必然抛 `AttributeError`。`munk serve` 默认启动 recording bridge（`src/munk/adapters/local_api/app.py:74`、`app_lifespan.py:46-49`），因此每次退出都会踩。
- 改动（待定）：Windows 分支改用 `process.terminate()`，超时后用 `taskkill /F /T /PID <pid>` 兜底。注意 `_start_process`（:325）传的 `start_new_session=True` 在 Windows 上是空操作，子进程未被隔离，只 terminate 父进程会留下 node 子进程，所以必须带 `/T`。
- 换基线时的判定方法：grep `os.killpg` 与 `except ProcessLookupError`；若上游已加平台分支则本条作废。

### P2 摘掉官方 judge runtime 的 entry point 声明

- 状态：未改
- 位置：`packages/agents/judge-agent-runtime-local/pyproject.toml:22-23`
- 症状/动机：`resolve_judge_runtime_factory()` 在装有两个以上 judge runtime 且未显式传 `runtime_name` 时抛 `JudgeRuntimeConflictError`（`packages/agents/judge-agent-api/src/munk/judging/runtime.py:55-60`），而调用侧 `src/munk/services/judge_runtime.py:9-13` 永远不传名字。因此我们自己的确定性 judge runtime 无法与官方 `local` 并存，必须先让官方包不再注册 entry point。
- 改动：注释掉这两行 entry point 声明。包本身仍作为依赖安装，我们的 runtime 通过 `from munk_judge_local import build_judge_runtime_factory` 直接 import 并委托，探索型 case 仍走模型判定。
- 换基线时的判定方法：若上游已让调用侧支持从配置读取 judge runtime 名，则本条作废，改为配置选择。

### P3 `munk serve` 无条件启动 recording bridge

- 状态：**已收进上游，见 P20**（2026-12-18）。原先是"上游未改、我们用自建的 serve 脚本直接调 `create_local_api_app(..., start_recording_bridge=False)` 绕开"；launcher 删掉后这条绕法没有了，改成上游 CLI 带 `--disable-recording-bridge`、配置带 `local.recording_bridge.autostart`。
- 位置：`src/munk/adapters/local_api/app.py:74`（默认值 `start_recording_bridge: bool = True`）
- 症状/动机：`serve_local_api()`（`src/munk/adapters/local_api/server.py:9-24`）原先不透传该参数，CLI 也没有开关或环境变量。启动时 `app_lifespan.py:46-49` 直接 `bridge_manager.ensure_running()` 且无异常保护，node 侧产物不存在就抛 `RecordingBridgeError`，服务起不来。这对"只跑 Android 点检、不需要投屏"的场景是纯阻碍。
- 绕开后失去什么：只失去投屏/录制相关工作区（`sidecars/recording-bridge-local`），跑 case、judge、读 run 记录都不经过它。是否连带影响 `/v1/interactive/sessions` 的实时看屏**未实测**，只确认了点检链路不调用它。
- 前端实测补充（2026-12-06）："起服务不需要 node"成立，但"浏览器里有页面"需要先构建 web-ui：`npm install` 会因 `openapi-typescript@7.13.0` 的 peer 要求 `typescript ^5.x` 而撞上 `apps/web-ui/package.json:52` 的 `~6.0.0`（pnpm 对此只告警，npm 硬失败），需 `--legacy-peer-deps`；该冲突只影响契约生成脚本，`vue-tsc --build` 与 `vite build` 均通过（构建产物 `node_modules` 285 MB、`dist` 约 1.5 MB，两者已 gitignore）。
- 连带结论：P3 绕开后，跑 case → judge → 读记录这条链不需要 node；node 只在"让 web-ui 有页面"时用一次（见上一条实测补充）。`pnpm-workspace.yaml` 只列了三个互不引用的包，无 catalog、无任何 `workspace:` 协议用法，所以 npm 用 `--prefix` 逐个装完全等价，pnpm 并非必需；唯一代价是 `pnpm-lock.yaml`（lockfileVersion 9.0）npm 读不了，需要重新解析版本。web-ui 未构建时对应路由只返回 503 与构建提示（`src/munk/adapters/local_api/ui_routes.py:20-35`），不影响 Local API、runner 与 judge。运行期硬编码 `pnpm` 的位置共三处：`src/munk/runtime_distribution/build_env_assets.py:54`（仅构建 standalone runtime 时）、`src/munk/services/recording/bridge_manager.py:341`（dev 布局下启动录屏桥，P3 绕过、P20 已加 npm 兜底）、`src/munk/services/ios/ios_device_bridge_manager.py:294`（iOS，Windows 用不到）。
- 换基线时的判定方法：grep `start_recording_bridge`，看 CLI 是否已暴露开关（本仓库的 P20 已加，上游若有官方开关就以官方为准，删掉 P20 的 `serve_command` 半边）。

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
- 改动：给 judge 一个"读工具轮数"开关，`0` 表示只出一次模型请求。默认仍是 2，上游行为不变。我们的生效配置在 Munk profile 根的 `config/config.yaml`（Windows：`%LOCALAPPDATA%\MunkAI\config\config.yaml`；macOS：`~/Library/Application Support/MunkAI/config/config.yaml`）的 `local.agents.judge.tool_budget: 0`（放 local 层，避免随 shared 层同步出去）。judge 首轮 prompt 已含 `[PRIMARY_EVIDENCE]` 摘要与终点截图，短行不需要再读一次。生效性先零成本验过：`packages/agents/pointcheck-runner/scripts/replay_judge.py` 的 dry-run 打印 `judge tool_budget in effect: 0`，且重建 prompt 与线上那份 9,047 字符逐字一致；这个生效值现在还由服务进程自己报出来（`GET /v1/pointcheck/readiness`，见 P21），`check_env` 不再自己解析配置。
- **代价（2026-12-17 模拟器实测，补上原先的"未测"）**：budget=0 下四行的 `result.json.token_usage`（整行，含我们规划那一发）与端到端耗时（run 目录 `run.log` → 最后一个产物的 mtime）分别是
  - 004 `passed` 3,899 tok（judge 3,215 / 规划侧 684）· 24.5 s；005 `passed` 4,000（judge 3,290）· 24.3 s；006 `passed` 4,051（judge 3,398）· 22.7 s；010 `inconclusive` 6,002（judge 4,659，另 3 发是我们自己的规划 + 看图判）· 32.6 s。
  - 对照 12-10 那次 budget=2 的同表单行（`run_20261210_102202_741126_0651c9dd`）：**23,829 tok / 40.07 s**（`diagnostics.started_at→finished_at`；judge 自己占 23,217 / 4 请求）。
  - 也就是**单价约 5.9×、整发耗时约 1.7×**，且这四行里没有一行是因"读不到屏"而 inconclusive——010 本来就是表里写了主观词、按规则必须留给人。`judge_tool_calls.json` 全为 `[]`，符合 0 轮的预期。
  - 结论：对"短行 + 终点截图足够"的点检，关工具轮没看到判定质量损失；复杂行（多屏对比、要回看中间帧）仍未测。需要时只改一行配置开回 2。
- 换基线时的判定方法：`grep -rn "DEFAULT_JUDGE_TOOL_BUDGET" packages/agents/judge-agent-runtime-local`；若上游已把 tool_budget 放进 judge 配置段则本条作废。

### P8 Case 详情页的设备下拉改按当前 app 的平台查（U7 的前端绕法，已回退）

- 状态：**已回退**（2026-12-09）。P9 落地并接上真机后，实测 `'all'` 这条路本身就能把设备填进下拉框（见下面"回退后的验证"），绕法不再需要，`CaseDetailPage.vue` 已 `git checkout HEAD --` 还原并重打 dist。记录保留，是因为换基线或 P9 被上游改掉时这仍是同一个坑的处置历史。
- 位置：`apps/web-ui/src/features/tests/pages/CaseDetailPage.vue` —— 原 `:47` 的 `useDevicesQuery('all')` 删除，声明移到 `:92`（紧跟 `selectedAppDetail`，因为要用 app 详情的平台）
- 症状/动机：见 U7。`'all'` 在 `useDevicesQuery.ts:11` 映射成 `listDevices(undefined)` → `GET /v1/devices` 不带 platform → 本机缺 `sidecars/ios-device-bridge/dist/app.js`，iOS 工厂异常未隔离，整片 500 → 下拉框只剩"选择设备" → `runDisabled` 的 `!selectedDeviceRef.value` 永真 → **Run Case 永久置灰**。
- 改动：`const devicesQuery = useDevicesQuery(computed(() => selectedAppDetail.value?.profile.platform ?? 'all'))`，与 `PlanDetailPage.vue:43` 的既有写法一致，不给 composable 加新参数、不改 `useDevicesQuery`。改完 `npm run build` 重打 `apps/web-ui/dist`（1.0s，服务不用重启）。
- 影响面：只影响 Case 详情页。`HomePage.vue:23`、`RunsPage.vue:37`、`RunDetailPage.vue:42`、`SchedulesPage.vue:45` 仍写死 `'all'`——在 P9 之前那四页照旧 500，P9 之后由接口侧兜住。另外 app 详情返回前的那一帧仍会先发一次不带 platform 的 `/v1/devices` 再由 `platform=android` 覆盖，Plan 页是同一个行为，不是本条引入的。
- 验证（本机，零模型调用）：浏览器实测网络序列 `GET /v1/devices [500]` → `GET /v1/devices?platform=android [200]`；下拉框出现 `M9200 (android)`，选中后 Run Case 从 disabled 变为可点。`npx vitest run src/features/tests/__tests__/CaseDetailPage.spec.ts` → 6 passed。真机单行的实际 token 仍未测。
- 回退后的验证（2026-12-09，接上 PAX A960，零模型调用）：还原后 `npx vitest run src/features/tests/__tests__/CaseDetailPage.spec.ts` → 6 passed，`npm run build` → 954ms；浏览器进 case 001 详情页，网络里只有 `GET /v1/devices [200]`（不再需要 `platform=android`），下拉框出现 `A960 (android)`，选中后 **Run Case 由 disabled 变为可点**。**没有点它**（原因见"环境前置条件"里的设备侧观测通道）。
- 换基线时的判定方法：`grep -n "useDevicesQuery" apps/web-ui/src/features/tests/pages/CaseDetailPage.vue`；若上游已在 `src/munk/adapters/shared/device_queries.py` 的工厂循环里做 per-factory try/except（U7 根治），或该页本身已改成按平台查，则本条作废。

### P9 设备发现按工厂做故障隔离（U7 的根治）

- 状态：已改（2026-12-09，本机回归脚本 + 重启服务后的浏览器实测；**没插设备，所以 items 为空是环境不是补丁**）
- 位置：`src/munk/adapters/shared/device_queries.py`（无 platform 的那条分支）、`src/munk/adapters/shared/payload_models_device.py`（`DeviceListData` 加字段）、`src/munk/adapters/shared/payload_models.py`（再导出）
- 动机：见 U7。首页/运行记录/运行详情/定时任务/设备五处要么写死 `'all'` 要么以"全部"为默认标签页，只要机器缺任一平台的工具链，整片设备接口 500，健康的平台也一个都看不见。P8 只能救一个页面，且救不了"默认全部"的设备页。
- 改动：把无 platform 的循环抽成 `discover_devices()`，逐工厂 `try/except Exception`；失败的工厂记一条 `DeviceDiscoveryFailureData(runtime, message)` 并 `_logger.warning`，成功的照常 `extend` 后统一排序。`list_devices_payload(None)` 把失败列表放进 `data.discovery_failures`。显式带 platform 的路径**语义不变**：仍是单工厂、失败仍抛（要 iOS 就该看见 iOS 为什么没有）。`list_discovered_devices()` 保持原签名，所以 `count_connected_devices()` 与 `device_control.py:114` 的设备解析不受影响。
- 为什么不是"降级成一条 unavailable 设备"：那样它会出现在下拉里、能被选中，然后 run 报一个和真因无关的错。改成 items 只放真设备 + failures 显式列出，接口不撒谎。代价是 web-ui 当时不读 `discovery_failures`，页面上只看到"当前没有可用设备"而看不到原因（这条已由 P10 补上）。
- 影响面：只影响不带 platform 的整片发现。新增响应字段对两个 MCP handler（`tool_handlers.py:89`、`device_tool_handlers.py:78`）和 openapi-fetch 前端都向后兼容（`normalizeDeviceDescriptor` 只挑已知字段，多余字段忽略）。**动了上游 Python，必须重启 `munk serve` 才生效。**
- 验证（本机，零模型调用）：`verify_upstream_patches.py` 新增 4 条断言（坏工厂不连坐 / 失败被报告 / 显式平台路径不变 / 字段进序列化）全 PASS，原有 10 条不变；重启后 `GET /v1/devices` → 200 且 `discovery_failures:[{runtime:"ios",…}]`，`?platform=android` → 200；浏览器实测首页、运行记录、定时任务、设备四页的 `/v1/devices` 全部 200（此前是 500）。
- 换基线时的判定方法：`grep -n "def discover_devices" src/munk/adapters/shared/device_queries.py`；若上游的无 platform 分支已自带 per-factory try/except 则本条作废，但上游未必有 `discovery_failures` 这个响应字段，届时确认失败平台是"被吞"还是"被报告"。

### P10 设备页把发现失败的平台显示出来（P9 的前端半边）

- 状态：已改（2026-12-09，vitest + type-check + 浏览器实测）
- 位置：`apps/web-ui/src/shared/api/recording.ts:295-332`（新增 `DeviceDiscoveryFailure`/`DeviceDiscoveryResult`/`listDeviceDiscovery`，`listDevices` 改成薄封装）、新文件 `apps/web-ui/src/features/devices/queries/useDeviceDiscoveryQuery.ts`、`apps/web-ui/src/features/devices/pages/DevicesPage.vue:12/18/70-79/144-150`、`src/shared/i18n/locales/{zh-CN,en-US}.ts` 各加一个 `devices.discoveryFailed`、`src/features/devices/__tests__/DevicesPage.spec.ts`（改 mock + 1 条新用例）
- 症状/动机：P9 之后接口把失败原因放进 `data.discovery_failures`，但前端不读它，设备页只显示"当前没有可用设备"，用户分不清"没插设备"和"iOS 工具链缺失"。
- 改动：设备页换用 `useDeviceDiscoveryQuery`（queryKey 用 `['devices','discovery',platform]`，与 `useDevicesQuery` 的 `['devices','list',platform]` 分开，避免两种数据形状撞同一个缓存键）；`failures.length > 0` 时在工具栏下方渲染一条提示，平台名走既有的 `devices.filters.*` 文案，原因直接用上游原文。其余页面继续用 `useDevicesQuery`，返回形状没变。
- 为什么不动 `apps/web-ui/openapi/local-api.json`：那份快照是上游提交的、描述未打补丁的后端，为多出的一个可选字段重生成会把无关漂移一起扫进 diff。`listDevices` 本来就用内联类型而非 `components['schemas']`，新字段沿用同一写法，`npm run check:local-api-types` 不受影响。
- 影响面：只有设备页换成新查询；`listDevices` 行为逐字不变，所以其它 8 处 `useDevicesQuery` 调用方（首页、运行记录、运行详情、定时任务、schedule 详情、run plans、plan 详情、case 详情）与它们的 spec 都不动。文案 zh/en 成对加，缺一个就会渲染出 key（实测中文环境显示正常）。
- 验证（本机，零模型调用）：`npx vitest run src/features/devices/__tests__/DevicesPage.spec.ts` → 3 passed（含新用例）；`npm run type-check` → rc=0；`npm run build` → 914ms；浏览器实测设备页显示"iOS 没有出现在列表里：该平台的设备发现失败（ios device bridge build output missing: …）"，切到 iOS 标签页则是原有的错误态、显示同一句原因。**注意浏览器缓存**：改完 dist 直接刷新 `/devices` 跑的还是旧 bundle（实测加载了 `index-Boo7OWny.js` 而不是新构建的 `index-4sNWBoNF.js`），要强刷或加个查询参数再看。
- 未修的：其它页面的下拉框仍不会解释"为什么少了一个平台"，只在设备页显示。全量 `npx vitest run` 有 2 个**先前就存在**的失败（`RunDetailPage > renders timeline and evidence preview`、`PlanDetailPage > creates a case…`，断言的是 `Context Prepare · Completed` 这类文案分隔符）——我在 `/tmp` 拉了个 HEAD 的 worktree 复跑，同样失败，与 P9/P10 无关，worktree 已删。
- 换基线时的判定方法：`grep -n "discovery_failures" apps/web-ui/src/shared/api/recording.ts`；若上游设备页已自带同类提示（或 `DeviceListData` 的字段名变了），本条作废，注意同步 `useDeviceDiscoveryQuery.ts` 这个新文件是否还要保留。

### P12 optimize 子操作做成开关（默认关）+ 把子进程的存储根对齐回父进程（U9）

- 状态：**已改，且 2026-12-18 随 launcher 退役整体搬进上游**——开关成了 `config.post_run.optimize_case`（见 **P19**），根目录对齐由官方 `munk serve` 自己做（见 **U9**）。本条保留是因为动机、代价与那批实测证据都属于它，改的只是"落在哪个文件"。
- 现在的位置：`src/munk/services/running/post_run_child_operations.py`（`run_case_completion_hooks` 里的门）、`src/munk/config/schema.py`（`PostRunChildOperationsConfig`）、`src/munk/config/resolve.py`（`resolve_post_run_child_config`）、`src/munk/services/running/operation_service.py`（两处调用点传 `resolved_config`）。**曾经的位置**：`packages/agents/pointcheck-runner/scripts/` 下那个已删除的 serve 脚本里的两个封点函数。
- 动机：见 U9。用户 2026-12-10 的决定是"这个功能要留，但先关掉，等 AI 通道稳了再打开"——所以要的是一条**开关**，不是删能力；顺带把 U9 那个"子进程找不到 plan"的根因修掉，否则将来打开开关它还是原样红。
- 改动一（对齐根目录）：**不再由我们做**。官方 `munk serve` 入口第一件事就是 `apply_default_home(StorageMode.PROFILE)`（`src/munk/adapters/cli/serve_command.py:88`），它会把 `MUNK_HOME` 写进自己的进程环境（`src/munk/storage_mode.py:59-72`），而子进程是 `os.environ.copy()` 起 CLI（`services/operations/launcher.py:41`），于是父子看同一棵树。我们当年是因为绕开了这条 CLI 才需要自己钉。外部已设 `MUNK_HOME` 时走 `ENV_OVERRIDE` 分支，不会被改写。
- 改动二（开关，默认关 → 现在默认**开**，由配置关）：`run_case_completion_hooks` 先读 `resolve_post_run_child_config(config)`，`optimize_case: false` 时连 `_run_optimize_child_if_needed` 都不进。开回来：profile 配置里删掉这行或设 `true`，重启 serve。上游原本**没有**这个开关（`OptimizeCasePolicy.should_trigger` 只看 judge 写的 `needs_optimization`，见 `policy.py:14-29`），所以这条门是我们加的。
- 影响面：只影响"judge 认为该优化时是否自动追一条 `optimize_case` 子操作"。判定、产物、时间线、页面都在 hooks 之前写完，逐字不变；`_run_knowledge_post_action_if_needed` 那条有自己独立的键，两个开关互不影响。⚠️ 改动一现在是**无条件**的上游行为：任何由 API 派生的 CLI 子进程都落到 profile 根。副作用与当年相同——在这台机器上从 serve 里派生的命令再想用 `<repo>/.munk` 那棵 workspace 树，得显式给 `MUNK_HOME`；直接开终端敲 `munk <命令>` 走的是 WORKSPACE 默认，不受影响。
- 验证（本机，零模型调用）：**行为级**——一次性脚本拿 12-10 那发 006 真实的 `result.json` 走一遍：`verdict=failed`、`build_optimize_trigger_candidate` 非空、`OptimizeCasePolicy().should_trigger()` **本应 True**、`should_trigger_knowledge_post_action()` 本应 True（条件全中，说明关得住不是因为"本来就不会触发"）；关闭态下 `run_case_completion_hooks()` 调用后 `operations` 分组计数逐字不变（`optimize_case` 2 / `knowledge_post_action` 2 / `run_case` 6）。根目录那条是双向对照：不设 `MUNK_HOME` 时子进程入口算出 `assets_root=/Users/xiaoyh/Desktop/munk-ai-full/.munk/assets` 且 plan `exists=False`（复现 U9 报错），profile 根下 `assets_root=/Users/xiaoyh/Library/Application Support/MunkAI/assets` 且 **plan `exists=True`**。
- 可复现的检查（**2026-12-18 重写**）：`scripts/verify_upstream_patches.py` 的 `check_post_run_child_switches()` 用 recorder 顶掉两个子函数、只数"网关放不放行"（无配置文件 / 两个都关 / 只关 optimize / `post_run: {}` 四种配置），`check_child_operation_home()` 验 `apply_default_home(PROFILE)` 确实把 `MUNK_HOME` 写进环境且外部值不被覆盖，`check_plan_run_progress()` 之外再加 AST 断言"两处调用点都传了 `resolved_config`"。不再 import 任何我们的起服务脚本。
- 生效确认（历史记录，2026-12-10）：当时靠 serve 启动横幅连打四行确认补丁在常驻进程里是活的；launcher 删除后这条判活改成 `verify_upstream_patches.py` 全绿 + `/v1/devices` 200（`munk serve` 的横幅在重定向时是块缓冲的，别拿它判活）。
- **非 passed 行的复验（2026-12-17，模拟器，真发的那五发）**：当天 5 条 `run_case` 里有 **010 `inconclusive`（judge 亲笔 `needs_optimization: true`）和 009 `failed`**，条件全中；跑完后 `operations.sqlite3` 的分组计数仍是 `optimize_case` **2** / `knowledge_post_action` **2** / `run_case` **11**（12-10 那次的基线是 2/2/6）。两个开关在真实非 passed 行上兜住了，没追子操作、详情页也没再挂 U9 那个红叉。
- 换基线时的判定方法：`grep -n "resolve_post_run_child_config" src/munk/services/running/post_run_child_operations.py`；若上游自己给 post-run 子操作加了配置开关，删掉我们那三处（schema / resolve / 门）改用官方键，注意 `operation_service.py` 的两处 `resolved_config=` 传参要一并撤。根目录对齐无需再验：`grep -n "apply_default_home(StorageMode.PROFILE)" src/munk/adapters/cli/serve_command.py` 在就行。

### P11 暂时关掉自动追加的 knowledge_post_action 子操作（U8 的成本半边）

- 状态：**已改，且 2026-12-18 随 launcher 退役搬进上游**——开关成了 `config.post_run.knowledge_post_action`（见 **P19**）。原先的落点是"我们在 serve 脚本里把触发函数换成恒 False"，动机、代价、那批端到端证据都还是这条的。
- 现在的位置：`src/munk/services/running/post_run_child_operations.py`（`run_case_completion_hooks` 里读 `resolve_post_run_child_config` 的那道门）、`src/munk/config/schema.py`、`src/munk/config/resolve.py`。
- 动机：见 U8。实测每行只要 verdict≠passed 就多烧 18k–33k，而且崩点在校验自己的输出模型之前，失败信息还和点检无关。
- 改动：`post_run.knowledge_post_action: false` 时连 `_run_knowledge_post_action_if_needed` 都不进，因此 `should_trigger_knowledge_post_action`（`post_run_analysis/trigger.py:20`，被 `post_run_child_operations.py:138` 按名字调）根本不会被问到。**原件一字未动**，判定链路也一字未动。开回来：删掉这行或设 `true`，重启 serve。
- 为什么门加在 `run_case_completion_hooks` 而不是 `operation_service`：单行（`operation_service.py:59`）和 run plan 的子 case（`:251`）都汇到这一个函数，且两处现在都把 `resolved_config` 传进来——一个门覆盖两条入口，不用在调用侧各加一次判断。
- 影响面：只砍"失败行自动长出知识卡片"。`optimize_case` 那条另有自己的键（P12/P19），互不影响。我们自己的 `scripts/run_case.py` 本来就不经过 `run_case_completion_hooks`（全仓只有 `operation_service.py` 两处调用），所以它从来不会触发 post action。
- 与"进程内打补丁"那段的关系（历史）：当年封点在常驻 serve 进程的模块全局上，所以只对"从 API 起的 run"生效，`munk` CLI 直接 run 是另一个进程、覆盖不到。**改成配置之后不再有这条边界**：谁读到这份 config，谁就按它走；从官方 `munk serve` 派生的子进程同样继承（`MUNK_HOME` 与配置上下文都在父进程里定下）。仍要重启才生效，因为配置是进程启动时读的。
- 为什么"重启 serve 才生效"这条要求跑不掉（实测依据，12-09）：web-ui 的入口是 `POST /v1/run/case` 且 `apps/web-ui/src/features/tests/pages/CaseDetailPage.vue:253-262` 传 `{ wait: false, detach: false }` → 走 `background_operation_supervisor.submit`（同进程后台任务），不是子进程；只有 `detach=true` 才会 `build_submit_argv` 起新进程。旁证：那次 run 的 `run.log` 在 run 结束（16:22:16）之后还继续写进设备轮询日志（16:22:21/31/40、16:34:33 三条），说明 run 的日志 handler 挂在常驻的 serve 进程上。所以配置和代码都是"起服务那一刻读进去"的。
- 不影响的：判定链路在它之前已经全部落盘——`pointcheck_local_report.json`、`judge_result.json`、`result.json`、时间线都写完才调 hooks，所以 verdict、产物、页面展示逐字不变。
- 连带（**修正 U8 的修法选择**）：库里知识卡片保持 0 张（`assets/apps/android-settings/` 只有 `app.yaml` + `introduction.md`，没有 knowledge 构建目录；`operations.sqlite3` 里那 2 条 `knowledge_post_action` 都以失败收口），于是 `loader.py:23-33` 一直走 document-backed 读侧，**不再需要先下 `nomic-embed-text-v1.5`（91 MB）**——U8 的修法 ① 可以挂起。要恢复闭环时先补模型，否则回到"烧完 token 再报缺模型"的原状态。
- 验证（本机，零模型调用）：配置层——`verify_upstream_patches.py::check_post_run_child_switches()` 四种配置（无配置文件 / 两个都关 / 只关 optimize / `post_run: {}`）逐一断言 recorder 被调序列，全 PASS。行为层（历史，12-09）：拿 007 真实的 `result.json` 构造 `CaseExecutionResult`，`verdict=failed`、`artifacts` 含 `result` → 未关时 `should_trigger=True`、关后整条 hooks 不进这个函数。
- 端到端复验的基线（2026-12-09 17:4x 从 `-readonly` 打开的 `~/Library/Application Support/MunkAI/operations/operations.sqlite3` 读的，`operations` 按 `kind,status` 分组）：`knowledge_post_action|failed|2`、`optimize_case|failed|1`、`run_case|succeeded|4`、`run_case|cancelled|1`。库里那条 `optimize_case|failed|1` 就是 17:32 那发的产物，新增的是它不是 post action。（列名是 `kind` 不是 `operation_type`。）
- **端到端已复验（2026-12-09 17:32:35，`op_20261209093235_7e000e3c`，模拟器 `emulator-5554` 跑 003）**：这发是真数据不是构造——`status=finished`、`verification_verdict=failed`、`artifacts` 里有 `result`、`token_usage` 3 请求 8,166 token（`qwen3-vl-plus`），也就是**触发条件三条全中**。封点生效前同一条链在 16:22 的 007 上会追出 `knowledge_post_action`（U8 实测二），这次库里 post action 仍是 2 行、run 目录下没有 `knowledge/`，而同一次 `run_case_completion_hooks` 里**前面的 `_run_optimize_child_if_needed` 照常追出了 `optimize_case` 子操作**（`op_20261209093309_f2009427`，见 U9）。同一个进程、同一次 hooks 调用，一个没建、一个建了——这才叫封住了那一条而不是整个 hooks。
- 换基线时的判定方法：`grep -n "resolve_post_run_child_config" src/munk/services/running/post_run_child_operations.py`；若上游自己给 post-run 加了配置开关，改用官方键并撤掉我们那三处（schema / resolve / 门）。

### P13 上游 `AndroidDevice.info()` 拿不到 serial（`device_ref` 恒为 None）

- 状态：已改（2026-12-09，本机两台上位实测；`packages/devices/**` 之前**漏登记**，今天补上）
- 位置：`packages/devices/device-runtime-android/src/munk_device_android/device.py:53-58`（`AndroidDevice.info()` 里那一行 `device_ref`）
- 症状/动机：上游写的是 `device_ref = info.get("serial")`，但 uiautomator2 的 `info` 是设备端 JSON-RPC `deviceInfo()` 的返回（`uiautomator2/base.py:117-118`），键只有 `currentPackageName` / `displayWidth` / `displayHeight` / `productName` / `sdkInt` 这类，**没有 `serial`**。serial 在另外两处：`base.py:121-135` 的 `device_info`（读 `ro.serialno`）和 `__init__.py:439` 的 `Device.serial`。所以 `DeviceInfo.device_ref` 永远是 `None`。
- 为什么之前没暴露：全仓只有我们自己的 `pointcheck/munk_backend.py:37` 读 `device.info().device_ref`（上游其它 `device_ref` 都取自请求，不取自 info）；而旧版 `open_backend` 拿不到 serial 时**静默回退成"默认设备"**（`AdbBackend(serial="")` → `_adb_prefix` 不加 `-s`）。只接一台时看不出问题，12-09 接上模拟器当天就炸：`op_20261209092907_551e23f5`（003）2.65 s 收口，`judge_reason` = `adb 失败(1) adb: more than one device/emulator`。比报错更坏的是 adb 只有一台在线时的另一种情形：**静默挑一台**，动作和抓取发到别的机器上，判错设备的点检结论比跑不起来更坏。
- 改动：`device_ref = info.get("serial") or getattr(self._device, "serial", None)`。**保留前一种写法**而不是直接换成 `.serial`，是为了不把 `jsonrpc.deviceInfo()` 已经带 serial 的那些分支/未来版本扔掉；取不到时仍是 None，交由调用方决定（我们那侧是 P13→我们的 serial 守卫，见"我们的 runner 挂载"里的"serial 不许回退"）。
- 顺序依赖：**必须先于 serial 守卫合入**。只提守卫不提本条，这台机器上每一行都会在准备阶段报"拿不到这台设备的 adb serial"，一行都跑不起来。
- 设备上留什么：什么都不留。纯读属性，不 push 文件、不改设置、不装 APK。
- 验证（本机，零模型调用）：`open_backend` 的 `DeviceSerialTests` 两条（`tests/test_offline.py`，一台取到 `emulator-5554`、取不到时抛 `DeviceError`）；真机侧是 12-09 17:32:35 那发模拟器 run 端到端通过（34.6 s、5 帧、判定落盘）。全量 `python tests/test_offline.py` → 75 tests OK。
- 换基线时的判定方法：`grep -n 'info.get("serial")' packages/devices/device-runtime-android/src/munk_device_android/device.py`；若上游改成读 `device_info["serial"]` 或 `.serial` 则本条作废。

### P14 录屏 sidecar 改由 npm 装的 `fastify-cli` 启动（不再要求 pnpm）

- 状态：已改（2026-12-10 本机模拟器端到端实测；**2026-12-18 从封点改成上游源码本身**，见 **P20**）
- 位置：现在是 `src/munk/services/recording/bridge_manager.py:340-373`——`RecordingBridgeManager._build_command` 的 dev 分支里直接写着"pnpm 在就用 pnpm，不在就用 node 跑 `node_modules/fastify-cli/cli.js`"。**曾经是**我们 serve 脚本里对 `_build_command` 的替换（`MUNK_RECORDING_BRIDGE=upstream` 可退回），那条脚本已删。
- 症状/动机：就是 P3 那条"运行期硬编码 `pnpm` 共三处"里的第二处。上游 dev 布局下起桥是 `pnpm --dir sidecars/recording-bridge-local exec fastify start …`，且拿不到 `pnpm` 直接抛 `missing local Node.js or pnpm executable`。这台机器的 Node 是手工放的独立副本，pnpm 装不上（见"Mac 开发机"环境记录），而 sidecar 的依赖本来就能用 npm 解——`sidecars/recording-bridge-local/package.json` 里没有任何 `workspace:` 协议依赖，`pnpm-workspace.yaml` 那三个包互不引用。
- 改动：`shutil_which("pnpm")` 有结果时**原样走上游那条命令**（一字未改），只有它为空时才走 `[node, <self.fastify_cli_path>, "start", "-l", "warn", "-a", host, "-p", port, "dist/app.js"]`；`node` 仍取 `shutil_which("node")`（上游 `HEAD:340` 就是这一条取名路径，**我们不给它加任何私有 env 或配置键**——node 装在哪属于那台机器的 PATH，见 P22 的撤销记录）。参数形状、`cwd`、端口协商、`_start_process` 的 env 全不动，只多一条兜底。**distribution 分支（bundled node + `standalone_bootstrap.js`）一个字没碰**。
- 为什么 `recording_bridge.autostart: false` 保留（原 `start_recording_bridge=False`）：它是"开机不自启"，不是"禁用录屏"——真正点录屏时 `create_bridge_session` 会懒调 `ensure_running()`（`:208`）自己把桥拉起来。留着只是为了不让"可选 sidecar 没就绪"在 lifespan 里把整个 Local API 打死（P3 的原始症状），和录屏能不能用无关。现在这条走 P20 的配置 + CLI 参数。
- 设备上留什么：跑完不留。`@yume-chan/adb-scrcpy` 的 `pushServer` 会把 `server.bin` 推到 `/data/local/tmp/scrcpy-server.jar`（`sidecars/recording-bridge-local/src/config.ts:7`）并在会话 stop 时删掉；实测两轮（进程内 smoke + 真服务 `rec_20261210_171629_833616_4bd4d483`）之后 `emulator-5554` 与 `1180245619` 的 `/data/local/tmp/` 都没有 scrcpy 残留（只有之前 P13 之前就存在的 `u2.jar` 和 `pointcheck_window_dump.xml`）。仓外只多一个录屏产物目录 `~/Library/Application Support/MunkAI/assets/recordings/android-settings/rec_*`。
- 验证（本机，两层）：
  - 进程内（12-10 那次）：`ensure_running()` 用起好的命令拉起桥 → `is_healthy()` True；`POST /sessions {device_ref: emulator-5554}` 200 → `POST /sessions/smoke-1/start` 200，`hello` = `{codec: 1748121140, deviceName: sdk_gphone64_arm64, width: 1080, height: 2400}`（1748121140 即 `'H264'` fourcc）——这一发同时证明 jar 抓得下来、推得上去、`app_process` 拉得起、MediaCodec 开了流；`DELETE` 204、`shutdown()` 后健康位转 False。
  - 真服务（12-10 那次）：带 `MUNK_NODE_BIN` 重启 serve 后，`POST /v1/recordings` → `POST .../begin` 返回 `status=recording`、`latest_frame_seq` 3 秒内从 1 涨到 15；子进程命令行实测为 `~/.local/share/node/v22.23.5/bin/node <repo>/sidecars/recording-bridge-local/node_modules/fastify-cli/cli.js start -l warn -a 127.0.0.1 -p 16900 dist/app.js`，父 pid 就是 serve —— 即"懒启动 + npm 装的依赖 + 真出帧"整条走通，不经 pnpm。`stop` 200。**那次是 P14 那版 `bridge_manager` 读 `MUNK_NODE_BIN`（launcher 也帮忙设过它）；2026-12-18 撤 P22 时把这个 env 一起删了，现在代码里没人读它，node 只看进程 PATH。**
  - 自检（**2026-12-18 重写**）：`verify_upstream_patches.py::check_recording_bridge_command()` 直接调真 `_build_command`（不再替换它），stub 掉 `shutil_which` 与 `resolve_runtime_layout`，验六种形状：有 pnpm 时走上游原命令、无 pnpm 时走 node+fastify-cli、两条参数尾部逐字相同、node/pnpm 都没有时报上游那句错、sidecar 未构建时同样报错、报错话术指向进程 PATH、distribution 分支仍走上游。全 stub 不碰 node 与设备。真起桥一次（撤 P22 之后，2026-12-18）：`PATH="$HOME/.local/share/node/v22.23.5/bin:$PATH" python -c "RecordingBridgeManager(project_root=Path('.').resolve()).ensure_running()"` → `is_healthy()` True、`base_url=http://127.0.0.1:16900`，`shutdown()` 后进程回收；不发模型、不碰设备。
- 顺带关掉 P3 的"未实测"：P3 里"绕开后是否连带影响实时看屏"当时没验，现已验**能通**（上面真服务那条），录屏不再是绕开的代价。
- 换基线时的判定方法：`grep -n 'shutil_which("pnpm")' src/munk/services/recording/bridge_manager.py` 后面是否紧跟 `fastify_cli_path` 兜底；若上游自己已改成探测包管理器或直接跑 `node node_modules/fastify-cli/cli.js`，本条与 P20 的命令半边一起作废。

### P15 `run_plan` 的进度上报补上必填的 `phase`（U6 的根治）

- 状态：**已改并在真实多行 plan 上验通**（2026-12-17 空 plan 0-token；2026-12-18 真表子集 `op_20261218051341_5ae2fdda`：5 行、`status=succeeded`、进度 `total_cases=5 / completed_cases=5`）
- 位置：`src/munk/services/plan_execution_service.py:123`、`:134`、`:156` 三处 `_update_operation_progress(...)` 各加一个 `phase="running"`。**只有这三行，模型和构造器都没动。**
- 症状/动机：见 U6。整表入口 `POST /v1/run/plan` 约 95 ms 报 `invalid progress payload for operation kind 'run_plan' against 'RunPlanProgressPayload': phase: Field required`，run 目录只落 `plan.json`。点检的用法本来就是"一张表跑完看报告"，这个入口坏着整套东西就没法交付。
- 为什么是这三行而不是别的写法（都实测/读过）：
  - `_validated_subset_model_dump`（`payload_normalization.py:249-253`）把 payload 按模型字段**分两半，校验核心那半，非模型字段原样保留**（`{**extras, **dump}`）。所以 `total_cases` / `completed_cases` / `current_case_id` / `last_case_id` 从来不是问题，**唯一缺的就是必填的 `phase`**。
  - 因此**不能**改用上游的 `build_run_plan_progress_payload(...)`（`operation_payload_builders.py:85-104`）：它只认 `current_child_*` / `last_child_*` 这套词汇，内部是 `model_dump(exclude_none=True)`，走它反而会把四个计数字段丢掉——而前端 `runSummaryMappers.ts:160-161` 读的正是 `progress.total_cases` / `completed_cases`。
  - 值取 `"running"` 是抄上游自己的用法（`running/operation_service.py:166/257` 同一模型都是 `phase="running"`；`"completed"` 只在整批收尾处写）。前端只特殊判 `'planned'`（`RunDetailPage.vue:240`），自由串的 `phase` 在 plan run 里不渲染，不会撞词。
  - 读侧不需要动：`adapters/shared/payload_models_operation.py:66-83` 的 `OperationProgressData` 早就声明了 `phase` + 四个计数字段（全部可选），OpenAPI 里是非严格对象（`apps/web-ui/openapi/local-api.json` 的 `OperationProgressData`），**不用重新生成契约**。
- 影响面：只影响 `run_plan` 父操作的进度写入。基线上这条路径必挂，所以不存在"原来能跑现在行为变了"。残留一处：**父操作收尾不写终态 phase**，操作记录里 `phase` 停在 `"running"` 而 `status=succeeded`（上游只在自己的 writer 里写终态，见上面 `operation_service.py:243`）。前端不读它，暂不修。
- 验证（本机，**0 模型调用**）：
  - 单元层：直接调 `normalize_operation_progress_payload("run_plan", {...})`——不带 `phase` 逐字复现上游报错；带 `phase` 通过且四个计数字段原样落在结果里。
  - 真服务层：用 `PlanStore` 存了一份 **cases=[] 的空 plan**（`plan_20261217104241_7bce92b3`，名字"U6 冒烟（空 plan）"），`POST /v1/run/plan` → `op_20261217104246_284b6635` **`status=succeeded`**，操作记录 `progress_json={"total_cases":0,"completed_cases":0,"phase":"running",...}`，run 目录 `plan_run_20261217_184246_524359_7cd1c511/` 里 `plan_execution.json` + `report.json` + `artifact_manifest.json` 全部落盘，`token_usage: null`（没子 case，所以一发模型都没发）。修之前同一条命令是 95 ms 失败且目录里只有 `plan.json`。
  - 回归检查：`scripts/verify_upstream_patches.py` 新增 `check_plan_run_progress()` 六条（AST 找出三处调用点并逐条喂真 normalizer；另有一条"不带 phase 仍能复现上游报错"，保证这组断言不是自证的）。全量 → **33 PASS、0 failure**。
  - **真实整表层（2026-12-18，真发 token）**：`POST /v1/run/plan?wait=false`（body `app_id/plan_id/device_ref=emulator-5554/package`）→ `op_20261218051341_5ae2fdda`，5 行全部执行完，父操作 `succeeded`，`progress` 里 `total_cases=5 / completed_cases=5 / current_case_id=010 / last_case_id=010 / phase="running"`；5 条 `run_case` 子操作顺序跑（每条 45 s 上下），每条的 run 目录都有我们的 `pointcheck_local_report.json` + `decision_trace.jsonl` + `screenshots/raw` 5 张，且**每条子操作的 children 都是 0**——P11/P12 那两个封点在 plan 的子 case 路径上同样成立（`operation_service.py:251` 走的是同一个 `run_case_completion_hooks`）。
- 换基线时的判定方法：`grep -n "_update_operation_progress(" src/munk/services/plan_execution_service.py` 看是否已带 `phase=`；或 `grep -n "phase" src/munk/services/running/operation_payload_models.py` 看 `RunPlanProgressPayload.phase` 是否已给默认值。任一成立本条作废。
- **上游没有这条修复（2026-12-18 核对）**：最新 release/tag 仍是 `v0.34.1`（2026-08-19），就是我们的基线；`main`（`824d683`，2026-10-07）只多两笔提交，把整个工程移进 `munk-test/`，`git diff 142a678:src 824d683:munk-test/src` 为空——代码一字未改，那三处调用点在新路径下原样缺 `phase`（`munk-test/src/munk/services/plan_execution_service.py:123/134/156`），模型也仍写 `phase: str`。**结论：跟上游解决不了这条，P15 必须自维护**；而且真要跟 main 还得先改 `_bootstrap` 的仓库根探测（现在按"同时有 `src/munk` 与 `packages` 的目录"找，main 的根下只有 `munk-test/`）。上游仓库最后一次 push 是 2026-10-07，仓库只有 1 个 open issue，没人提过这条。

### P16 web-ui 入口收敛（写死在代码里，构建开关已去掉）

- 状态：**已改并在浏览器实测**（12-18 是"带 env 才收"，**2026-12-21 上午**按用户指令改成写死；`http://127.0.0.1:16888/`，中文界面）。恢复上游全量菜单的方式**只有一个**：改 `src/shared/lib/uiProfile.ts` 里那个集合，并一并翻回下面登记的五条用例断言（或直接 `git revert` 本条）。
- 动机：复用 munk-ai 的 web-ui 后，侧边栏九项里点检实际用不到五项，交付演示时反而要解释"这个云端、这个录屏是干嘛的"。用户要求"把没用到的功能在前端里不显示"，并明确**不要删功能**。
- 位置与内容（全部在 `apps/web-ui/`，6 个源文件 + 2 个上游用例）：
  - 新增 `src/shared/lib/uiProfile.ts`：把 `schedules / recording / apps / cloud / ai-plan-creation` 写死进隐藏集，导出 `isEntryPointShown(entry)`。放 `shared/lib` 是因为 `features/*` 不能反向依赖 `app/*`（全仓没有一个 feature 文件 import `@/app/...`，这条依赖方向不能由我们破坏）。
  - `src/app/shell/navigation.ts:36` 的过滤器加一个条件——**侧边栏本来就 100% 由路由表的 `meta.sidebar` 派生，所以没有动 `routes.ts` 一行**，隐藏靠 feature 名而不是路由标志。
  - 硬编码入口逐个 `v-if`：`features/home/pages/HomePage.vue:166`（`/recording`）与 `:175`（`/schedules`）两个快捷链接、`features/devices/pages/DevicesPage.vue:190` 设备卡的「录屏」按钮、`features/tests/components/TestsShellActions.vue:40` 下拉里的「新建（AI 建 plan）」项。
- 为什么把 env 开关删掉、改成写死（2026-12-21，用户指令「去除掉这种写法，直接写死在代码里，如果以后需要恢复了直接改代码」）：`dist` 不进仓，构建期开关的效果**只有在每台机器每次构建都记得带那个变量时才存在**。实测踩到的就是这一条——同一份仓、同一个 commit，Windows 机器不带 env 重建出来的是上游全量菜单，操作者只会理解成"这个改动没生效"。改成写死后"clone → build → 起服务"就是交付形态，没有第二步真相。
- **代价（如实登记，这是本条新增的上游测试改动）**：`app/__tests__/AppShell.spec.ts` 三条断言与 `features/home/__tests__/HomePage.spec.ts` 两条断言原来钉的是"录屏/定时/新建入口在"，写死后必然变红，已改成 `not.toContain(...)` 并各留一行注释指回 `uiProfile.ts`——它们现在钉的是**交付形态**，恢复全量菜单时要一并翻回去。
- 影响面（要如实说明的三处）：
  - 只藏入口，路由与页面都在：浏览器直达 `http://127.0.0.1:16888/recording` 仍渲染出录制工作台（写死后再次实测），已落库的 schedule 照旧被后端执行，P14 的录屏 sidecar 不受影响。
  - `features/runs/pages/RunPlansPage.vue:204` 那个「Enable schedule」复选框**没藏**：同页 `RunPlansPage.spec.ts:201/235/286` 三条用例直接依赖它。后果是——在 Run Plans 页勾上定时仍能建出一个 schedule，而侧边栏看不到它（只能从 URL `/schedules` 看）。要收掉它得连带改上游测试，等这份 profile 转正再做。
  - 顶部那个下拉按钮的标题仍是 `tests.createTitle`（"创建测试计划"），展开后只剩「导入」一项——没动 i18n 文案，交付话术里按"导入点检表"理解。
- 验证（本机，**0 模型调用**，2026-12-21 上午写死后重跑）：`npm run type-check` 退出码 0；`npx vitest run` = **172 passed / 2 failed**，那两条（`RunDetailPage > renders timeline and evidence preview`、`PlanDetailPage > creates a case from the minimum required fields…`）**在 HEAD 的独立 worktree 里同样失败**（2026-12-18 用 `git worktree add --detach /tmp/munk_base_head HEAD` 复跑确认），属基线既有红灯，与 P16 无关；写死前的中间态是 5 failed，多出的 3 条就是上面登记的入口断言，改口径后回到 2 条。`npm run build-only`（**不带任何 env**，10:18 重建的 `dist`）产出的 `dist/assets/index-*.js` 里 `ai-plan-creation` 出现 2 次、整个 `dist` 里搜不到 `VITE_MUNK_UI_ENTRIES` 字符串；浏览器实测侧边栏只剩 首页看板/设备/测试/运行记录/设置，首页快捷操作只剩 查看测试/打开运行记录。回归判据搬进了 `verify_upstream_patches.py::check_ui_entry_profile_is_hardcoded()`（13 条：隐藏集硬编码、`uiProfile.ts` 里没有 `import.meta.env`、`apps/web-ui` 全工程除 `node_modules`/`dist` 外搜不到那个变量、四个 `isEntryPointShown` 调用点还在、六条用例断言的极性；`dist` 只报新旧对比的 INFO，不判红——新机器本来就没建过，而 Vite 的 define 折叠让"产物里搜不搜得到变量名"恒真）。全量（2026-12-21 上午那一轮）：`verify_upstream_patches.py` **90 PASS / 7 INFO / 0 failure**，`unittest` 112 条 OK。同一天晚些时候（自然语言生成 plan + setup 取件，以及取件的源顺序改成镜像优先）之后：`verify_upstream_patches.py` **90 PASS / 7 INFO / 0 failure**（INFO 那几条念的是本机状态，机器不同数目会浮） 、真 app 路由数 99、`unittest` **141 条 OK**。
- 换机器重建（`dist` 不进仓，所以每台机器都要自己 build 一次；菜单收敛现在在源码里，不用再带任何变量）：
  ```bash
  export PATH="$HOME/.local/share/node/v22.23.5/bin:$PATH"   # Windows 上是仓库里那份 node
  cd apps/web-ui && npm install
  npm run build-only      # `npm run build` 会并行多跑一次 vue-tsc（本机 rc=0，但没必要）；两条都不会跑 vitest
  ```
- 换基线时的判定方法：`grep -n "isEntryPointShown" apps/web-ui/src/app/shell/navigation.ts`；若上游自己给了界面配置化的导航（设置页或 profile 文件），本条作废并改用那个开关。

### P17 页面里的「导入」吃点检表（CSV / xlsx，路由在我们包里，上游只动前端）

- 状态：**已改并在浏览器实测**。CSV：`http://127.0.0.1:16888/tests` 选 `packages/agents/pointcheck-runner/tables/settings.csv` 那 10 行真表 → `plan_20261218073029_a3a7e51c`。xlsx：同页选一份由 openpyxl 独立产出的真 OOXML（合并大标题压在第 1 行 + 表头在第 2 行 + 单元格内换行 + 后面挂一个"说明" sheet）→ `plan_20261218080645_3eb0c346`，10 条 case，警告"表头在第 2 行，之前 1 行按标题跳过"原样回显在弹窗里。两次落库文件的 `source_metadata` 都带 `page/entry/row_no/fingerprint/assert_*`，010 那种主观行只有前三项。
- 动机：交付用法是「一张表跑完看报告」，而"表 → plan"这一步原来只有命令行（`scripts/import_table_to_plan.py`），换一台机器就要教一次。用户要求页面里能直接选表，并且明确"不拖拽也可以，读取文件就行，不要那么死板"；随后又指出实际场景里 Excel 比 CSV 常见，要求支持 xlsx 读取。
- 位置与内容：
  - **我们包里的（不算上游改动）**：`src/pointcheck/table.py` 把读表拆成 `csv_rows` / `requests_from_bytes`（:85，按 zip 头认 xlsx，不看扩展名）/ `parse_rows`（:120），`load_requests` 退化成"读文件再交给字节入口"；新增 `src/pointcheck/xlsx.py`（零依赖：zip + ElementTree，覆盖 sharedStrings / 富文本 run / inlineStr / 稀疏列引用 / 布尔 / 数字，带 part 数量与解压尺寸上限，看到 DTD 或实体声明直接拒）；新增 `src/pointcheck/table_plan.py`（`to_case` :17 + `raw_plan_from` :42，从脚本里提出来，CLI 与页面共用一份，免得两份 `to_case` 漂移）；新增 `src/pointcheck/table_import_api.py` = `POST /v1/pointcheck/plans:import-table`（:64）；挂载**原先**靠 serve 脚本调 `include_router`（开关 `MUNK_POINTCHECK_TABLE_API=0`），现在由 `pyproject.toml` 里登记的 `munk.local_api.routers` entry point 交给 `create_local_api_app()` 扫挂，见 **P21**。**落库走上游 `PlanImportService.import_plan`，不新写第二套校验和存储**。
  - **格式不对的兜底（都在 `parse_rows` 里，12-18 用 12 种畸形表打真路由逐条验过）**：
    - 表头不再写死第一行：`locate_header`（:109）在前 10 行里找第一个含「点检项」或「预期结果」的行，找到就把上面的行按标题跳过并警告；找不到抛 `TableFormatError` → 422 `table_header_not_found`。改这条是因为原来"表头上面压一行大标题"（Excel 最常见）会静默导出一个每条 case 都叫「第 2 行」的空壳 plan。
    - 一行连点检项和预期结果都没有 → 丢弃 + 警告（原来是补一个「第 N 行」标题照样入库，尾部"备注：本表由测试组提供"会变成一条真会跑的 case）。
    - 有点检项列但该行没填 → 警告"报告里这一条只能叫「第 N 行」，判官看到的也是它"。
    - 编号重复 → 警告点名（上游 `import_service.py:101-108` 会把后者静默改名成 `case-<uuid>`，报告和表就对不上）。
    - ≥50 行 → 警告报单价（12-18 实测 judge 单行 ~4k token / ~23s，@tool_budget=0），只报价不拦人。
    - 行号按表里的真实位置数（空行不再压缩掉），否则警告里的"第 7 行"人找不到。
  - **上游前端（本条真正的上游改动，4 个文件改 + 1 个文件新增）**：
    - `apps/web-ui/src/features/tests/components/ImportPlanDialog.vue`：`accept` 加 `.csv` 与 `.xlsx`（:267，原来只有 `.json`，浏览器层面就选不到表）；`handleFileChange` 按扩展名分流（:89 的 `TABLE_FILE_RE`）——表走 `FileReader.readAsDataURL` 拿 base64，**不在前端 `JSON.parse`、不校验 `cases[]`**（那套校验读的是 importer 的字段，表里根本没有）；`handleSubmit` 同样分流（:173 走新增的 `submitTable` :193）；有警告时留在弹窗里让人读完再跳（:68 `submitLabel` 把主按钮改成「查看计划」，`handleSubmit` 见到 `importedPlan` 只跳转不再提交，所以点第二下不会导出第二个 plan）。JSON 分支的校验与提交体一行未改。
    - `apps/web-ui/src/shared/api/tests.ts:89` 新增 `importPointcheckTable`，走原生 `fetch`——这条路由不在 `apps/web-ui/openapi/local-api.json` 那份快照里，生成的 client 类型没有这个 path；手改快照会让 `npm run check:local-api-types` 和真实 schema 脱钩，不如把这一处显式写成 fetch 并留注释。
    - `apps/web-ui/src/features/tests/queries/useTableImportMutation.ts`（新增，失效键与 `usePlanImportMutation` 相同）。
    - `src/shared/i18n/locales/zh-CN.ts` / `en-US.ts`：加 `tests.import.tableWarningTitle`、`tests.import.actions.openPlan` 两个键，改 `dialog.description` 与 `fields.file` 两句文案（含 .xlsx）。
- 影响面（要如实说明的）：
  - 并列入口，不改语义：`/v1/plans:import`、录屏、AI 建 plan 一个字节没动；不管用哪种方式重建 `dist` 都照样有这条表分支（P16/P17 是两件事）。
  - 读不出来要说人话，不静默：编码不认识（含改名的 .xls）→ 422 `table_encoding_unsupported`；认不出表头 → 422 `table_header_not_found`；空表、行行都没判定、超大（>4 MB）、坏 zip → 422 `table_not_readable` / `table_empty`；App 不存在 → 404 `app_not_found`（与 JSON 导入同码）；缺列、入口不合法、断言类型不认识、编号重复、说明行 → **200 + `warnings[]`** 回给页面，plan 照建。
  - 落库是原子的（上游 `import_plan` 先全量校验再 `save`，`import_service.py:52-62`），所以不会出现"导了一半"；plan_id 每次重新生成，不会覆盖旧 plan。
  - xlsx 的已知边界：日期与数字样式不还原（Excel 把 `001` 存成数字就只能拿回 `1`，已用 fixture 钉成回归），`.xls`（97-2003 二进制）不支持，只读 workbook 里的第一个 sheet。
  - 本轮明确不做：页面里建 App（`POST /v1/apps` 仍撞 U5 的 embedding 422，建 App 还是 `--create-app` 那条磁盘路径）、表里的"核心/步数上限"列（等 U10/#26 定了一起做）。
  - 换机器/新基线要记得：这条路由靠我们包登记的 `munk.local_api.routers` entry point 挂载（P21），**包没装进那个 venv 就没有它**；改了路由或改了 pyproject 的 entry point 都要重装 + 重启 serve 才加载。
- 验证（本机，**0 模型调用**）：`tests/test_offline.py` 103 条全绿（本条累计新增 29 条：文本读表 = 文件读表、引号内换行不拆成两行、GBK 表能读、UTF-16 抛错而不是读成乱码、sidecar 与入口进 `source_metadata`、xlsx 单元格四类取值、稀疏列不串位、第二个 sheet 不混入、坏 zip 与带 DTD 的 part 被拒、四种畸形表兜底、路由 200/422/404 三态、造出来的 cases 能过上游 `_normalize_cases` 白名单）；`npm run type-check` 退出码 0；`npx vitest run` = 172 passed / **2 failed**（就是 P16 里那条已用 HEAD worktree 证实的基线红灯），新增 `ImportPlanDialogTable.spec.ts` 3 条钉住"表不在前端 parse"、"二进制不被损坏"、"警告不导致重复导入"；浏览器实测见上两条 plan。
- 换基线时的判定方法：`grep -n "plans:import-table" apps/web-ui/src/features/tests/components/ImportPlanDialog.vue`；若上游自己支持表格导入，或 importer 把验收标准透传了（#26），本条相应作废或与之合并。

#### P17 追加（2026-12-21）：同一个弹窗再加一个入口——一两句自然语言生成点检表

- 状态：**代码写完、离线回归绿、`npm run type-check` 退出码 0、`npm run build-only` 已重建（`plans:from-words` 出现在新 bundle 里）、浏览器里点过这一路**。但**点的那一次是脚本通道**（`MUNK_POINTCHECK_PROVIDER=script` 起的一台临时 serve，验完已停），所以只证明"页面→路由→错误回显"通，**真模型写出来的表长什么样仍未验**——那要发额度，由用户自己点。
- 动机：用户今天的原话是「我今天只是要修复一些在其他机器上看到的问题，以及加 自然语言生成plan 这个功能」，中间问过一句「自然语言生成plan的逻辑目前是啥样的」。
  **口径更正（2026-12-21 晚）**：这一条原本记的三句"用户要求"——「通过一两句话直接生成点检表」「生成时也要参考本项目已有的点检表」「入口优先 deeplink」——在会话原始记录的 user 正文里只出现在压缩摘要中，查不到用户本人说过，**不再当作用户要求引用**；这条功能为什么这么设计以下面的落点为准。其中「入口优先 deeplink」那批改动（表契约的 `DEEPLINK_RE` / `entry_is_valid`、`launch_entry` 的 VIEW 分支、9 条用例、模板 006 行）已整批回退。
- 位置与内容：
  - **我们包里（不算上游改动）**：新增 `src/pointcheck/nl_table.py`——prompt 带两份锚点（`CANONICAL_HEADER` 的 11 格 + `reference_tables()` 从 `tables/` 现读的真表，每份最多 6 行、按 canonical 形状重映射，别名表也喂成同形），要求"「入口」只在需求里给过 Android 动作名（`android.settings.WIFI_SETTINGS`）或 包名/.Activity 时才填，**绝不自己编一个入口**"；`rows_from_reply` 只判形状（剥代码栏、丢掉重复表头、短行补齐），**语义一律留给 `table.parse_rows`**；新增 `scripts/gen_table_from_words.py`（命令行同一条路，`--show-prompt` 零成本看 prompt）。`src/pointcheck/table_import_api.py` 在**同一个 router** 上加 `POST /v1/pointcheck/plans:from-words`，通道取法复用 `munk_runtime.build_provider(load_resolved())`（**和跑一行是同一个 resolver**，所以 `MUNK_POINTCHECK_PROVIDER=script` 在这条上同样有效），落库复用 `_import_or_error` → 同一个 `PlanImportService.import_plan`；`model_usage` 只回请求数与上游 provider 报的整数用量，**不落任何凭据**。错误码：`model_channel_unavailable` 422 / `table_not_generated` 422 / `table_empty` 422 / `model_call_failed` 502 / `app_not_found` 404。
  - **上游前端（本条的上游改动，3 个文件改 + 1 个新增）**：`ImportPlanDialog.vue` 加 `words` 分支（`usingWords` 与文件/JSON 互斥，切换时互相清空，避免一份提交体里两种来源）——主按钮走 `submitFromWords()`，**有警告就停在弹窗**（把"模型通道=…"和成本提示念完再让跳转），并显示用量与「下载这张表」（带 BOM，Excel 直接开）；`src/shared/api/tests.ts` 把两条点检 POST 收敛成一个 `postPointcheck`（**后端 `warnings`/错误 message 是唯一文案来源，前端不再抄一份**），`PointcheckWordsImportData` 只多 `table_csv` / `model_usage` 两个可选字段；新增 `queries/useTableFromWordsMutation.ts`（失效键与 `useTableImportMutation` 相同）；两份 locale 加 `tests.import.fields.words` / `hints.words` / `descriptions.words` / `placeholders.words` / `actions.generating` / `actions.downloadTable` / `generatedTitle` / `generatedDescription`。
- 影响面：文件导入与 JSON 导入两条分支的语义一行未改（`submitTable` / `handleSubmit` 的原有路径不变，只是多了互斥）；生成物**只落到"表"这一层**，所以点检表格式仍是唯一真相，改完还能下载回来人工修再导；这条路**要花额度**（一次生成一发请求，行数随表长涨），故默认把通道说明与用量回给页面，让人先看清是哪条通道在答。
- 验证（本机，**0 模型调用**）：`tests/test_offline.py` **141 条全绿**（HEAD 的 121 条 + 生成形状 9 条 + 生成路由 8 条 + 取件源顺序 3 条）；`npm run type-check` 退出码 0；`npx vitest run` 仍 = 172 passed / **2 failed**（HEAD 独立 worktree 同样红，基线既有）。
- 验证（本机，2026-12-21 下午，同样 **0 模型调用**）：`npm run build-only` 重建后 `dist/assets/index-*.js` 里搜到 `plans:from-words` 一次，`verify_upstream_patches.py` 那条"产物比源码旧的文件数"从 5 回到 **0**，全量 **90 PASS / 8 INFO / 0 failure**。运行侧用 `MUNK_POINTCHECK_PROVIDER=script` 起了一台临时 serve（验完 `TaskStop` 停掉；16888 上那台官方 serve 一直活着，现在读 `/v1/devices` 仍 200。**别拿脚本通道那台当日常入口——它会把真跑变成回放**）：`GET /v1/pointcheck/readiness?fmt=text` 七项全绿；`POST /v1/pointcheck/plans:from-words` 空体 → 422 且 `loc` 点名 `app_id`/`words`，多余字段 `package` → `extra_forbidden`（说明 body 仍是 `extra="forbid"` 那一份），带真 `app_id` → **502 `model_call_failed`**，message 原文带着 prompt 开头（`【参考：本项目已在用的点检表…】` + `settings.csv` 前几行的 11 格表头）——即"锚点确实现读了仓里的表、通道确实按 profile 建"。浏览器侧：`/tests` →「创建测试计划」→「导入」，弹窗出现「或：一句话说要点检什么」与「会发一次模型请求」提示，填了话后主按钮改成「生成并导入」（**仍要求 Plan 名称，空名时 disabled**），点下去后卡片原样回显后端那句 502 文案，**前端没有自己重写一份错误话术**。未验的只剩真通道那一发的答案质量。

### P18 runner runtime 改由配置选名（我们的包正式登记 entry point）

- 状态：已改（2026-12-18，0-token 全绿 + 官方 `munk serve` 起服务实测；**"官方 serve 下真发一行"没重跑**，见验证条）
- 位置：`src/munk/config/schema.py`（`RunnerRuntimeConfig` + `MunkConfig.runner_runtime`）、`src/munk/config/resolve.py`（`resolve_runner_runtime_name`）、`src/munk/config/__init__.py`（导出）、`src/munk/services/running/service.py`（`create_runner_runtime(...)` 那一处调用加 `runtime_name=`）、`packages/agents/pointcheck-runner/pyproject.toml`（新增 `[project.entry-points."munk.runner.runtimes"] pointcheck = "pointcheck.munk_runtime:build_runner_runtime_factory"`）
- 症状/动机：执行器原先是靠我们那个 serve 脚本替换模块全局 `munk.running.runtime.list_runner_runtime_factories()` 挂上去的，代价是"起服务必须走我们的脚本，官方 `munk serve` 里根本没有这条执行链"。读码确认上游早就接了名字——`resolve_runner_runtime_factory(runtime_name=None)`（`packages/agents/runner-agent-api/src/munk/running/runtime.py:41`），**只有调用侧**（`services/running/service.py`）永远不传。所以缺的是 1 行传参 + 一个配置字段，不需要任何替换。
- 改动：`resolve_runner_runtime_name(config)` 把 `runner_runtime.runtime_name` 读成名字（空白串归一成 None）；service 把它作为 `runtime_name` 传给 `create_runner_runtime`；我们的包正式声明 runtime entry point。**刻意不给默认值**：不写这条配置就是"没选"，两个 runtime 并存时由上游抛 `RunnerRuntimeConflictError`，报错原文列清 available，比在我们侧猜一个默认诚实。
- 影响面：`runtime_name` 默认 None，所以 `diagnose_runner_runtime()` 和任何不传名字的调用方行为逐字不变；只有我们这一处调用侧开始传。配置文件里没这个 section = 回到上游行为（单 runtime 时照选，双 runtime 时报冲突）。**改 pyproject 的 entry point 后必须重装一次这个包**（`pip install -e packages/agents/pointcheck-runner --no-deps`），entry point 是装包时烤进 dist-info 的，改源码不会刷新——本机第一次就漏了这步。
- 验证（本机，零模型调用）：`verify_upstream_patches.py::check_runner_runtime_selection()` —— entry point 可见 `['local','pointcheck']`、按名字取到的是 pointcheck 工厂、不传名字确实抛冲突、编出来的名字抛 `RunnerRuntimeUnavailableError`、配置的读法（有值 / 空白 / 没这个 section）三种、AST 钉住调用侧确实传了 `runtime_name=resolve_runner_runtime_name(...)`。这台机器的 profile 配置解析出来是 `runner_runtime.runtime_name: pointcheck`（脚本以 INFO 行打出来）。**没有**再发真 run：起官方 serve 后跑一行要烧 judge 那一发（judge 无条件跑），这条链在 serve 进程里的选型路径与上面 in-process 检查走的是同一个 `create_runner_runtime`。
- 换基线时的判定方法：`grep -n "runtime_name" src/munk/services/running/service.py`；若上游自己让调用侧从配置读 runtime 名（或给 `munk serve` 加了 `--runner` 参数），撤掉我们这三处（schema / resolve / 传参），只留 pyproject 里的 entry point 声明和配置里那行。

### P19 两条 post-run 子操作做成配置开关 `local.post_run.*`（P11/P12 的落点搬家）

- 状态：已改（2026-12-18，0-token 四种配置对照全绿；真实非 passed 行的端到端证据沿用 P11/P12 那两发，未重烧）
- 位置：`src/munk/config/schema.py`（`PostRunChildOperationsConfig`）、`src/munk/config/resolve.py`（`resolve_post_run_child_config` + `ResolvedPostRunChildConfig`）、`src/munk/services/running/post_run_child_operations.py`（`run_case_completion_hooks` 加 `resolved_config` 参数并过门）、`src/munk/services/running/operation_service.py:59` 与 `:251`（两处调用把已持有的 `resolved_config` 传进去）
- 症状/动机：见 P11/P12。原先两个开关是我们打在常驻进程上的模块全局替换，只在"从我们那个 serve 脚本起的进程"里生效，`munk` CLI 另起进程就漏；launcher 一删，这两个封点没有宿主了。上游本身没有这个开关（`OptimizeCasePolicy.should_trigger` 只看 judge 写的 `needs_optimization`，`knowledge` 侧只看 verdict），所以只能加。
- 改动：`post_run.knowledge_post_action` / `post_run.optimize_case` 两个布尔，**默认 True**（= 上游原行为，不写配置什么都不变）；`run_case_completion_hooks` 先解析开关再决定进不进那两个 `_run_*_if_needed`。
- 影响面：判定、产物、judge 结论、页面展示全部在 hooks 之前落盘，关门不动它们。`resolved_config` 是新加的**可选**参数（默认 None → 上游行为），所以第三方调用方不破。这台机器上 profile 配置把两条都设了 `false`（与 launcher 时代的默认一致）。
- 验证（本机，零模型调用）：`verify_upstream_patches.py::check_post_run_child_switches()` 用 recorder 顶掉两个子函数，数"网关放不放行"：无配置文件 → `['optimize','knowledge']`；两个都关 → `[]`；只关 optimize → `['knowledge']`；`post_run: {}` → 两条都在。另加 AST 断言两处调用点都传了 `resolved_config`。
- 换基线时的判定方法：`grep -n "resolve_post_run_child_config" src/munk/services/running/post_run_child_operations.py`；若上游给了官方键（`local.agents.post_run.*` 之类），换键名并撤掉我们这三处。

### P20 录屏 sidecar：`_build_command` 的 npm 兜底与 serve 的自启开关都进上游（P3/P14 的落点搬家）

- 状态：已改（2026-12-18，命令形状全 stub 验证 + 官方 serve 实测不拉起 sidecar；**改完之后没有再真录一次屏**，录屏本身那两发实测记在 P14）
- 位置：`src/munk/services/recording/bridge_manager.py:340-373`（dev 分支加"没有 pnpm 就用 node 跑 fastify-cli"）、`src/munk/adapters/local_api/server.py:15/24`（`serve_local_api` 透传 `start_recording_bridge`）、`src/munk/adapters/local_api/app.py:74/84`（原来就有参数，我们只确认它被透传）、`src/munk/adapters/cli/serve_command.py`（`_recording_bridge_autostart()` + `disable_recording_bridge` 形参）、`src/munk/cli.py`（`munk serve --disable-recording-bridge`）、`src/munk/config/schema.py` + `resolve.py`（`recording_bridge.autostart`）
- 症状/动机：这两件事原先都靠我们的 serve 脚本硬做（`create_local_api_app(start_recording_bridge=False)` + 替换 `_build_command`）。删 launcher 就必须给它们一个上游的家，否则官方入口又变回"起不来 / 必须装 pnpm"。
- 改动：① 起法——`shutil_which("pnpm")` 有结果时**走上游原命令一字未改**，为空时才用 `node <fastify_cli_path>`，node 仍按上游那条 `shutil_which("node")` 从进程 PATH 找。② 自启——CLI 参数只能关（`--disable-recording-bridge`），配置 `recording_bridge.autostart` 决定默认，两边都没说 = 上游原来的 True。
- 影响面：录屏是懒启动的（`ensure_running()` 在第一次真正录制时才 spawn），所以 `autostart: false` **不禁用录屏**，只是不让可选 sidecar 没就绪时把 serve 打死（P3 的原症状）。这台机器 profile 配置写了 `autostart: false`。另一处行为差别要记着：**不再有我们的脚本替你把 node 准备好**——`pnpm` 或 `node` 必须在**起 serve 那个进程的 PATH** 上（本机 Node 是手工放的独立副本，`.zshrc` 只覆盖交互式 shell，所以要么从已挂好 PATH 的终端起，要么把目录写进 `~/.zshenv`，见 P22 的撤销记录）。
- 验证（本机，零模型调用、不碰 node 与设备）：`check_recording_bridge_command()` 六条形状断言（有 pnpm 走原命令 / 无 pnpm 走 node+cli / 两条尾部逐字相同 / 无 node 无 pnpm 报上游那句 / sidecar 未构建同样报错 / 话术指向 PATH）+ distribution 仍归上游；`check_recording_bridge_autostart()` 验 `serve_local_api`/`create_local_api_app` 都有这个参数、CLI 只关不开、默认值仍是上游的 True。运行侧：官方 `munk serve --port 16888` 起服务后 `pgrep` 查不到 fastify / recording-bridge 进程（autostart=false 生效），`/v1/devices` 200。
- 换基线时的判定方法：见 P14 那条；额外 `grep -n "disable-recording-bridge" src/munk/cli.py`——若上游自己暴露了同名 CLI 开关，撤掉 `_recording_bridge_autostart` 与形参，配置键那半边可以留。

### P21 Local API 加扩展点 `munk.local_api.routers`（额外路由不再需要我们的入口脚本）

- 状态：已改（2026-12-18，路由在官方 serve 上真发过一次导入并落库；同日这个组里又挂了第二条只读路由 `/v1/pointcheck/readiness`，配置生效自检的判据就在它上面）
- 位置：`src/munk/adapters/local_api/app.py:41`（`include_plugin_routers()` + `LOCAL_API_ROUTER_ENTRY_POINT_GROUP`）、`app.py:147`（`create_local_api_app` 里在 UI catch-all 之前调用它）、`packages/agents/pointcheck-runner/pyproject.toml`（`[project.entry-points."munk.local_api.routers"]` 里两条：`pointcheck_table` → `pointcheck.table_import_api:build_table_import_router`、`pointcheck_readiness` → `pointcheck.readiness_api:build_readiness_router`）
- 症状/动机：`POST /v1/pointcheck/plans:import-table`（P17）原先由我们的脚本 `include_router` 挂上去，官方入口没这条。上游给 judge/runner/device/plan 等都有 entry point 组，唯独 Local API 没有挂载点，所以加一个通用扩展点，而不是把点检这条硬编码进 `create_local_api_app()` 的 import 表。
- 改动：扫 entry point 组，逐个 `entry_point.load()()` 拿 `APIRouter` 再 `include_router`；**每个插件单独 try/except**，坏插件只让它自己那条路不通，连 `_logger.warning` 都不让它掀翻整个 app；返回挂载名字列表。入口是无参可调用对象，交出 router 即可。
- 影响面：**顺序是有意义的那一行**——必须赶在 `build_ui_router()` 的 `/{path:path}` catch-all 之前，否则 `/v1/...` 会被前端兜底吞成 200 HTML，那条路静默哑掉。上游自带的其余 96 条路由不受影响（没有插件声明时 `include_plugin_routers` 返回空列表、行为逐字同从前）。多一个组意味着多一个可被第三方包挂路由的入口，这是刻意的通用化，不是点检专用。
- 验证（本机，零模型调用）：`check_plugin_router_mounting()` —— entry point 可见 `pointcheck_table` / `pointcheck_readiness`、`include_plugin_routers` 在裸 `FastAPI()` 上挂出 `/v1/pointcheck/plans:import-table`、`/v1/pointcheck/plans:from-words`（2026-12-21 加的生成路由，同一个 router）与 `/v1/pointcheck/readiness`、塞一个 `load()` 后抛错的假 entry point 时返回 `[]` 且 app 路由数不变、源码里调用点在 `build_ui_router(` 之前、真 app（`create_local_api_app(enable_mcp=False, start_recording_bridge=False)`）**99 条路由**里三条点检路径都在位且最后一条是 `/{path:path}`。运行侧：官方 serve 上 `POST /v1/pointcheck/plans:import-table` 用真表返 200 并落库 `plan_20261218100739_8d05e28f`（1 条 case，无挂载告警）；`GET /v1/pointcheck/readiness?fmt=text` 在官方 serve 上返七项全绿（12-18 实测 pid 59218，含 `recording_bridge.autostart=false` 与 16900 无人监听），`check_env.sh` 的「配置生效」就是去 grep 这份文本（服务没起或端口不对时它 WARN 说"问不到"，不自己判定）。**`plans:from-words` 2026-12-21 已在跑着的 serve 上打过**（脚本通道，所以拿到的是 422 校验态与 502 通道态，200 那一发要等真模型——见 P17 追加）。
- 换基线时的判定方法：`grep -n "LOCAL_API_ROUTER_ENTRY_POINT_GROUP" src/munk/adapters/local_api/app.py`；若上游自己加了插件路由机制，改用官方的组名并撤掉这个函数。

### P22 （**已撤销**，2026-12-18 当天加了又删）录屏 sidecar 的 node 位置进配置

- 状态：**加了又撤**。代码、配置键、profile 里那行、以及 verifier 里为它加的检查都已删除；`recording_bridge` 这一节只剩 P20 的 `autostart`。号留着不复用。
- 当时加了什么：`src/munk/config/schema.py` 的 `RecordingBridgeConfig.node_bin`、`resolve.py` 的 `resolve_recording_bridge_node_bin`、`__init__.py` 的导出、`bridge_manager.py` 的 `_dev_node_candidates()` / `_configured_node_bin()`，把 dev 分支的 node 查找做成 env `MUNK_NODE_BIN` > 配置 > PATH 三层，并把报错话术扩成"列出查过哪几处 + 该写哪个键"。当天 75 项 verifier（0 failure）+ 103 条 unittest 全绿，还用临时配置真起过一次桥。
- 撤的原因：**这套查找是我们自己写的多余代码**。"node 装在哪"是运行环境的事实，上游已经给了标准落点——进程 PATH；我们为它再造一个私有 env 和一个私有配置键，等于让每个使用者再记一套只有本项目才懂的写法。代码越少越好，所以回到 `shutil_which("node")`（上游 `HEAD:340` 原样），代价只是"起 serve 的进程要能看到 node"这一句给使用者的话。
- 撤完的影响面：dev 分支 = 有 pnpm 走上游原命令；无 pnpm 且 `node` 在 PATH 且 `node_modules/fastify-cli/cli.js` 在位 → `node <cli.js> start -l warn -a host -p port dist/app.js`；否则抛 `RecordingBridgeError`，原文 `missing local Node.js or pnpm executable for recording bridge; node 和 pnpm 只按起 serve 那个进程的 PATH 查找，装在外面就要先把它挂上 PATH`。这句到人眼前不用改前端：`recording_routes.py::_error_response` 把它塞进 503 的 `message`，而 `apps/web-ui` 没有 `errors.recording_bridge_unavailable` 这条 i18n，`translateErrorCode` 原样回显（`ScrcpySurface.vue` 渲染）。点检跑单行仍不依赖录屏（`services/running/**` 无 bridge 调用）。
- 给使用者/换机器的做法（**这才是替代那三层查找的东西**）：把 node 目录放到**起 serve 那个进程**的 PATH 上。zsh 下写 `~/.zshenv` 而不是 `~/.zshrc`——实测 `.zshrc` 只在交互式 shell 生效，非交互的 `zsh -c` 读不到；`~/.zshenv` 两种 shell 都读（用 `ZDOTDIR=/tmp/zshenv_probe zsh -c 'command -v node'` 验过）。本机那一行是 `export PATH="$HOME/.local/share/node/v22.23.5/bin:$PATH"`。装完 node 后**重启 serve**（PATH 是进程起时定死的），第一次点录制会懒启动。
- 验证（本机，零模型调用、不碰设备）：`check_recording_bridge_command()` 六条（见 P14）在 node 只来自 PATH 的前提下全绿；真起桥那次同上，`is_healthy()` True。全量：`verify_upstream_patches.py` 69 PASS / 6 INFO / 0 failure，`unittest` 103 条 OK。
- 若以后又要机器相关的 node 落点：**先确认 PATH 这条路真的走不通**再考虑加键，且优先复用上游已有的键名风格，不要再造第三个。

### P23 plan（整表）的**判定结论**在页面上看不见——聚合只数执行状态

- 状态：已改（2026-12-21，141 条 unittest + verifier 108 PASS / 8 INFO / 0 failure + `npm run type-check` + `npm run build` + 官方 serve 现查 + 浏览器实读，全程 0 模型 token）
- 位置：`src/munk/adapters/shared/payload_models_operation.py:192-196`（`BatchRunAggregateData` 加四个桶）、`src/munk/services/operations/query_service.py:324-341`（新 `OperationQueryService._verdict_counts`）、`:358`（`_build_batch_aggregate` 里 `**` 展开）、`:61-65`（`get_operation` 走父记录快照那条路时按现查子记录重算）；前端 `apps/web-ui/src/shared/api/operations.ts`（类型内联扩展）、`apps/web-ui/src/features/runs/components/RunParentDetailView.vue`（`判定结论` 一行面板 + `执行进度` 一行 + 子 case 行的单胶囊）、`pages/RunDetailPage.vue:235-241` 与 `pages/RunsPage.vue:176-181`（同一条单胶囊规则）、`src/shared/i18n/locales/{zh-CN,en-US}.ts`（`runDetail.batch.verdictPanel.*` / `runDetail.batch.execution.*` / `runs.axes.verdict`）、`src/features/runs/__tests__/RunDetailPage.spec.ts`（一条用例）
- 症状/动机：整表跑完，父操作只有一排计数条——`总 CASE 数 / 已完成 / 失败数 / 排队中 / 运行中`——而它们**全数的是流程走到哪**：`failed_children = sum(item.status == "failed")`（`query_service.py:352`），`status` 是执行结果（跑没跑完、有没有异常），不是判官结论。判官判"这条不符期望"写进的是 `verification_verdict`。于是本机那条真跑记录 `op_20261218133834_a93edcf4` 显示**失败数 0、已完成 8**，看着像全过，实际 8 行里 2 行判失败、1 行待确认。用户原话："我一直都不知道 plan 的结论是什么。"
- 改动：聚合体新增四个**可选（默认 0）**字段 `verdict_passed_children` / `verdict_failed_children` / `verdict_inconclusive_children` / `verdict_absent_children`，`_verdict_counts(children)` 按子记录的 `verification_verdict` 分桶（既不是 passed/failed/inconclusive 的、含 None，都归 absent，所以四桶之和恒等于子记录数）。两条读路径都补：自己拼聚合的（`run_plans` 那种批）走 `**` 展开，父记录里存了快照的（`run_plan`）用 `model_copy(update=…)` 按**现查**的子记录覆盖，避免历史快照里的判定和后来重判过的子记录对不上。页面在原来的计数条**上方**加一块 `判定结论`：左边是父记录自己的 `verification_verdict`（不在前端重算），右边四格是分桶；原来的计数条原样保留，只是补了个 `执行状态` 小标题。**总结论这条数据本来就有**——`plan_execution_service.py:322-332` 用每行 verdict 汇总出 plan 的 `status`（有 failed 就 failed，其次 inconclusive），再由 `command_helpers.py:87-92` 映射成父操作的 `verification_verdict` 落库，这次只是把它读出来显示，没改判定口径。
- 改动（同日第二轮，按用户反馈收形状）：第一版把面板做成"上面判定五格、下面执行状态七格"，用户看着更乱——"**那个已成功和失败的label同时显示感觉很突兀**"、"**我看了第一反应就是困惑：到底是成功还是失败**"。所以这轮改两件事：① **同一条记录上不再并排挂两颗状态胶囊**——有 `verification_verdict` 时只挂判定那颗并写成 `判定 · 失败`，没判定的（未跑完、已取消）才回落挂 `runs.status.*`。这不是我们发明的口径，是抄上游自己的 `RunSummaryPanel.vue:59-64`（`summaryStatus`：有 verdict 用 verdict，否则用 status），只是它原先只用在单 case 摘要卡上；改到 `RunDetailPage.vue:235-241`（父 run 头部）、`RunsPage.vue:176-181`（运行记录列表）、`RunParentDetailView.vue:233-237`（子 case 行）三处。`verification_verdict` 在取消时恒为 None（`operation_service.py:107`），所以"已取消"仍出得来，不会变成没胶囊。② 判定面板从五格压成一行（`总结论 [失败] 5 通过 · 2 失败 · 1 待确认 · 0 未判定`，`data-testid="verdict-panel"`），执行状态那排压成一行小字（`执行进度 · 总 Case 数 8 · 已完成 8 · 执行失败 0 · 总消耗 31,362`，`data-testid="execution-line"`；排队中/运行中/当前 case 只在非零时出现），并删掉 `runDetail.batch.executionTitle` 与 `runDetail.batch.fields.{completed,queued,running,failed}Children` 那几个键，改由 `runDetail.batch.execution.*` + `runs.axes.verdict` 供词——不在前端留第二份"执行状态"的措辞。
- 影响面：只有读侧（GET `/v1/runs/{id}` 的 `aggregate`）多了四个键，写侧、判定、产物、数据库 schema 一律没动，**不需要迁移**——历史 run 立刻就有分桶。`BatchRunAggregateData` 的新字段带默认值，所以第三方（含上游自己拼聚合体的地方）不传也构得出来，`_batch_aggregate_from_owner` 读到的旧快照 `model_dump` 出来少这几个键 → 前端 `?? 0`，不报错。**不重生成 openapi 快照**（`apps/web-ui/openapi/local-api.json` 是上游产物），沿用 P10 的做法把新字段内联进 `src/shared/api/operations.ts` 的导出类型，`npm run check:local-api-types` 口径不变。前端只在父操作视图出现，单 case 的详情页不受影响。
- 验证（本机，零模型调用）：`verify_upstream_patches.py::check_plan_verdict_buckets()` 十八条——模型有这四个键且默认 0、给定 passed/passed/failed/inconclusive/None/未知值 六条记录时分桶确实是 2/1/1/2 且总和等于记录数、两条读路径的源码里那两个表达式都还在位、页面确实渲染 `verdict-panel` / `verdict-conclusion` / `verdict-tile-*`、总结论读的是 `props.detail.verification_verdict`、执行进度那行有自己的 `execution-line`、**头部/列表/子行三处都是"有 verdict 就不挂状态胶囊"且判定胶囊带 `runs.axes.verdict` 前缀**、前端类型有这四个键、中英文案齐且旧的 `*Children` 计数键已删净、单测钉住"执行状态 0 失败 vs 判定 1 失败"这个分歧和"有结论时不再出现 Succeeded 胶囊"。全量：`unittest` **141 条 OK**、`verify_upstream_patches.py` **108 PASS / 8 INFO / 0 failure**（此前三轮 90/7 → 101/8）、真 app 路由数仍 99、`npm run type-check` 干净、`npm run build` 出 `dist`。`npx vitest run src/features/runs/__tests__/RunDetailPage.spec.ts` = 16 passed / 1 failed，全量 = **173 passed / 2 failed**，那两条是本文件 :154 与 :248 已登记的基线红灯（HEAD worktree 复跑同样失败），与本次无关。运行侧真数据三发：`op_20261218133834_a93edcf4` → 面板 `总结论 失败 / 5 通过 · 2 失败 · 1 待确认 · 0 未判定`，而它自己 `result` 里的 plan 服务口径是 `passed_cases 5 / failed_cases 2 / inconclusive_cases 1`（两条独立算法对上了），执行进度那行仍写 `总 Case 数 8 · 已完成 8 · 执行失败 0 · 总消耗 31,362`——**两排数不同正是这次要暴露的东西**；`op_20261218051341_5ae2fdda` → 3/0/2/0；`op_20261217104246_284b6635`（无子记录）→ aggregate 仍为 None。浏览器（重建 `dist` 后 `ignoreCache` 重读，确认加载的是 `index-BvNi1uFZ.js`）：该 run 头部只剩一颗 `判定 · 失败`，八条子行只剩 `判定 · 通过/失败/待确认`，`/runs` 列表 20 行同样每行一颗；`op_20261208085808_46806e65`（已取消、`verification_verdict` 为 null）回落成单独一颗 `已取消`。截图 `/tmp/p23_ui_final_header.png`（第一轮的 `/tmp/pointcheck_plan_verdict_panel.png` 是五格面板，已被这版取代）。
- 换基线时的判定方法：`grep -n "verdict_passed_children" src/munk/adapters/shared/payload_models_operation.py`；若上游自己给聚合加了按 verdict 的分桶（或把计数条改成显示 verdict），撤掉 `_verdict_counts` 与两处调用，前端只把面板指到官方键上。页面这块的判据在 verifier 里，不在文档里。胶囊那一层跟着 `RunSummaryPanel.vue` 的 `summaryStatus`（上游自己的口径）：哪天官方把"有 verdict 只报 verdict"推广到列表和头部，就删掉我们那三处 `v-if` 与 `runs.axes.verdict` 前缀，用官方的。

## 运行期依赖（不是源码改动，但换机器必须重建）

实测跑通一条 android case 所需、且**不在 `uv.lock` 的 editable 安装里自动生效**的东西：

1. `pip install onnxruntime==1.23.2 rapidocr>=3.8.1` —— perception engine 构造期硬依赖（`provider.py:34` 的 `_required_path(assets.icon_model_path)` 之前先要 `import onnxruntime`；`ocr.py:17` 缺 rapidocr 直接抛）。版本取自 `packages/shared/perception-sdk-full/pyproject.toml:14-15`。
2. `detect.onnx`（77 MB）需构建期下载：`python packages/shared/perception-sdk-full/build_helpers.py prepare-icon-model`，落 `src/munk_perception_full/resources/models/detect/detect.onnx`（已 gitignore，`.gitignore:47`）。sha256 与 `config/build/runtime-version.json:29` 的 pin 一致（`29176508…4b24`），本机下载耗时 8m49s。**必须归到编译机下载、随离线包分发**，内网机器拿不到该域名。**这台 Mac 已补**（2026-12-08：`prepare-icon-model` 13.8s 下完，80,933,212 字节，sha256 `29176508…4b24` 与 pin 一致；`diagnose_assets()` 返回 `ok=True provider=full`，`FullPerceptionProvider` 构造 0.5s 通过——就是原先 context prepare 挂掉的那一步）。OCR 三个模型（`resources/vision-core/*.onnx`）随源码入库，无需下载。
   **2026-12-21 起这一步归到 `setup`**：`scripts/fetch_runtime_assets.py` 在装完包后自动取它（和第 7 条的 platform-tools 一起），所以"另一台机器 setup 过了、run plan 才报 `NO_SUCHFILE`"不该再发生。取件走上游自己的 `prepare_icon_model`，`--check` 按同一个 sha256 逐字核对本地文件（**只 `exists()` 会把半截下载当成有**），已在位时 0.26 s、不联网。
3. **必须按 `uv.lock` 装，不能只按 pyproject 的 `>=` 下限装。** 本次先用 pip 直接解析，66 个包漂到最新 majors，其中 `pydantic-ai-slim` 1.89.1→2.79.0 删掉了 `Agent(output_retries=...)`（三处调用点：plan/review/runner runtime），表现为 `run failed: Agent.__init__() got an unexpected keyword argument 'output_retries'`。修法是 `pip install -c <由 uv.lock 生成的 constraints> -r <已装且漂移的包清单>`，对齐后 `pip check` 干净。生成好的两份文件在 `packages/agents/pointcheck-runner/env/munk-uv-lock.constraints.txt`（200 条）和同目录 `munk-align-drifted.txt`（36 条）。
4. 遥测默认关：`config/defaults.py:78-81` 的 `posthog_api_key=None`，门在 `telemetry/service.py:141`；不设 `MUNK_TELEMETRY_POSTHOG_API_KEY` 就不外发。
5. 要用录屏才需要重建 sidecar 产物（不用则整段跳过，P3 的 False 会让它开机不起，但第一次点录屏仍会因缺产物报错）：`cd sidecars/recording-bridge-local && npm install --registry=https://registry.npmmirror.com`（384 包 / 46s）→ `./node_modules/.bin/tsc`（出 `dist/app.js`）→ `./node_modules/.bin/fetch-scrcpy-server 3.3.3`（出 `node_modules/@yume-chan/fetch-scrcpy-server/server.bin`，90,164 字节）。最后这步**必须显式跑**：`scrcpy_server_binary.ts` 的 `ensureServerBinary` 只做 `fs.access`，`bridge_manager.py:145` 的 pre-flight 只查文件在不在，两处都不会补下载。GitHub release asset 本机可达（302 → `release-assets.githubusercontent.com`，跟随后 206 有真字节），拿不动时才用 `MUNK_SCRCPY_SERVER_BINARY` 手动指路径（`bridge_manager.py:103-105` 与 `config.ts:26-28` 都读它）。**产物齐了还差 node 本身**：dev 分支起桥时 `pnpm exec` 或 `node <fastify-cli>` 都要现找可执行文件，找的是**起 serve 那个进程**的 PATH，跟登录终端那份不是一套。所以把 node 目录写进 `~/.zshenv`（`.zshrc` 只管交互式 shell，非交互 shell 读不到），或者干脆从已经能看到 node 的终端里起 serve；装 pnpm 则用不到这条。代码里没有 `MUNK_NODE_BIN`，也没有 `recording_bridge.node_bin`（都撤了，见 P22）。
6. **profile 根的 `config/config.yaml`**（macOS `~/Library/Application Support/MunkAI/`、Windows `%LOCALAPPDATA%\MunkAI\`）里除了通道还要有这几行，都在 `local:` 下面：`runner_runtime.runtime_name: pointcheck`（P18，**少了它每行都会在准备阶段撞 `RunnerRuntimeConflictError`**）、`post_run.knowledge_post_action: false` 与 `post_run.optimize_case: false`（P19，成本开关，不写就是上游的 true）、`recording_bridge.autostart: false`（P20）、`agents.judge.tool_budget: 0`（P7）。都写在 `local:` 下面，但**这不是读取的必要条件**：`load_config_file` 读的是 `deep_merge(shared, local)` 之后的 effective 字典，实测同一份 `post_run` 写在扁平根、`shared:`、`local:` 三处都能读到 `knowledge_post_action=False`。分层的真实差别只在**同步**：`SHARED_TOP_LEVEL`（`layered.py:38-49`）不含这三个键，`sanitize_shared_for_sync` 会把它们从可同步载荷里剔掉（实测 `{"post_run": …}` → `{}`），而 P7 的 `agents` 是 shared 键、会随团队配置同步（实测原样保留）。所以"成本开关只影响这台机器"是刻意的，写在 `shared:` 下也带不走。
7. **让 Munk 找得到 adb**：开发态布局下它读 `<repo>/android-adb/<os>/platform-tools/adb`（`src/munk/runtime_distribution/resolver.py:154-161`，`android-adb/` 在 `.gitignore:54`），且这条查找**不回退 PATH**（同文件 `_resolved_adb_path:163-167`）。正路是上游自带的取件脚本，而不是让操作者去设变量——`MUNK_ADB_PATH` 是 `munk/paths.py:48-52` 的 `export_adb_env()` 在进程内写给 `munk_device_android/discovery.py:96-101`（进而交给 adbutils）的**交接位**，`adapters/shared/device_queries.py:35/50` 每次列设备前都会先写它，上游 `packages/devices/device-runtime-android/tests/` 两条用例也钉着它；不是我们加的，也不该由人手抄一遍。**"让它自己下载"本来就是上游的做法，只是发生在准备阶段而不是起服务时**：官方源码路径 `python3 scripts/bootstrap_standalone_dev.py --force`（`README.md:62-71`）第 186 行调 `copy_adb_sidecar`，其 `destination_root` 写死就是 `project_root / "android-adb"`（`build_env_android.py:195-200`）；官方发布包路径（`install.sh` / `install.ps1`）在打包时用同一个函数把 platform-tools 塞进 `sidecars/android-adb/platform-tools`（`scripts/runtime_release/assembly.py:277`），运行期走分发布局那条（`resolver.py:149-151`）。我们因为跳过了 uv/pnpm 那套 bootstrap 直接 venv 直跑，才只跑取件这一小段——它是上面两处下载逻辑的独立入口。取件命令（本机 2026-12-18 实测跑通，零模型 token，约 15 MB，`dl.google.com` 这台机器 HEAD 200）：

   ```bash
   # 2026-12-21 起的入口（setup 会自动跑；--check 只量现状；adb 的源顺序写死成"国内镜像先、官方源兜底"，不用带参数）
   .venv/bin/python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py

   # 它内部等价于上游这条（两个参数是必须的，原因见下）
   .venv/bin/python scripts/device/download_android_platform_tools.py \
     --version-config config/build/runtime-version.json --destination-root android-adb
   ```

   读 `config/build/runtime-version.json` 里钉的 `android_platform_tools`（37.0.0，三平台各带 sha256），下载→校验→解压到 `<destination-root>/<os>/platform-tools/`，再写 `.munk-android-platform-tools-version` 标记（`build_env_android.py:151-169`）；装完官方 `munk serve` 裸跑就能列出设备，变量和软链都不需要。**这两个参数是必须的**：脚本自己的默认路径是坏的——`ROOT_DIR = Path(__file__).resolve().parents[1]`（`scripts/device/download_android_platform_tools.py:8`）在 `scripts/device/` 下算出来的是 `<repo>/scripts`，于是默认 `--version-config` 指向不存在的 `scripts/config/build/runtime-version.json`、默认 `--destination-root` 解压到 `scripts/android-adb`。同目录的 `check_ios_wda_signing.py:15`、`install_wda_shared.py:22` 是同一个写法（`scripts/` 根下那批脚本这样算是对的，挪进子目录后没人跟）。我们不改上游，用命令行参数绕开。**软链不作为方案**（本机 12-18 已把指向 SDK 的软链删掉，改成脚本装出的 37.0.0）：它是机器本地的产物，换台机器（尤其 Windows）就得重来，而它绕开的正是上游自己的版本钉。**取不到件时的次序（2026-12-21 定，同日把顺序改成写死在脚本里）**：① **adb 的第一源就是国内镜像** `packages/agents/pointcheck-runner/config/android-platform-tools-cn.json`（腾讯 `platform-tools_r37.0.0-{darwin,linux,win}.zip`，本机实测 sha256 与上游钉的逐字相同），取不成才兜 `dl.google.com`；`--mirror` 现在只表示"连兜底那一发官方源也不发"。这么定是因为**另一台机器实测官方源十几 KB/s 而它并不报错**——上游 `build_env_downloads.py:58-96` 的 curl 没有 `--max-time`／`--speed-limit`，"慢"永远不会变成异常，把官方源当第一源等于让 setup 等一小时；顺序换掉不碰正确性（sha256 与 `Pkg.Revision` 仍由上游校验）。**这份钉只允许换 URL**，version 与 sha256 一旦和 `config/build/runtime-version.json` 漂移，镜像那一源直接拒用并让你把它改成一致——否则它会安静装出一个旧版 adb。② 两个源都不通，就把归档放进 `<repo>/android-adb/downloads/`（文件名照上游钉的 URL 末段）再跑一次：上游的 `install_android_platform_tools` 见到同名归档跳过下载，但仍校验 sha256 与解压后的 `Pkg.Revision`。③ 最后才是手设一次**用户级**环境变量（macOS/Linux 写 `~/.zshenv`，Windows `[Environment]::SetEnvironmentVariable(...,"User")`，设完要重启 Local API 进程）——**而这条现在明确不推荐**：`resolver.py:163-167` 那条查找**先读 `MUNK_ADB_PATH` / `ADBUTILS_ADB_PATH`、后读布局**，所以"这台机器下载太慢，先用本机的 SDK"一旦留在环境里，取到位的钉版就永远轮不到，而且表面上一切正常。另一台机器上真实发生的就是这个。`fetch_runtime_assets.py`（`--check` 与取件成功两条路径都算）与 `check_env` 的「运行期变量」因此会把"装了但被变量盖过"报成一条红，并给出 `unset`。一处都不给时 android 落在 `/v1/devices` 的 `data.discovery_failures` 里（P9 之后不再连坐整片列表），`munk doctor --fix` 也不会补：它的 `_apply_fixes` 只装 Playwright Chromium（`src/munk/services/doctor_service.py:51-55`），adb 那行是 `if not adb.exists(): missing.append(...)`，**只报不修**。
   我们的执行链用 PATH 上的 `adb`（`packages/agents/pointcheck-runner/src/pointcheck/backend.py:68`），本机是 SDK 的 36.0.2，和仓内 37.0.0 不同版；12-18 实测两个客户端交替 `adb devices` 都不报 `server version ... killing`，共用同一个 server（pid 56283，SDK 那份启的），所以不额外为此加代码。

## 上游缺陷（没改上游的，由我们的执行链或运行期配置兜住）

以下十条（U1–U10）都是 2026-12-06/07/08/09/10/17/18 真机跑 `run case`、`run plan` 与挂我们自己的 runtime 时实测出来的。U1 已改为上游根治（见 P6），U6 已改为上游根治（见 P15），U2/U3 由 `packages/agents/pointcheck-runner/scripts/run_case.py` 与 `packages/agents/pointcheck-runner/src/pointcheck/backend.py` 承担。U10 是代码层定位、并用 12-18 那发真整表的产物确认过报告形状，未修（修法在"改上游透传"与"绕过 importer"之间待定）。**（2026-12-18 订正标题）**：这一节过去叫"由我们的 launcher 兜住"，serve 脚本删掉后兜的位置变了——U8/U9 落到 `local.post_run.*`（P19）与官方 `munk serve` 自己设的 `MUNK_HOME`（见下面的 U9），U1 落到 P6，都不再是 monkeypatch。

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
- **入口直达的洞（2026-12-09 实测并已修，改在我们自己的 `backend.py`）**：`AdbBackend.launch_entry` 原来发的是裸 `am start -a <entry>`。A960 上栈顶已经是蓝牙页时再发 `android.settings.DISPLAY_SETTINGS`，系统只回 `Warning: Activity not started, intent has been delivered to currently running top-most instance.`，**页面根本不动**，接着抓的那一屏其实是上一行的蓝牙页（连 `force-stop` 后冷启都仍停在 `ConnectedDeviceDashboardActivity`；只有加 `--activity-clear-task` 才落到 `Settings$DisplaySettingsActivity`）。也就是说"入口"这一列在多行连续跑时是假的，004/005 会被判到错误的屏上，008 那条"不该串页"的断言更是直接被绕过去。修法：`launch_entry` 固定带 `--activity-clear-task`（`-a`/`-n` 两种写法都覆盖），回归断言 `AdbEntryCommandTests` 两条，全量 `python tests/test_offline.py` → 73 tests OK。这条只动命令形状，设备上不留任何东西。
- **耗时实测（2026-12-09，macOS + PAX A960，0-token 直连 adb/u2，不发模型请求）**：`app_stop` 0.15s → `monkey -p com.android.settings -c LAUNCHER 1` **61.22s 才返回**（u2 的 `base.py:93` 默认 `timeout=60`，也就是说再慢一点就要抛）→ `app_wait` 1.08s 拿到 pid。所以 `start_state` 的 app_reset 一步在 PAX 上就要吃约 1 分钟，这就是页面上"任务开始了卡好一会儿才动"的主要来源；根因还是永不 idle（见"设备侧的观测与注入通道"），monkey 自己的 `waitForIdle` 也等不到。
- **同一条复位在模拟器上不卡（2026-12-09 17:32，`op_20261209093235_7e000e3c`）**：run 起点 17:32:35，第一张截图 17:32:41 —— unlock + `app_stop` + monkey + 首帧一共 **6 s**，五帧之间稳定 3 s 一张。所以上面那 61.22 s 和 `frame()` 的 50.34 s 都是 **PAX 那台机的属性**，不是这条启动链路本身的固有成本；换模拟器体验时"卡"这一档直接消失，不需要等任何修复。
- **附带发现，是我们自己那一侧的**：`munk_runtime.py:331` 的 `final_frame=_safe_frame(backend)` 无条件再跑一次 `frame()`。第一次已经因为永不 idle 判了 `BLOCKED_ENVIRONMENT`（实测 `frame()` = **50.34s**，见下），这次补证据的调用还会把同一个必败的 2×2 dump 轮次**再付一遍**。这条只影响成本，不影响判定，暂未改。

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

### U6 v0.34.1 的 `run plan` 必挂：progress payload 缺 `phase`（已由 P15 根治）

- 状态：**已修**（2026-12-17，见 P15：上游三行加 `phase="running"`；空 plan 端到端 0-token 验通）。下面这段是当时的定位记录，保留是因为换基线时要照它复核。

- 实测（2026-12-08，本机 web-ui 点 Run Plan）：操作 `op_20261207184423_d6150c70` 约 **95 毫秒**就失败了，`error_code: runtime_error`，
  `error_message: invalid progress payload for operation kind 'run_plan' against 'RunPlanProgressPayload': phase: Field required`。
  那次 run 目录（`%LOCALAPPDATA%\MunkAI\runs\plan_run_20261208_024423_551202_267764dc`）**只有 `plan.json`**——没有 sub_run、没有截图、judge 没启动，所以**没有烧任何 token**。
- 断链位置（全是上游，我们一行没改）：
  - `src/munk/services/plan_execution_service.py:123/134/156` 用 `update_progress(total_cases=…, completed_cases=…, current_case_id=…, last_case_id=…)` 上报进度；
  - `src/munk/services/operations/tracker.py:168-174` 把它交给 `normalize_operation_progress_payload("run_plan", …)`；
  - `src/munk/services/operations/payload_normalization.py:89-100` 在无 `parent_operation_id` 时选中 `RunPlanProgressPayload`；
  - `src/munk/services/running/operation_payload_models.py:129-136` 的 `phase: str` 是**必填**，而上面那四个字段一个都不在模型里 → 校验失败。
- 关键证据：上游自己的构造器 `operation_payload_builders.py:85-104`（`build_run_plan_progress_payload`）**是有 `phase` 形参的**，但 `plan_execution_service` 这条路径没有走它，而是直接 kwargs 上调。所以这是"构造器与调用点脱节"，不是模型写错。
- 我们的兜法：**已按根治走（P15）**——在 `plan_execution_service.py` 那三处 kwargs 补 `phase="running"`。当时排过的三个方案里，"走 `build_run_plan_progress_payload`" 那条**被否掉**了：`_validated_subset_model_dump` 会把非模型字段原样保留（`payload_normalization.py:249-253`），而那个构造器 `model_dump(exclude_none=True)` 只输出 `*_child_*`，改走它反而把前端要读的 `total_cases` / `completed_cases` 丢掉。
- 换基线时的判定方法：grep `plan_execution_service.py` 里 `_update_operation_progress(` 的实参，看是否已出现 `phase=`。

### U7 `/v1/devices?platform=all` 整片 500，前端多个页因此空白（已由 P9 根治）

- 实测：`GET /v1/devices`（不带 platform）返回 500；`GET /v1/devices?platform=android` 返回 `ok:true` 且能列出 `TB335FC (android)`。
- 原因：`src/munk/adapters/shared/device_queries.py:29-33` 的无 platform 分支会**遍历所有已注册设备工厂**，其中 iOS 工厂在 Windows 上会去起一个不存在的工具，异常没有被隔离，直接把整个请求带崩（和 U4 是同一类"一处失败全表失败"）。
- 前端影响面：`apps/web-ui/src/features/tests/pages/CaseDetailPage.vue:47` 用 `useDevicesQuery('all')` 填设备下拉框 → 下拉框空 → **Run Case 按钮永久置灰**；`home`、`runs`、`schedules` 三页同样用 `'all'`，所以设备计数/筛选也拿不到数据。Plan 页正常，因为它按 android 查。
- 当前可用绕法（不改代码）：请求时显式带 `platform=android`；页面上选 Android 而不是"全部"。
- 修法：① 上游侧在 `device_queries.py` 的循环里 per-factory try/except——**已实施，见 P9（2026-12-09）**；② 前端把 `'all'` 改成当前平台的明确值——Case 详情页曾按此实施（P8），P9 验通后已回退。
- macOS 复现（2026-12-08）：同一对请求在这台机器上也成立——`GET /v1/devices` → 500 `device_discovery_failed: ios device bridge build output missing`，`GET /v1/devices?platform=android` → 200 且列出 `M9200`。所以这不是 Windows 独有，是"缺 iOS 工具链"这一类环境问题。

### U8 行不 passed 就自动追 knowledge post action，缺 embedding 模型时先烧一轮 token 再失败

- 实测（2026-12-08，macOS + M9200，`run_case` 007）：run 本身死在 context prepare（`detect.onnx` 不存在，见"运行期依赖"第 2 条），`llm_transcript.jsonl` 0 字节、`judge_result.token_usage=None`——**runner 和 judge 一次模型请求都没发**。但 verdict≠passed 触发 `src/munk/services/post_run_analysis/trigger.py:20-26` 的 `should_trigger_knowledge_post_action`，子操作 `op_20261208084327_d19255d9` 先发了 2 次真实请求（6,586 + 11,603 = **18,189 input / 395 output**，`cached_input_tokens` 全 0），随后才报 `knowledge embedding model directory not found`。
- 实测二（2026-12-09，macOS + PAX A960，`run_case` 007，从 web UI 点的）：这次的拦路是**关于页永不 idle**（见"设备侧的观测与注入通道"），`local_status=BLOCKED_ENVIRONMENT`、judge `verdict=failed` 且 `token_usage=None`、`llm_transcript.jsonl` 0 字节——**runner 和 judge 仍然 0 请求**。但同一个 post action 这次烧了 **3 次请求、32,870 input / 781 output（`cached_input_tokens` 3,456，三次全 200）**，子操作 `op_20261209082216_b295d13b` 最后报 `Exceeded maximum retries (1) for output validation`，即这 33k 连结果都没落地。
- 更糟的是它**产出的结论是错的**：`events/000148_llm_response.json` 里那张候选卡片把失败归因成"iOS device bridge build output missing / Device discovery repeatedly fails for 'ios' runtime"，workaround 写的是"跑 Android 用例前先补齐包括 ios-device-bridge 在内的所有 sidecar 构建"。它把 **P9 那条例行 warning 当成了因果**，而真实原因是设备侧 dump 永不 idle。也就是说 post action 不只是烧 token，还会把噪声写成看起来可信的知识——这类内容一旦进卡片，会污染 plan 侧的知识召回。
- 原因：`build_default_app_knowledge_embedding_service()`（`packages/shared/agent-base/src/munk/app_knowledge/build_service.py:153-159`）在 LLM 工具循环**之后**才校验模型目录。`nomic-embed-text-v1.5/onnx/model_int8.onnx` 是随发行包落位的资产（`packages/shared/knowledge-runtime-local/src/munk_knowledge_local/constants.py:16-22` 指向包内 `resources/`，该目录在源码树里根本不存在），editable 安装拿不到，`uv.lock` 也不会带。
- 影响我们：每行只要不 passed 就多烧约 **18k–33k**（两次实测，取决于它在哪一步崩），而且失败信息和点检毫无关系，页面上像"run 失败了"。
- 修法待定（**这条已过时，见下面"结论"与 P11/P19**）：两条当时都尚未实施——① 补 embedding 模型——`config/build/runtime-version.json` 其实已经 pin 了：`knowledge_embed_model.url = https://downloads.munk.sh/models/embed/nomic-embed-text-v1.5.zip`、sha256 `81140ed3f09ac4fbef9f9f4f473cfca78e29f6fb335d6f9a85762c312f2698c4`、95,092,974 字节，本机 HEAD 200 可达。但 `build_helpers.py` 只有 `prepare-icon-model` 一个子命令，没有 embed 版，要手工下载解压到 `packages/shared/knowledge-runtime-local/src/munk_knowledge_local/resources/models/nomic-embed-text-v1.5/`，落位文件名是 `onnx/model_int8.onnx`（`constants.py:9-11`）。② 把触发开关做进配置（**当初写的是"在 serve launcher 里包一层"，实际先落 launcher、2026-12-18 收进上游 `local.post_run.knowledge_post_action`**）。
- **补模型不等于省这 18k**：那 18,189 input 花在请求侧，崩点在请求之后。补上以后 post action 会真的跑完并写出卡片，token 只会 ≥18k。
- **但这套能力要留，不关**（2026-12-08 复核，纠正本条早先"对我们的流程没用"的说法）：知识是上游闭环的读侧，接入点比先前写的多——`packages/agents/plan-agent-runtime-local/src/munk_plan_local/prompt_builders.py:86` 把 `build_plan_knowledge_recall_section` 拼进 plan prompt；`src/munk/services/planning/runtime_host.py:114-127` 给 plan 挂 `build_app_knowledge_tools`；卡片还有独立的 review/approval 流水（`src/munk/services/knowledge/card_service.py`、`approval_service.py`）和整页 UI（`AppKnowledgePage`）。
- **而且读侧同样吃这个模型，没有中间态**：`src/munk/services/knowledge/loader.py:23-33` 只在**零卡片**时走 document-backed（不需要 embedding）；一旦 post action 写出过卡片，就走 `build_runtime_backed_knowledge_provider` → `create_knowledge_runtime` → `packages/shared/agent-base/src/munk/app_knowledge/index_sync_service.py:24` 必须建 embedding service。所以要保留闭环就必须补模型，"先跑起来以后再说"会把自己卡在读写都不可用的中间状态。
- 结论（**2026-12-09 改了**）：原先写的是"采纳修法 ①，② 只在额度吃紧时临时用"。实际先落的是 **修法 ②**，见 P11（当时在 serve 脚本里把触发函数换成恒 False，`MUNK_KNOWLEDGE_POST_ACTION=1` 一键恢复）。随之 **修法 ① 挂起**：卡片保持 0 张，读侧一直走 document-backed，那个 91 MB 的 embedding 模型现在不需要下。**能力没删**——`card_service.py` / `approval_service.py` / `AppKnowledgePage` / plan 召回全部还在，只是自动写卡这条路暂时停摆；要真正用上闭环时先补模型再打开开关。**（2026-12-18）**：那条 env 变量随 serve 脚本一起没了，恢复这条路现在是 `local.post_run.knowledge_post_action: true`（P19）。

### U9 API 派生的子操作走 CLI 子进程，落到的存储根和父进程不是同一个（每条失败行都会挂一条红的 optimize_case）

- 实测（2026-12-09 17:33，模拟器跑 003 失败后自动追加的 `op_20261209093309_f2009427`）：1.2 s 收口 `status=failed`，产物只有一个 `launcher.log`，里面是 `RequirementPlan not found: /Users/xiaoyh/Desktop/munk-ai-full/.munk/assets/plans/android-settings/plan_20261208075720_a6f57d2b.json`。这个 plan **存在**，只是在另一棵树里：`/Users/xiaoyh/Library/Application Support/MunkAI/assets/plans/android-settings/plan_20261208075720_a6f57d2b.json`。**2026-12-10 10:22:42 的 006 又原样复现一次**（`op_20261210022242_81e1b5c6`，1.6 s，同一句话、同一个不存在的路径），说明它不是偶发。
- 原因（三层，都核实过；**下面 ② 那句是当时的形态，serve 脚本已删**）：① 子操作是**子进程**，`services/operations/launcher.py:41-51` 用 `os.environ.copy()` + `cwd=Path.cwd()` 起 CLI，只往里塞 `OPERATION_ID`/`OPERATION_DB`，**不塞父进程实际在用的 home**。② 父进程（当时是我们自己的 serve 脚本 → local API）用的是 profile 根：`src/munk/user_data.py:13` 直接 `default_profile_home()`，即 `~/Library/Application Support/MunkAI`。③ 子进程走 CLI 入口 `src/munk/cli.py:53` 的 `apply_default_home(StorageMode.WORKSPACE, workspace_root=Path.cwd())` → `<repo>/.munk`。`storage_mode.py:59-72` 只在 `MUNK_HOME` **没设**时才按 mode 取默认并写回环境，而我们的脚本从来不设它（`munk serve` 会设，见 `adapters/cli/serve_command.py:88`，我们当时绕过了那条命令）。
- 上游自己的不一致：`munk serve` 用 PROFILE，`munk <其它命令>` 用 WORKSPACE，子进程却总是走 WORKSPACE 那条入口。所以这条缺陷的触发条件是"父进程不是 `munk serve`"——用官方命令起服务时 `MUNK_HOME` 已被写进环境，子进程 `os.environ.copy()` 直接继承，两棵树自然一致（这一点由 `check_child_operation_home()` 零 token 验过）；用库形态 `create_local_api_app()` 或任何别的入口起进程时它照旧成立。
- 影响我们：在**当时的形态下**每条 verdict≠passed 的行都会在子操作列表里挂一条**与点检无关的红色 `optimize_case`**（P11 只封了 post action，没动 optimize），失败原因还是"plan 不存在"这种误导信息。0 token，但污染时间线和页面。plan 侧那棵树本身没坏。
- 修法（**2026-12-10 已落，见 P12；2026-12-18 换了落点**）：两条都做过——① 过去在我们的 serve 脚本里把 `MUNK_HOME` 钉成 profile 根（根因，无条件生效），现在这条**由官方 `munk serve` 自己提供**（`adapters/cli/serve_command.py:88` 的 `apply_default_home(StorageMode.PROFILE)` 写环境变量，子进程 `os.environ.copy()` 就带上），脚本已删；② optimize 触发默认封住，过去要设 `MUNK_OPTIMIZE_POST_ACTION=1` 才开回来，现在写 `local.post_run.optimize_case: true`（P19）。用户 2026-12-10 的要求原话是"加个开关，现在先关掉，等之后 AI 通道稳定了再打开"。开回来之后 `--assets-root` 的 fallback 会指向 `<Munk AI home>/assets`（`cli.py` 选项帮助里写明了这条 fallback），plan 找得到，**也就是真会开始按每条失败行烧一发请求**。注意**上游没有布尔开关**：`OptimizeCasePolicy.should_trigger`（`services/optimization/policy.py:14-29`）只看 judge 给的 `needs_optimization`、`attempt_count>1` 和几个 signal，而 judge 只要认为该优化就会把 `needs_optimization` 置真（10:22 那发 006 的 `judge_result.json` 就是 `needs_optimization=true`），所以开关只能加在我们侧（现在加在上游的配置层，P19）。
- 顺带记下同一个请求里的另一个上游毛病：子操作 `request_json` 的 `case_title` 填的是 judge 那句 summary（"The test passed based on verifying…"）而不是用例标题，说明 optimize 侧取错了字段。不影响本次失败（它死在读 plan 之前）。

### U10 `/v1/plans:import` 把验收标准整条链路丢了 → 导入器产的 plan 报告永远缺覆盖率那一节

- 现象（2026-12-17 读代码定位，没为它花钱跑）：整表跑完的 `report.json` 里 `acceptance_criteria=[]`、`acceptance_criteria_coverage=[]`，`metadata` 里没有 `uncovered_acceptance_criteria_indices`；`core_case_summary` 写 "No core cases were marked in this plan."。这两节正是"点检表跑完看报告"要看的东西。
- 原因：`src/munk/planning/import_service.py:53-61` 建 `RequirementPlan` 时**只取 `name/app_id/source/version/cases/source_metadata`**，`raw_plan["acceptance_criteria"]` 读了都不读；`_normalize_cases`（`:65-96`）逐字段白名单重建 `TestCase`，`is_core_case`（`:82`）、`budget`（`:84`）、`ai_guidance`（`:86`）都在白名单里、**只有 `acceptance_criteria_indices`（`packages/shared/shared-api/src/munk/testing/models.py:116`）不在**——所以每 case 那一维是"写了也会被静默丢掉"，plan 那一维是"连读都不读"。而报告侧确实依赖它们：`reporting/service.py:46-61` 用 `plan.acceptance_criteria` + `case.acceptance_criteria_indices` 算覆盖，`planning/acceptance_criteria_mapping.py:125` 在列表为空时直接返回空覆盖。
- 对照：plan-agent 那条路是全的（`plan-agent-runtime-local/service.py:218` 会把 `acceptance_criteria` 抄回 plan），所以这不是"上游没这个功能"，是**导入接口这条入口没接**。
- 我们能用的、不改代码的那一半：`is_core_case` 有正规外部来源——`plan_execution_service.py:254` 每次跑 plan 前都会用 `CoreCaseRegistry.apply_to_cases()` 覆盖它，读的是 `<assets_root>/apps/<app_id>/core_cases.yaml`（`planning/storage.py:25-55`，形状 `cases: [{case_id: "004"}, …]`）。⚠️ 它是**以文件为准的双向覆盖**：文件里没列的行会被强制降级成非核心，所以要么把该算核心的行都写进去，要么别写。
- **真数据已确认（2026-12-18 那发 5 行整表）**：`report.json` 实测 `acceptance_criteria=[]`、`acceptance_criteria_coverage=[]`、`metadata={}`（所以也没有 `uncovered_acceptance_criteria_indices`）、`core_case_summary="No core cases were marked in this plan."`、5 条 `case_reports` 的 `acceptance_criteria_texts` 全空。另外补一条读产物才知道的：`report.json` 里**没有 token 汇总**，聚合 `token_usage` 在 `plan_execution.json` 顶层（那发是 22,191 / 12 请求）。
- 我们没做的：`acceptance_criteria` 这一节要么改上游（在 import 里透传两个字段，一条小 patch，候选 **P24**；P16 被 web-ui 入口收敛占号、P17 被点检表导入占号、P18–P21 被拆 launcher 那四条占号、P22 已撤销但号留着不复用、P23 被 plan 判定分桶占号），要么绕过接口直接 `PlanStore.save`（冒烟 plan 就是这么写的）。报告形状已由 12-18 那发确认就是缺这两节，**但补不补等用户定**——它只影响报告的完整度，不影响判定。

## 我们的代码在仓库里的位置（2026-12-07 迁入）

点检执行链不再是同级的另一个目录，而是本仓库里的一个子项目：`packages/agents/pointcheck-runner/`，
形状与 `packages/agents/runner-agent-runtime-local` 一致（`pyproject.toml` + `src/pointcheck/` + `tests/` + `scripts/`）。

```
packages/agents/pointcheck-runner/
├── pyproject.toml          name = munk-pointcheck-runner；正式登记两个 entry point（munk.runner.runtimes=pointcheck、munk.local_api.routers=pointcheck_table，见 P18/P21）
├── README.md               怎么起、怎么测、表怎么填、哪些不进版本库
├── PLAN.md / ENVIRONMENT.md
├── src/pointcheck/         model table plan ui check runner backend provider report cli
│                           + munk_backend munk_runtime table_plan table_import_api nl_table readiness_api xlsx + fixtures/
├── tests/test_offline.py   141 条离线回归（含 MunkArtifactShapeTests）
├── scripts/                _bootstrap.py（仓库根与 sys.path 的唯一来源）+ 入口脚本（run_case / import_table_to_plan / gen_table_from_words / fetch_runtime_assets / verify_upstream_patches / check_reset / probe_vision / replay_judge）+ setup 与 check_env 各两对（.sh/.ps1）
├── config/                 android-platform-tools-cn.json（platform-tools 的国内镜像钉，只换 URL）
├── env/                    uv.lock 生成的 constraints 与对齐清单（换机器重建用）
├── tables/                 模板与自造样例，不含真实点检表
└── fixtures/munk_smoke/    M0 阶段的 app/case request yaml
```

三条必须知道的约定：

- **包名以 `munk-` 开头是有意的**：`scripts/setup.{ps1,sh}` 按 `pyproject.toml` 里 `^name = "munk` 扫描本地包，这样它会被同一条 `pip install -e` 带上，不需要改脚本。
- **装包与 sys.path 两条路现在都在用，但分工不同**：官方 `munk serve` 那条路**只认装包登记的 entry point 元数据**（P18 的 runner、P21 的路由都靠它，`importlib.metadata.entry_points` 不看 sys.path），所以改过 `pyproject.toml` 必须重装一次本包才生效；`scripts/_bootstrap.py` 把仓库 `src`、每个 `packages/*/*/src` 和本包的 `src` 塞进 sys.path，服务的是我们自己的命令行脚本，仓库根按"往上找同时有 `src/munk` 与 `packages` 的目录"确定，不写死层级。
- **产物一律落 `.munk/pointcheck/`**（日志、截图、诊断）：上游 `.gitignore:42` 已忽略 `.munk/`，所以没有为它改 gitignore。注意 serve 进程自己的 run 产物落在 profile 根的 `runs/`（macOS `~/Library/Application Support/MunkAI/runs/`、Windows `%LOCALAPPDATA%\MunkAI\runs\`，官方 `munk serve` 把 `MUNK_HOME` 钉在 profile 根，见 U9），不在仓库里。

## 我们的 runner 挂载与证据契约

- 挂载（**2026-12-18 改了落点，见 P18**）：`pyproject.toml` 里声明 `munk.runner.runtimes` 的 `pointcheck`，Munk 查执行器走 `resolve_runner_runtime_factory(runtime_name)`；`src/munk/services/running/service.py` 过去调 `create_runner_runtime()` 不传名字，两个 runtime 并存时直接抛 `RunnerRuntimeConflictError`——P18 让上游把 `local.runner_runtime.runtime_name` 传下去，于是官方 `munk serve` 起服务就选到我们的 runtime。以前这条路是靠 serve 脚本在运行时替换模块全局 `list_runner_runtime_factories`（脚本已删，`verify_upstream_patches.py` 现在验的是 entry point + 配置 + AST 钉住的调用侧参数，不再 monkeypatch）。
- 命名空间包：`sys.path` 必须是**字符串**条目。`src/munk/__init__.py` 用 `pkgutil.extend_path`，塞 `Path` 对象会让 `munk.running` 找不到（本机踩过）。
- 证据契约（真机实测，形状错了 judge 就当没有）：
  - `decision_trace.jsonl` 按行切证据、只取最后 20 行、每行必须是完整 JSON（`evidence_builder_support.py:78-91`）；行内 `result_summary` 才是给 judge 读的那句话，判定类记录要放最后。
  - ⚠️ **由此推出的一条口径纠正（2026-12-17）**："本地判定只是旁路、不进 judge"这句话不成立。上面那条注入路径意味着**我们 `_fold` 出来的本地断言文字就是 judge prompt 的一部分**，它会朝我们的结论倾斜。真实归属是：judge 有最终署名权，但它不是独立观测者。这也是为什么那天必须修 `runner.py:293` 的自相矛盾（本地 `UNCERTAIN` 行却在 `reason` 里写"本地断言全部通过"）——那句假话会被原样喂给 judge。回归测试：`tests/test_offline.py::test_model_uncertain_reason_does_not_claim_local_assertions_passed`。
  - `runner_history.json` 顶层是**数组**，元素字段 `step_index` / `action_type` / `outcome_summary`（同文件 :131-148）。
  - 屏面文字要写成 `observation/frames/step_NNNN.json`，字段 `tree_nodes[].{text,content_desc,resource_id,class_name}`，judge 会用它自己做 `focus_hits`（`evidence_builder_observation.py:36,160-181`）——这样它是按 case 原文匹配，而不是抄我们的结论。
  - 图集只认 `screenshots/raw|annotated`（`/artifacts/{id}/children` 返回 `image_directory`）；PNG 放进 `observation/frames` 页面上一条都看不到，该目录的 children 接口直接 unsupported。
  - 产物 id 在 run 记录里带 attempt 前缀（`attempt_0_decision_trace`），顶层 `decision_trace` 查不到。
- 回归检查：`packages/agents/pointcheck-runner/tests/test_offline.py` 的 `MunkArtifactShapeTests` 钉住上面三个形状（在 Munk venv 里跑；无 Munk 时自动 skip）。
- **serial 不许回退（2026-12-09，接了模拟器之后必须由我们兜住）**：`munk_backend.open_backend()` 拿不到 `device_ref` 时过去回退成"默认设备"（`AdbBackend(serial="")` → `_adb_prefix` 不加 `-s`）。只接一台时看不出问题，接上第二台就出事：17:29:07 那发 003（`op_20261209092907_551e23f5`，A960 + `emulator-5554` 同时在位）2.65 s 就收口，`judge_reason` 是 `adb 失败(1) adb: more than one device/emulator`——动作发到了哪台都不知道。现在改成取不到 serial 直接抛 `DeviceError`（`munk_backend.py:20-29`），宁可跑不起来也不判错设备。同一条 run 在 17:32:35 serve 重启加载该改动后重跑就正常（`op_20261209093235_7e000e3c`，34.6 s，5 帧、判定落盘），是一组现成的前后对照。

## 环境前置条件

已在仓库内（2026-12-07 随点检包入库）：`packages/agents/pointcheck-runner/ENVIRONMENT.md` 是分级前置条件表，`packages/agents/pointcheck-runner/scripts/check_env.{ps1,sh}` 只读自检，`packages/agents/pointcheck-runner/scripts/setup.{ps1,sh}` 建 venv（默认落在仓库根的 `.venv`）并按扫描结果 `pip install -e` 全部本地包，**装完再调 `fetch_runtime_assets.py` 取两份运行期产物**（`detect.onnx` + 上游钉版 platform-tools，缺一样非零退出）。换基线或换机器时以这三样为准，不要把某台机器已装的东西当前提。
扫描器只认 `pyproject.toml` 里 `^name = "munk`，我们的包名 `munk-pointcheck-runner` 因此会被同一条 `setup` 脚本以 editable 方式装进 `.venv`——P18/P21 的 entry point 就是靠这次安装登记的元数据被官方 `munk serve` 看见的。反过来，**根 `pyproject.toml` 的 dependencies 里没有我们**——那条列表是面向最终用户的 standalone runtime 安装路径（从 PyPI 装到 site-packages），我们不在 PyPI 上，加进去只会在装包机上 404。

## 已知不需要改的部分

- 覆盖率（含未覆盖验收标准）、报告模型（`src/munk/reporting/service.py`）、runs 页面、旧坐标点击防护（`pre_execute_guard`）、LLM 配置与设置页（`src/munk/config/`）均为上游已有能力，直接复用。
- Python 依赖可用 pip 安装：根 `pyproject.toml` 的 `[project].dependencies` 含 24 个 `munk-*` 本地包（仓库内共 25 个子项目，其中 `munk-recording-agent-api` 未被根包依赖），它们只由 `[tool.uv.sources]` 映射到 `packages/**`，在 PyPI 上全部 404（已核实），因此需要显式传 `-e` 路径列表；`setup` 脚本按扫描结果传入，不写死数量。所有子项目版本均为 0.1.0，恰好满足根包的 `>=0.1.0`。
- `packages/shared/perception-sdk-full` 用普通 setuptools，ONNX 模型（`resources/vision-core/*.onnx`）随源码入库，安装时不联网下载模型。
- 不安装 `uv`、不下载 PBS Python、不构建 standalone runtime。上游 `scripts/install.ps1` 是"下载预编译 standalone runtime"的安装器，不是源码开发引导脚本，与我们的路径无关。

### 设备侧的观测与注入通道（2026-12-09 复测，结论已改）

三台真机各缺不同的半边，都是 ROM/EMM 策略，不是我们的代码，也不是上游缺陷：

| 设备 | 注入（`adb shell input`） | 抓取（截图 / 控件树） |
| --- | --- | --- |
| PAX M9200（`2870000262`） | 拒：`INJECT_EVENTS` SecurityException，rc=255 | 截图可用；`uiautomator dump` 在设置"关于"页永不 idle，卡死 |
| Redmi `2312DRAABC` | 拒：MIUI 需先开「开发者选项 → USB 调试（安全设置）」 | **正常**，包括它的"关于手机"页（68 节点，含"认证型号"） |
| **PAX A960**（`1180245619`，PayDroid 14 / Android 14，720x1600） | **可用**：`keyevent 4` 真把 Settings 退回 launcher（`topResumedActivity` 变了） | **可用**，只有"关于设备"页永不 idle，见下 |
| **本机 Android 模拟器**（`emulator-5554`，`sdk gphone64 arm64`，Android 16 / SDK 36，语言见下） | 可用：`keyevent 4` 1.21s 把设置退回 `NexusLauncherActivity`，`screencap` 1.80s 出 1,393,883 字节真 PNG | **可用且快**：WLAN/蓝牙/显示/声音/日期与时间五页 `uiautomator dump --windows` 全部 2.0–2.4s、65–102 节点；**但"关于设备"页同样 `ERROR: could not get idle state.`，11.95s** |

- **纠正上面那条归因（2026-12-09）**：原先写"非 PAX 的 Redmi 同一页能 dump，说明这是 PAX 固件的层级特征，不是通用缺陷"。**这句话不成立**：Android 16 的 AOSP 模拟器在同一页（`Settings$MyDeviceInfoActivity`）失败签名和耗时（11.95s）与两台 PAX 机逐字一致。所以"永不 idle"是**新版 AOSP 设置关于页自己的特征**，PAX 只是恰好也中招；换设备/换模拟器都躲不开 007/008 这两行，能躲开的只有旧 ROM（那台 Redmi）。选行跑之前别拿"不是 PAX"当安全依据。
- 模拟器另一个坑：它是 **en-US**，屏面文字是 `Wi‑Fi`（中间是 U+2011 非断字符）、`Brightness`、`Media volume`、`Date`——表里的中文断言目标一条都不命中，想在模拟器上跑通必须先把系统语言切成简体中文。
- **该语言前提已满足（2026-12-09 17:4x 复测）**：`adb -s emulator-5554 shell getprop persist.sys.locale` = `zh-Hans-CN`（Android 16，`sys.boot_completed=1`）。所以中文断言现在能命中，17:32 那发 003 的本地断言就是靠屏上的『蓝牙』过的。
- **模拟器是这台机器目前唯一端到端跑通的执行面（2026-12-09 17:32:35，web UI 点 003，`op_20261209093235_7e000e3c`）**：整发 **34.6 s**（对照 A960 上 007 的 149.2 s 卡顿），5 帧截图 + `observation/frames/step_0000.json`（1,770 字节树）全部落盘，首帧只用了 6 s；模型 3 请求 / 8,166 token / `qwen3-vl-plus`；judge 正常出 verdict。**"关于页永不 idle"那一档在模拟器上同样存在**（上表 11.95 s 那次就是模拟器测的），所以 007/008 在模拟器上照样别点。
- 上面那发之前 3 分钟（17:29:07，同一个 003、同一个模拟器）2.65 s 就死在 `adb: more than one device/emulator`——那是 A960 和模拟器同时在位、`open_backend` 还没加 serial 守卫时发的。修完并重启 serve 才有 17:32 那发，见"我们的 runner 挂载"里的 serial 条。

A960 的抓取通道当天从"全废"变成"通"：`exec-out screencap -p` 和 `shell screencap -p /sdcard/x.png` 都出图（1,381,329 / 90,377 字节，取回肉眼验过是真图，不是黑屏）；`uiautomator dump` 与 `--windows` 在桌面、设置首页、蓝牙、显示、声音、日期与时间六个页面全部成功（8,378–36,314 字节，`--windows` 那份含 `com.android.settings` + `com.android.systemui` 两个窗口）。前一天同机同命令是 `ERROR: null root node returned by UiTestAutomationBridge` + screencap 0 字节 —— 说明这是 EMM 侧可动的策略，不是固件的永久限制。

唯一还失败的是 `android.settings.DEVICE_INFO_SETTINGS`（关于页），plain / `--windows` / `--compressed` 三种写法都返回 `ERROR: could not get idle state.`，失败签名和 M9200 完全一致：`dumpsys activity top` 里有两个 `android.widget.ProgressBar{... V.ED.V... ......ID 0,0-0,0}`（可见、零尺寸、无限动画）。`uiautomator` 命令没有跳过 idle 的参数（未知参数被当路径静默忽略），动画缩放归零在 M9200 上已实测无效。单次失败 dump 实测 12.1 s，我们的两轮 × 两变体 + 0.6 s 释放 ≈ **每帧多约 50 s**。

- 后果：只有 007/008 这两行（都指向关于页）在 PAX 机上跑不了，其余八行的观测+注入通道在 A960 上是齐的。
- ⚠️ 点这两行在 12-09 当时还会连带烧一发 `knowledge_post_action`（U8，约 18k）；**P11/P12 入库后这两个子操作默认已封**，现在点下去只烧这一行自己的 planner + judge（~4K–6K），代价是它一定判红。
- **决策（2026-12-09，用户定的）：不修，选"换设备/跳过这两行"。** 理由：① 影响面只有 2/10 行；② 非 PAX 的 Redmi 同一页能 dump，说明这是 PAX 固件的层级特征，不是通用缺陷；③ uiautomator2 兜底要往设备 push `/data/local/tmp/u2.jar` 并用 `app_process` 起常驻 server（本机装的 v3.5.0：`core.py:70`、`core.py:240`），输入文字那条路还要装 `app-uiautomator.apk`（`_input.py:71`），而那个 server 独占全局唯一的 UiAutomation 槽位、会把我们的 adb dump 直接 SIGKILL（`backend.py:145` 的 `_free_ui_automation()` 就是为它存在的）。用户原话："u2 不是不能上，但不是现在。"
- 另一条独立的坑：007 的期望值"型号"在 A960 的中文关于页上根本不出现（页面写的是"设备名称 A960"，"型号"可能在"设备详细信息"更下面，需滚动）。这属表迁就 ROM 措辞那一类，改期望值 0 token，不用等任何修复。
- 附带观察：关于页**首帧是空白的**（`am start` 后立刻截图只拿到水印），等内容渲染完再截才有全图。我们 `frame()` 的截图发生在 dump 尝试之后约 12 s，实测拿到的是有内容的图，所以像素兜底不会踩这个坑。
- **计时复核（2026-12-09，同机）**：单次 `uiautomator dump` 12.12 s（rc=0、stdout 空、不落文件，stderr `ERROR: could not get idle state.`），`AdbBackend.frame()` 端到端 **50.34 s**，`screencap` 1.02 s、`screen_size` 0.14 s、`current_activity` 0.39 s——50 s 全在 dump 轮次上。失败时前台已确认是 `com.android.settings/.Settings$MyDeviceInfoActivity` 且连续 25 s 稳定，所以永不 idle 与屏保无关。
- **一个会把人带偏的现象**：复位期间 monkey 挂住那一分多钟里屏幕会落进 PAX 屏保，此时 `mCurrentFocus` 是 `com.paxsz.screensaver/android.service.dreams.DreamActivity`，而 `topResumedActivity` 已经是 settings。我们 `backend.py:30-37` 的 `ACTIVITY_QUERIES` 把 `mCurrentFocus` 放在第一条，所以 `current_activity()` 在这种时刻会报屏保而不是真正的活动页——判断"有没有进到目标页"要看 `topResumedActivity`，别信这个返回值。
- **A960 逐行 0-token 预检（2026-12-09，直接调 `AdbBackend._dump_xml` + `_nodes`，不发模型请求）**：003 蓝牙 3.48s / 48 节点 / 命中『蓝牙』✓；006 声音 3.51s / 59 节点 / 命中『音量』✓（媒体音量、铃声音量…）；009 日期与时间 3.47s / 54 节点 / 命中『日期』✓（含"2026年12月9日"）；004/005 当时读到的还是上一行的蓝牙屏面（就是上面那个入口洞）。所以第一个 green 应该从 **003 或 006** 里挑，而不是继续点 007。
- 复测命令（只读，零 token）：`adb exec-out screencap -p > /tmp/x.png`、`adb shell uiautomator dump --windows /sdcard/p.xml`、`adb shell input keyevent 4` 前后对比 `dumpsys window | grep mCurrentFocus`、`adb shell dumpsys activity top | grep ProgressBar`。

#### AOSP-16 的 `input text` 打不了中文（2026-12-17 实测，009 那发 `failed` 的真因）

- 命令级复现（零 token，同机同 emulator）：`adb -s emulator-5554 shell input text "test"` → rc=0；`adb -s emulator-5554 shell input text "日期"` → **rc=255** + `java.lang.NullPointerException: Attempt to get length of null array at com.android.server.input.InputShellCommand.sendText(InputShellCommand.java:393)`。**这是 ROM 侧的实现洞**（AOSP-16 的 `input text` 只吃 ASCII），不是我们的 adb 写法，也不是上游缺陷。
- 归因有一半在我们自己：`backend.py:39` 的 `TEXT_SAFE` 白名单显式放行了 `一-鿿`（`\u4e00-\u9fff`），`backend.py:18` 的 `CAPABILITIES` 又对规划器声明了 `type`，所以**规划器选打字步骤是合法的**，然后死在设备上。要么从能力声明里摘掉 `type`（规划器就不会走这条路），要么换成能写中文的通道（`am broadcast` / IME / uiautomator2）——两条都是改动执行语义，不是今天该顺手做的。
- 失败形状（run `run_20261217_165351_090805_2bc46040`，009 导航行，emulator-5554）：`DeviceError` 是硬中止 → `steps_completed=0`、`decision_trace.jsonl` 与 `llm_transcript.jsonl` 都是 **0 字节**、`runner_history.json` 空数组、`observation/frames` 空目录、**`pointcheck_local_report.json` 根本没写**（我们的 sidecar 在收尾才落盘）。judge 只剩 `supporting_evidence_ids:["execution"]` 一条证据，出 `verdict=failed`，`result.json` 和 `judge_result.json` 的 `token_usage` 均为 null。也就是说这一行既没拿到结论，也没留下可复盘的规划内容——想追规划质量得靠重放，光看 run 目录看不到它选了打字。
- **决策（2026-12-17，用户定的）：先不修，等换 uiautomator2 输入通道再测打字类行**（对应任务 #24）。在那之前，表里凡是"必须输入中文才能到目标页"的行都属于跑不了，不要靠改期望值绕过去——009 的期望值本身没问题，它输在怎么走。

