# 测试指南（TESTING_GUIDE）

- 基线版本：`1.5.2`（`2aa52a2`）
- 本文所有条数与"全绿"结论，都是 2026-12-27 在本机真跑出来的，不是抄的。

## 一、测试体系长什么样

- **脚本式断言**，不是 pytest/unittest。每个测试文件独立可跑，末尾打印 `RESULT: ALL EXPECTED`，失败会打印 `RESULT: N FAILED` 并非零退出。
- 靠 `tests/_tmpdir.py` 给每次运行开独占临时目录，跑完只删自己那份，还会打印 `CLEANUP-OK n dirs`。
- 全部是 Python 源码直跑，不需要先打包。少数用例会 import 真 `typecount` 模块并用假 `user32` 替换。
- 没有 CI，全部本机手工跑。

## 二、环境准备

```powershell
cd D:\TypeCountWork\repo
$env:PYTHONIOENCODING="utf-8"; $env:PYTHONUTF8="1"
py -3.13 tests\i18n_test.py
```

- Python：3.13 实测；最低 3.9（`build.ps1` 的 `MinPythonMinor`）。
- 编码变量必须设，否则中文输出会乱码、个别断言会因为编码差异假红。
- `installer_probe_test` 需要 Inno Setup 6 的 `ISCC.exe`（本机在 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`），没有会 skip 掉 iss-compiles 那条。
- `preview_test` 需要 Pillow。

⚠️ **必须分批跑**。一条 PowerShell 命令里串跑十几个文件，会以 `0xC00000FD`（栈溢出）崩在 `tray_test`。单跑没问题。

**加测试文件时三处必须同步**：`packaging/build.ps1` 的 `$suites`、`tests/packaging_test.py` 顶部的 `EXPECTED_SUITES`、`docs/RELEASE_CHECKLIST.md` 的 S2 清单。漏一处门槛就红。

**打包门槛是 25 套**（`packaging/build.ps1` 的 `$suites`，2026-12-27 从 22 套补齐 `i18n` / `key_repeat` / `hook_slow`）。`tests/packaging_test.py` 里有三条硬校验：`build-dryrun-plans-tests` 用 `-DryRun` 实测列出套件名并逐条核对；`build-gate-covers-every-test-file` 要求 `tests/*_test.py` 全部注册（漏一个就红）；`build-dryrun-detects-*` 三条证明核对逻辑本身不会瞎通过。加测试文件时不改 `$suites` 会直接被门槛打回。

## 三、全套清单（2026-12-27 实跑结果）

| 文件 | 条数 | 覆盖什么 | 类型 |
| --- | --- | --- | --- |
| `i18n_test.py` | 33 | 词表完整性、语言解析优先级、切换、单位双语、安装器语言 | 单元 |
| `key_repeat_test.py` | 17 | 长按自动重复过滤、外壳窗口降噪（含用真 `KBDLLHOOKSTRUCT` 喂 `_hook_proc`） | 单元 + 集成 |
| `hook_slow_test.py` | 6 | 钩子回调变慢留痕（假 `user32` 模拟 `CallNextHookEx` 变慢） | 单元 |
| `state_test.py` | 8 | 监听状态准入 | 单元 |
| `message_loop_test.py` | 4 | `GetMessageW` 返回 0 / -1 的退出语义 | 单元 |
| `resource_test.py` | 8 | 托盘图标与窗口资源生命周期 | 集成 |
| `tray_test.py` | 15 | 托盘菜单、暂停/恢复、关窗收托盘、数据完整性 | 集成 |
| `ui_test.py` | 8 | 主界面渲染、行高、无网络注入 | 集成 |
| `concurrency_test.py` | 11 | 并发计数不丢、报告失败重试、Tk 回调异常 | 集成 |
| `robustness_test.py` | 25 | 坏 stats.json、异常回调、schema 清洗、原子写容错 | 数据完整性 |
| `privacy_test.py` | 9（skip 2） | 隐私边界、安装边界、应用名抹除 | 安全 |
| `safety_test.py` | 9 | 安全审查基线（含 `vkCode` 上限） | 安全 |
| `security_fix_test.py` | 306 | v1.4.1 安全修复全量回归 | 安全 |
| `security_r1_test.py` | 72 | v1.4.4 第一轮安全整改回归（含 version-* 三条、decide-rehook） | 安全 |
| `security_r2_test.py` | 151 | v1.4.5 第二轮安全整改回归 | 安全 |
| `packaging_test.py` | 55 | 打包工具链、构建 dry-run、许可与声明文件存在性 | 打包 |
| `installer_probe_test.py` | 58 | `installer.iss` 真编译（iss-compiles）+ 安装器结构断言 | 安装 |
| `icon_test.py` | 6 | 图标资源 7 个尺寸、缺失时降级 | 资源 |
| `preview_test.py` | 4 | 预览图绘制（需 Pillow） | 开发工具 |
| **合计** | **805** | 以上 19 个文件 | —— |

长跑/soak 系列（不属日常回归，跑之前先问）：

| 文件 | 干什么 | 时长量级 |
| --- | --- | --- |
| `soak_test.py` | 真 `on_key` 路径长跑、零丢失、内存漂移 | 小时级 |
| `soak_metrics.py` / `soak_metrics_test.py` | 长跑指标口径计算 + 离线回归 | 秒级 |
| `soak_atomic.py` / `soak_atomic_test.py` | 原子写 JSON 的真故障测试 | 秒级 |
| `soak_finalize.py` / `soak_finalize_test.py` | 收尾编排（等线程真退出再允许出报告） | 秒级 |
| `soak_retention_test.py` | 长跑证据保留（`_tmpdir.retain`） | 秒级 |
| `soak_r2/*` | 第二轮长跑框架、观察者、退出码一致性 | 小时级 |

## 四、八类测试怎么落地

| 类型 | 落在哪 | 备注 |
| --- | --- | --- |
| 单元测试 | 大部分 `*_test.py` | 用假 `user32`/假路径隔离 |
| 集成测试 | `tray_test`、`ui_test`、`concurrency_test`、`resource_test` | 真建 Tk 窗口 |
| Windows 真机运行 | 手动：`pythonw typecount.py` + 真按键 + 看 `--stats` | **没有自动化**，每次要写明"本机源码版真跑" |
| 长时间稳定性 | `soak_test.py`、`soak_r2/` | 8 小时记录见 `docs/长跑最终报告-v1.4.1.md` |
| 数据完整性 | `robustness_test`、`soak_atomic_test` | 坏文件留档、原子写 |
| 安装/卸载 | `packaging/verify.ps1` + `installer_probe_test` | verify 会装、跑、卸、验残留 |
| 升级兼容 | `packaging/verify.ps1` 的升级用例 | 装旧版→装新版→验数据还在 |
| 安全性 | `safety_test`、`privacy_test`、`security_fix_test`、`security_r1/r2_test` | 共 547 条 |

## 五、三条铁律

1. **不碰真实数据**：测试一律用 `tests/_tmpdir.py` 或环境变量 `TYPECOUNT_DIR`。真实数据在 `%LOCALAPPDATA%\TypeCount\`，只读。
2. **不改预期值让红变绿**。红就查，查不出就如实报"未通过 + 原因"。
3. **结论只写跑过的**。没跑就写"未跑"，跑了就说跑了什么、结果如何。

## 六、常见红灯原因

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `packaging_test` build-dryrun 3 条 + `security_r1/r2` version-* 3 条一起红 | 版本号只改了一处 | 三处同步（`typecount.py` / `installer.iss` / `version_info.txt`） |
| `installer_probe_test` 少一条 `iss-compiles` | ISCC 没找到 | 装 Inno Setup 6 或 `-Iscc` 指定 |
| 中文全乱码 / 断言假红 | 没设 `PYTHONUTF8` | 设编码变量 |
| 崩在 `tray_test` | 一次串跑太多 | 分批 |
| `cleanup` 报 retained > 0 | 有测试失败需要留证据 | 先看失败再用 `_tmpdir` 清理入口清 |
| 真实数据被改了 | 某用例漏了隔离 | 立刻停下来查，不许继续 |

## 七、测试输出怎么记

每次任务至少贴：

```
===== i18n_test =====
共 33 条，失败 0 条
RESULT: ALL EXPECTED
CLEANUP-OK 1 dirs (retained 0)
```

条数、失败数、`RESULT` 行、`CLEANUP` 行四样齐全，才算"记录了实际执行结果"。
