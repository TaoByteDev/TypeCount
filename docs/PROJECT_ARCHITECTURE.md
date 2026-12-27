# TypeCount 架构说明（PROJECT_ARCHITECTURE）

- 适用版本：`1.5.2`（基线提交 `2aa52a2`）
- 行号引用均指 `1.5.2` 时的 `typecount.py`，代码一改就会位移，只作定位线索，不作契约。

## 一、一句话定位

TypeCount 是 Windows 桌面小工具：后台用低级键盘钩子只做计数，不记录按键内容；每 5 秒把增量落盘到本地 JSON；每晚 22:00 弹一张卡片告诉你今天打了多少键、哪几个程序打得多。

## 二、运行形态

| 入口 | 命令 | 形态 |
| --- | --- | --- |
| 默认 | `pythonw typecount.py` | 托盘 + 主界面（关窗收进托盘，后台继续统计） |
| 只跑统计 | `pythonw typecount.py --headless` | 钩子 + 落盘，无托盘无窗口（托盘起不来时的退路） |
| 看今天 | `typecount.py --report` | 弹报告卡片，不改 `report_shown` |
| 终端数字 | `typecount.py --stats` | 打今天数字（调试用） |
| 自启 | `typecount.py --install` | 写启动目录快捷方式 |
| 停 | `typecount.py --stop` | 按 pid 记录停掉实例（带身份核验） |
| 抹应用名 | `typecount.py --forget-apps [--yes]` | 只删历史里的应用名统计，不动总键数 |
| 版本 | `typecount.py --version` | 打印版本 |

安装版同理：`TypeCount.exe` 等价 `pythonw typecount.py`。

## 三、进程与线程模型

单进程，多线程，全部 daemon，主线程是 Tk。

```
主线程 (Tk mainloop, App)
├── after(TICK_MS)  → tick() → flush_once() 落盘 / 定时报告判断
├── flusher 线程      name="flusher"       每 FLUSH_SEC 把 PEND 搬进 Store
├── hooked-pump 线程  name="hooked-pump"   装钩子 + 自己跑消息循环（WM_PING 用于探活）
├── hook-health 线程  name="hook-health"   每 HEALTH_INTERVAL 判活，必要时重装
├── app-resolver 线程 name="app-resolver"  把窗口句柄解析成进程名（查询可能阻塞，所以放线程）
└── 报告线程（临时）  每次弹报告起一个，自带 Tk root + mainloop
```

几个必须知道的点：

1. **钩子必须装在"跑消息循环的那个线程"里**。`_install_hook_here()` 只能由 hooked-pump 线程自己调，跨线程装会失败（`SetWindowsHookExW` 要求线程有消息队列）。
2. **报告窗口用独立 Tk root**（`render_report` 里 `tk.Tk()`，`root.mainloop()` 在报告线程），主界面的 Tk root 在 `App` 里。两套 root 不同线程，互不共享控件——历史上出过 Tcl 跨线程 abort（提交 `a5a33e3`），现在靠"不跨线程"这条纪律保证。
3. **钩子回调里绝不碰磁盘、不碰 Tk**。回调只做自增和几行判断，超时要记账（v1.5.2 的 `HOOK_SLOW_*`）。

## 四、数据流

```
键盘
 → WH_KEYBOARD_LL 回调 _hook_proc(nCode, wParam, lParam)
      · nCode < 0     → 直接 CallNextHookEx（系统规定必须转发）
      · WM_KEYDOWN / WM_SYSKEYDOWN → REPEAT_FILTER.key_down(vk) 判是否计数
      · WM_KEYUP / WM_SYSKEYUP     → REPEAT_FILTER.key_up(vk)
      · 计数 → on_key(vk)  → PEND（PEND_LOCK 保护，只自增）
      · 前台窗口句柄 → queue_app_resolve(hwnd) 丢给 app-resolver

PEND ──flush_once()──→ Store（内存 dict，按天）
                       │
                       ├─ 每 5 秒 _atomic_write(stats.json)：写 .tmp → fsync → os.replace
                       └─ 每晚 22:00 / 错过补报 → render_report 读 Store → 卡片
```

`PEND` 与 `Store` 之间用同一把锁（`PEND_LOCK`）：读完再清零之间溜进来的键会被清零吃掉，这是 v1.0 的真 bug，现在是硬约束。

## 五、模块分节（typecount.py 内部）

| 分节 | 起始行 | 职责 | 关键符号 |
| --- | --- | --- | --- |
| 多语言 | 51 | 中英词表、语言解析与切换 | `LANGS` / `LANG` / `STR` / `L()` / `detect_system_language()` / `resolve_language()` / `set_language()` |
| Win32 结构 | 342 | 钩子与输入结构体 | `LASTINPUTINFO` / `KBDLLHOOKSTRUCT` |
| 存储 | 403 | 数据目录、ACL、pid、设置、stats | `data_dir()` / `harden_data_dir()` / `Store` / `read_pid_record()` / `classify_daemon()` / `log_error()` |
| 计数器 | 1189 | PEND 自增与落盘、应用名解析 | `on_key()` / `flush_once()` / `queue_app_resolve()` / `app_label()` |
| 监听状态 | 1500 | 运行/暂停状态机、钩子回调 | `ListenerState` / `_hook_proc` / `KeyRepeatFilter` / `REPEAT_FILTER` |
| 报告窗口 | 1830 | 卡片渲染与展示调度 | `render_report()` / `show_report_async()` / `human()` / `peak_range()` |
| 系统托盘 | 2261 | Shell_NotifyIcon 封装 | `Tray` / `NOTIFYICONDATAW` / `apply_window_icon()` |
| 主循环 | 2586 | 单实例、装钩子、探活通道 | `single_instance_guard()` / `start_hook()` / `stop_hook()` / `request_rehook()` / `ping_pump()` |
| 监听健康监控 | 2934 | 判活与重装策略 | `decide_hook_action()` / `health_tick()` / `restart_hook()` |
| 托盘 + 主界面 | 3148 | App 主窗口、自启安装、停止逻辑、`main()` | `App` / `run_app()` / `install_startup()` / `stop_daemon()` / `main()` |

## 六、落盘文件与结构

数据目录：`%LOCALAPPDATA%\TypeCount\`，可用环境变量 `TYPECOUNT_DIR` 覆盖（测试靠它隔离）。

| 文件 | 内容 | 说明 |
| --- | --- | --- |
| `stats.json` | `{"days": {"YYYY-MM-DD": {...}}}` | 主数据，原子写 |
| `settings.json` | `{"language","collect_apps","theme","privacy_notice_ack",...}` | 用户设置，原子写 |
| `daemon.pid` | 两行：pid / 进程创建时间戳 | `--stop` 的身份依据 |
| `error.log` | `[ISO 时间] 一句话` | 超 `LOG_MAX_BYTES` 滚动一份 `.1` |
| `instance.lock` | 空文件，独占打开 | 与互斥量配合做单实例 |

单日字段：`keys`、`backspace`、`hourly[24]`、`apps{exe名: 次数}`、`active_seconds`、`report_shown`、`first_ts`。保留 `KEEP_DAYS=400` 天。

## 七、必须守住的不变量

1. **不存按键内容**。只有次数、小时分布、程序名。任何"顺手记一下是按了什么键"的改动都是破红线。
2. **钩子回调里不做 IO**。磁盘、Tk、网络一律禁止。
3. **回调必须 `CallNextHookEx` 转发**，否则会拖累整条系统钩子链（真出过 2 秒卡顿，虽然上游是别人）。
4. **`PEND` 与 `Store` 同一把锁**，不许"先解锁再清零"。
5. **单实例按数据目录区分**：互斥量名 `Local\TypeCount_<stable_tag(DATA_DIR.lower())>` + `instance.lock`。测试并行靠这个，但也意味着不同 `TYPECOUNT_DIR` 能同时跑两份、同一批键各记一次。
6. **`--stop` 只杀验证过是"自己"的进程**：pid 记录里的创建时间戳要对得上，命令行里的脚本绝对路径要和 `OUR_SCRIPT` 是同一个文件（`_same_file`）。跨目录的旧副本必须用它自己的 `--stop`。
7. **原子写**：先写 `.tmp` 再 `os.replace`，坏文件留档不覆盖（`*.broken-*`）。
8. **i18n 不能有硬编码中文**：界面字符串一律 `L("key")`，词表在 `STR`；`PRIVACY_NOTICE_TEXT` 按语言分字典。漏一处就有一条中文漏到英文界面。

## 八、关键机制速查

- **单实例**：`single_instance_guard()` → `CreateMutexW` + `instance.lock` 独占；失败时 `INSTANCE_FAIL_REASON` 记原因，供日志用。
- **身份核验**：`classify_daemon(pid, created)` 返回 `ours / not_ours / unknown / gone`；`unknown` 时**保守保留** pid 文件，不乱删。
- **钩子生命周期**：`start_hook()` 起 hooked-pump → 线程内 `_install_hook_here()` → 消息循环；`stop_hook()` 停泵 + 卸钩 + `REPEAT_FILTER.reset()`；`request_rehook()` 走 WM_PING 让线程自己重装。
- **健康监控**：`health_tick()` 每 `HEALTH_INTERVAL=10s` 跑一次，`decide_hook_action()` 给结论（`ok / rehook / restart`），配合 `HOOK_STALL_SEC=120`、`HOOK_CONFIRM_TICKS=2`、`HOOK_REHOOK_COOLDOWN=1800`。这是目前误报最多的地方，见 `KNOWN_ISSUES.md`。
- **长按过滤**：`KeyRepeatFilter` 记住"哪些键还按着"，同一键松开前的重复 KEYDOWN 丢弃；30 秒没新事件就整体作废（`STALE_SEC=30`）。
- **外壳降噪**：`SHELL_NOISE` 名单里的进程（开始菜单、搜索、输入法等）不参与程序榜，但按键总数照算。
- **i18n**：优先级 `TYPECOUNT_LANG` 环境变量 > `settings.json` 的 `language` > 系统 UI 语言；主界面右上角按钮切换后写设置并 `rebuild()`。
- **报告**：`report_due()` 判"到点/漏报"；`_mark_shown()` 记已展示；补报窗口期内仍会弹。

## 九、打包产物

- `packaging/build.ps1`：PyInstaller onedir → `dist\TypeCount\`，再 ISCC → `dist-installer\TypeCount_Setup.exe`。
- `packaging/installer.iss`：按用户安装（`PrivilegesRequired=lowest`，不弹 UAC），装到 `{localappdata}\Programs\TypeCount`，`AppId` 固定 GUID，x64，中/英双语安装界面。
- `packaging/verify.ps1`：装/卸/升级/隔离运行验证，全程用独立 `TYPECOUNT_DIR`，不碰真实数据。
- `packaging/typecount.spec`：PyInstaller 配置（图标、版本信息、隐藏控制台）。

## 十、明确的边界（不要越界）

- 只支持 Windows：钩子、互斥量、进程查询全是 Win32。
- 不联网、无服务端口、无账号体系。
- 不做跨平台、不做云同步、不做按键内容记录——这些都是产品定位，不是待办。
