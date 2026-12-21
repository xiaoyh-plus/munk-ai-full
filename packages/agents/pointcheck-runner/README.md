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
munk serve --port 16888                         # 官方入口，我们的东西靠 entry point + 配置挂上去（P18–P21）
curl -s -X POST http://127.0.0.1:16888/v1/run/case -H 'Content-Type: application/json' \
  -d '{"app_id":"android-settings","plan_id":"<A2 打印的>","case_id":"004","package":"com.android.settings"}'
```

两个只有 Mac 才有的差别：① profile 根是 `~/Library/Application Support/MunkAI/`（config、plans、runs 都在那，不在仓库里）；
② `munk serve` 除了往终端写，还把日志落到 `<profile>/logs/serve.log`（`adapters/cli/serve_command.py:89`）；
本机实测把 stdout 重定向到文件时启动那几行是块缓冲的、看不到，判活请用 `/v1/devices` 返 200。
adb 不设环境变量、也不建软链：上游开发态布局找的是 `android-adb/macos/platform-tools/adb`（`src/munk/runtime_distribution/resolver.py:154-161`），
本机由 `scripts/fetch_runtime_assets.py` 装出这一份（上游钉的 37.0.0，**默认先走国内镜像、官方源只做兜底**，见下面"adb 是每台机器准备一次"）；**`setup.sh` / `setup.ps1` 装完包会自动跑它**。
`MUNK_ADB_PATH` 不是兜底而是风险：上游那条查找**先读变量再读布局**，设了它取到位的钉版就轮不到，所以口径是"别设，设过就 unset"。
不给 adb 时 `/v1/devices` 里 android 会落在 `discovery_failures`（P9 之后不会再把整片列表打死）；
上游那条查找**不回退 PATH**，所以我们的执行链（走 PATH 上的 `adb`）不受这条影响——详见下面"adb 是每台机器准备一次"。

### 交接五条（换电脑 / 新会话接手时，先读这段）

1. **现状一句话**：**同一张表里已有 3 行端到端拿到 `passed`（004 亮度 / 005 深色 / 006 媒体音量），外加 1 行按规则该留给人的 `inconclusive`（010 排版错位）**，
   设备是本机 Android 16 模拟器 `emulator-5554`（2026-12-17，judge `tool_budget: 0`，单行 judge 3.9K–4.1K token、整发 22–25 s）。
   执行链整体住在仓库 `packages/agents/pointcheck-runner/`。
   已知的跑不了的两档：**007/008**（关于页永不 idle，12-09 定为"跳过/换设备"）；**009**（AOSP-16 的 `input text` 打不进中文，见 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"）。
   web-ui 侧：**Run Plan 已修并真跑通（P15）**——上游 `plan_execution_service.py:123/134/156` 三处进度漏了必填的 `phase`，补上后
   12-17 先做空 plan 的 0-token 端到端验通（`op_20261217104246_284b6635`），12-18 又用真表子集跑了第一发整表
   （`op_20261218051341_5ae2fdda`：5 行全执行，3 passed / 2 inconclusive / 0 failed，**22,191 token、12 次请求、3 分 42 秒**）。
   Run Case 由 P9 接口侧根治能点；单行入口 `POST /v1/run/case`（A4）仍然保留，用来定位单行问题。
2. **读的三份，按顺序**：本节（三条路和全部命令）→ 同目录 `ENVIRONMENT.md` 的"换机器时的已知约束"和"换机器后能不能接着做"
   → 仓库根 `LOCAL_PATCHES.md`（P1–P21 补丁、U1–U10 缺陷，每条带 file:line 证据；P22 当天撤销，记录仍在）。
   **别把某台机器"已经装好了"当前提**，一切以 `check_env.ps1`（macOS/Linux 用 `check_env.sh`）的自检结果为准。
3. **不在仓里、必须问人的三样**：① 模型通道（实测可用的是 `qwen3-vl-plus`，走 OpenAI 兼容地址、
   以 `/compatible-mode/v1` 结尾；具体 host 和 key 属于账号，不进仓也不进日志）；② 新机器要把自己的公钥
   重新加到 GitHub 才推得动；③ Munk profile 根的 `config/config.yaml`（Windows `%LOCALAPPDATA%\MunkAI\`、
   macOS `~/Library/Application Support/MunkAI/`）里那几行运行期配置：`local.runner_runtime.runtime_name: pointcheck`
   （不写就撞 P18 的 runtime 冲突）、`local.post_run.*: false`（成本开关）、`local.recording_bridge.autostart: false`（P20）、
   外加 `local.agents.judge.tool_budget: 0` —— 这条是**为省额度设的，不是选定的默认值**，正式用要回上游的 2；
   12-17 的实测代价是"judge 不再补读屏"，短行未见质量损失，复杂行仍未测（P7）。
   **录屏不靠配置键找 node**：`pnpm`/`node` 只按**起 serve 那个进程**的 PATH 找（P14/P20；为它加过配置键的 P22 已撤销），
   所以用录屏的机器要把 node 目录写进 `~/.zshenv`（zsh 的非交互 shell 读不到 `~/.zshrc`），或者从已经能看到 node 的终端里起 serve。
   **这份配置不在仓里，新机器上空有代码也起不来**；`android-adb/<os>/platform-tools`（找 adb）、
   `packages/shared/perception-sdk-full/.../detect/detect.onnx`（perception engine 构造期要，缺了 run 死在 context prepare 报 `NO_SUCHFILE`）、
   `apps/web-ui/dist`、`sidecars/*/node_modules`（页面与录屏）同样要各机器自己建一次——前两份 `setup` 会自动取，取没取齐用
   `fetch_runtime_assets.py --check` 问它（`check_env` 的那条"运行期产物"就是它的输出）。
4. **他定过、不要自己改主意的规矩**：**用法是"一张表跑完看报告"（2026-12-17 明确）**，但第一次整表跑要先用可跑子集，且知道行数直接乘额度；落点是 WLAN 屏的行不走公网通道；
   判定严格按表里原文，对不上先改那一行而不是改代码；最终结论归 Munk 的 judge，**但本地断言的文字会进 judge 的 prompt，所以它的措辞必须自洽**（见顶部判定归属）；
   **不许为了省 token 做降级或多余操作**；任何上游改动都要登记进 `LOCAL_PATCHES.md`（原因 + 影响面）；
   能用离线回归（Route C）验掉的事，不要花钱发模型请求。
5. **还悬着的决定，摆给他选，别替他定**：
   - 整表跑法下报告缺的那几样要不要补（见 `LOCAL_PATCHES.md` 的 U10）：每行 `budget`（不设就走 config 的 30 步上限，成本没封顶）、
     `is_core_case`（现在全 false → 报告写"No core cases were marked"，但这条**不用改代码**：跑 plan 前上游会用 `<assets_root>/apps/<app>/core_cases.yaml` 覆盖它，
     只是那个文件是双向的，没列进去的行会被强制降级为非核心）、plan 级 `acceptance_criteria` + 每行 `acceptance_criteria_indices`
     （覆盖率那一节；这两个键**走 `/v1/plans:import` 传不进去**，`import_service.py:53-94` 是字段白名单，要么改上游要么直接 `PlanStore.save`）。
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
# setup 装完包会自动取两份运行期产物（detect.onnx + 上游钉版 platform-tools），国内网络加 -IndexUrl 也行
powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\setup.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File packages\agents\pointcheck-runner\scripts\setup.ps1

# 装完却想单独重取/只量一下（--check 不联网、不写文件）
.\.venv\Scripts\python.exe packages\agents\pointcheck-runner\scripts\fetch_runtime_assets.py --check
.\.venv\Scripts\python.exe packages\agents\pointcheck-runner\scripts\fetch_runtime_assets.py --only adb

# 浏览器那条路的页面是静态产物，且 dist 被上游 gitignore 了，所以要自己建一次
# 跳过这步不报错，只是 http://127.0.0.1:16888/ 返回 503 的 JSON（需要 Node ≥ 20）
# 点检用不到的菜单（P16）写死在 apps/web-ui/src/shared/lib/uiProfile.ts 里，构建不用再带任何变量
cd apps\web-ui ; npm install ; npm run build-only ; cd ..\..
```

分级前置条件与换机器已知约束在 [`ENVIRONMENT.md`](ENVIRONMENT.md)。

### A. 主路径：走 Munk 自己的 web-ui（交付要演示的就是这条）

```powershell
# A1. 起 Munk 的 Local API + web-ui。我们的东西全靠 entry point + 配置挂上去，起服务不再需要第二个入口
$env:PYTHONIOENCODING = "utf-8"
munk serve --port 16888
```

**adb 与 `detect.onnx` 是每台机器准备一次的运行期产物，不在配置里，也不靠环境变量**（下面这段就是那"一次"的内容）：
Munk 自己的设备发现走 `resolve_runtime_layout().adb_path`，开发态布局下它指向仓库内 `android-adb/<os>/platform-tools/adb`，
而 `_resolved_adb_path`（`src/munk/runtime_distribution/resolver.py:163-167`）**不回退 PATH**——所以"把 platform-tools 挂上 PATH"
只喂到我们的执行链（`pointcheck/backend.py:68` 默认调 `adb`），喂不到它的设备列表。
`MUNK_ADB_PATH` 是上游自己进程内的交接位（`munk/paths.py:48-52` 的 `export_adb_env()` 写、`munk_device_android/discovery.py:96-101` 读，
`adapters/shared/device_queries.py:35/50` 每次列设备前都会先写它，上游测试也钉着），**不是留给人手设的入口**，更不是我们加的——所以没有"删掉"这一说。
但要清楚它的优先级：那条查找**先读变量、后读布局**，所以手设一次"先用本机 adb"之后，取到位的钉版就永远轮不到，页面列出的还是 SDK 那份。
**口径是别设它；设过就 `unset`（Windows 删用户级变量），让 `setup` 取到的那一份生效**——取件成功不等于生效，`fetch_runtime_assets.py` 两种情况都会念出来。

取件用我们包里的一个入口。**adb 的源顺序写死在脚本里：先国内镜像，取不成才兜官方源**——`dl.google.com` 在国内是"慢但不失败"，上游那条 curl 又没有任何时限，把官方源当第一源等于让 setup 等一小时；正确性跟顺序无关（照旧由上游校 sha256 与 `Pkg.Revision`，镜像钉漂了直接拒用）。模型那份仍只有上游一个源。

```bash
.venv/bin/python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py            # setup 装完包会自动跑这一条
.venv/bin/python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py --check    # 只量现状，不联网、不写文件
.venv/bin/python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py --mirror   # 只走镜像，连兜底那一发官方源也不发
```

`--mirror` 读的是 `config/android-platform-tools-cn.json`（默认第一源就是它）：腾讯镜像的 `platform-tools_r37.0.0-{darwin,linux,win}.zip`，
**只换 URL，version 与 sha256 必须继续和 `config/build/runtime-version.json` 一模一样**（取件前会比对，钉漂了直接拒用并让你把镜像文件改成一致）。
adb 那份走的是上游自己的下载逻辑：`scripts/bootstrap_standalone_dev.py:186` 和发布包 assembly `scripts/runtime_release/assembly.py:277`
调的同一个 `install_android_platform_tools`，**起服务时不会下载**——`munk doctor --fix` 也只报 `adb missing`，不补。
上游那个独立脚本 `scripts/device/download_android_platform_tools.py` 也能用，但**两个参数不能省**（`--version-config` / `--destination-root`）：
它的 `ROOT_DIR = parents[1]` 从 `scripts/device/` 算出来是 `<repo>/scripts`，默认路径全指错（详见 `LOCAL_PATCHES.md` 运行期依赖第 7 条）；取件脚本已经把这两个参数带好了。
**不要用软链**：那是机器本地的产物，换台机器（尤其 Windows）就得重来，还顺带把上游钉的版本（37.0.0）换成了本机 SDK 那份。
两个源都不通时的正解也不是设变量：把 `platform-tools_r<版本>-<系统>.zip` 放进 `<repo>/android-adb/downloads/`（文件名照上游钉的 URL 末段）再跑一次本脚本——
上游会先按钉的 sha256 校验这个归档、再读解压后 `source.properties` 的 `Pkg.Revision`，所以塞进去的东西对不上就装不出来。
一处都不给时 android 那条会进 `/v1/devices` 的 `data.discovery_failures`（Windows 上是 `[WinError 2]`；P9 之后不再连坐整片列表）。

**起服务这一侧现在没有我们的脚本了**（launcher 已删，见 `LOCAL_PATCHES.md` 的 P18–P21）。挂上去的五件事各有各的位置：

| 事 | 现在在哪 |
|---|---|
| 我们的执行器被看见 | `packages/agents/pointcheck-runner/pyproject.toml` 里登记的 `munk.runner.runtimes` entry point（包必须 editable 装进 `.venv`，改过 pyproject 要重装一次才刷新元数据） |
| 选哪个执行器 | profile 配置 `local.runner_runtime.runtime_name: pointcheck`（P18）。两个 runtime 并存又不写这条，上游自己抛 `RunnerRuntimeConflictError` |
| 两条 post-run 子操作的成本开关 | profile 配置 `local.post_run.knowledge_post_action` / `optimize_case`（P19） |
| 点检表导入、一句话生成表、配置生效自检三条路由 | `munk.local_api.routers` entry point，由 `create_local_api_app()` 扫描挂载（P21） |
| 录屏 sidecar 起不起、node/pnpm 上哪找 | profile 配置 `local.recording_bridge.autostart`（P20）+ `_build_command` 的 npm 兜底（P14/P20）；node/pnpm **只按起 serve 那个进程的 PATH 找**，我们为它加过 env 和配置键，2026-12-18 又撤了（P22 撤销记录）；`munk serve --disable-recording-bridge` 是 autostart 那条的命令行形态 |

**这几条配置不是都要重启**：`runner_runtime` / `post_run` / `agents.judge.tool_budget` 是每次运行现读的（上游 `MachineCommandService._require_resolved_config` 每个操作都重新解析一遍配置文件，`load_config_context` 没有缓存），改了下一行就生效；只有 `recording_bridge.autostart` 在起服务那一刻读一次（`serve_command.py:115`）；改上游的 Python 源码同理，必须重启。**不用背这张表**——`GET /v1/pointcheck/readiness?fmt=text` 会逐项告诉你生效值和它是哪一类。挂载没生效时终端不会给你任何提示，用这几条判活：
`GET /v1/devices` 返 200、`GET` 打开页面能看到设备、`GET /v1/pointcheck/readiness` 返 JSON（返 HTML 就是路由没挂上，被 UI catch-all 吞了）、跑一次
`python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py`（2026-12-21 实跑 108 项 PASS、0 failure、8 条 INFO 只描述本机，一个 token 都不发）。

想整份退回官方执行器做对照，把配置那行改成 `runtime_name: local` 再重启。想省掉我们规划那一发，
起服务之前 `$env:MUNK_POINTCHECK_PROVIDER = "script"`（这条仍是环境变量，我们的 provider 代码读它）。

**成本开关现在是配置，不是启动横幅**（`~/Library/Application Support/MunkAI/config/config.yaml`，Windows 在 `%LOCALAPPDATA%\MunkAI\`）：

```yaml
local:
  runner_runtime:
    runtime_name: pointcheck
  agents:
    judge:
      tool_budget: 0          # P7，为省额度设的，正式用要回上游的 2
  post_run:
    knowledge_post_action: false   # P19
    optimize_case: false           # P19
  recording_bridge:
    autostart: false               # P20：不让可选 sidecar 没就绪时打死 serve
```

- `knowledge_post_action: true` 开回"失败行自动长知识卡片"。**开之前**要先补 `nomic-embed-text-v1.5`
  （91 MB，见 `LOCAL_PATCHES.md` 的"运行期依赖"），否则它会烧完一轮 token 再报缺模型（U8）。
- `optimize_case: true` 开回"judge 认为该优化时自动追一条 `optimize_case`"。子进程和 API 看同一棵数据树是官方入口
  本来做的事（`munk serve` 会设 `MUNK_HOME`，P12 的 U9 因此不再需要我们补），开回来子进程找得到 plan，
  也就是**真会按每条失败行烧一发请求**。
- 什么都不写 = 上游行为（两条子操作都开、serve 启动就拉录屏 sidecar）。
- 官方入口和以前那个 launcher 有两处行为差别：**MCP 默认开着**（不要就 `munk serve --disable-mcp`），
  以及 `MUNK_NODE_BIN` 不再由我们的脚本注入——**代码里现在没有任何地方读它**，录屏起桥只按 `shutil_which("pnpm")` / `shutil_which("node")`
  在**起 serve 那个进程的 PATH** 上找（P22 加过 env→配置→PATH 三层查找，2026-12-18 撤销）。本机 Node 是手工装的独立副本，
  `.zshrc` 只覆盖交互式 shell，所以要把它写进 `~/.zshenv`（实测非交互的 `zsh -c` 读 `.zshenv`、不读 `.zshrc`）：
  `export PATH="$HOME/.local/share/node/v22.23.5/bin:$PATH"`，**然后重启 serve**——PATH 是进程起时定死的。
  没配上时点录屏报 503，原文就写着"node 和 pnpm 只按起 serve 那个进程的 PATH 查找"，页面看得见、不用改前端。

换机器后想知道"这个 shell 里的 node 能不能真的把桥起来"，不用点页面也不用跑 case（0 token、不碰设备，跑完自己收掉进程）。
**在打算用来起 serve 的那个 shell 里跑**——它验的就是这个 shell 传给子进程的那份 PATH：

```bash
.venv/bin/python -c "
from pathlib import Path
from munk.services.recording.bridge_manager import RecordingBridgeManager
m = RecordingBridgeManager(project_root=Path('.').resolve()); m.ensure_running()
print('healthz', m.is_healthy(), m.base_url); m.shutdown()"
```

设备页可以选"全部"了：`src/munk/adapters/shared/device_queries.py` 的无 platform 分支原来会被单个坏掉的
发现工厂连坐（本机没有 iOS 工具链 → 整片 `device_discovery_failed` 500），现已按工厂做故障隔离，失败的平台
落在响应的 `data.discovery_failures` 里（P9）。**改完上游源码要重启服务才生效**。设备页会把这个字段念出来
（P10：`useDeviceDiscoveryQuery` + 工具栏下方一条提示），其它页面的下拉框仍然不解释"为什么少了一个平台"。

```powershell
# A2. 另开一个终端，把一张点检表推成它的 plan（表没有就先用模板；`--csv` 也吃 `.xlsx`）
python packages/agents/pointcheck-runner/scripts/import_table_to_plan.py `
  --csv packages/agents/pointcheck-runner/tables/settings.csv `
  --app-id android-settings --package com.android.settings --create-app
```

打印里的 plan id 形如 `plan_20261206190221_5a683478`。**这条路的表、plan、run 产物都落在
Munk 自己的 profile 根下（Windows `%LOCALAPPDATA%\MunkAI\`、macOS `~/Library/Application Support/MunkAI/`），不在仓库里**，
仓库 `.munk/pointcheck/` 只有我们这边的日志和截图。

**App 已经建好之后不必再开终端**：页面 `测试` → 「创建测试计划」→「导入」，文件框直接选 `.xlsx` 或 `.csv`（P17，
后端是 `POST /v1/pointcheck/plans:import-table`，由 `munk.local_api.routers` entry point 挂载，**改了这条要重启 serve**）。
同一个组还挂了 `GET /v1/pointcheck/readiness`（`?fmt=text` 直接读）：**它报的是这个服务进程实际读到的生效值**——
`runner_runtime.runtime_name`、两条 `post_run.*`、`agents.judge.tool_budget` 每次运行现读，`recording_bridge.autostart`
只在起服务时读一次（所以要重启），另附一条"16900 上现在到底有没有人在监听"的观察值。判据全在
`src/pointcheck/readiness_api.py`，逐项调用上游运行期用的那批 resolver，`check_env` 只是去问它、不再自己解析 `config.yaml`。
xlsx 用零依赖自研读取（zip + ElementTree），**不装 openpyxl**；因此 Excel 把 `001` 存成数字时拿回来的是 `1`，日期样式不还原，
只读第一个 sheet，`.xls`（97-2003 二进制）不支持。表缺列、入口不合法、断言类型不认识、编号重复、尾部说明行这些不会静默——
弹窗会把 `warnings` 念完再让你进 plan；表头在前 10 行里都认不出来直接 422 `table_header_not_found`（这种表导进去一定是空壳 plan）；
编码不是 UTF-8/GBK 直接 422 告诉你选 `.xlsx` 或另存为 CSV UTF-8。`--create-app` 只有命令行有（`POST /v1/apps` 撞 U5 的 embedding 422）。

**没有表也可以只说一句话**：同一个弹窗切到「一句话生成」，写"点检一下 WLAN 页，能看到已保存的网络"这类两三行描述，
后端是 `POST /v1/pointcheck/plans:from-words`（`src/pointcheck/nl_table.py` + 同一个 import service，P21 那个组）。
它**只生成表**，不另起一条落库路径：模型按 `CANONICAL_HEADER` 的 11 格回数据行，表头由我们自己补，
交回来的行照走 `parse_rows` → `to_case` → 和文件导入**同一个** `PlanImportService.import_plan`，
所以警告、编号、入口合法性、断言类型这些判据完全一致，没有第二条真相。prompt 里带两份锚点：
canonical 表头 + 仓里现成的表（`tables/settings.csv` 等，`reference_tables()` 取，每份最多 6 行），
并写死"「入口」只在需求里给过 Android 动作名或 包名/.Activity 时才填，**绝不自己编一个入口**"。
plan 就在这一次调用里建好；弹窗同时把生成的表原文和用量摊出来给你核对，有警告就停在弹窗里念完再让你跳转，
旁边一个「下载这张表」（带 BOM，Excel 直接开）——改完可以走导入那条路重导。
生成 0 行 422 `table_empty`、回的又不是表 422 `table_not_generated`、通道没配 422 `model_channel_unavailable`。
命令行同一条路：`python packages/agents/pointcheck-runner/scripts/gen_table_from_words.py "点检一下 WLAN 页，能看到已保存的网络" --out /tmp/t.csv`（`--show-prompt` 只看 prompt 不发请求）。
**这条路是要花额度的**（一次生成一发请求，行数多则按表长涨），所以想零成本先看形状就在起 serve 前设 `MUNK_POINTCHECK_PROVIDER=script`——
它会让这条路回放脚本而不是打模型，`warnings` 第一条「模型通道=脚本回放（…），本次不产生真实调用」会原样显示在弹窗里；
真通道时第一条则是「模型通道=\<来源\>（base_url / model）」，只有形状没有 key。

3. 浏览器开 `http://127.0.0.1:16888/`：先在设置页把模型通道填好（base_url / model / api_key，
   落 `~/Library/Application Support/MunkAI/config/config.yaml`，不进仓库）；然后选中这个 app 的 plan，点 **Run Plan** 整表跑。
   跑完看三处：结论（它的 judge 出的 `passed / failed / incomplete`）、证据面板（judge 引用的屏幕文字）、
   产物图集（截图必须落 `screenshots/raw` 才会出现在这里）。

   - **Run Plan 已可用（P15 修掉 U6，2026-12-17）**：基线上这个按钮约 95 ms 报 `phase: Field required`，
     现在 `plan_execution_service.py` 的三处进度上报都带上了 `phase`，Plan 页按钮和 `POST /v1/run/plan` 是同一条 service。
   - **Run Case**（用例详情页）按钮曾经永久置灰：那个页面用 `platform=all` 查设备，本机没有 iOS 工具链，接口整片 500，
     下拉框是空的。现在由接口侧按工厂隔离解决（P9）；页面侧曾改按当前 app 的平台查（P8），P9 验通后已回退。
   命令行 `POST /v1/run/case`（见下面 A4）仍是**单行调试**最可控的入口；整表用 Plan 页。
   **今天真正卡住真机 run 的不是按钮，是设备侧的注入/抓取策略**，对照表和复测命令在 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"。

   想先零成本确认链路通不通，建一个空 cases 列表是进不了 importer 的（`import_service.py:49` 拒绝空表），
   直接拿 `PlanStore.save` 写一个只有一行、且那行落点在已授权设备上的最小 plan，或者复用本机那个
   「U6 冒烟（空 plan）」资产（`plan_20261217104241_7bce92b3`，它绕过 importer 直接落盘，`total_cases=0`，
   实测 `succeeded` 且 `token_usage: null`）——**它只为验证按钮和产物目录，不代表真实跑表**。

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
这条走的是和 web-ui 完全同一个 service、同一套产物目录，适合单行复测。

```bash
# A5. 整表入口：POST /v1/run/plan（和 Plan 页那个 Run Plan 按钮同一个 service）
curl -sS -X POST http://127.0.0.1:16888/v1/run/plan \
  -H 'Content-Type: application/json' \
  -d '{"app_id":"android-settings","plan_id":"<A2 打印的 plan_id>","package":"com.android.settings"}'
```

字段见 `operation_routes.py:149` 与 `machine_requests.py:83`。它不是"把 N 次 run_case 拼起来"：
服务端 `RunOperationService.execute_plan` 顺序给每行建一个 `run_case` **子操作**，在同一进程里执行（`running/operation_service.py:112-190`），
父操作进度里带 `total_cases / completed_cases / current_case_id`（P15 之后 `phase` 才补齐）。
**代价按行数乘**：真整表实测（12-18，5 行一发）每行 3,913–6,042 token、**约 45 s 一行**，5 行合计 22,191 token / 12 次请求 / 3 分 42 秒；
`plan_execution.json` 顶层就带聚合 `token_usage`（`report.json` 不带）。
请求体另有 `fail_fast`（默认 `false`，所以某一行判红仍会继续跑下一行；设 `true` 会在第一条 `verdict=failed` 后停下，
`plan_execution_service.py:168`）。想中途止损只能取消父操作，而取消只在行与行之间被检查（`:131`）——当前那一行会跑完并烧掉它的 token。

**跑完在页面上看两行数，别只看一行**（P23，2026-12-21）：父操作详情页第一行是 `判定结论`——总结论（父记录自己的 `verification_verdict`）
加"通过 / 失败 / 待确认 / 未判定"四个桶；第二行是 `执行进度`——总 case 数 / 已完成 / 执行失败（排队中、运行中只在非零时出现），数的是流程走到哪。
**两者不等价**：一行"跑完了但判官说不符期望"在 `执行进度` 里只让 `已完成 +1`，`执行失败` 仍是 0，只有 `判定结论` 那行会红。
同一次整表实测：`已完成 8 / 执行失败 0` 与 `总结论 失败 / 5 通过 · 2 失败 · 1 待确认 · 0 未判定`。
**胶囊只挂一颗**：有判官结论的地方（详情页头部、运行记录列表、子 case 行）只显示 `判定 · 失败`，不再并排挂一颗"已成功"——
两颗同时亮会让人问"到底成没成"；没结论的（还在跑、已取消）才回落显示执行状态。口径抄的是上游单 case 摘要卡的 `RunSummaryPanel.summaryStatus`。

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
python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py   # 上游 P1–P23 还在不在 + 配置生效自检的判据 + 菜单收敛是否写死 + 判定分桶，108 项（0 failure，2026-12-21 实跑）
cd packages/agents/pointcheck-runner
python -m unittest discover -s tests -t tests        # 141 条
```

C 里的"模型调用 N 次"是脚本命中次数，不是真实请求，额度不动。
**2026-12-21 在这台 macOS 上三条都实跑过**：`demo` 六行出 `out/demo/report.html`、`verify_upstream_patches.py` 108 项 0 failure（8 条 INFO，那几条念的是本机状态）、`unittest` 141 条全绿（bash 版命令同 README 顶部那段，把 `powershell` 块换成 `source .venv/bin/activate`）。检查项是随补丁长出来的（12-17 那轮 33 项 / 74 条，之后 P18–P23、配置生效自检、点检表少一列、菜单写死、一句话生成表、取件判据各加一批），**别拿文档里的数当基线**——跑一次脚本自己报，`print` 的就是判据。

### 读结果时的四条边界

1. **整表是主用法**（2026-12-17 明确），代价按行数乘：一行 ~3.9K–4.1K token、多断言行 ~6K，judge 无条件跑。
   第一次跑整表要先用**能跑通的子集**——007/008 的"关于页"在模拟器上永不 idle、009 要往输入框打中文（AOSP-16 的 `input text` 不支持），
   这几行现在只会稳定飘红并把预算烧在已知阻塞上，明细在 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"。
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
| `table_plan.py` | 一行点检表 → Munk 的 case（`source_metadata` 带 entry / assert_type / fingerprint） |
| `nl_table.py` | 一两句话 → 表的数据行：只判形状（11 格、入口写法），语义仍交给 `table.parse_rows` |
| `table_import_api.py` | 页面上那两条路由：选表导入、一句话生成——共用同一个 import service，无第二套落库 |
| `readiness_api.py` | `GET /v1/pointcheck/readiness` 的判据：逐项问上游运行期用的同一个 resolver |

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
**2026-12-18 又在这一台机器上把整表入口跑通了**：`POST /v1/run/plan` 一发 5 行（003/004/005/006/010）→ `op_20261218051341_5ae2fdda` `succeeded`，
3 passed / 2 inconclusive / 0 failed，**22,191 token、12 次请求、3 分 42 秒（约 45 s 一行）**；五条子操作各自重建设备会话、各自落 5 张 `screenshots/raw`、
children 全为 0（P11/P12 在 plan 子 case 路径上同样封住）；010 那行这次跑在 `_fold` 修复之后，`local_reason` 写的是"模型判定 实际 仅提供文字列表……"而不是自相矛盾的"本地断言全部通过"。
003 判 `inconclusive` 是**表自己的语义不一致**：点检项写"能看到设备名"、预期结果只断言页面上有"蓝牙"两字，judge 直接指出两者不是一回事——按"对不上先改那一行"处理，改表不动代码。
**P16 的入口收敛 12-18 在浏览器里实测过，2026-12-21 上午改成写死**（一开始是 `VITE_MUNK_UI_ENTRIES=pointcheck` 的构建开关，后来按要求去掉开关、隐藏集直接写在 `apps/web-ui/src/shared/lib/uiProfile.ts`，因为 `dist` 不进仓、换一台不带这个变量构建的机器就又看到全量菜单——那台 Windows 机器上就是这么被读成"改动没提交"的）：侧边栏只剩 首页看板/设备/测试/运行记录/设置，首页快捷操作只剩两项，设备页卡片的「录屏」按钮与「创建测试计划」下拉里的「新建」都收掉，而 `http://127.0.0.1:16888/recording` 直达仍能打开录制工作台——**藏入口，没删功能**。写死后 `npx vitest run` = 172 passed / 2 failed（改的是上游 `AppShell.spec.ts` 三条、`HomePage.spec.ts` 两条入口断言的口径，那两条红在 HEAD 的独立 worktree 里同样失败，是基线既有问题）。这件事本身由 `check_ui_entry_profile_is_hardcoded()` 钉住：集合硬编码、`apps/web-ui` 全工程搜不到那个变量、四个 `isEntryPointShown` 调用点还在、两个上游用例的口径和隐藏集一致；`dist` 只报 INFO（它不进仓，一台新机器上根本没有；而"打包后搜不搜得到某个串"在 Vite 的 define 折叠下恒真，钉不住东西）。
**同日 P17：页面里直接选一张表就出 plan**（`tables/settings.csv` 那 10 行 → `plan_20261218073029_a3a7e51c`，落库文件里 `source_metadata` 带着 `entry/assert_type/assert_target`，010 那种主观行只有 `page/row_no/fingerprint`；导入后自动跳 plan 详情页）。
**同日补上 `.xlsx`（零依赖自研读取，没装 openpyxl）**：用 openpyxl 独立造一份真 OOXML（第 1 行合并大标题 + 第 2 行表头 + 单元格内换行 + 多余的「说明」sheet）从页面选进去 → `plan_20261218080645_3eb0c346`，10 条 case，弹窗原样回显"表头在第 2 行，之前 1 行按标题跳过"，读完警告才让跳转。
畸形表的兜底也在真路由上逐条打过（12 种表）：表头认不出来 → 422 `table_header_not_found`；尾部"备注：本表由测试组提供"、点检项空、编号重复、≥50 行 → 200 + 点名 `warnings`。改这轮之前这些表会静默导出空壳 plan。空表报 422 `table_not_readable`、UTF-16 表报 422 `table_encoding_unsupported` 都在真实服务上验过回话。离线套件当时 **112 条全绿**（P17 累计新增 29 条：xlsx 四类取值、稀疏列、坏 zip、带 DTD 的 part、第三方产出的表、六种畸形表兜底、路由三态），`npm run type-check` 退出码 0，`npx vitest run` = **172 passed / 2 failed**（还是那两条基线红灯，P17 自带的 3 条表用例在内）。
**少一列这一种是 12-18 夜里补的**：`tables/settings.csv` 的 010 行自己就少打了一个逗号，"提示"整格挪到了"期望值"，而期望值没配断言类型根本没人读（`Assertion` 只在断言类型合法时才建）——错得静默，所以解析器现在遇到"有期望值、无断言类型"的行会点名"该行可能比表头少一列、内容整体左移了一格"，表也补回 11 格。两条用例钉住改好的表导入零警告、少一格必须报。
**同日 21:38 第一次跑完整张 8 行表**（`plan_20261218085823_8389d0cb`，官方 serve，`op_20261218133834_a93edcf4`）：`run_plan` `succeeded`，8 条子 case = **5 passed（001/002/004/005/006）/ 2 failed（003、009）/ 1 inconclusive（010，设计如此）**，4 分 37 秒、约 31,362 token（逐行 3.0k–4.5k，009 那行死在输入通道所以没记账）。003 仍是那条语义不一致：点检项写"能看到设备名"、预期结果只断言页面上有"蓝牙"两字，judge 原话指出"属于弱校验，未覆盖核心业务需求"——按"对不上先改那一行"处理，改表不动代码。009 的 `judge_reason` 是 `adb 失败(255) ... InputShellCommand.sendText NullPointerException`，就是等 uiautomator2 输入通道那一件。**这张 `report.json` 里没有任何 token 字段**（`totals` 只有 case 计数），单价仍要逐行去 run 目录的 `result.json` 看——#26 那条残缺没修。
**2026-12-21 这两件事只在离线套件里成立（29 条新用例，套件 141 条全绿）**：一句话生成的形状与错误码（`MockProvider` / `ScriptedProvider` 走真路由）、取件脚本的判据（缺件 / 版本不符 / 被 `MUNK_ADB_PATH` 盖过 / 镜像钉漂移 / 默认源顺序是"镜像先、官方兜底"且推荐命令不带参数）。
**同日下午「一句话生成」补了运行侧与页面侧（仍然 0 模型调用）**：`npm run build-only` 重建后新 bundle 里有 `plans:from-words`；用 `MUNK_POINTCHECK_PROVIDER=script` 临时起一台 serve，`POST` 打到 422（缺 `app_id` / 多余字段被 `extra="forbid"` 拒）与 502 `model_call_failed`（message 里带着实读 `settings.csv` 的 prompt 开头），浏览器弹窗点「生成并导入」后原样回显这句——**验完把那台 serve 停了**（脚本通道会让真跑变成回放）。**没验的仍是一件事**：真模型写出来的表长什么样（要发额度，你自己点）。

未验证：`order_for_reuse` 那条接屏优化在真机上仍未验过（**而且它在整表跑法里不生效**——plan 的每条子操作各自起一台设备会话，
`running/operation_service.py:112-190` 建子操作时 `requires_device=False`、`services/running/runtime_host.py:121-132` 在每条子操作里重新 open，12-18 那发也确实是每行都从复位开始）；
换 App / 换 ROM 后文字定位是否照样够用；可逆写行的还原语义（分类定过，代码没有）；
需要打字的行（009 已实测死在 AOSP-16 的 `input text`，等 uiautomator2 输入通道）；
budget=2 下复杂行是否真能靠补读屏翻案；
**页面「一句话生成」的真模型那一发**（路由与弹窗已在脚本通道上点通，见上一条；换成 profile 里那条真通道后生成的表是否可用、行数与 token 多少，仍未验——这是要花钱的，由你点）；
**Windows 侧的 `setup.ps1` / `check_env.ps1` / `fetch_runtime_assets.py`**（本机没有 PowerShell，这三份只做过静态检查，取件与镜像链路未在 Windows 上跑过）。
