# TypeCount · 每日打字统计

Windows 下的小工具：后台静默记录今天按了多少键（中英文、数字、标点、表情面板全算），每晚 **22:00** 弹一张卡片告诉你今天打了多少。只计数，不记录你打了什么。

当前版本 **v1.4.1（安全修复）**：加了系统托盘和主界面，可以随时暂停/恢复监听，界面上写清当前是「正在监听 / 已暂停 / 初始化中 / 监听异常 / 正在退出」。平时不进 Tk，托盘常驻约 14 MB，打开界面才涨到 20 MB 左右。

v1.4.1 修了第一轮审查留下的五个口子：关闭前台程序名统计**不会**再顺带删掉历史（要删得自己执行 `--forget-apps`，还得加 `--yes` 才真删）；停进程前必须核到命令行里带 `typecount`，不会顺手杀掉别的 python；`TerminateProcess` 失败或进程没真退出时保留 pid 文件并记错误，不再假装停成功；日期 key 用真实日期解析（`2026-13-40` 这种直接丢）、`active_seconds` 拦 NaN 和 ±inf、apps 键值加固；权限收紧覆盖到目录里**已经存在**的 `stats.json` / `error.log` / `daemon.pid`。

v1.4.0 是安全审查与整改：自启快捷方式不再把路径拼进 PowerShell 命令、数据目录收权限、stats.json 加 schema 清洗、日志滚动、pid 文件加创建时间核对、前台程序名可关闭；审查报告见 docs/安全审查-v1.4.0.md。

v1.3.5 修的是预览图：深色底那行放正常态、浅色底那行放暂停态，两行都排 256/48/32/16。

v1.3.4 换了新图标：深海军蓝底 + 电光蓝 T 键帽 + 数据柱，一张设计稿出 7 档尺寸的 ico，主窗口和托盘共用同一套，图标缺失时窗口照开、托盘退回系统图标。

v1.3.3 修的是消息循环的退出语义：`GetMessageW` 返回 0 当正常退出、返回 -1 当异常，异常时状态推到「监听异常」并记下 Win32 错误码，两种情况都会把键盘钩子和托盘窗口清干净，正常退出不会被误判成监听出错。

v1.3.2 修了两个审查问题：监听准入改成白名单（只有「正在监听」才计数，init / error / quitting 期间的按键单独记为 `rejected`，不再混进统计），托盘图标的句柄和窗口在所有失败路径上都能正确回收。

## 隐私（v1.4.1 补写，如实说）

- **只数次数，不收内容**：不保存键值、字符、扫描码、输入法候选、窗口标题、剪贴板。钩子回调里 `vk` 只跟「退格键」比一次就丢掉。
- **不联网**：源码零网络模块、零 Win32 网络 API，没有遥测、没有检查更新、没有上传。
- **存哪儿**：`%LOCALAPPDATA%\TypeCount\` 三个文件——`stats.json`（统计）、`error.log`（出错记录，超 1 MB 滚一份）、`daemon.pid`（进程号 + 创建时间）。首次运行会把该目录**以及目录里已有的这些文件**的权限收成「当前用户 + SYSTEM + 管理员」。
- **前台程序名**：只取前台进程的 exe 文件名（如 `chrome.exe` → `Chrome`），用来回答「主要在哪个程序里打字」。这能反映使用习惯，属于敏感信息。
- **「停止新增」和「删除历史」是两件事**，别混：
  | 你想做的 | 怎么做 | 实际效果 |
  | --- | --- | --- |
  | 以后不再记程序名 | 环境变量 `TYPECOUNT_NO_APPS=1`（或 `true`/`yes`/`on`） | 从此连前台窗口都不查。**历史里的应用名照旧留着**，不会被删 |
  | 把历史里的应用名删掉 | `python typecount.py --forget-apps` 先看会删多少，再加 `--yes` 真删 | 只清 `apps` 字段；按键数、退格数、每小时分布、活跃时长**一个不动** |
- **删数据**：直接删整个 `TypeCount` 文件夹即可，程序下次启动会重新建。

## 它做什么

- 全局监听按键次数，每 5 秒批量落盘一次
- 记四类数据：按键总数、退格数、活跃时长、每小时分布、前台程序分布
- 22:00 自动弹窗：今天总量、与昨天对比、最忙时段、24 小时柱状图、主要在哪个程序里打的；配色跟随系统明暗
- 托盘图标右键可暂停/恢复监听、查看状态、打开主界面、退出；左键双击打开主界面
- 关掉主窗口只是收进托盘，统计继续跑；只有托盘「退出程序」才真正结束
- 暂停期间按的键不算数，也不清空、不删历史；暂停了多少次单独计数（`dropped`），跟「丢数据」区分开；初始化/异常期间混进来的按键计 `rejected`，同样不入账

## 怎么用

| 想做什么 | 双击 |
| --- | --- |
| 打开主界面 / 托盘常驻 | `启动后台统计.vbs` |
| 立刻看今天的统计卡片 | `看今天统计.vbs` |
| 停止后台统计 | `关闭后台统计.bat` |

开机自启：`python typecount.py --install`，会在启动文件夹放一个指向 `wscript.exe + 启动后台统计.vbs` 的快捷方式，删掉即恢复。自启时带 `TYPECOUNT_START_HIDDEN=1`，只出托盘图标，不弹窗抢焦点。

命令行：

```bat
pythonw typecount.py             :: 托盘 + 主界面（默认）
pythonw typecount.py --headless   :: 只有后台计数，没有托盘和界面
pythonw typecount.py --report    :: 立刻看今天
python  typecount.py --stats     :: 终端打印今天数字
python  typecount.py --install    :: 装开机自启
python  typecount.py --stop       :: 停掉后台统计（核进程路径 + 命令行指向本脚本 + 创建时间）
python  typecount.py --forget-apps       :: 看看历史应用名会删多少条（不删）
python  typecount.py --forget-apps --yes :: 真删应用名，其他统计不动
python  typecount.py --version    :: 看版本
```

`--stop` 只认「两行格式」的 `daemon.pid`（第一行 pid，第二行创建时间）。如果记录是旧版写下的一行 pid，或者创建时间是 0 / 乱码，程序**不会**结束任何进程——pid 会被系统复用，光凭 pid 加减过路径说明不了它是谁。这时会提示你用任务管理器关掉那个 pid，再启动一次后台统计，记录就会升级成两行（也可以删掉 `daemon.pid` 再重开）。

环境变量：`TYPECOUNT_DIR` 改数据目录，`TYPECOUNT_REPORT_HOUR` 改汇报时间（默认 22），`TYPECOUNT_THEME` 定卡片明暗（`light` / `dark` / `auto`，默认跟随系统）。

## 数据与隐私

- 数据只存在本机 `%LOCALAPPDATA%\TypeCount\stats.json`，按天一条，保留最近 400 天
- 不存按键内容：`vkCode` 只用来判断"是不是退格键"
- 零网络代码：不联网、不上传、无遥测
- 不需要管理员权限：不装服务、不装驱动、不写注册表

## 文件结构

```
typecount.py              主程序（单文件，无第三方依赖）
assets/typecount.ico      托盘图标：正常态
assets/typecount_paused.ico  托盘图标：暂停态
启动后台统计.vbs          静默拉起托盘版（开机自启指向它）
看今天统计.vbs            立刻弹统计卡片
关闭后台统计.bat          按 pid 精确停止，不误杀其他 Python 程序
tools/make_icons.py       离线生成上面两个 ico；带 --png 从设计稿出图，带 --preview 出预览
tools/mem_watch.py        只读采样某个正在运行的进程内存，量真实驻留
docs/开发历程.md          需求、架构、踩坑记录、v1.1 ~ v1.3.3 修改与测试
docs/送审须知.md          给审查方的导读
docs/效果预览.png         22:00 弹窗实拍
tests/concurrency_test.py 11 个用例：并发丢数 + 报告五条失败/恢复路径
tests/ui_test.py          10 条界面断言：按钮点击区、复制与回弹、悬停、明暗主题、0/1/4 条应用布局
tests/soak_test.py        长跑：合成按键走真实 on_key/flush_once 路径，判零丢失 + 内存无漂移
tests/state_test.py       8 条：五个监听状态的准入、白名单恒等式、多线程状态切换不重不漏
tests/resource_test.py    8 条：托盘图标/窗口句柄的释放、幂等 stop、三条初始化失败路径
tests/message_loop_test.py 4 条：GetMessageW 返回 0 / -1 的退出语义、异常进 ST_ERROR、异常时清托盘
tests/icon_test.py        6 条：ico 的 7 档尺寸、源图、窗口挂载、托盘加载与释放、缺文件退化
tests/preview_test.py     4 条（要 Pillow）：预览图深色行正常态、浅色行暂停态、四个尺寸都在
assets/typecount.ico      正常态图标，含 16/24/32/48/64/128/256
assets/typecount_paused.ico 暂停态图标（去色压暗版），同样 7 档
assets/typecount_src.png  图标源图 1254×1254，方便以后重出
tests/tray_test.py        15 条断言：状态机、暂停不计数、并发暂停账目闭合、真托盘、托盘失败、
                          钩子启停、界面文字状态、关窗只隐藏、反复开关不重复装钩、数据完整性
```

## 依赖

零第三方运行时依赖。托盘是 ctypes 直接调 `shell32!Shell_NotifyIconW`，没有用 pystray（那要额外带 Pillow，多几 MB，还要写依赖说明）。图标是预生成的两个 `.ico`，运行时用 `LoadImageW` 加载。

`tools/make_icons.py` 需要 Pillow，但只在开发机生成图标时用一次，成品不引用它。

## 内存

同一台机器、Python 3.13、`pythonw` 冷启动稳定后：

| 形态 | 私有内存 | 工作集 |
| --- | --- | --- |
| 只有托盘 + 钩子（`--headless` 或自启隐藏） | 14.3 MB | 25.9 MB |
| 同上 + 主界面已打开 | 20.6 MB | 43.5 MB |

打开界面多出来的约 6 MB 是 Tk/Tcl 本体，关掉窗口也只隐藏不销毁，所以不会退回 14 MB——除非退出重开。想要更小只能改用原生小程序，本机没有可用编译器。

## 已知局限

- 口径是**按键次数**，不是字数：打一个汉字要拼音 + 选词，通常折算 3~6 次按键
- 表情面板按操作次数计（打开、翻页、确认各算一次）
- 依赖 Python 3 + tkinter（本机 3.13.16），没打包成 exe
- 活跃时长按 5 秒窗口近似，单段误差上限 5 秒
- 首次运行托盘图标可能被 Win11 收进「^」溢出区，拖到任务栏即可常驻

## 测试

```bat
python tests/concurrency_test.py
python tests/ui_test.py
python tests/tray_test.py
python tests/state_test.py
python tests/resource_test.py
python tests/message_loop_test.py
python tests/icon_test.py
python tests/preview_test.py
python tests/privacy_test.py
python tests/safety_test.py
python tests/security_fix_test.py
python tests/robustness_test.py
python tests/soak_test.py --minutes 2 --kps 5
```

十二条都预期输出 `RESULT: ALL EXPECTED`、退出码 0（`privacy_test` 里依赖 `dist/` 的两条在未打包时标 SKIP）。`robustness_test.py` 是 v1.4.2 新增的：坏 stats.json 留档、写盘失败不丢内存历史、钩子回调异常计数与日志、单实例互斥量释放。长跑要真泡时间就把 `--minutes` 调大，`--csv` 存采样表：

```bat
python tests/soak_test.py --minutes 480 --kps 5 --sample 300 --csv docs/soak-8h.csv
python tools/mem_watch.py --pid <pid> --minutes 60 --csv docs/real-1h.csv
```
## 装到 Windows（v1.4.1 安装版）

`TypeCount_Setup.exe` 是自解压的 Inno Setup 安装器，装的是 PyInstaller onedir 包，**不需要 Python**。

- 默认装到 `%LOCALAPPDATA%\Programs\TypeCount`，当前用户权限，不弹 UAC
- 开始菜单快捷方式默认建，桌面快捷方式要勾「创建桌面快捷方式」
- 「开机自启」是可选任务，装完可在托盘菜单里随时关
- 统计数据和程序分开：数据在 `%LOCALAPPDATA%\TypeCount\`，升级、重装、卸载程序都不会碰它
- 装完可以勾「立即启动 TypeCount」

静默安装：`TypeCount_Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=install.log`

## 卸载

「设置 → 应用 → TypeCount → 卸载」，或者跑安装目录里的 `unins000.exe`。

卸载前程序会问一次**要不要连统计数据一起删**，默认「否」。选「否」时只删程序目录、快捷方式和自启动项，`%LOCALAPPDATA%\TypeCount\stats.json` 原样留着，下次装回来接着算。

彻底清干净：卸载后手动删 `%LOCALAPPDATA%\TypeCount`。

## 隐私（安装版补充）

- 只统计按键**次数**，不记录键值、不记录窗口标题、不读剪贴板、不截屏
- 没有网络代码：打包产物里没有 `socket`/`ssl`/`urllib`/`requests`，`tests/privacy_test.py` 每次构建都会扫一遍
- 没有遥测、没有广告、没有自动更新
- `stats.json` 只有 5 个字段（日期、按键数、活跃秒数、程序数、小时分布之类），schema 清洗会把多余字段丢掉
- 数据目录用 `icacls` 收紧到当前用户（去 Everyone 继承），日志只写 pid、错误码、路径

## 打包

```bat
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

默认先跑 13 套测试，任一套失败就停下不出包；`-SkipTests` 才跳过（日志会留 `TESTS=SKIPPED`），`-DryRun` 只看计划不打包。产物在 `dist-installer\`，旧包自动备份到 `dist-installer.prev-<时间戳>\`，两份并存。

## 文档

- `docs/审计-v1.4.1-通宵冲刺.md` —— 全项目审计，按严重程度分级
- `docs/安装测试-v1.4.1-*.txt` —— 安装器逐项验证
- `docs/长跑数据核验-v1.4.1.md` —— 8 小时长跑与 CSV 一致性
- `docs/送审须知.md` —— 送审版本与复跑命令
