# soak_r2 长跑工具修复说明（v1.4.3）

修复对象：`tests/soak_r2/launcher.ps1`、`watchdog.ps1`、`verify.py`，新增 `tests/soak_r2/test_harness.py`。
约束：未启动第二轮测试；未改动 `D:\TypeCountSoak\repo`（正在跑的第一轮）、`D:\TypeCountSoak\data`、`D:\TypeCountSoak\evidence\soak-r2`；未改生产代码 `typecount.py`。

## 一、三个阻断级问题

### 1. 默认 DataRoot 与"禁止 Temp"预检自相矛盾（已修）

证据（修复前）：`launcher.ps1` 第 41 行 `if (-not $DataRoot) { $DataRoot = Join-Path $env:TEMP "tc_r2" }`，
第 84 行 `if ($DataRoot -match '[\\/](Temp|tmp)([\\/]|$)') { $prefixOk = $false }`。
即不传 `-DataRoot` 时预检必然失败（exit 15）。两个计划任务都显式传了 `-DataRoot "D:\TypeCountSoak\data"`，所以问题被掩盖。

修复后的目录口径：

| 场景 | 数据根 | 说明 |
| --- | --- | --- |
| 不传 `-DataRoot` | `<仓库上一级>\soak-data` | 仓库在 `D:\TypeCountSoak\repo` 时为 `D:\TypeCountSoak\soak-data`；不在 Temp，不被存储感知清理 |
| 正式 24h（计划任务） | `D:\TypeCountSoak\data` | 显式传参，与第一轮数据并列但不重叠（新 run 目录名带时间戳） |
| 证据目录 | `D:\TypeCountSoak\evidence\soak-r2` | 由 `-OutRoot` 显式指定 |

预检规则重写为 `Get-DataRootProblem`，统一拒绝：相对路径、含 `Temp/tmp` 段、含 `tc_soak/tc_soak24`、等于仓库、位于仓库内。
结果写入 `precheck.json` 的 `dataroot_policy` 检查项，失败映射退出码 14。

### 2. verify.py 把磁盘 waived 当通过（已修）

证据（修复前）：第 101 行 `ok_disk = (disk_ok is True) or waived`。
修复后：`disk_gate = (disk_ok is True) and not (waived and not args.allow_waived)`，默认 waived 直接 FAIL 并在 notes 写明
"磁盘门槛靠 waived 豁免，正式 24h 不得据此判 PASS"；`--allow-waived` 只为机制验证保留。

### 3. verify.py 不校验 exit_code_mapped（已修）

证据（修复前）：只把 `exit_code_mapped` 原样写进报告，判定逻辑完全没引用它；`exit.json` 缺失也能走到 PASS/CONDITIONAL。
修复后：新增 `--expect-exit`（默认 0），并额外要求：退出码来源不能是 `fallback`、`exit_code_consistent` 不能为 false。
任一条不满足 → FAIL，notes 里给出具体段和值。

## 二、六项附加检查的结论

| 检查项 | 结论 | 证据 |
| --- | --- | --- |
| 计划任务账户与权限 | 有条件可用，有明确限制 | 两个任务 `UserId=38251`、`LogonType=Interactive`、`RunLevel=Limited`、`MultipleInstances=IgnoreNew`、`ExecutionTimeLimit=PT0S`、`RestartCount=3/PT5M` |
| Watchdog 能否识别两种宿主 | 旧版不能，已修 | 旧版只查 `Name='pwsh.exe'`，本机没有 pwsh 7，等于防重复实例失效；新版查 `powershell.exe OR pwsh.exe` |
| 旧 exit.json / 旧心跳误判 | 旧版会误判，已修 | 旧版不看 run_id，只要 `exit.json` 存在且 mapped∈{0,10,12,…} 就"干净退出"；新版要求 `exit.run_id == 当前 run_id`，并单独处理 `stage=finished` |
| 自动重启覆盖前一轮证据 | 旧版会覆盖，已修 | 旧版 `run.json/exit.json/progress.json/final.json/run.csv` 固定路径直写；新版开跑前把上一段整体移到 `out\history\<run_id>\`，并新增 `-ArchiveOnly` 便于验证 |
| launcher 与 observer 退出码核对 | 旧版只取其一，已修 | 旧版先 `$proc.ExitCode`，取不到再扫 events.jsonl 的最后一条 EXIT（不按 run_id 过滤），还拿不到就按 1；新版 `GetExitCodeProcess` 拿内核码 + 按 run_id 匹配 observer 的 EXIT，两者不一致时记 `exit_code_consistent=false` 并判 11 |
| 24h 磁盘余量 | 当前够，但不宽裕 | 实测 07:02 C 0.66 GB / D 3.75 GB；第一轮产物 ≈0.35 MB，24h 不是空间杀手；但 D 只剩 3.75 GB，写作 `precheck` 门槛 2 GB，长跑期间心跳会记录 `disk_free_gb`，低于 1 GB 写警告 |

## 三、回归测试（真实执行）

`python tests/soak_r2/test_harness.py -v` → **16 tests OK**（5.0 s）。覆盖：

- 默认 DataRoot 不在 Temp、且与预检正则兼容（静态 + `-SelfCheckOnly` 实跑，断言失败项只能是 `stale-soak-test-running`）
- 归档：`-ArchiveOnly` 把 `run.json/exit.json/run.csv` 移入 `history\r-old-1`，根目录不再有 `exit.json`
- verify：正常 → PASS；`waived` → FAIL；缺 exit.json → FAIL；mapped=11 → FAIL；来源 fallback → FAIL；两段 → CONDITIONAL
- watchdog（`-DryRun` 无副作用）：stop.flag → human-stop；`stage=finished` → 跳过；旧 exit.json 不被当 clean-exit 且 run_id 取新的；不写 `restarts.json`；同时识别 powershell.exe / pwsh.exe

既有套件回归（同一工作副本）：state 8/8、privacy 9（2 SKIP）、safety 9/9、robustness 21/21、resource 8/8、message_loop 4/4、security_fix 306/306，全部通过。

## 四、运行测试 vs 静态审查

- 已实际执行：上述 16 条回归 + 7 套既有套件；`launcher.ps1 -ArchiveOnly` / `-SelfCheckOnly` 两次真实调用；计划任务定义与磁盘、进程状态的只读查询。
- 仅静态审查：launcher 的退出码双通道、归档顺序在真实 24h 结束时的行为；watchdog 真正执行 `schtasks /Run` 的分支（DryRun 未覆盖）；计划任务在用户注销后的行为。
- 未验证：真实 24h 端到端跑满、安装包重打、安装/卸载实测、高 DPI 实测。

## 五、仍存风险

1. **正在跑的第一轮仍由旧版 watchdog 看守**：`D:\TypeCountSoak\repo\tests\soak_r2\watchdog.ps1` 是旧版（禁止改动）。若第一轮中途崩溃触发重启，旧版仍可能被上一段 `exit.json` 误判为"干净退出"而不重启，或用 pwsh 检查漏掉重复实例。本次修复只对下一轮生效。
2. **`LogonType=Interactive`**：注销/关机后任务被终止，长跑随之结束。要"未登录也跑"必须改存密码的 `Password` 登录类型，属权限变更，需用户拍板；本轮不改。
3. **D 盘余量 3.75 GB**：够跑，但没有冗余。若期间有其他写入吃满 D，`Store.save` 会失败（v1.4.2 已改成返回 False 而非崩溃），但采样会中断。
4. 旧版 `launcher.ps1` 生成的 `mono_elapsed_s` 为负（`Get-Date -UFormat %s` 是本地时区基准），第一轮已存在的该段数据保持原样不修；新版用 `[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()`。

## 六、v1.4.3 复审追加修复（campaign 分组 + 逐段退出码）

复审指出两个验收问题，均已修。

### 6.1 历史段无条件累计（已修）

修复前：`verify.py` 的 `collect_segments` 把 `history/` 下所有子目录都当成"本次测试"的段，时长直接累加。
后果：以前跑的短测/旧批次会把本次 24h 凑满。

修复：
- `launcher.ps1` 新增 `-CampaignId`（默认 = `-RunIdBase`），写入 `precheck.json`、`run.json`、`exit.json`、`launcher.heartbeat`；watchdog 拉起的重启段沿用同一任务参数 → 同批次自动归组。
- `verify.py` 新增 `--campaign-id`；不给就从当前段的 exit/run/precheck 里取；两处都取不到直接 **FAIL**（不再退化成"全部累计"）。
- 只把 `campaign_id` 等于目标批次的分段计入时长、采样、缺口、计数；其余进 `segments_ignored`（带 `reason=campaign-missing / other-campaign`），只作参考。

### 6.2 只检查最后一段退出码（已修）

修复前：`v2` 只对 `final_seg` 做退出码判断，前段 mapped=11 也可能 PASS。

修复：遍历本批次每一段，逐段检查 `exit.json` 是否存在、`exit_code_mapped == --expect-exit`、`exit_code_consistent != false`、`exit_code_source != fallback` 且来源合法。
任一段不合格 → `segment_bad` 非空 → `exit_gate_pass=false` → **FAIL**，notes 里逐段列出问题。

### 6.3 回归测试（真实执行，23 条全过）

`python tests/soak_r2/test_harness.py` → **23 tests OK**。本轮新增/覆盖：

| 用例 | 断言 |
| --- | --- |
| `test_old_campaign_history_not_counted` | 旧批次 86400 s 不计入，`actual_seconds=100`，FAIL |
| `test_history_cannot_fill_24h` | 当前 3600 s + 旧批次 82800 s → 仍 FAIL，`reached_planned=false` |
| `test_restarted_run_is_conditional` | 同批次两段各 43200 s → 累计 86400，但只给 CONDITIONAL |
| `test_earlier_segment_bad_exit_is_fail` | 前段 mapped=11、后段 0 → FAIL，notes 点名该段 |
| `test_earlier_segment_fallback_is_fail` | 前段来源 fallback + 不一致 → FAIL |
| `test_missing_campaign_id_is_fail` | 记录里没有 campaign、CLI 也不给 → FAIL 并提示 |
| `test_segments_without_campaign_ignored` | CLI 给了批次但段记录没有 → 不累计，`actual_seconds=0`，FAIL |
| `test_launcher_records_campaign` | `campaign_id` 至少写入 4 处（precheck/run/exit/心跳） |

另：实跑 `launcher.ps1 -CampaignId camp-probe -SelfCheckOnly`，`precheck.json` 与 `launcher.heartbeat` 均含 `campaign_id`；唯一失败项是 `stale-soak-test-running`（第一轮正在跑），符合预期。

### 6.4 仍未做

- 未启动第二轮测试；未改 `D:\TypeCountSoak\*`；未改生产代码。
- 计划任务参数尚未加 `-CampaignId`（创建/修改任务需另行批准）；不加也能工作，默认取 `-RunIdBase`。
- 正在跑的第一轮证据里没有 `campaign_id`，用新版 verify 核对它时需要显式传 `--campaign-id r2-real`，否则会因缺批次判 FAIL（这是刻意的保守行为）。

## 七、v1.4.3 第三次审查修复（exit_code_consistent 严格布尔）

复审指出：`if consistent is False:` 只在字段明确为 false 时报警，字段缺失、`null`、字符串 `"true"` 都能混过去。

修复（`verify.py`）：

```python
consistent_ok = isinstance(consistent, bool) and consistent is True
if not consistent_ok:
    seg_problems.append("exit-code-consistent-not-true(%s)" % json.dumps(consistent))
```

只认 JSON 布尔 `true`。缺失 / `null` / `false` / `"true"` / `1` 等一律让该段进 `segment_bad` → `exit_gate_pass=false` → FAIL，notes 里带上实际值。

新增回归（5 条，真实执行）：

| 用例 | 断言 |
| --- | --- |
| `test_consistent_missing_is_fail` | 整条键缺失 → FAIL，problems 含 consistent |
| `test_consistent_null_is_fail` | `null` → FAIL |
| `test_consistent_string_true_is_fail` | 字符串 `"true"` → FAIL |
| `test_consistent_bool_true_passes` | 布尔 true → PASS，problems 为空 |
| `test_history_segment_consistent_string_true_is_fail` | 历史段（同批次）写成字符串也拦住 |

全量：`python tests/soak_r2/test_harness.py` → **28 tests OK**（6.6 s）。
本轮只改 `verify.py` 与 `tests/soak_r2/test_harness.py`，未动 `launcher.ps1`、`watchdog.ps1`、生产代码和任何长跑数据。