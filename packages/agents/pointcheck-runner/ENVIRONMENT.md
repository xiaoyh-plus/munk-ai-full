# 运行环境

**这一份只回答一个问题：换一台机器，什么在仓里、什么必须在这台机器上重建。**
与具体是哪台电脑无关；分步实验流程在包内 `README.md`，上游补丁与缺陷登记在仓库根 `LOCAL_PATCHES.md`。

## 建环境

```bash
# 都在仓库根执行
# 0. 先装 uv（Python 侧唯一的依赖解析器，链路不替你去下），装法走系统自己的方式：
#    macOS：       brew install uv   或   curl -LsSf https://astral.sh/uv/install.sh | sh
#    Linux：       curl -LsSf https://astral.sh/uv/install.sh | sh
#    Windows：     powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
# 1. 建环境（三个系统逐字相同：Windows 的 `/` 由 PowerShell 与 uv 自己吃，分隔符不用改）
uv run --project . python scripts/bootstrap_standalone_dev.py
```

`uv --version` 报 command not found 就是第 0 步没做——**链路不替你去下它**，bootstrap 一上来（`:84`）就抛 `missing 'uv' executable`。
它是一颗原生单文件二进制（`file` 出来是 Mach-O，不是脚本），installer 放 `~/.local/bin`，装完确认那个目录在 PATH 上；域名拿不动就从别的机器拷那颗二进制。
上面三条与仓库根 `README.md` 的 Build Locally 块同源。

跑起来之后它按这个顺序把环境做完（`scripts/bootstrap_standalone_dev.py:84-295`，只有带 P 的那几处是我们改的）：

1. **认平台、认 uv**（`:86-87`）——`ensure_uv_available()` 就是那句 `missing 'uv' executable` 的出处，平台不支持也在这里挡。
2. **下 PBS 内嵌 Python**（`:94`）建 `dist/runtime-dev`，版本由 `config/build/runtime-version.json` 钉。
3. **取知识 embed 模型**（`:126`）——选中的 workspace 里有 knowledge 包时；落包内 `resources/models/`（gitignore）。
4. **下 bundled node，并用它自带的 npm 备好 pnpm**（`:151`，P13）——装进那颗 node 自己的 bin，`prefix` / `cache` / `registry` 全走命令行参数而不靠 npm 默认。提前到依赖之前是我们加的：上游问 pnpm 那句在 `prepare_recording_source_assets`（tag 的 `build_env_assets.py:255`），下 node 那句却在 `copy_recording_runtime_assets`（tag 的 `:336`）——按原样跑就是"先要 pnpm，后才有 node"。**交付形态（P17）里这一句走的是界面那条腿**：`recording` 与 `ios` 都关着，`:151` 那个 `if` 不成立，node 由 `prepare_ui_runtime_assets` → `ensure_bundled_pnpm` 下到 `dist/runtime-dev/sidecars/node`。
5. **同步 Python 依赖**（`:172-179`）：`uv lock --check` → `uv export --locked` → `uv pip install --python <那颗 PBS>`。
6. **editable 装上全部本地 munk 包**（`:181`）——含本包，runner entry point 就是这么被登记的；装 perception 那颗时顺带取 **`detect.onnx`**（`install_strategies.py:38/74` → `assembly_common.py:180` 的 `prepare-icon-model`）；再刷 review 知识、跑一次 `uv pip check`。
7. **装 dev 测试工具进 runtime**（`:201`）。
8. **取钉版 platform-tools**（`:202`）——落仓库根 `android-adb/<os>/platform-tools/`（设备列表读的就是这里），并另拷一份进 runtime 的 `sidecars/android-adb/`；然后**建页面**（`:209` 的录制腿关掉时走 `:225` 那条 UI 腿，见 P17），两个录屏 sidecar 在交付形态里不再建。
9. **预置一颗 App 与一份三行 plan**（`:274`，P20）——把包内 `seed/` 那三份文件拷进 serve 用的那颗 assets root（macOS `~/Library/Application Support/MunkAI/assets/`），已存在就跳过。这一步只在 dev：发布链没有它，`seed/` 也进不了 wheel。
10. **写启动器** `dist/runtime-dev/bin/munk`（`:275`）。

**两颗解释器都在项目内**（uv 自己下的受管 CPython 建根 `.venv`，bootstrap 下的 PBS 由 `runtime-version.json` 钉），所以宿主机不必装 Python、也不用带 pip；
这两个入口都不读系统那颗——上游文档里另有裸写 `python3 scripts/…` 的写法，本机 `/usr/bin/python3` 实测 import 期就挂（登记在 `LOCAL_PATCHES.md`），照抄那些行会撞在同一个地方。

**慢的是第 2、3、4、6、8 步要下的东西**（PBS python、node、两份模型、钉版 platform-tools），是网速不是卡住。重跑按指纹增量，`--force` 从头来（保留 `dist/runtime-dev`、下载目录与那份版本配置）。

**重跑只做加法**：`install_workspace_editables` 只 install 不卸载，所以清单里摘掉的包会留在已经建好的树里——P17 摘掉的两颗设备 runtime 就是这样，`dist/runtime-dev` 与根 `.venv` 里它们仍注册着 entry point，设备页因此还看得见 iOS。要清就显式卸（`uv pip uninstall --python dist/runtime-dev/python/bin/python3 munk-device-ios-runtime munk-device-web-runtime`，根 `.venv` 同理）或删树重建；新建的机器不会有这一层。

**改过任何 `pyproject.toml`** 先跑 `uv run --project . python scripts/update_uv_locks.py`：bootstrap 里 `uv lock --check` 是硬门禁，lock 不一致这个环境就建不下去。

**改过后端的路由或响应字段** 才需要重出契约：`pnpm -w run generate:contracts`（上游自己那两条，根 `package.json:12`），对照跑 `pnpm -w run check:contracts`。跑之前确认根环境看得见本包——它在根 `pyproject.toml` 的 `[dependency-groups] dev` 里（P12③），缺了这条命令会**静默**刷出少 3 条路由的快照。链路不替人跑它，`v0.34.1` 也是如此。

本包不带平行的安装入口，也不带只读自检脚本。"这台机器缺什么"由链路自己说（缺 uv 就是上面那一抛，缺产物就重新取）；
"配置读到了没有"由起着的进程说（见下面 readiness）。

## 装完还要手填一次的（不进仓）

profile 根：Windows `%LOCALAPPDATA%\MunkAI\`、macOS `~/Library/Application Support/MunkAI/`，文件 `config/config.yaml`：

```yaml
local:
  agents:
    judge:
      tool_budget: 0                  # P2，为省额度设的，正式用要回上游的 2
  post_run:
    knowledge_post_action: false      # P2，关的是每条失败行多烧的那一发 LLM 和它写出的不可信卡片
    optimize_case: false              # P2
```

加模型通道那几行（base_url / model / api_key，属账号，不进仓也不进日志）。App 与一份三行 plan 不用手建——上面第 9 步（P20）已经预置进这颗 profile home。

**别靠眼看核对**：起服务后开一次 `curl "http://127.0.0.1:16888/v1/pointcheck/readiness?fmt=text"`（Windows 上写 `curl.exe`——Windows PowerShell 5.1 里 `curl` 是 `Invoke-WebRequest` 的别名，那条 URL 的 `?` 会被它吃掉）。
它长在 `src/pointcheck/readiness_api.py`，逐项调用上游运行期用的同一批 resolver，所以"自检绿"和"跑起来真生效"是同一件事；
再写一个只读客户端去 grep 这份文本，等于把同一套核对抄成第二份。它报四项：前三项（
两条 `post_run.*`、`agents.judge.tool_budget`）**每次运行现读，改完不用重启**；最后一项看这个进程扫不扫得到 `pointcheck` 的 runner entry point
（editable 装没做成，红在这里；用哪颗执行器写死在上游调用点，不在这张表里，见台账 P8）。服务没起时这条问不到——它问的是进程，不是文件。
认输出先认抬头那行 `# 点检配置自检…`：路由没挂上时 `/v1/...` 会被 UI 的 catch-all 兜成 200 HTML，只数 `[FAIL]` 会把"没挂上"读成"全部生效"。

## 换机器时的已知约束

- **源码获取**：`git clone` 要全量历史，**别加 `--depth 1`**——基线 tag `v0.34.1` 必须在，每条补丁的核对都按它量（`git diff v0.34.1 -- <路径>`）；
  浅克隆往新仓推还会被拒（`remote unpack failed: index-pack failed`），已浅了就 `git fetch --unshallow <上游地址>`。国内直连 `git clone` 会中断，用 `https://ghfast.top/` 前缀。
- **换基线时核对哪些补丁**：`git diff v0.34.1 -- <路径>` 逐条量，怎么确认每条还在，都写在 `LOCAL_PATCHES.md`。优先看 P13（node/pnpm 那一整条，含起桥只认链路自己下的那颗——上游若自己改成这个做法，我们那段 dev 侧的找法就撤）、
  P3、P5（设备页不再整片空白、整表入口的进度上报）、P2（三个配置键）。用哪颗 runner 不在新机器要填的清单里——它写死在源码（P8）。台账里"未改的上游事实""运行期依赖"两节不进 diff——它们只登记事实，不需要在新基线上"重新打"。
- **许可证**：`License.txt` 为 Apache-2.0；`pyproject.toml` 里的 AGPLv3 classifier 是上游元数据笔误，不构成许可障碍。
- **控制台编码**：Windows 默认 GBK，脚本内已强制 UTF-8；手工跑 CLI 出现编码报错时设 `PYTHONIOENCODING=utf-8`。
- **执行设备**：PAX A960 的观测 / 注入通道是 EMM 侧可动的策略，M9200 直接拒注入——换机型前先确认这两台的行为。
  换机器后先做三件零 token 的事：`adb devices`、`adb exec-out screencap -p > screencap.png`（落当前目录，三个 shell 同一条；这个文件别 commit）、
  `uv run --project . python packages/agents/pointcheck-runner/scripts/check_reset.py --package <被测包名> --serial <那台>`（起真句柄、抓每一屏、打印落在哪个 activity）。
- **中文打字走上游设备句柄的自动化输入法**：`adb shell input text` 在 AOSP-16 上打不进中文（rc=255，`InputShellCommand.sendText:393` NPE），
  交付链的打字一律经设备句柄的自动化输入法，不经过那条 shell 命令；模拟器实测中文写入成功、打完 IME 还原。**未验**：真机上走完整 runner 的打字行。
- **模拟器要切成简体中文**：默认 en-US 时屏面是 `Wi‑Fi`（中间 U+2011）、`Media volume`，表里的中文断言一条都不命中。
- **公司 LLM 网关**：若要求自定义签名头，先试配置里的 `extra_headers`；仅当签名值是静态串时可用，HMAC/时间戳类签名需要上游支持。
- 本包脚本认仓库根靠 `scripts/_bootstrap.py`：从脚本位置往上找同时有 `src/munk` 与 `packages` 的目录，找不到就抛。

## 不在仓里、新机器要重建的

| 东西 | 来源 |
|---|---|
| Python 环境、`dist/runtime-dev`、启动器 | 跑一次 bootstrap |
| `apps/web-ui` 的 `node_modules` 与 `dist`（gitignore） | bootstrap 装并建（根 `pnpm install --frozen-lockfile` → 契约翻成 TS 类型 → `build`，node 与 pnpm 都用链路下的那颗）。只想重出页面就重跑 bootstrap，**不带任何构建变量**：菜单收敛写死在 `apps/web-ui/src/shared/lib/uiProfile.ts`（P6）。页面没建出来只影响浏览器里那份报告页（路由 503），API 与判定不受影响 |
| 录屏 sidecar 的 `node_modules`、`dist/app.js`、`fetch-scrcpy-server/server.bin` | **交付形态（P17）不建**——`build.yaml` 里没有 `recording:` 节，`munk-recording-agent-runtime-local` 不装，serve 启动期也不建桥。把那一节加回来才走这条腿：node 与 pnpm 都是链路自己下的那颗（P13），distribution 布局用 runtime 里的 bundled node 跑 `standalone_bootstrap.js`，开发布局认 `dist/runtime-dev/sidecars/node/bin/pnpm` |
| 三份运行期产物（钉版 adb、`detect.onnx` 77 MB、embed 模型 `nomic-embed-text-v1.5`） | bootstrap 自动取，源顺序写死"镜像先、官方兜"，**不用带参数**；都不通时把归档丢进 `dist/runtime-build/downloads/` 再跑一次。在不在位直接 `ls android-adb/<os>/platform-tools/adb` 和那份 `detect.onnx`——**别在 shell 里重算版本与 sha256**，那是上游 bootstrap 的事，第二处再算就是第二份真相。缺件的后果各不相同：`detect.onnx` 是 perception **构造期**就要，run 死在 context prepare 报 `[ONNXRuntimeError] 3 NO_SUCHFILE`，而那时规划那一发可能已经烧过 token；embed 模型缺了只让 `POST /v1/apps` 报 422（`build_service.py:153-159`），点检判定本身不用它；adb 缺件时 android 落在 `/v1/devices` 的 `data.discovery_failures` |
| profile 的 `config.yaml`（模型通道 + 上面那三个 key） | 手填一次 |
| A2 导入出来的 plan | 重跑 A2 或页面「导入」，会得到**新的 plan_id** |
| 历史 run 与产物（`<profile>/runs/*`） | 只能当留档，新机器不复现 |
| Route B 用的 `<repo>/.munk/assets/plans/android-settings/smoke.json` | gitignore，要么按 `fixtures/munk_smoke/` 重建，要么走 Route A |
| 设备（手机开 USB 调试 + 授权） | `unauthorized` 就手机上点允许（`emulator-5554` 出现即已授权）；新机器 adb 是新客户端，必须重新授权。执行链只有接了设备这一条路，不接设备能跑的只有单测。**装好了却被 `MUNK_ADB_PATH` 盖过**这件事文件量不出来，要读环境：POSIX `ps eww $(pgrep -f "munk.*serve")`，Windows PowerShell `Get-Item Env:MUNK_ADB_PATH -EA SilentlyContinue` 再问持久的那两处 `[Environment]::GetEnvironmentVariable('MUNK_ADB_PATH','User')` / `('Machine')`——写进用户环境变量就等于每个新终端都被盖。为什么别设那个变量在 `LOCAL_PATCHES.md` "运行期依赖"第 4 条 |

顺序（**半小时级，别当十分钟**：慢的就是上面第 2、3、4、6、9 那几步的下载。要机器的只有两样——目标分区留几个 GB，索引与镜像可达）：
clone（别加 `--depth 1`）→ `checkout pointcheck-local` → 确认 `uv --version`（装法见上面「建环境」）→
`uv run --project . python scripts/bootstrap_standalone_dev.py` → 填 `config.yaml` →
**起服务只用 bootstrap 写的那份启动器**：POSIX `./dist/runtime-dev/bin/munk serve --port 16888`；Windows 那颗的文件名由运行期 python 的后缀定（`build_env.py:241`），叫 `munk.cmd`，写法是 `./dist/runtime-dev/bin/munk.cmd serve --port 16888`——`/` 不用换，但开头的 `./` 必须带（裸写 `dist/...` 会被 PowerShell 当成命令名 `dist`）。新开终端 PATH 上没有它，路径要写全 →
**开一次 readiness** → 先跑一遍单测确认代码是好的（`uv run --project . --extra test python -m pytest packages/agents/pointcheck-runner/tests -q`，不接手机）→ A2 导入记下新 plan_id → A4 单行 POST。
