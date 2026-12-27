# Codex 开发环境评估（VMware Win11 虚拟机）

- 评估时间：2026-12-27
- 结论先说：**这台虚拟机现在没开机，本次无法做实测**。下面是"已核实的基线 + 开机后必须补的检查清单 + 已确认的红线"。

---

## 一、当场核到的事实

| 检查项 | 结果 | 证据 |
| --- | --- | --- |
| 虚拟机是否开机 | **没开** | `Test-Connection 192.168.62.133` → False；`Get-Process` 只有 `vmnat` / `vmnetdhcp` / `vmware-authd` / `vmware-tray` / `vmware-usbarbitrator64`，**没有 `vmware-vmx`**（跑着的虚拟机才会有的进程） |
| SSH 是否可达 | 不可达 | `ssh doubao111@192.168.62.133` → `Connection timed out`（255） |
| 宿主机 VMnet8 | 正常，`192.168.62.1/24` | `Get-NetIPAddress` |
| 宿主机 VMnet1 | `192.168.235.1/24`（Host-Only） | 同上 |

也就是说：网络侧是好的，虚拟机本身没启动。要评估就先把 VM 开起来。

## 二、已核实的基线（2026-12-19 实测记录，不是推测）

来源：`VM低权限账户-其他Agent连接手册.md`（本地文件，**含明文密码，永不入库**）。

| 项 | 值 |
| --- | --- |
| 主机名 | `DOUBAO` |
| IP | `192.168.62.133`（VMnet8 NAT） |
| SSH | `doubao111@192.168.62.133:22`，公钥免密（宿主机工具 `D:\Tools\OpenSSH-Win64\ssh.exe`） |
| RDP | `192.168.62.133:3389`，账号 `doubao111` |
| 低权限账户 | `noteboxrun`（仅 Users 组，`SeBatchLogonRight`，密码永不过期） |
| 隔离机制 | NTFS Deny ACE：`noteboxrun` 对 `C:\TypeCountWork` / `C:\TypeCountSoak` / `C:\TypeCountTest` **拒绝全权限**（实测 `UnauthorizedAccessException`） |
| 快照 | 「快照 2」是 2026-12-19 改造前状态，可回滚 |
| ACL 备份 | `C:\Projects\_evidence\acl-typecountwork-20261219-091827.txt` 等，可 `icacls /restore` |
| 已知口子 | SSH 密码登录没关，账户口令强度不足（**具体口令不得写入仓库、文档、报告或聊天**，只留在负责人本地手册里）；内核级未隔离；进程互相可见 |

**这套隔离对本项目是加分项**：TypeCount 三个目录对低权限账户是硬拒绝，正好用来放"Codex 干活"的沙箱范围。

## 三、开机后要补的 9 项检查（逐条给命令）

在宿主机跑（把输出贴进报告，不许估）：

```powershell
$ssh = "D:\Tools\OpenSSH-Win64\ssh.exe"
& $ssh -o BatchMode=yes doubao111@192.168.62.133 "powershell -NoProfile -Command \"...\"" 2>&1 |
  Where-Object { $_ -notmatch "post-quantum|store now|may need to be upgraded|openssh.com/pq" }
```

| # | 检查 | 命令要点 | 判据 |
| --- | --- | --- | --- |
| 1 | SSH 通不通 | `ssh -o BatchMode=yes ... "whoami"` | 返回 `doubao\doubao111` |
| 2 | Git 有没有 | `git --version` | ≥ 2.40 |
| 3 | Python 有没有 | `python --version`；`python -c "import tkinter,ctypes;print('ok')"` | ≥ 3.9，tkinter 能 import |
| 4 | 依赖是否齐 | `python -m pip list`（本项目运行时零依赖，只需确认没缺标准库组件） | 无缺 |
| 5 | 磁盘够不够 | `Get-PSDrive C` | 剩余 ≥ 15 GB（仓库 + 打包产物 + 测试临时目录） |
| 6 | 测试环境是否独立 | `Test-Path C:\TypeCountWork`、`C:\TypeCountTest` | 目录存在且与真实数据分离；真实数据目录 `%LOCALAPPDATA%\TypeCount` **不放在 Codex 可写范围** |
| 7 | Codex 能不能进来 | `node --version`；`npm --version`；`codex --version` | Node 需存在（npm 全局装 `@openai/codex`，**最低版本以官方文档为准，待核实**） |
| 8 | 打包链能不能用 | `Test-Path "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"`；`python -m PyInstaller --version` | 两个都在（否则打包类 113 条测试跑不全） |
| 9 | 能不能拉仓库 | `git clone https://github.com/TaoByteDev/TypeCount.git C:\TypeCountWork\repo` | 能 clone；**凭据用 VM 内 `gh auth login` 或 SSH key，不入仓库** |

## 四、要额外配的东西（配置项，不是代码）

1. **测试 runner**：`tests/run_all.ps1`（分批 spawn，汇总 `RESULT` 行）。本机还没有，见 `DEVELOPMENT_ROADMAP.md` 第 1 项。
2. **编码环境变量**：`PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`，写进 VM 的用户环境变量，省得每次设。
3. **Inno Setup 6**：VM 上没装就先装（打包与 `installer_probe_test` 要用）。
4. **PyInstaller**：`python -m pip install pyinstaller`。
5. **写权限边界**：`C:\TypeCountWork` 给 Codex 用；`C:\Projects\Project-B`（NoteBox）**不给**，那是另一条线。
6. **审计留痕**：Codex 的每个分支、每次提交、每份报告存 `C:\TypeCountWork\reports\`，方便事后查。

## 五、红线（用户明确要求，写死）

1. **不许把 GitHub Token、SSH 私钥写进项目文件**，也不许提交进仓库。凭据只存在 VM 的 `gh`/ssh-agent 里。
2. **不许擅自给 Codex 宿主机访问权限**。Codex 只在 VM 里跑，进不了宿主机。
3. **不许让 Codex 自动改宿主机**。宿主机上跑的 TypeCount 实例、桌宠进程、真实数据，一律不碰。
4. **不许关闭现有安全防护**：`noteboxrun` 的 Deny ACE、Windows Defender、防火墙规则都不许动。
5. **不许建虚拟桌面 / 额外登录会话 / PIP 隔离会话**（用户此前为此发过火）。
6. VM 上用 `doubao111` 日常维护即可，服务用 `noteboxrun`；不要用 `runas`（会弹 UAC 或开新会话），要换身份就建临时计划任务、用完删。

## 六、评估结论

| 维度 | 判定 |
| --- | --- |
| 硬件/系统基础 | ✅ Win11 + 有快照可回滚，够用 |
| 网络与远程接入 | ✅ SSH/RDP 都通（历史实测），宿主机网络现在正常 |
| 隔离条件 | ✅ 比一般开发机更严（Deny ACE + 低权限账户） |
| Git/Python 就绪 | ⚠️ 待开机实测 |
| Codex 自身就绪 | ⚠️ 未装（`codex --version` 未测到，因为 VM 没开） |
| 打包链就绪 | ⚠️ 待确认 ISCC / PyInstaller |
| 现在就适合接 Codex？ | **差一步**：开机 → 跑完第三节 9 项 → 装好 Codex 与打包链 → 才算可复现 |

**下一步动作（要人等）**：负责人把 VM 开机（VMware 里启动「快照 2」之后的那个状态），我再跑一遍 9 项检查，出实测版报告。在那之前，这份文档只能算"基线 + 清单"，不能算"验收通过"。
