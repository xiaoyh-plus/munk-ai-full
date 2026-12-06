# pointcheck —— 挂在 Munk 里的 Android 点检执行链

一行点检表 = 一条 case。Munk 负责设备占用、复位、judge 判定、产物存储和页面；
本包负责**读表 → 现场规划一次 → 本地文字定位走位 → 本地旁路判定 → 把证据写成 Munk judge 读得到的形状**。

判定归属（定过的，不要改）：最终结论由 Munk 的 LLM judge 出。本包的本地判定是**旁路**，
只写进 `pointcheck_local_report.json` 和 `decision_trace.jsonl` 供下次迭代对比，
`PointcheckRunnerRuntime` 返回的 `status` 是**执行状态**，不是点检结论。

## 怎么用

```powershell
# 1. 起 Munk 的 Local API + web-ui，并把我们的执行器挂上（上游 0 行改动）
python packages/agents/pointcheck-runner/scripts/serve_munk_api.py --port 16888

# 2. 把一张点检表推成 Munk 的 plan（页面里就能像官方用例一样选中跑）
python packages/agents/pointcheck-runner/scripts/import_table_to_plan.py --table <表.csv> --package com.android.settings

# 3. 浏览器开 http://127.0.0.1:16888/ 跑 case，看结论/证据/产物
```

省掉**规划那一次调用**（回放 `src/pointcheck/fixtures/device_settings_script.json`，我们的执行链不发模型请求）：

```powershell
$env:MUNK_POINTCHECK_PROVIDER = "script"
```

注意这只关掉我们的规划通道。Munk 的 judge 仍无条件跑，一行照样 ~3.6K token（实测 3,655），
那个开关不在本包里，在 `agents.judge.tool_budget` 和它自己的模型配置里。

离线回归（71 条，不需要手机、不需要 key）：

```powershell
cd packages/agents/pointcheck-runner
python -m unittest discover -s tests -t tests
```

上游两处补丁（P6 预算生效、P7 judge 读屏轮数）的回归检查，同样零模型调用：

```powershell
python packages/agents/pointcheck-runner/scripts/verify_upstream_patches.py
```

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

- `<repo>/.munk/pointcheck/`（日志、截图、模型通道诊断）——上游 `.gitignore` 已忽略 `.munk/`。
- 真实点检表：里面是 App 内部文案；截图像素里有附近 WLAN 名。仓库内只放自造样例。
- 模型通道凭据：由使用者在 Munk 的设置页里填，落 `%LOCALAPPDATA%\MunkAI\config\config.yaml`，
  不进仓库、不进离线包。`src/pointcheck/config.example.json` 只有形状，没有值。

## 已验证 / 仍是纸面

已在本机真机验过：一行点检通过 Munk 的 web-ui 跑通（我们的执行器 + 它的 judge，结论 `passed`，
judge 独立引用了屏上节点文字）；截图进图集、证据进证据面板的产物形状；`ScriptedProvider` 零 token 全链。

未验证：真实模型产出的规划质量（上面那次走的是脚本回放，prompt 等于没测）；整表耗时；
换 App / 换 ROM 后文字定位是否照样够用；可逆写行的还原语义（分类定过，代码没有）。
