# 正式发布前验收清单

用途：每次要对外发布时，按顺序过一遍。**任何一项没过，就不发。**

> 三条硬规矩，先写在这儿：
> 1. **构建成功不等于安装验证成功。** `build.ps1` 跑通只说明包出来了，不说明它能装、能跑、能卸。
> 2. **模拟测试不等于真机测试。** 单元测试/注入测试通过，不代表在干净 Windows 上装得好。
> 3. **本清单里的「真机」项必须在干净系统上做**（虚拟机快照 / 全新用户），在本机日常环境上跑只算冒烟，不算验收。

---

## 0. 阶段划分

| 阶段 | 内容 | 在哪做 | 结论怎么写 |
| --- | --- | --- | --- |
| S1 源码检查 | 版本一致性、语法、依赖 | 开发机 | 源码检查 |
| S2 自动化测试 | 25 套测试 | 开发机 | 自动化测试 |
| S3 构建 | PyInstaller + Inno Setup | 开发机 | 构建 |
| S4 包完整性校验 | SHA-256、包内容、清单 | 开发机 | 静态检查 |
| S5 干净机安装 | 全新安装、启动、快捷方式 | **干净 Windows** | 真机安装测试 |
| S6 数据保留 | 已有数据不被覆盖 | **干净 Windows** | 真机数据测试 |
| S7 升级 | 旧版→新版 | **干净 Windows（先装旧版）** | 真机升级测试 |
| S8 卸载 | 保留数据 / 删除数据 两条路 | **干净 Windows** | 真机卸载测试 |
| S9 安全检查 | 隐私、网络、权限 | 开发机 + 干净机 | 安全 |
| S10 发行页面 | Release 文案、校验值 | GitHub 网页 | 人工核对 |

---

## S1 源码检查

- [ ] `typecount.py` 里 `VERSION` = 本次要发的版本
- [ ] `packaging/installer.iss` 的 `MyAppVersion` 一致
- [ ] `packaging/version_info.txt` 的 `FileVersion` / `ProductVersion` / `filevers` 一致
- [ ] `python -m py_compile typecount.py` 通过
- [ ] 无 `TODO` / `FIXME` / 调试 `print` 残留
- [ ] `typecount.py` 无第三方运行时依赖（`privacy_test` 用 stdlib 差集校验）

判定：三项版本号一致 + 语法通过 = S1 通过。
（`build.ps1` 自带版本闸，不一致会直接 throw，不会出包。）

## S2 自动化测试

- [ ] `packaging\build.ps1 -DryRun` 能列出 **25 套**测试（确认关卡清单完整；少于 25 就是有人漏注册）
- [ ] 25 套全过：`security_r1` / `security_r2` / `concurrency` / `ui` / `tray` / `state` / `resource` / `message_loop` / `icon` / `preview` / `safety` / `security_fix` / `packaging` / `installer_probe` / `privacy` / `robustness` / `i18n` / `key_repeat` / `hook_slow` / `soak_metrics` / `soak_atomic` / `soak_finalize` / `soak_retention` / `soak_exitcode` / `soak(1min)`
- [ ] `tests\packaging_test.py` 的 `build-dryrun-plans-tests` 报 `suites=25 列出=25 问题=无`（它会逐个核对套件名、查重复、查总数，跟清单不一致就红）
- [ ] 每套都输出 `RESULT: ALL EXPECTED` 且退出码 0
- [ ] 没有 `SKIP` 被当成 `PASS`（`privacy_test` 的两条 SKIP 只在未构建时出现，构建后应转成 PASS）
- [ ] 新增测试文件后跑过 `packaging_test`：`tests\*_test.py` 只要没注册进 `build.ps1` 的 `$suites`，`build-gate-covers-every-test-file` 必红

判定：有失败就停，不许 `-SkipTests` 出包。`-DryRun` 只证明"会跑哪些"，**不等于测试通过**。

## S3 构建

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

- [ ] 日志开头有 `VERSION-CONSISTENT`
- [ ] 日志有 `TESTS=SUMMARY pass=25 unverified=0 fail=0`
- [ ] 日志没有 `TESTS=SKIPPED`
- [ ] 产物：`dist-installer\TypeCount_Setup.exe` + `.sha256` + `SHA256SUMS.txt`
- [ ] 旧包被备份到 `dist-installer.prev-<时间戳>\`（不许直接覆盖掉唯一可用的一份）

## S4 包完整性（静态检查，不是安装验证）

- [ ] `SHA256SUMS.txt` 里的值与 `Get-FileHash` 一致
- [ ] `dist\TypeCount\` 里只有 `TypeCount.exe` 一个可执行，无 `*.py` / `*.md` / 测试文件
- [ ] 无 `libcrypto` / `libssl` / `curl` / `sqlite3` 等不该有的 DLL
- [ ] 安装包清单是 `asInvoker`，不是 `requireAdministrator`
- [ ] 安装包体积与上一版相比没有异常暴涨（>20% 要查清原因）
- [ ] **安装包 EXE 不入库**（`.gitignore` 已含 `*.exe`，仍要 `git status` 确认）

## S5 干净机安装（真机测试）

前提：干净的 Windows 10/11 64 位，**没有装过 TypeCount，没有装 Python**。

- [ ] 双击安装包能正常打开向导（首次可能弹 SmartScreen，属预期）
- [ ] 默认路径 `%LOCALAPPDATA%\Programs\TypeCount` 安装成功
- [ ] 不弹 UAC
- [ ] 开始菜单出现 TypeCount 组（含卸载入口）
- [ ] 勾选任务时桌面快捷方式出现、开机自启项出现
- [ ] 装完能启动，托盘出现图标
- [ ] 主界面能打开，标题与版本号正确
- [ ] 首次启动弹出隐私说明，确认后不再弹
- [ ] 真实敲键盘，主界面数字会增加（**这条只能在真机做**）

判定：以上全过才算「装得上、跑得起来」。缺一条就是阻塞项。

## S6 数据保留（真机测试）

- [ ] 先在干净机上造一份已有数据（装旧版跑一会儿，或手工放 `stats.json`）
- [ ] 覆盖安装新版后，`stats.json` 内容与升级前一致（比对 SHA-256）
- [ ] 安装目录里不出现 `stats.json`（数据不许写进程序目录）
- [ ] 设置项（前台程序名开关）升级后保持原值

## S7 升级（真机测试）

- [ ] 干净机先装**上一版**，跑出一些数据
- [ ] 直接运行新版安装包（不卸载）
- [ ] 升级后版本号变成新版
- [ ] 历史数据仍在、统计接着累加
- [ ] 快捷方式、自启项状态没被意外改变
- [ ] 升级过程中若程序在运行，安装程序能处理（或给出明确提示）

## S8 卸载（真机测试，两条路都要走）

**路径 A：保留数据**
- [ ] 卸载有中文询问框，默认按钮是「否」
- [ ] 选「否」后：程序目录删除、开始菜单清除、桌面快捷方式清除、自启项清除
- [ ] `%LOCALAPPDATA%\TypeCount\stats.json` 仍在，内容未变
- [ ] 重装后历史数据接上

**路径 B：删除数据**
- [ ] 选「是」后 `%LOCALAPPDATA%\TypeCount\` 整个消失
- [ ] 静默卸载默认保留数据；`/DELETEDATA=1` 才删

- [ ] 卸载后「已安装的应用」里没有残留条目

## S9 安全检查

- [ ] 日志里没有按键内容（`privacy_test` 的 `log-no-keystrokes`）
- [ ] 产物无网络模块（`privacy_test` 的 `no-network-import`）
- [ ] 数据目录 ACL 去掉了 Everyone（`privacy_test` 的 `stats-acl`）
- [ ] 安装目录无 Everyone / Users 写权限（`verify.ps1` T4）
- [ ] 程序不读剪贴板、不截屏、不记窗口标题（代码审查 + 审计报告）
- [ ] 安装包不捆绑其他软件（`[Files]` 段只有 onedir 产物 + 1 个 vbs）
- [ ] 无遥测、无自动更新（代码审查）

## S10 发行页面

- [ ] Release 标题与版本号一致
- [ ] 说明使用 `docs/RELEASE_NOTES_DRAFT.md` 的内容
- [ ] 附上 `TypeCount_Setup.exe` 的 SHA-256（与包一致）
- [ ] 系统要求、已知问题写清楚
- [ ] 下载说明里写清「只从本页下载」
- [ ] **发布前再确认一次：安装包 EXE 没被提交进仓库**

---

## 发布动作（只有全部通过才做）

- [ ] 打 tag（`v1.4.x`）
- [ ] 创建 GitHub Release，上传安装包与校验文件
- [ ] 在 Release 说明里写明 SHA-256

> 打 tag / 建 Release / 上传安装包是**不可撤销的公开动作**，必须由项目所有者本人拍板执行。

---

## 当前阻塞项（截至 v1.4.7 发行准备）

1. **没有代码签名证书** → SmartScreen 会拦，普通用户需要点「仍要了解 → 仍要运行」。这是首个正式版最大的体验缺口。
2. **S5–S8 四项真机验收尚未在干净 Windows 上做过**（只有开发机 + `verify.ps1` 的部分自动化）。
3. **仓库没有 LICENSE 文件** → 用户不知道能怎么用、能不能商用。
4. **没有 EULA / 安装向导许可页**（可选，但正式发行通常要有）。
5. **安装包未做过杀毒软件多引擎扫描**（VirusTotal 之类），误报情况未知。

以上 1–3 建议在首个正式版前解决；4–5 建议至少做一次记录。