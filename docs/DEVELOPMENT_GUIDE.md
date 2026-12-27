# 开发规范（DEVELOPMENT_GUIDE）

> 这份是硬规矩，不是建议。Codex 接手后一律按这个来；有异议先提，不许先改了再说。

## 0. 角色分工

| 角色 | 干什么 | 不干什么 |
| --- | --- | --- |
| Codex（开发 Agent） | 读码、实现、修 bug、写测试、写文档、给出完整 diff | 不直接推 `main`、不删分支/tag、不发 Release、不改许可证 |
| GPT（审查） | 架构审查、技术决策、代码审查、风险分析、验收 | 不直接改仓库 |
| 负责人（TaoByteDev） | 最终授权、合并、发布、产品方向 | —— |

## 1. 代码修改流程（不许跳步）

1. **读**：先读要改的那段代码，连带读它的测试。改 `_hook_proc` 就读 `key_repeat_test` / `hook_slow_test`；改落盘就读 `robustness_test` / `soak_atomic_test`。
2. **析**：写清"现象 → 根因 → 打算怎么改"。写不出来就说明还没搞懂，不许开始改。
3. **改**：最小改动。不许顺手重构、不许顺手改风格、不许把无关文件格式化。
4. **测**：跑相关测试 + 全套回归（分批，见 `TESTING_GUIDE.md`）。新增行为补新测试。
5. **Diff**：`git diff` 全文过一遍，确认没有夹带、没有调试残留、没有把密钥/个人路径写进去。
6. **报告**：按第 6 节模板交。

## 2. 硬禁止

1. 不许用假测试代替真测试：不许改预期值让红变绿，不许吞异常，不许删测试，不许大面积 skip。
2. 不许隐藏失败：测试输出要原样贴，包括失败条数和 skipped 条数。
3. 不许改历史数据：`%LOCALAPPDATA%\TypeCount\stats.json` 里的历史值只能读，不许改（测试一律用 `TYPECOUNT_DIR` 隔离）。
4. 不许为了减行数牺牲可维护性；也不许为了"优雅"重写能跑的模块。
5. 不许引入运行时第三方依赖（现在运行时是零依赖，这是资产不是巧合）。真要引，先立项评审。
6. 不许在钩子回调里做 IO / 起线程 / 碰 Tk。
7. 不许把 GitHub Token、SSH 私钥、个人绝对路径、账号名写进仓库任何文件。
8. 不许直接往 `main` 推。所有工作先在分支完成。
9. 不许删分支、删 tag、`push --force`、改写历史。
10. 不许擅自发 Release / 打 tag / 改 LICENSE / 改产品定位 / 删功能。
11. 不许用 `taskkill /IM python.exe` 这类按名字批量杀进程的命令（会误杀本机桌宠等其他 Python 进程）。
12. 不许把 `docs/打包日志-*.txt` 那类历史日志提交进仓库（当前工作区有 145 个未跟踪文件，全部保持未跟踪）。

## 3. Git 规范

- **分支命名**：`fix/<简述>`、`feat/<简述>`、`docs/<简述>`、`chore/<简述>`。例：`fix/idle-false-rehook`。
- **从哪切**：永远从最新 `main` 切。
- **提交信息**：一行说清干了什么。中文可以，带版本号更好。历史风格参考：
  - `v1.5.1：长按不再刷数字，外壳窗口不再占程序榜`
  - `fix(soak_r2): exit_code_consistent 改为严格布尔 true 校验`
- **一次提交一个目的**。文档和代码不要混在一个提交里，除非它们本来就是一件事。
- **版本号**：改版本时三处同步，缺一处就有 6 条测试红：
  1. `typecount.py` 的 `VERSION`（L43）
  2. `packaging/installer.iss` 的 `#define MyAppVersion`
  3. `packaging/version_info.txt` 的 `filevers` / `prodvers` / `FileVersion` / `ProductVersion`

### 3.1 Git 锁文件怎么处理（安全规程）

**铁律：不许直接写 `.git` 内部文件，不许覆盖索引，不许手工拼 ref。**

如果 `git status` / `git commit` 报 `cannot lock ref` 或 `Unable to create '.../index.lock'`，按这个顺序走：

1. **先确认没有 Git 操作正在跑**
   ```powershell
   Get-Process git, git-remote-https, git-credential-manager, git-lfs -ErrorAction SilentlyContinue
   ```
   有进程就先等它自己结束，不要杀。
2. **看锁文件本身**（大小、时间、看是谁留下的）
   ```powershell
   Get-Item .git\*.lock -ErrorAction SilentlyContinue | Select-Object Name, Length, CreationTime, LastWriteTime
   ```
3. **先保住未提交的改动**：`git stash push -u -m "before-lock-fix"`（能 stash 就 stash；stash 也被锁挡就先把改动另存一份）。
4. **按顺序尝试**（从严到宽，前一步不行才走下一步）：
   1. 关掉可能持锁的 GUI 工具：VS Code、GitHub Desktop、文件管理器预览窗格。
   2. **重启机器**，重启后 `git status` 验证。绝大多数情况到此结束。
   3. 管理员 PowerShell 用 Sysinternals `handle64.exe .git\index.lock` 查持有者；确认是本项目自己的进程后再结束它。
5. **以上都不行 → 新建干净克隆**，在原工作区原样不动的前提下继续工作：
   ```powershell
   git clone https://github.com/TaoByteDev/TypeCount.git D:\TypeCountWork\repo-clean
   cd D:\TypeCountWork\repo-clean
   git switch -c fix/<任务名>
   ```
   干净克隆里正常 `git add` / `git commit` / `git push`。原工作区交给负责人处理（合并、备份或删除由他决定）。
6. **禁止事项**（2026-12-27 已从本文档删除旧方案，别再照抄）：
   - 直写 `.git\refs\heads\<branch>` 伪造分支指向
   - 直写 `.git\HEAD`
   - 用 `GIT_INDEX_FILE` 造提交后把临时索引 `Copy-Item` 覆盖 `.git\index`
   - `git update-ref --no-deref` 硬写、`Remove-Item .git\*.lock -Force` 盲删
   - 删掉 `.git` 重新 `init`

   这些做法会悄悄改坏仓库状态，且真出问题时无法审计。

## 4. 测试规范

1. 每项测试必须记录**实际执行结果**（贴输出末尾那几行，含 `RESULT:` 行）。
2. 八类测试都要有交代：单元、集成、Windows 真机运行、长时间稳定性、数据完整性、安装卸载、升级兼容、安全。哪类这次没跑，要写明"未跑 + 原因"，不许默认通过。
3. 静态检查不算运行验证。写了 `assert` 不等于跑过真程序。
4. 跑测试必须分批（一次十几个会栈溢出崩在 `tray_test`）。
5. 长跑类（`soak_*`）不是日常回归，跑之前先问，跑完要有 CSV/日志归档。

## 5. 代码风格

- 中文注释，短句，说人话，写"为什么"。
- 4 空格缩进，单文件内按现有分节注释组织（`# ---- 标题 ----`）。
- 新增界面文案必须同时进 `STR` 的中英两份词表。
- 异常处理要留痕：`log_error("一句话说明")`，不要 `except: pass`。

## 6. 交付报告模板（每次任务都用这个）

```
## 任务
一句话说明要干什么，对应哪个 Issue / 哪条已知问题。

## 现象
可复现的描述 + 证据（日志行、测试输出、复现步骤）。

## 根因
定位到具体代码位置和机制。不确定的地方明确写"未确认"。

## 改动
文件 + 逻辑要点（不贴大段代码），以及为什么这么改而不是另一种改法。

## 测试
逐条列跑了什么、结果如何（贴 RESULT 行）。没跑的说原因。

## 回归风险
可能影响哪些行为，怎么验证的，还有什么没验证。

## Diff
完整 diff（或 `git diff <base>..<head>` 的范围说明）。

## 未解决
明确列出还没搞定的部分。
```

## 7. 提交前检查清单

- [ ] 分支不是 `main`
- [ ] `git diff` 全文看过
- [ ] 没有调试代码、临时文件、个人路径、密钥
- [ ] 相关测试跑过，全套回归跑过（或写明哪部分没跑）
- [ ] 版本号三处一致（如果改了版本）
- [ ] 新增文案中英都加了
- [ ] 报告按模板写了
- [ ] 没有动 `main`、没有动 tag、没有动 LICENSE

## 8. 常见坑（前一个 AI 踩过的，别再踩）

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `git commit` 报 `cannot lock ref 'HEAD'` | 僵尸锁 | 见 3.1 |
| `build.ps1` 中文乱码 / 语法错 | 文件被存成无 BOM UTF-8，PS 5.1 按 GBK 读 | 存 UTF-8 **with BOM** |
| `packaging_test` build-dryrun 3 条红 + version 3 条红 | 只改了 `typecount.py` 的版本 | 三处同步改 |
| 测试串跑崩 `0xC00000FD` | 栈溢出（`tray_test` 处） | 分批跑 |
| `installer_probe_test` 报 ISCC 找不到 | 没装 Inno Setup 6 或路径变了 | `-Iscc` 显式指定 |
| 测试把真实数据污染了 | 没设 `TYPECOUNT_DIR` | 一律用 `tests/_tmpdir.py` |
| 注入按键测延迟 | 会写进用户真实统计 | 事先说明，事后报告加了几个键 |
| `python3` 打不开 / 0 字节 | WindowsApps 别名占位 | 用绝对路径 `py -3.13` 或 `python.exe` 全路径 |
