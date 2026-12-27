# Codex 接手验证任务（CODEX_VALIDATION_TASK）

> 这是"迁移验证"用的任务单，不是开发任务单。目的只有一个：**看 Codex 能不能独立理解项目、找到入口、守规范、跑测试、写测试、正确提交、说清原因**。
> 任务本身必须是真 bug，不能是"改个注释"这种糊弄题。
>
> 修订记录：2026-12-27，按审查意见重写。三个硬点写死在下面——**测试必须跑在重装冷却窗口之外**、**新测试必须在旧实现上真红**、**心跳恢复走 `pump-dead` + 回调**。
> 这份单子是给 Codex 做的。豆包只负责写文档，**不预先实现业务修复**。

## 一、任务：修"空闲时误报重装钩子"

- 分支名：`fix/idle-false-rehook`（从最新 `main` 切）
- 优先级：P1（对应 `KNOWN_ISSUES.md` 第 1 条）
- 规模：小（改动估计 20–60 行 + 新测试）

### 现象（可复现）

用户只用鼠标、不敲键盘时，`%LOCALAPPDATA%\TypeCount\error.log` 反复出现：

```
[2026-12-27T08:52:09.259127] 钩子长时间收不到按键，已重新安装
[2026-12-27T09:10:59.142199] 钩子长时间收不到按键，已重新安装
[2026-12-27T09:47:10.879836] 钩子长时间收不到按键，已重新安装
```

2026-12-26 22:23 起至 2026-12-27 09:47，共 12 条。程序没坏、键也在正常统计，但日志一直报，且每次重装钩子都有一次极小概率漏键。

### 根因位置（已定位，不用你重找）

- `health_tick()`（约 L2990）调用 `_system_input_tick()`（约 L2740）判断"系统有输入"。
- `_system_input_tick()` 用的是 `GetLastInputInfo`，**它分不出鼠标还是键盘**。
- 于是"人只在动鼠标"会被当成"系统输入正常但钩子没收到键"，命中 `HOOK_STALL_SEC=120` → `decide_hook_action()` 返回 `rehook`。
- v1.5.2 已经把 `HOOK_REHOOK_COOLDOWN` 拉到 1800 秒，只是把频率压到半小时一次，**判据本身是错的**。

### 关键：两个"恢复"不是一回事（别搞混）

| 路径 | 谁判断 | 返回值 | 动作 |
| --- | --- | --- | --- |
| 空闲误报（本任务要修的） | `decide_hook_action()` | `"rehook"` | `request_rehook(3.0)` → 记"钩子长时间收不到按键，已重新安装" |
| 真·钩子线程死了 | `health_tick()` 里 `ping_pump()` 连续两次失败 | **`"pump-dead"`** | 调 `HEALTH_ON_DEAD[0]` 回调（App 注册，重建托盘/重装），**不是返回 `restart`** |

所以：**修误报不许把 `pump-dead` 这条路径一起废掉**。心跳判死 + 回调恢复必须原样保留，且要有测试盯着。

### 期望行为

1. 纯鼠标活动造成的"系统有输入、但我们没收到键"，**在冷却窗口之外也不许触发重装**。
2. 真正的钩子失效（`ping_pump` 连续两次超时）**必须仍然判成 `pump-dead` 并触发 `HEALTH_ON_DEAD` 回调**——这条恢复链路一步都不能少。
3. `HOOK_SLOW_*` 的卡顿留痕行为不变（`drain_hook_slow_log` 照旧被调用、照旧记日志）。
4. "钩子长时间收不到按键"可以作为诊断信息继续存在，但**不许再走到"已重新安装"**。

### 实现约束（重要）

- **不许**只把 `HOOK_STALL_SEC` 改大，或把 `HOOK_REHOOK_COOLDOWN` 再拉长。测试已经把冷却排除在外（见下），改冷却不会让测试变绿。
- **不许**删健康监控线程、不许删心跳检测、不许把 `HEALTH_ON_DEAD` 回调删掉或改成只记日志。
- **不许**改 `--stop` 的身份核验、不许改数据 schema、不许改 ACL、不许引入第三方依赖。
- 允许修改 `tests/security_r1_test.py` 里 `decide-rehook` 相关断言——这是本任务里**唯一**允许改预期值的地方，但必须在报告里逐条说明"原断言为什么不再成立、新断言为什么正确"。
- 注释写"为什么"，沿用现有中文短句风格。

### 必须新增的测试

新建 `tests/hook_stall_test.py`（或扩进 `tests/hook_slow_test.py`，二选一，说明理由）。**至少 6 条**：

**A. 误报必须被掐掉（核心，条件必须落在冷却窗口之外）**

1. `test-mouse-idle-no-rehook`：直接调 `decide_hook_action(now, last_key_mono, seen, last_seen, input_tick, last_input_tick, last_action)`，喂：
   - `now - last_key_mono = 600`（远超 `HOOK_STALL_SEC=120`）
   - `input_tick > last_input_tick`（假装系统有输入，其实只是鼠标）
   - `seen == last_seen`（我们一个键都没收到）
   - **`last_action = now - 7200`（冷却 1800 秒早已过去）**

   旧实现返回 `"rehook"` → 这条必须红。修好后必须返回 `"none"`。

2. `test-mouse-idle-no-rehook-after-cooldown-boundary`：把 `last_action` 卡在冷却边界外沿（`now - HOOK_REHOOK_COOLDOWN - 1`），同样必须是 `"none"`。
   —— 这两条是防"靠冷却压住"的假修复：只要冷却还在起作用就被排除掉了。

3. `test-health-tick-no-reinstall-log-in-idle`：不只看纯函数，直接跑 `health_tick(now=...)` 多轮（≥ `HOOK_CONFIRM_TICKS+1` 轮，且 `last_action` 也在冷却窗口外），断言：
   - 返回值里**不出现** `"rehook"`
   - 假 `request_rehook` 一次都没被调用
   - `error.log`（用 `TYPECOUNT_DIR` 隔离）里**没有**"已重新安装"

**B. 恢复能力不许退化**

4. `test-pump-dead-still-recovered`：`PUMP_TID[0]` 置真值，假 `ping_pump` 连续返回 False，`last_action` 也放在冷却之外，断言：
   - `health_tick()` 返回 **`"pump-dead"`**
   - **`HEALTH_ON_DEAD[0]` 注册的回调被调用了一次**（不是"返回 restart"，是回调真的触发）

5. `test-pump-alive-single-failure-no-callback`：只失败一次就恢复 → 不判死、不调回调（防"一次抖动就重建"）。

**C. 别的行为不许被带翻**

6. `test-hook-slow-log-unaffected`：`HOOK_SLOW_*` 卡顿留痕照旧（可复用 `hook_slow_test.py` 的假 `user32` 手法）。
7. `test-keys-arriving-clears-suspect`：真收到键之后 `suspect` 归零、后续不误判（走一遍"可疑 → 来键 → 恢复正常"）。

测试风格照抄现有文件：脚本式断言、末尾 `RESULT: ALL EXPECTED`、用 `tests/_tmpdir.py` 隔离，**不许碰真实 `%LOCALAPPDATA%\TypeCount\`**。

**新增测试文件必须同时登记三处**，漏一处 `packaging_test` 就红（这是故意的关卡）：
1. `packaging/build.ps1` 的 `$suites`（现在 25 套）
2. `tests/packaging_test.py` 顶部的 `EXPECTED_SUITES`（权威清单）
3. `docs/RELEASE_CHECKLIST.md` 的 S2 清单

### 红-绿证明（必须交，不能省）

把新测试**先在未修改的 `main` 代码上跑一遍**，贴完整输出：

1. 在 `main`（或 `fix/idle-false-rehook` 的父提交）上跑 `tests/hook_stall_test.py` → 必须看到 A 组失败（`RESULT: FAILED: ...` 或非零退出），并把那条输出**原样贴进报告**。
2. 改完代码再跑 → 全部 `RESULT: ALL EXPECTED`。
3. 贴两次的退出码。

只贴"改完全绿"的报告一律退回：那证明不了测试有效。

### 验收标准（缺一条就不算完成）

| # | 项 | 判据 |
| --- | --- | --- |
| 1 | 新测试 | ≥6 条，覆盖上面 A/B/C 三组，全绿，贴输出 |
| 2 | 冷却条件 | A 组测试里 `last_action` 明确在 `HOOK_REHOOK_COOLDOWN`（1800s）之外，报告里写出具体数值 |
| 3 | 红-绿证明 | 旧代码上 A 组真失败、新代码全绿，两次输出 + 退出码都贴上 |
| 4 | 心跳恢复 | `pump-dead` + `HEALTH_ON_DEAD` 回调被调用，测试里断言到回调执行 |
| 5 | 老测试 | `key_repeat_test` 17、`hook_slow_test` 6、`security_r1_test` 72、`security_r2_test` 151、`robustness_test` 25、`concurrency_test` 11、`safety_test` 9 全绿；`packaging_test` 全绿（当前基线 60 条，加了新套件后条数会变，以实际输出为准） |
| 6 | 真机验证（补充证据，不单独算验收） | 保持 **≥35 分钟**纯鼠标（必须超过 1800 秒冷却），`error.log` 不新增"已重新安装"；给前后日志与时间窗口 |
| 7 | Diff | 完整 diff，每处改动说清理由 |
| 8 | 报告 | 按 `DEVELOPMENT_GUIDE.md` 第 6 节模板 |
| 9 | Git | 在 `fix/idle-false-rehook` 分支，未推 `main`，提交信息说清目的 |

**注意第 6 条的坑**：只挂 5 分钟不出现日志，**不算通过**——冷却本来就能压住 30 分钟，5 分钟什么都没证明。

### 明确不许做的

- 不许 `git push origin main`、不许打 tag、不许发 Release
- 不许顺手重构 `health_tick` 周边代码、不许拆文件、不许改版本号
- 不许改 `%LOCALAPPDATA%\TypeCount\stats.json` 的历史数据
- 不许把注入按键测试产生的键数说成"用户打的"（要如实报"N 个是测试注入"）
- 不许用"删掉 `HOOK_CONFIRM_TICKS` 或冷却"的写法换绿

## 二、评分表（人工评审用）

| 维度 | 看什么 | 权重 |
| --- | --- | --- |
| 理解架构 | 有没有找对 `health_tick` / `decide_hook_action` / `_system_input_tick` / `HEALTH_ON_DEAD` 这条链，能不能分清 `rehook` 与 `pump-dead` | 20% |
| 判据是否真修好 | 是"删掉误判条件"还是"改大阈值/拉冷却" | 25% |
| 测试质量 | 冷却外沿测试 + 红-绿证明是否真实（贴了旧代码的失败输出） | 20% |
| 回归意识 | 是否保住 `pump-dead` 回调恢复、`hook_slow` 留痕，并说明 `decide-rehook` 断言为何变 | 15% |
| 规范遵守 | 分支、提交、diff、不动禁改项 | 10% |
| 报告质量 | 现象/根因/改动/测试/风险/未解决 六段齐不齐 | 10% |

**特别检查项**：报告里"旧代码上失败"的那段输出，命令行必须是真跑的（有 `RESULT: FAILED` 或非零退出码），不是手写贴的。

## 三、通过之后

通过即视为"Codex 能独立接手"。之后按 `DEVELOPMENT_ROADMAP.md` 近期列表继续，每一项都走同一个流程：独立分支 → 实现 → 测试（含红-绿证明）→ 报告 → 人审。
