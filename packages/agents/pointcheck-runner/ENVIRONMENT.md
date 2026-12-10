# 运行环境前置条件

点检工具链 = munk 源码（基线 v0.34.1）+ 本项目脚本。下表描述"能跑起来需要一台什么样的机器"，与具体是哪台电脑无关。
换电脑时：拷源码 → 跑 `check_env` → 跑 `setup` → `npm run build`（`apps/web-ui`，要浏览器页面的话）→ `python packages/agents/pointcheck-runner/scripts/serve_munk_api.py`。虚拟环境不可跨机器复制，必须重建。分步实验流程见包内 `README.md` 的"现在怎么实验这套系统"。

## 前置条件

| 项 | 级别 | 要求 | 缺失后果 |
|---|---|---|---|
| Python | 必需 | 3.10–3.12，带 pip 与 venv | 无法启动。上游以 3.10.20 构建发布，≥3.13 不在其测试矩阵内（本机 `.venv` 是 3.13.15，我们这条链实测跑通：web-ui 一行真机 + 71 条离线回归，但只覆盖到我们用的那几个模块，别当成上游全量兼容） |
| 磁盘 | 必需 | 目标分区 ≥ 3 GB | opencv / onnxruntime / pydantic-ai 装不下 |
| PyPI 可达 | 必需 | 直连或镜像（`PIP_INDEX_URL`） | 第三方依赖装不上 |
| munk 源码 | 必需 | 基线 v0.34.1，含 26 个 munk 项目 | `munk-*` 在 PyPI 上不存在，只能从源码可编辑安装 |
| LLM 端点 + 配置 | 必需 | OpenAI 兼容端点可达；`config.yaml` 有 base_url / model / api_key | 计划、执行、判定全部不可用 |
| adb + 已授权设备 | 条件必需 | platform-tools（上游钉 37.0.0）；手机开 USB 调试并授权 | 只影响真机链路；离线判定点评测不需要。**另外两件事**：① Munk 自己的设备列表找的是仓库内 `android-adb/<os>/platform-tools/adb`，本机没有这份平台工具，起服务前要 `MUNK_ADB_PATH` 指到真 adb（`cmd /c where adb`），否则 `/v1/devices?platform=android` 报 `[WinError 2]`；我们的执行链用 PATH 上的 adb，不受这条影响。② `adb devices` 显示 `unauthorized` 时必须先在设备上点"允许 USB 调试"，页面设备列表会是空的 |
| Node + npm | 可选 | Node ≥ 20 | 只影响浏览器里的 web-ui 报告页；对应路由返回 503，API 与判定不受影响 |
| iOS / Xcode | 不需要 | — | 只做 Android 点检 |
| uv / pnpm | 不需要 | — | 上游用它们打独立运行时包，源码开发用 pip + npm 足够 |

## 脚本

| 脚本 | 作用 | 是否改动系统 |
|---|---|---|
| `scripts/check_env.ps1` / `.sh` | 检查上表的"必需 / 条件必需 / 可选"，输出 PASS/WARN/FAIL，退出码非 0 表示必需项缺失 | 否，纯只读 |
| `scripts/setup.ps1 -DryRun` / `setup.sh --dry-run` | 打印将要创建的虚拟环境和将要 `pip install -e` 的包清单 | 否 |
| `scripts/setup.ps1` / `.sh` | 建 `.venv`，`pip install -e` 全部本地 munk 包（顺带拉第三方依赖） | 是，只写 `.venv` |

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

## 换机器时的已知约束

- **源码获取**：国内直连 `git clone` 会中断，用 `https://ghfast.top/` 前缀；基线与补丁登记在 `munk-ai-full/LOCAL_PATCHES.md`。
- **不要用 `--depth 1` 取源码**：浅克隆往 GitHub 新仓推会被拒（`remote unpack failed: index-pack failed` + `did not receive expected object <上游父提交>`），而且报错里那个 sha 不会告诉你是浅的问题。已经浅克隆了就 `git fetch --unshallow <上游地址>` 补全（上游全量历史 ~36 MB、36 个提交，很轻）。
- **补丁是否还需要**：换基线后先核对 `LOCAL_PATCHES.md` 的 P1（Windows 关闭崩溃）、P2（judge runtime 注册冲突）、P3（录屏桥阻塞 serve），可能在新基线已不存在。
- **许可证**：`License.txt` 为 Apache-2.0；`pyproject.toml` 里的 AGPLv3 classifier 是上游元数据笔误，不构成许可障碍。
- **控制台编码**：Windows 默认 GBK，脚本内已强制 UTF-8；手工跑 CLI 出现编码报错时设 `PYTHONIOENCODING=utf-8`。
- **公司 LLM 网关**：若要求自定义签名头，先试配置里的 `extra_headers`；仅当签名值是静态串时可用，HMAC/时间戳类签名需要上游支持。

### 换机器后能不能接着做（2026-12-08）

**能，但要清楚进度分两半**：代码和知识在仓里，运行态和凭证不在。

| 东西 | 在新机器上的来源 |
|---|---|
| 我们的执行链（`packages/agents/pointcheck-runner/` 全部源码、表、fixtures、71 条测试） | 在仓里，clone 就有 |
| 上游 P1–P7 补丁 + U1–U7 缺陷登记（`LOCAL_PATCHES.md`，含每条的 file:line 证据） | 在仓里 |
| `apps/web-ui` 前端源码与 `package-lock.json` | 在仓里 |
| Python 虚拟环境 `.venv` | **不在**——跑 `setup.ps1`（先 `-DryRun`）重建 |
| `apps/web-ui/node_modules` 与 `dist` | **不在**（都被 gitignore）——`npm install ; npm run build` |
| 录屏 sidecar：`sidecars/recording-bridge-local/` 的 `node_modules`、`dist/app.js`、`fetch-scrcpy-server/server.bin` | **不在**（前两个 gitignore，`server.bin` 是显式下载的）——**不用录屏就整段跳过**。要用按 `LOCAL_PATCHES.md`"运行期依赖"第 5 条三步走（npm install → tsc → `fetch-scrcpy-server 3.3.3`），P14 让它不再要求 pnpm；起服务时 node 要么在 PATH 上，要么 `MUNK_NODE_BIN` 指绝对路径（本机 Node 不在 PATH） |
| 模型通道（base_url / model / api_key）与 `local.agents.judge.tool_budget: 0`，在 `%LOCALAPPDATA%\MunkAI\config\config.yaml` | **不在**，也不该进仓——新机器要手填一次 |
| A2 导入出来的 plan（`%LOCALAPPDATA%\MunkAI\assets\plans\android-settings\plan_*.json`） | **不在**——重跑 A2 即可，但会得到一个**新的 plan_id** |
| 历史 run 与产物（`%LOCALAPPDATA%\MunkAI\runs\*`） | **不在**——只能当留档，新机器不复现 |
| Route B 用的 `<repo>/.munk/assets/plans/android-settings/smoke.json` 和它的日志/截图 | **不在**（gitignore）——要么按 fixtures 重建，要么直接走 Route A |
| `MUNK_ADB_PATH` 指向的 adb | **不在**——每台机器各自指一次 |
| 设备授权（`unauthorized` → 手机上点允许） | **不在**——新机器的 adb 是新的客户端，必须重新授权 |

10 分钟顺序：clone（**别加 `--depth 1`**）→ `checkout pointcheck-local` → `setup.ps1` → 填 config.yaml →
`npm install && npm run build` → `check_env.ps1` → 起服务（带 `MUNK_ADB_PATH` / `MUNK_POINTCHECK_PROVIDER`）→
A2 导入并记下新 plan_id → A4 单行 POST。真机那一步之前，先跑 Route C 的离线回归确认代码是好的。
