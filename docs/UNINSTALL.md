# 卸载 TypeCount

**中文** · [English](UNINSTALL.en.md)

---

## 一、标准卸载（推荐）

1. 先退出程序：任务栏托盘图标右键 → **退出程序**
   （不退出也能卸载，安装程序会自己尝试停掉后台进程，但先退出更稳）
2. 打开 **设置 → 应用 → 已安装的应用**
3. 找到 **TypeCount**，点右边的三个点 → **卸载**
4. 卸载向导会弹一个问题：

   > 是否同时删除 TypeCount 的统计数据？
   > 统计数据位置：`C:\Users\<你的用户名>\AppData\Local\TypeCount`
   > 选择「是」删除统计数据；选择「否」保留（默认保留，以后重装还能接着用）。

5. **想保留历史就点「否」**，想彻底清干净就点「是」
6. 等进度条走完，点「完成」

也可以直接运行安装目录里的 `unins000.exe`：

```
%LOCALAPPDATA%\Programs\TypeCount\unins000.exe
```

（在文件资源管理器地址栏粘贴这行就能打开那个目录。）

## 二、什么被删了，什么被留着

### 选「否」（默认，保留数据）

被删除：

- 程序目录 `%LOCALAPPDATA%\Programs\TypeCount\`（含 `TypeCount.exe`、运行库、卸载程序）
- 开始菜单里的 TypeCount 组（含「TypeCount」和「卸载 TypeCount」两个快捷方式）
- 桌面快捷方式（如果你当初勾了）
- 开机自启项（如果你当初勾了）
- Windows「已安装的应用」里的条目

被保留：

- **统计数据** `%LOCALAPPDATA%\TypeCount\stats.json` —— 每天的按键数、退格数、每小时分布、活跃时长、程序分布
- **设置** `%LOCALAPPDATA%\TypeCount\settings.json` 及其备份 `.bak`
- **日志** `%LOCALAPPDATA%\TypeCount\error.log`（及滚动出来的 `error.log.1`）
- **进程记录** `%LOCALAPPDATA%\TypeCount\daemon.pid`
- **单实例锁文件** `%LOCALAPPDATA%\TypeCount\instance.lock`

结果：以后重新安装，历史数据接着用，统计曲线不断。

### 选「是」（连数据一起删）

上面两份清单一并删掉，包括整个 `%LOCALAPPDATA%\TypeCount\` 目录。

**注意：这一步不可撤销。** 没有云端备份、没有回收站恢复（程序删的是文件本身）。

### 卸载程序**不会**碰的东西

- 你自己的其他文件、其他软件
- 系统设置、注册表里的系统项、电源计划
- 用环境变量 `TYPECOUNT_DIR` 自定义过的数据目录（见下）

## 三、特殊情况

### 3.1 你改过数据目录（`TYPECOUNT_DIR`）

如果你曾用环境变量把数据目录改到别处，卸载程序只会检查默认位置
`%LOCALAPPDATA%\TypeCount`，**不会**去删你自定义的那个目录。

自己清理：找到那个目录，整个删掉即可。

### 3.2 静默卸载（给批量部署用）

```bat
unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
```

静默模式**默认保留数据**。要连数据一起删，必须显式加参数：

```bat
unins000.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DELETEDATA=1
```

### 3.3 装坏了怎么重来

如果程序打不开、安装目录残缺：

1. 到 `%LOCALAPPDATA%\Programs\TypeCount\`，如果有 `unins000.exe` 就先运行它卸载
2. 如果连 `unins000.exe` 都没了，直接把这个目录整个删掉
3. **不要**碰 `%LOCALAPPDATA%\TypeCount\`（那是数据），除非你也想清数据
4. 重新下载安装包安装

### 3.4 卸载后想彻底清干净

按顺序检查这三处，存在就删：

1. `%LOCALAPPDATA%\Programs\TypeCount\`（程序目录，通常已被卸载程序删掉）
2. `%LOCALAPPDATA%\TypeCount\`（数据目录，选「是」时已被删）
3. 开始菜单 → 程序 → 看有没有残留的 TypeCount 文件夹

## 四、卸载后你的数据去哪了

| 你的选择 | 数据命运 |
| --- | --- |
| 选「否」 | 原样留在 `%LOCALAPPDATA%\TypeCount\`，重装后继续累加 |
| 选「是」 | 随卸载一起删除，不可恢复 |
| 静默卸载、没加 `/DELETEDATA=1` | 同「否」，数据保留 |

## 五、常见问题

**卸载时提示文件被占用？**
先在托盘退出程序，或者用任务管理器结束 `TypeCount.exe`，再重新卸载。

**卸载后「已安装的应用」里还有 TypeCount？**
刷新一下列表；如果重启后还在，说明卸载没走完，重新运行 `unins000.exe`。

**我不想留数据，但已经点了「否」怎么办？**
手动删 `%LOCALAPPDATA%\TypeCount` 整个文件夹即可。

**卸载会不会影响我之前的统计截图/记录？**
不会。程序只删自己目录里的东西。