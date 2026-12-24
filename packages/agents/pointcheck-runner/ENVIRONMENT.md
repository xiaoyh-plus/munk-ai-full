# 运行环境前置条件

**这一份只回答一个问题：换一台机器，什么在仓里、什么必须在这台机器上重建。**
与具体是哪台电脑无关；分步实验流程在包内 `README.md`，上游补丁与缺陷登记在仓库根 `LOCAL_PATCHES.md`。

## 一条命令

```bash
# 仓库根执行（Windows 把 / 换成 \，其余逐字相同）
uv run --project . python scripts/bootstrap_standalone_dev.py
```

它是上游自己那份 dev bootstrap，一次做完：取 PBS python 建 `dist/runtime-dev` → `uv lock --check` + `uv export --locked` 装依赖 →
editable 装上全部本地 munk 包（含本包，runner entry point 就是这么被登记的）→ 生成 openapi 契约 → 取 `detect.onnx` 与钉版 platform-tools →
按镜像下 bundled node 并用它的 corepack 备好 pnpm → 装并建两个 sidecar 与页面 → 写 `dist/runtime-dev/bin/munk`。
**慢的是那两份模型归档，不是卡住**；重跑按指纹增量，`--force` 从头来。改过任何 `pyproject.toml` 先跑 `uv run --project . python scripts/update_uv_locks.py`——
bootstrap 里 `uv lock --check` 是硬门禁，lock 不一致环境就建不下去。

本包不带平行的安装入口，也不带只读自检脚本。"这台机器缺什么"由链路自己说（缺 uv 直接抛 `missing 'uv' executable`，缺产物就重新取）；
"配置读到了没有"由起着的进程说（见下面 readiness）。

## 前置条件

| 项 | 级别 | 要求 | 缺失后果 |
|---|---|---|---|
| uv | 必需 | PATH 上能跑 `uv --version`，不校验版本 | **Python 侧唯一的依赖解析器**，链路不替你去下。补一句 `python3 -m pip install --user uv`（Windows 用 `python -m pip`） |
| 机器上的 Python | 条件必需 | 能跑、带 pip 就行，**版本不参与判定** | 只剩一件职责：装 uv。wheel 是 `py3-none` 的，不挑解释器；bootstrap 用的解释器由 `uv run --project .` 给，运行环境用的是它下的 PBS 3.10.20，都不读系统 python 版本 |
| 磁盘 / PyPI | 必需 | 目标分区 ≥ 3 GB；直连或镜像 | opencv / onnxruntime / pydantic-ai 装不下 |
| munk 源码 | 必需 | 基线 v0.34.1 全量历史（**别 `--depth 1`**） | `munk-*` 在 PyPI 上不存在，只能从源码可编辑安装；浅克隆往新仓推会被拒（`remote unpack failed: index-pack failed`），已浅了就 `git fetch --unshallow <上游地址>` |
| LLM 端点 + 配置 | 必需 | OpenAI 兼容端点可达；profile 的 `config.yaml` 有 base_url / model / api_key | 规划、执行、判定全部不可用 |
| adb + 已授权设备 | 条件必需 | bootstrap 取到仓库内 `android-adb/<os>/platform-tools/`；手机开 USB 调试并授权（`emulator-5554` 出现即已授权） | 执行链只有真机这一条路，缺它整条跑不了（单测不需要设备）。**Munk 的设备列表只认仓库内那一份 adb 且不回退 PATH**，缺件时 android 落在 `/v1/devices` 的 `data.discovery_failures`。取法、源顺序、为什么别设 `MUNK_ADB_PATH`，判据在 `LOCAL_PATCHES.md` "运行期依赖"第 4 条 |
| `detect.onnx` | 条件必需 | 77 MB，perception 包内 `resources/models/detect/`（gitignore），bootstrap 自动取 | perception engine **构造期**就要它：缺了 run 死在 context prepare（`[ONNXRuntimeError] 3 NO_SUCHFILE`），而那时规划那一发可能已经烧过 token |
| 知识 embed 模型 `nomic-embed-text-v1.5` | 建 App / 用知识召回才要 | `runtime-version.json` 的 `knowledge_embed_model`，上游 bootstrap 的 `prepare_workspace_external_assets()` 取并验 sha256，落 knowledge-runtime-local 包内 `resources/models/`（gitignore） | 缺了 `POST /v1/apps` 报 422（`build_service.py:153-159` 的 `knowledge embedding model directory not found`），知识卡片读侧也走同一个模型；点检判定本身不用它 |
| Node / npm / pnpm | 不需要装 | — | Node 侧只有一条 pnpm 路，pnpm 来自链路自己下的那颗 bundled node，registry 同样镜像先、官方兜。缺页面只影响浏览器里的报告页：路由返回 503，API 与判定不受影响 |
| iOS / Xcode | 不需要 | — | 只做 Android 点检 |

在不在位直接 `ls android-adb/<os>/platform-tools/adb` 和那份 `detect.onnx`——**别在 shell 里重算版本与 sha256**，判据归上游 bootstrap，第二处再算就是第二份真相。
要查的是"布局装好了却被 `MUNK_ADB_PATH` 盖过"：它读的是起 serve 那个进程的环境，怀疑就 `ps eww $(pgrep -f "munk.*serve")`。

## 装完还要手填一次的（不进仓）

profile 根：Windows `%LOCALAPPDATA%\MunkAI\`、macOS `~/Library/Application Support/MunkAI/`，文件 `config/config.yaml`：

```yaml
local:
  runner_runtime:
    runtime_name: pointcheck          # 少了这条，每行都撞 runtime 冲突（P8）
  agents:
    judge:
      tool_budget: 0                  # P2，为省额度设的，正式用要回上游的 2
  post_run:
    knowledge_post_action: false      # P9，关的是每条失败行多烧的那一发 LLM 和它写出的不可信卡片
    optimize_case: false              # P9
```

加模型通道那几行（base_url / model / api_key，属账号，不进仓也不进日志）。

**别靠眼看核对**：起服务后开一次 `curl "http://127.0.0.1:16888/v1/pointcheck/readiness?fmt=text"`。
判据长在 `src/pointcheck/readiness_api.py`，逐项调用上游运行期用的同一批 resolver，所以"自检绿"和"跑起来真生效"是同一件事；
再写一个只读客户端去 grep 这份文本，等于把同一套判据抄成第二份。它报五项：前四项（`runner_runtime.runtime_name`、
两条 `post_run.*`、`agents.judge.tool_budget`）**每次运行现读，改完不用重启**；最后一项看这个进程扫不扫得到 `pointcheck` 的 runner entry point
（editable 装没做成，红在这里）。服务没起时这条问不到——它问的是进程，不是文件。
认输出先认抬头那行 `# 点检配置自检…`：路由没挂上时 `/v1/...` 会被 UI 的 catch-all 兜成 200 HTML，只数 `[FAIL]` 会把"没挂上"读成"全部生效"。

## 换机器时的已知约束

- **源码获取**：国内直连 `git clone` 会中断，用 `https://ghfast.top/` 前缀。
- **换基线时核对哪些补丁**：`git diff v0.34.1 -- <路径>` 逐条量，判据都在 `LOCAL_PATCHES.md`。优先看 P15（起桥用链路自己下的那颗 node/pnpm——上游若自己改成这个做法就撤掉我们的 dev 分支）、
  P3/P4/P5（接口、页面、进度上报的三处根治）、P8/P9/P2（三个配置键）。**台账里那三条从未落地的登记不在 diff 里**，它们是"未改的上游事实"，不需要在新基线上"重新打"。
- **许可证**：`License.txt` 为 Apache-2.0；`pyproject.toml` 里的 AGPLv3 classifier 是上游元数据笔误，不构成许可障碍。
- **控制台编码**：Windows 默认 GBK，脚本内已强制 UTF-8；手工跑 CLI 出现编码报错时设 `PYTHONIOENCODING=utf-8`。
- **执行设备**：这台 macOS 上唯一端到端跑通过的执行面是本机 **Android 16 模拟器**（`emulator-5554`，`persist.sys.locale=zh-Hans-CN`）；
  PAX A960 的观测/注入通道是 EMM 侧可动的策略，M9200 直接拒注入。换机器后先做三件零 token 的事：`adb devices`、
  `adb exec-out screencap -p > /tmp/x.png`、`uv run --project . python packages/agents/pointcheck-runner/scripts/check_reset.py --package <被测包名> --serial <那台>`（起真句柄、抓每一屏、打印落在哪个 activity）。
- **中文打字走上游设备句柄的自动化输入法**（P16）：`adb shell input text` 在 AOSP-16 上打不进中文（rc=255，`InputShellCommand.sendText:393` NPE），
  现在 `type_text` 不调那条命令；模拟器实测中文写入成功、打完 IME 还原。**未验**：真机上走完整 runner 的打字行。细节在 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"。
- **模拟器要切成简体中文**：默认 en-US 时屏面是 `Wi‑Fi`（中间 U+2011）、`Media volume`，表里的中文断言一条都不命中。
- **公司 LLM 网关**：若要求自定义签名头，先试配置里的 `extra_headers`；仅当签名值是静态串时可用，HMAC/时间戳类签名需要上游支持。
- 本包脚本认仓库根靠 `scripts/_bootstrap.py`：从脚本位置往上找同时有 `src/munk` 与 `packages` 的目录，找不到就抛。

## 不在仓里、新机器要重建的

| 东西 | 来源 |
|---|---|
| Python 环境、`dist/runtime-dev`、启动器 | 跑一次 bootstrap |
| `apps/web-ui` 的 `node_modules` 与 `dist`（gitignore） | bootstrap 装并建（根 `pnpm install --frozen-lockfile` → 契约翻成 TS 类型 → `build`）。只想重出页面就重跑 bootstrap，**不带任何构建变量**：菜单收敛写死在 `apps/web-ui/src/shared/lib/uiProfile.ts`（P6） |
| 录屏 sidecar 的 `node_modules`、`dist/app.js`、`fetch-scrcpy-server/server.bin` | bootstrap 一起装建，用的 pnpm 来自链路自己下的那颗 node。**起桥不需要你配 node**：启动器 export `MUNK_RUNTIME_ROOT` → distribution 布局直接用 runtime 里那颗 bundled node 跑 `standalone_bootstrap.js`；开发布局也先认链路下的那颗 `bin/pnpm`（P15）。两条都不看宿主 PATH |
| 两份运行期产物（adb、`detect.onnx`） | bootstrap 自动取，源顺序写死"镜像先、官方兜"，**不用带参数**；都不通时把归档丢进 `dist/runtime-build/downloads/` 再跑一次 |
| profile 的 `config.yaml`（模型通道 + 上面那四个 key） | 手填一次 |
| A2 导入出来的 plan | 重跑 A2 或页面「导入」，会得到**新的 plan_id** |
| 历史 run 与产物（`<profile>/runs/*`） | 只能当留档，新机器不复现 |
| Route B 用的 `<repo>/.munk/assets/plans/android-settings/smoke.json` | gitignore，要么按 `fixtures/munk_smoke/` 重建，要么走 Route A |
| 设备授权（`unauthorized` → 手机上点允许） | 新机器 adb 是新客户端，必须重新授权 |

顺序（**半小时级，别当十分钟**：慢的是 PBS python、node、torch/onnxruntime 与两份模型归档，是网速不是卡住）：
clone（别加 `--depth 1`）→ `checkout pointcheck-local` → 确认 `uv --version` →
`uv run --project . python scripts/bootstrap_standalone_dev.py` → 填 `config.yaml` →
**起服务只用 bootstrap 写的那份启动器** `dist/runtime-dev/bin/munk serve --port 16888`（Windows `dist\runtime-dev\bin\munk.cmd`；新开终端里 `command -v munk` 找不到，路径要写全）→
**开一次 readiness** → 先跑一遍单测确认代码是好的（`uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q`，不接手机）→ A2 导入记下新 plan_id → A4 单行 POST。
