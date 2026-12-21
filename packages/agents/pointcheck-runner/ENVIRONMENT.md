# 运行环境前置条件

点检工具链 = munk 源码（基线 v0.34.1）+ 本项目脚本。下表描述"能跑起来需要一台什么样的机器"，与具体是哪台电脑无关。
换电脑时：拷源码 → 跑 `check_env` → 跑 `setup`（它 editable 装上全部本地 munk 包，含我们自己的那份，entry point 就是这么被登记的；**装完还会自动取两份运行期产物——`detect.onnx` 与上游钉版 platform-tools**，缺一样就非零退出；只改过 `pyproject.toml` 的话重装这一个包即可：`pip install -e packages/agents/pointcheck-runner --no-deps`）→ `npm run build-only`（`apps/web-ui`，要浏览器页面的话；不带任何构建变量，菜单收敛在源码里）→ 填 profile 的 `config.yaml` → `munk serve --port 16888`。虚拟环境不可跨机器复制，必须重建。分步实验流程见包内 `README.md` 的"现在怎么实验这套系统"。

## 前置条件

| 项 | 级别 | 要求 | 缺失后果 |
|---|---|---|---|
| Python | 必需 | 3.10–3.12，带 pip 与 venv | 无法启动。上游以 3.10.20 构建发布，≥3.13 不在其测试矩阵内。两台实测：Windows 那台的 `.venv` 是 3.13.15，我们这条链跑通（web-ui 一行真机 + 全量离线回归），但只覆盖用到的那几个模块，别当成上游全量兼容；macOS 这台按 3.12.16 建，在官方区间内（2026-12-17：74 条离线回归全绿 + 三行真机 `passed`） |
| 磁盘 | 必需 | 目标分区 ≥ 3 GB | opencv / onnxruntime / pydantic-ai 装不下 |
| PyPI 可达 | 必需 | 直连或镜像（`PIP_INDEX_URL`） | 第三方依赖装不上 |
| munk 源码 | 必需 | 基线 v0.34.1，含 26 个 munk 项目 | `munk-*` 在 PyPI 上不存在，只能从源码可编辑安装 |
| LLM 端点 + 配置 | 必需 | OpenAI 兼容端点可达；`config.yaml` 有 base_url / model / api_key | 计划、执行、判定全部不可用 |
| adb + 已授权设备 | 条件必需 | platform-tools（上游钉 37.0.0）；手机开 USB 调试并授权 | 只影响真机链路；离线判定点评测不需要。**另外两件事**：① Munk 自己的设备列表找的是仓库内 `android-adb/<os>/platform-tools/adb`（`src/munk/runtime_distribution/resolver.py:154-161`），且那条查找**不回退 PATH**（`resolver.py:163-167`），所以光把 platform-tools 挂上 PATH 喂不到它。正路是取件脚本，**`setup` 装完包会自动跑一次**，单独跑也行：`python packages/agents/pointcheck-runner/scripts/fetch_runtime_assets.py`（**adb 默认先走国内镜像、官方源只做兜底**，`--check` 只量现状不联网）。它调的是上游自己的 `install_android_platform_tools`（读 `config/build/runtime-version.json` 钉的 37.0.0 + sha256，装完写 `source.properties` 标记），只是把上游 `scripts/device/download_android_platform_tools.py` 那两个必须手带的参数（`--version-config` / `--destination-root`，脚本自己的 `ROOT_DIR = parents[1]` 算错了，账在 `LOCAL_PATCHES.md` 运行期依赖第 7 条）固定好，并允许国内镜像只替换 URL，而且**默认把它当第一源**（官方源在国内慢到不能等，正确性与顺序无关）。**不要设 `MUNK_ADB_PATH`**：同一条查找**先读变量、后读布局**，设了它取到位的钉版就轮不到，页面列出的还是本机 SDK 那份——这正是"下载太慢，先用本机的"留在机器上的痕迹。设过就 `unset`（Windows 删用户级变量），`fetch_runtime_assets.py --check` 与 `check_env` 会把这种"装了但没生效"报出来。**软链也不是方案**（本机 12-18 已删掉指向 SDK 的软链，改用脚本装出的 37.0.0）。两个源都不通时的兜底是把 `platform-tools_r<版本>-<系统>.zip` 放进 `<repo>/android-adb/downloads/` 再跑一次脚本（sha256 与 `Pkg.Revision` 仍由上游校验）。一处都不给时 `/v1/devices` 的 android 会落在 `data.discovery_failures`（P9 之后不再连坐整片列表）；我们的执行链用 PATH 上的 adb（`pointcheck/backend.py:68`），不受这条影响。② `adb devices` 显示 `unauthorized` 时必须先在设备上点"允许 USB 调试"，页面设备列表会是空的。**模拟器也算设备**：`emulator-5554` 出现即已授权，不需要这步 |
| `detect.onnx` | 条件必需 | 77 MB，落 `packages/shared/perception-sdk-full/src/munk_perception_full/resources/models/detect/`（gitignore） | perception engine **构造期**就要它：缺了 run 死在 context prepare（`[ONNXRuntimeError] 3 NO_SUCHFILE`），而那时规划那一发可能已经烧过 token。同样由 `setup` 自动取，`fetch_runtime_assets.py --check` 会按 `config/build/runtime-version.json` 的 sha256 逐字核对（半截下载算缺件） |
| Node + npm | 可选 | Node ≥ 20 | 只影响浏览器里的 web-ui 报告页；对应路由返回 503，API 与判定不受影响 |
| iOS / Xcode | 不需要 | — | 只做 Android 点检 |
| uv / pnpm | 不需要 | — | 上游用它们打独立运行时包，源码开发用 pip + npm 足够 |

## 脚本

| 脚本 | 作用 | 是否改动系统 |
|---|---|---|
| `scripts/check_env.ps1` / `.sh` | 检查上表的"必需 / 条件必需 / 可选"，输出 PASS/WARN/FAIL，退出码非 0 表示必需项缺失 | 否，纯只读 |
| `scripts/setup.ps1 -DryRun` / `setup.sh --dry-run` | 打印将要创建的虚拟环境和将要 `pip install -e` 的包清单 | 否 |
| `scripts/setup.ps1` / `.sh` | 建 `.venv`，`pip install -e` 全部本地 munk 包（顺带拉第三方依赖），**装完自动调下面的取件脚本**（缺一样就非零退出并给命令） | 是，写 `.venv` 与两份运行期产物 |
| `scripts/fetch_runtime_assets.py` | 取 `detect.onnx` 与上游钉版 platform-tools（`--embed-model` 才取那 91 MB 的 embedding）；adb 默认先走国内镜像、官方源兜底；`--check` 只量现状、`--mirror` 只走镜像不发官方、`--force` 重取、`--only model|adb` | 是（除 `--check`），只写 `android-adb/` 与模型目录 |
| `config/android-platform-tools-cn.json` | 国内镜像钉：**只允许换 URL**，version 与 sha256 必须与 `config/build/runtime-version.json` 一致，取件前比对，漂了就拒用 | 否，它是配置 |

自检只回答"这台机器缺什么"，不审计已装了哪些库——首次 `setup` 会自己补齐。本地包清单由脚本扫描源码树得出，不写死数量，换基线后仍然有效。
`-Repo` / `MUNK_REPO` 一旦显式给出即生效，无效就直接失败，不会回退到默认目录。

```powershell
# Windows（先看计划，再执行）
powershell -ExecutionPolicy Bypass -File scripts\check_env.ps1
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple
```

```bash
# Linux / macOS
bash scripts/check_env.sh
bash scripts/setup.sh --dry-run
bash scripts/setup.sh
```

> 维护提示：两个 `.ps1` 必须存成 **UTF-8 with BOM**，否则 Windows PowerShell 5.1 会把中文按 ANSI 解析并报错。编辑后需重新补 BOM。

> `check_env.sh` 的 node 那条量三层：本终端、`env -i` 起的非交互 shell（只读得到 `.zshenv` 那类每次启动生效的文件）、真在跑的 `munk serve` 进程自己的 PATH（`ps eww`）。起录屏桥的是 serve，所以只有最后一层绿了点录制才不 503；serve 没在跑时才轮到前两层。python 那条默认只看 PATH 上的 `python3`/`python`，venv 建好后要让它量 venv 就写 `MUNK_PYTHON=.venv/bin/python bash scripts/check_env.sh`。

> 「运行期产物」那条也**不在脚本里判定，是去问取件脚本**：`fetch_runtime_assets.py --check`（纯 stdlib，不联网、不写文件）。
> 缺件、`Pkg.Revision` 与钉的不符、`detect.onnx` 的 sha256 对不上、以及**布局装好了却被 `MUNK_ADB_PATH` 盖过**——四种都由它报，
> 每项自带下一步命令（`check_env` 不再自己算 `android-adb/<os>` 那段路径，避免同一件事两份判据）。

> 「配置生效」那条**不在脚本里判定，是去问在跑的那个服务**：`GET /v1/pointcheck/readiness`（`?fmt=text` 给人和脚本看）。判据长在 `src/pointcheck/readiness_api.py`，逐项调用上游运行期用的同一批 resolver，所以"自检绿"和"跑起来真生效"是同一件事；脚本里再写一份 YAML 解析就成了第二份真相。它报七项：`runner_runtime.runtime_name`、`post_run.knowledge_post_action`、`post_run.optimize_case`、`agents.judge.tool_budget` 这四项**每次运行现读**，改完不用重启；`recording_bridge.autostart` **只在起服务时读一次**，改完必须重启 serve（这条自检还会看 16900 上实际有没有人在监听：自启关着却有监听 = 残留进程或改了没重启）；最后一项看这个进程扫不扫得到 `pointcheck` 的 runner entry point（换了机器忘了 `pip install -e` 就红在这里）。服务没起时它只会 WARN 说"问不到"——这条检查的意义就是问进程，不是问文件。

## 换机器时的已知约束

- **源码获取**：国内直连 `git clone` 会中断，用 `https://ghfast.top/` 前缀；基线与补丁登记在 `munk-ai-full/LOCAL_PATCHES.md`。
- **不要用 `--depth 1` 取源码**：浅克隆往 GitHub 新仓推会被拒（`remote unpack failed: index-pack failed` + `did not receive expected object <上游父提交>`），而且报错里那个 sha 不会告诉你是浅的问题。已经浅克隆了就 `git fetch --unshallow <上游地址>` 补全（上游全量历史 ~36 MB、36 个提交，很轻）。
- **补丁是否还需要**：换基线后先核对 `LOCAL_PATCHES.md` 的 P1（Windows 关闭崩溃）、P2（judge runtime 注册冲突）、P20（录屏桥阻塞 serve，官方入口现在自带 `--disable-recording-bridge`），可能在新基线已不存在。
- **许可证**：`License.txt` 为 Apache-2.0；`pyproject.toml` 里的 AGPLv3 classifier 是上游元数据笔误，不构成许可障碍。
- **控制台编码**：Windows 默认 GBK，脚本内已强制 UTF-8；手工跑 CLI 出现编码报错时设 `PYTHONIOENCODING=utf-8`。
- **执行设备**：这台 macOS 上唯一端到端跑通过的执行面是本机 **Android 16 模拟器**（`emulator-5554`，`persist.sys.locale=zh-Hans-CN`，一行 22–25 s）；PAX A960 的观测/注入通道是 EMM 侧可动的策略（12-09 当天从"全废"变"通"），M9200 直接拒注入。换机器后先做三件零 token 的事：`adb devices`、`adb exec-out screencap -p > /tmp/x.png`、`adb shell uiautomator dump --windows /sdcard/p.xml`。
- **AOSP-16 的 `adb shell input text` 打不进中文**（rc=255，`InputShellCommand.sendText:393` NPE，本机实测 ASCII 通 / CJK 不通）：需要打字的行会硬中止在 `type_text`，本地报告与 trace 都不落盘。细节与决策在 `LOCAL_PATCHES.md` 的"设备侧的观测与注入通道"。
- **模拟器要切成简体中文**：默认 en-US 时屏面是 `Wi‑Fi`（中间 U+2011）、`Media volume`，表里的中文断言一条都不命中。
- **公司 LLM 网关**：若要求自定义签名头，先试配置里的 `extra_headers`；仅当签名值是静态串时可用，HMAC/时间戳类签名需要上游支持。

### 换机器后能不能接着做（2026-12-08）

**能，但要清楚进度分两半**：代码和知识在仓里，运行态和凭证不在。

| 东西 | 在新机器上的来源 |
|---|---|
| 我们的执行链（`packages/agents/pointcheck-runner/` 全部源码、表、fixtures、141 条离线回归） | 在仓里，clone 就有 |
| 上游 P1–P21 补丁 + U1–U10 缺陷登记（`LOCAL_PATCHES.md`，含每条的 file:line 证据；P22 当天撤销） | 在仓里 |
| `apps/web-ui` 前端源码与 `package-lock.json` | 在仓里 |
| Python 虚拟环境 `.venv` | **不在**——跑 `setup.ps1`（先 `-DryRun`）重建 |
| `apps/web-ui/node_modules` 与 `dist` | **不在**（都被 gitignore）——`npm install ; npm run build-only`。点检用不到的菜单（P16）写死在 `apps/web-ui/src/shared/lib/uiProfile.ts` 里，所以换机器**不必带任何构建变量**；以前那个 `VITE_MUNK_UI_ENTRIES=pointcheck` 开关 2026-12-21 已删（不带它的机器会得到全量菜单，正是它在 Windows 上被误读成"改动没生效"），恢复全量菜单改成改那个集合 |
| 录屏 sidecar：`sidecars/recording-bridge-local/` 的 `node_modules`、`dist/app.js`、`fetch-scrcpy-server/server.bin` | **不在**（前两个 gitignore，`server.bin` 是显式下载的）——**不用录屏就整段跳过**。要用按 `LOCAL_PATCHES.md`"运行期依赖"第 5 条三步走（npm install → tsc → `fetch-scrcpy-server 3.3.3`），P14 让它不再要求 pnpm。**node 没有配置键可指**：`_build_command` 只按起 serve 那个进程的 PATH 找 `pnpm`/`node`（我们加过 `MUNK_NODE_BIN` + `local.recording_bridge.node_bin` 那套三层查找，2026-12-18 撤销，见 P22），所以新机器要把 node 目录写进 **`~/.zshenv`**（实测非交互 `zsh -c` 读 `.zshenv`、不读 `.zshrc`）再重启 serve；找不到时点录屏报 503，原文就写着"只按起 serve 那个进程的 PATH 查找" |
| 模型通道（base_url / model / api_key）与运行期配置：`local.runner_runtime.runtime_name: pointcheck`（P18）、`local.post_run.*`（P19）、`local.recording_bridge.autostart`（P20）、`local.agents.judge.tool_budget: 0`（P7），都在 profile 根的 `config/config.yaml`（Windows `%LOCALAPPDATA%\MunkAI\`；macOS `~/Library/Application Support/MunkAI/`） | **不在**，也不该进仓——新机器要手填一次。**少了 `runner_runtime.runtime_name` 这条，起服务后每行都会撞 P18 的 runtime 冲突**。手填完别靠眼看：起服务后跑一次 `check_env`，或直接开 `http://127.0.0.1:16888/v1/pointcheck/readiness?fmt=text`，它给的是**这个进程实际读到的生效值**（判据见上一条说明） |
| A2 导入出来的 plan（`%LOCALAPPDATA%\MunkAI\assets\plans\android-settings\plan_*.json`） | **不在**——重跑 A2 即可（或页面「导入」直接选那张表，`.csv` / `.xlsx` 都吃，P17；同一个弹窗还可以只写一两句让模型现写一张表，P17 追加，**会发一次模型请求**），但会得到一个**新的 plan_id** |
| 历史 run 与产物（`%LOCALAPPDATA%\MunkAI\runs\*`） | **不在**——只能当留档，新机器不复现 |
| Route B 用的 `<repo>/.munk/assets/plans/android-settings/smoke.json` 和它的日志/截图 | **不在**（gitignore）——要么按 fixtures 重建，要么直接走 Route A |
| 两份运行期产物：`android-adb/<os>/platform-tools/adb`（Munk 的设备列表只认这一份）与 `detect.onnx`（缺了 run 报 `NO_SUCHFILE`） | **都不在**（`android-adb/` 与模型目录都在 gitignore 里）——`setup` 装完包会自动取（adb 默认先走国内镜像，不用带参数）；只想量一下用 `fetch_runtime_assets.py --check`。**别设 `MUNK_ADB_PATH`**，它比布局优先，设了取到位的钉版就轮不到（**不建软链**）。见上表 adb 与 detect.onnx 两行 |
| 设备授权（`unauthorized` → 手机上点允许） | **不在**——新机器的 adb 是新的客户端，必须重新授权 |

10 分钟顺序：clone（**别加 `--depth 1`**）→ `checkout pointcheck-local` → `setup.ps1`（**它会在装完包后自动取 `detect.onnx` 与钉版 platform-tools，adb 的源顺序已经写死成"国内镜像先、官方源兜底"，不用带参数**；
取件没齐 setup 会非零退出并把命令念给你）→ 填 config.yaml →
`npm install && npm run build-only` → `check_env.ps1`（它的「运行期产物」就是 `fetch_runtime_assets.py --check` 的输出，含"设了 `MUNK_ADB_PATH` 所以钉版没生效"这一种）→
**两样东西要落在 Local API 进程看得见的地方**（进程的环境是起的时候定死的，改完必须重启它）：node 目录要在那台机器**每次启动都生效**的 PATH 里（macOS 是 `~/.zshenv`，`.zshrc` 只管交互式 shell；Windows 用用户级环境变量），`munk` 这个命令本身要么先激活 `.venv` 要么写全路径——实测新开的终端里 `command -v munk` 是找不到的 →
`munk serve --port 16888`（要用脚本省掉规划那一发就在此之前设 `MUNK_POINTCHECK_PROVIDER=script`）→
**再跑一次 `check_env`**：这一次服务在跑，"配置生效"那条会替你把上面四个 key 和 node 的 PATH 一起核对掉（离线回归覆盖不到"装在进程里"的东西）→
A2 导入并记下新 plan_id → A4 单行 POST。真机那一步之前，先跑 Route C 的离线回归确认代码是好的。
