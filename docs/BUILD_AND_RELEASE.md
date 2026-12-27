# 构建与发布（BUILD_AND_RELEASE）

- 适用版本：`1.5.2`
- 产物：`dist\TypeCount\`（PyInstaller onedir）+ `dist-installer\TypeCount_Setup.exe`（Inno Setup）

## 一、工具链

| 工具 | 本机路径 | 版本要求 |
| --- | --- | --- |
| Python | `C:\Users\<用户>\AppData\Local\Programs\Python\Python313\python.exe` | 3.9+，实测 3.13 |
| PowerShell | `pwsh` 7.x（脚本兼容 5.1） | 7 优先 |
| PyInstaller | `py -m PyInstaller` | 能打 onedir 即可，实测 6.x |
| Inno Setup 6 | `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe` | 6.x |
| Pillow | 只有生成图标/预览图要 | 可选 |

`build.ps1` 会自动探测 Python 与 ISCC，探不到会列出"试过哪些位置"。也可以显式传 `-Python` / `-Iscc`。

## 二、构建

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

| 参数 | 作用 |
| --- | --- |
| `-DryRun` | 只做检查 + 打印测试计划，不打包 |
| `-SkipTests` | 跳过测试（日志里会留 `SKIPPED` 标记，不许悄悄用） |
| `-TestTimeoutSec` | 单测超时，默认 600 |
| `-Python` / `-Iscc` | 显式指定工具链 |
| `-MinPythonMinor` | 低于此小版本直接停，默认 9 |

流程：读 `VERSION` → 探测工具链 → 跑测试（超时算失败）→ PyInstaller（`packaging\typecount.spec`，onedir，带图标与版本信息，隐藏控制台）→ ISCC 编译安装器 → 产物落 `dist\` 与 `dist-installer\` → 日志写 `docs\打包日志-v<版本>-<时间戳>.txt`（**这类日志不入库**）。

> 文件编码：`build.ps1` / `verify.ps1` 必须 **UTF-8 with BOM**，否则 Windows PowerShell 5.1 按 GBK 解析中文注释直接报错。`installer.iss` 现在是 UTF-8 BOM + LF，ISCC 编译正常，别随手改行尾。

## 三、安装包做了什么

`packaging/installer.iss` 要点：

- `AppId={{6D2B1F2E-6E0B-4F5B-9E4C-3F5C7E1A9B21}`，固定 GUID，升级能覆盖旧版。
- `PrivilegesRequired=lowest`：**按用户安装，不弹 UAC**，装到 `{localappdata}\Programs\TypeCount`。
- `ArchitecturesAllowed=x64compatible`。
- 语言：简体中文（`languages\ChineseSimplified.isl`）+ English（`compiler:Default.isl`），`ShowLanguageDialog=no`，按系统语言走。
- 可选任务：桌面图标（默认不勾）、开机自启（默认不勾，勾了写 `{userstartup}\TypeCount` → `wscript.exe TypeCount_Start.vbs`）。
- 卸载：删程序目录、删快捷方式；删数据目录走"从卷根起查祖先链 + 规范化比对"的安全逻辑（`75e63b6`、`3ad36bd`），不是简单 `Remove-Item`，防手滑删错目录。

## 四、安装包验证

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\verify.ps1
```

- 全程用独立 `TYPECOUNT_DIR` 隔离，**不碰真实数据**。
- 报告写 `docs\安装测试-v<版本>-<时间戳>.txt`。
- 覆盖：静默安装、首次启动、托盘出现、自启项、数据隔离、升级覆盖、卸载、卸载后残留、`/DATADIR` 参数、路径安全、退出码。
- `Run()` 统一带超时，超时杀整棵进程树；**超时与失败分开记**，超时的 `ExitCode` 是 `$null`，不许当 0 用。

历史记录：v1.4.1 时是 22 项安装验证（`docs/安装测试-v1.4.1.md`），现在以脚本实际输出为准。

## 五、版本号怎么改

三处，缺一处就有 6 条测试红：

1. `typecount.py` → `VERSION = "1.5.2"`
2. `packaging/installer.iss` → `#define MyAppVersion "1.5.2"`
3. `packaging/version_info.txt` → `filevers=(1,5,2,0)`、`prodvers=(1,5,2,0)`、`FileVersion`、`ProductVersion` 四处

改完跑 `packaging_test.py` + `security_r1_test.py` + `security_r2_test.py` 验回绿。

## 六、发布纪律

1. **不许擅自发 Release、不许擅自打 tag**。现状：只有 `v1.1.0`–`v1.3.5` 有 tag，`v1.4.x`/`v1.5.x` 没有；GitHub 上没有任何 Release。
2. 不许直接往 `main` 推。合并由负责人做。
3. 不许删旧 tag、旧分支。
4. 发布前对照 `docs/RELEASE_CHECKLIST.md` 与 `docs/发布前检查清单.md`。
5. 变更摘要写进 `docs/RELEASE_NOTES_DRAFT.md`（按版本分段），发版时再搬。

## 七、产物校验

- 两次构建哈希天然不同（PyInstaller 打包带时间戳），历史上记录过"三次构建同源不同哈希"，这是正常现象，不是构建坏了。
- 安装包大小、SHA256 记在发版记录里。

## 八、构建失败的常见原因

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `读不到 VERSION` | `typecount.py` 被改动破坏 | 检查 `^VERSION = "..."` 这行 |
| `找不到 Python` | 探测失败 / 商店占位程序 | 显式 `-Python` 传真解释器路径 |
| ISCC 阶段失败 | `MyAppVersion` 与 `VERSION` 不一致，或 `languages\ChineseSimplified.isl` 缺 | 对齐版本、确认语言包在 |
| 测试阶段失败 | 就是测试红了 | 先修测试，不许 `-SkipTests` 蒙过去 |
| 中文乱码 | 脚本被存成无 BOM | 存回 UTF-8 with BOM |
