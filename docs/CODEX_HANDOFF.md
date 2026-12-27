# Codex 交接书（CODEX_HANDOFF）

> 这份文档写给接手的 AI 编程 Agent（Codex）。目标：**只看仓库 + 这份文档，就能独立干活**，不需要翻阅之前和别的 AI 的聊天记录。
>
> 写于 2026-12-27，基线提交 `2aa52a2`，版本 `1.5.2`。
> 文中每条结论都来自真实源码、真实测试或真实运行记录；无法核实的会明确标「待核实」。

## 0. 三十秒读完

- 一个单文件 Windows 工具：`typecount.py`，3391 行，纯标准库 + tkinter + ctypes。
- 后台低级键盘钩子只数次数，不记内容；5 秒落一次盘；每晚 22:00 弹卡片。
- 数据在 `%LOCALAPPDATA%\TypeCount\`，四个文件：`stats.json` / `settings.json` / `daemon.pid` / `error.log`。
- 26 个自研测试脚本，脚本式断言（不是 pytest），全绿是合入门槛。
- 打包：PyInstaller（onedir）+ Inno Setup 6，产出 `TypeCount_Setup.exe`，按用户安装、不提权。
- 没有 CI、没有 Issue/PR 历史、只有一个 `main` 分支、11 个 tag（只到 v1.3.5）。

## 1. 项目定位

个人打字量统计小工具，面向 Windows 单用户桌面。产品卖点只有三条：

1. **轻**：常驻内存约 30–35 MB，钩子回调耗时微秒级。
2. **私**：本地 JSON，不联网，不存按键内容，应用名可以一键抹掉。
3. **稳**：长跑 8 小时零丢失（`docs/长跑最终报告-v1.4.1.md`），异常有日志有兜底。

不做的：跨平台、云同步、账号、排行榜、按键内容分析。

## 2. 当前版本

| 项 | 值 |
| --- | --- |
| 版本 | `1.5.2`（`typecount.py` 的 `VERSION`、`packaging/installer.iss` 的 `MyAppVersion`、`packaging/version_info.txt` 四处，三份文件必须同步） |
| 基线提交 | `2aa52a2`（"v1.5.2：钩子卡顿留痕，重装冷却拉长"） |
| 许可证 | MIT（v1.4.8 起；v1.4.7 及更早为 GPL-3.0，已发布的旧版本不可撤回） |
| 运行实例 | 本机源码版 `pythonw typecount.py`，写这份文档时 pid 20492 |
| Python | 开发用 3.13；代码最低 3.9（`build.ps1` 的 `MinPythonMinor=9`） |

## 3. 技术栈

- 语言：Python 3（单文件，无包结构）
- GUI：`tkinter`（主界面 + 报告卡片，Canvas 手绘）
- 系统调用：`ctypes`（`user32` / `kernel32` / `advapi32` / `shell32`）
- 托盘：手写 `Shell_NotifyIconW`，不用第三方库
- 存储：`json` + `os.replace` 原子写
- 打包：PyInstaller（onedir）+ Inno Setup 6（`ISCC.exe`）
- 测试：自研脚本式断言，无 pytest/unittest 依赖
- 运行时第三方依赖：**零**（`typecount.py` 只 import 标准库）

## 4. 项目架构

详见 `PROJECT_ARCHITECTURE.md`。这里只给最必要的：

```
主线程(Tk) ──after──> tick() ──> flush_once() ──> Store ──> stats.json
hooked-pump 线程（钩子 + 消息循环）──> on_key() ──> PEND
hook-health 线程 ──> decide_hook_action() ──> 重装/重启钩子
app-resolver 线程 ──> 窗口句柄 → 进程名（可能阻塞，所以单开线程）
报告线程（临时）──> 独立 Tk root + mainloop
```

## 5. 核心模块说明（都在 `typecount.py` 一节一节排着）

| 分节 | 干什么 | 改它之前必须知道 |
| --- | --- | --- |
| 多语言（L51） | `STR` 词表 + `L()` + 语言解析 | 界面不许硬编码中文；新增文案两种语言都要给 |
| 存储（L403） | 数据目录、ACL、pid、settings、Store | 原子写、schema 校验、ACL 加固都在这里，动之前读 `SECURITY_GUIDE.md` |
| 计数器（L1189） | PEND 自增、flush、应用名解析 | `PEND` 与 `Store` 必须同一把锁 |
| 监听状态（L1500） | 状态机、`_hook_proc`、长按过滤 | 回调里禁止 IO；必须 `CallNextHookEx` |
| 报告窗口（L1830） | 卡片渲染、展示调度 | 只由报告线程操作自己的 Tk root |
| 系统托盘（L2261） | 图标、菜单 | 资源要在退出时回收，`resource_test` 会盯 |
| 主循环（L2586） | 单实例、装/卸钩子、WM_PING 探活 | 钩子只能由 hooked-pump 线程装 |
| 健康监控（L2934） | 判活、重装 | 当前误报集中区，见 `KNOWN_ISSUES.md` 第 1 条 |
| 托盘+主界面（L3148） | App、自启、`--stop`、`main()` | `--stop` 有身份核验，不许放宽 |

## 6. 关键代码入口

| 想做什么 | 从这里进 |
| --- | --- |
| 改计数逻辑 | `_hook_proc`（L1692）→ `on_key`（L1617）→ `flush_once`（L1792） |
| 改落盘/schema | `Store`（L1055）、`_clean_day`（L990）、`_atomic_write` |
| 改界面文案 | `STR`（L47 起）、`L()`（L273） |
| 改主界面布局 | `App`（L3168） |
| 改报告卡片 | `render_report`（L1858） |
| 改钩子生命周期 | `start_hook`（L2829）/ `stop_hook`（L2918）/ `install_startup`（L3629） |
| 改判活策略 | `decide_hook_action`（L2947）/ `health_tick`（L2990） |
| 改安装包 | `packaging/installer.iss` |
| 改构建流程 | `packaging/build.ps1`、`packaging/verify.ps1` |
| 加测试 | `tests/`，照现有文件的结构写，末尾打印 `RESULT: ALL EXPECTED` |

## 7. 开发环境搭建

Windows 10/11 x64。需要：

1. Python 3.9+（推荐 3.13），要带 tkinter（官方安装包默认带）。
2. Git（本机 `C:\Program Files\Git\cmd\git.exe`）。
3. 打包才需要：`py -m pip install pyinstaller`、Inno Setup 6（`ISCC.exe`）。
4. 图标预览才需要：`Pillow`（只有 `tools/make_icons.py` 和 `preview_test` 用）。

跑起来：

```powershell
cd <仓库>
py -3.13 typecount.py            # 前台跑，看界面
py -3.13 typecount.py --stats    # 看今天数字
```

**注意**：真跑会加载真实数据目录 `%LOCALAPPDATA%\TypeCount\`。要隔离就设 `TYPECOUNT_DIR`，测试全部靠这个。

## 8. 测试方式

```powershell
cd <仓库>
$env:PYTHONIOENCODING="utf-8"; $env:PYTHONUTF8="1"
py -3.13 tests\i18n_test.py       # 一次跑一个文件
```

⚠️ **不要在一个 PowerShell 命令里串跑十几个测试**，会以 `0xC00000FD`（栈溢出）崩在 `tray_test`。分批跑。

全套基线（v1.5.2 实跑，全部 `RESULT: ALL EXPECTED`）见 `TESTING_GUIDE.md`。

## 9. 构建方式

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1            # 全流程：测试 → PyInstaller → ISCC
pwsh -File packaging\build.ps1 -DryRun                                      # 只检查 + 列测试计划
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\verify.ps1          # 装/卸/升级/隔离运行验证
```

产物：`dist\TypeCount\`（onedir）、`dist-installer\TypeCount_Setup.exe`。两者都在 `.gitignore` 里，不入库。

细节和坑见 `BUILD_AND_RELEASE.md`。

## 10. Git 工作流

仓库：`https://github.com/TaoByteDev/TypeCount.git`，`main` 是唯一长期分支。

规矩（本项目已定，不许自己改）：

1. 每个独立功能/修复一个分支，从最新 `main` 切。
2. **不许直接往 `main` 推**，先在分支上做完、跑完测试、给出完整 diff。
3. 提交信息一行说清干了什么，中文可以，带版本号更好（例：`v1.5.1：长按不再刷数字，外壳窗口不再占程序榜`）。
4. 不许删分支、不许删 tag、不许改写历史、不许擅自发 Release。
5. 版本号一改，三处一起改（`typecount.py` / `installer.iss` / `version_info.txt`），否则 `packaging_test` 与 `security_r1/r2_test` 会有 6 条红。
6. 提交前看一遍完整 diff，不许夹带 `docs/打包日志-*.txt` 这类历史日志（现在有 145 个未跟踪文件，**都不要提交**）。

## 11. 当前开发进度

- v1.1 → v1.5.2 已发布并推送，工作区 tracked 干净。
- 最近三版：v1.5.0 中英双语、v1.5.1 长按去重 + 外壳降噪、v1.5.2 钩子卡顿留痕 + 重装冷却拉长。
- 版本演进全过程见 `CHANGELOG.md`。

## 12. 未完成事项

1. **`v1.4.x` / `v1.5.x` 没有 tag、GitHub 上没有 Release**（只有 v1.1.0–v1.3.5 有 tag）。要不要补、补哪些，等负责人拍板。
2. **没有 CI**：`.github/` 目录不存在，所有测试都是本机手工跑。
3. **安装版没做过真实按键验证**（真机跑的是源码版）。
4. **重启持久性没真测**（只验了文件在，没重启机器）。
5. **许可证是否改 MITNC**：只做了调查，没落地，见 `LICENSE_POLICY.md`。

## 13. 已知问题

完整清单在 `KNOWN_ISSUES.md`。最要紧三条：

1. 空闲时误报"钩子长时间收不到按键"并重装（`error.log` 一天十几条）。
2. 打字延迟的元凶是**别的程序**的低级钩子，不是本项目（已用挂起对比法排除），但上游进程至今没定位。
3. `stats.json` 无 `fsync`，断电最多丢 5 秒。

## 14. 不许随意改的核心设计

| 设计 | 为什么不能动 |
| --- | --- |
| 单文件结构 | 现在就在 3391 行。想拆包必须先立项、单独评审，不许一边修 bug 一边拆 |
| 钩子回调极简 | 回调里加一行 IO 就可能拖慢整条系统钩子链 |
| 只存次数不存内容 | 产品红线，也是安全审计的基础 |
| 原子写 + schema 清洗 | 数据完整性靠它，坏数据自愈靠它 |
| `--stop` 身份核验 | 防止误杀别人的 Python 进程，放宽就是事故 |
| 按用户安装、不提权 | UAC 一提权，安装体验和安全边界都变 |
| i18n 全走 `L()` | 硬编码一处，英文版就漏一处 |
| 测试脚本式、零依赖 | 换成 pytest 等于重写测试体系，得单独立项 |

## 15. 代码质量要求

1. 改之前先读相关代码和测试，别凭猜。
2. 先分析问题再动手；不许为了"看起来干净"顺带重构。
3. 不许把失败改成通过：不许改预期值、不许吞异常、不许 skip 掉红用例。
4. 每个改动都要能说出"哪条测试证明它对"。
5. 新增行为要补测试；改旧行为要同时改测试并说明理由。
6. 注释写"为什么"，不写"这行在干嘛"。
7. 中文注释保持现有风格：短、口语、说人话。

## 16. 接手后的第一批任务（建议顺序）

1. **读**：`PROJECT_ARCHITECTURE.md` → `KNOWN_ISSUES.md` → `TESTING_GUIDE.md`。
2. **跑**：按 `TESTING_GUIDE.md` 分批跑全套，确认基线全绿（这一步就是环境自检）。
3. **做**：`CODEX_VALIDATION_TASK.md` 里那个小 bug（空闲误报重装），在独立分支上完成，附 diff + 测试 + 说明。
4. **报**：按 `DEVELOPMENT_GUIDE.md` 的报告格式交作业，等人审。

## 17. 交接时明说的坑（省你几个小时）

| 坑 | 真相 |
| --- | --- |
| 本机 `.git` 里有 4 个 0 字节僵尸锁 | `index.lock` / `HEAD.lock` / `packed-refs.lock` / `AUTO_MERGE.lock`，`git commit` 会失败。**Codex 接手前先把这四个删掉**（重启机器后一般就能删）。删不掉就用 `commit-tree` + 直写 ref 绕行，做法见 `CODEX_MIGRATION_REPORT.md` |
| `build.ps1` / `verify.ps1` 必须 UTF-8 with BOM | Windows PowerShell 5.1 无 BOM 会按 GBK 读，中文注释直接炸；`installer.iss` 是 UTF-8 BOM + LF，ISCC 能编，改成 CRLF 也能编但别乱动 |
| 改版本号会让 6 条测试变红 | 三处版本文件同步改就好 |
| 长跑测试动辄几小时 | `soak_test.py` 等是长跑框架，不是日常回归，别随手跑 |
| 真实数据目录只有一份 | 测试一律 `TYPECOUNT_DIR` 隔离；**不许动** `%LOCALAPPDATA%\TypeCount\stats.json` 的历史值 |
| 注入按键会进真实统计 | 用 `SendInput` 测东西时，用户的数据会真的 +N，必须事先说明 |
| 桌宠进程不能杀 | 本机另有两个 `pythonw.exe hide_console.pyw`（桌宠），和本项目无关，别按名字批量杀 Python |
