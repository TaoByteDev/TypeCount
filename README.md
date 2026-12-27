# TypeCount · 每日打字统计

**中文** · [English](README.en.md)

一个 Windows 小工具：在后台安静地数你今天按了多少次键，每晚 22:00 弹一张小卡片告诉你今天的成绩。

**只数次数，不记录你打了什么。不联网，不上传，没有账号。**

---

## 它能做什么

- 后台统计今天按了多少键、退格多少次、哪个小时最忙、在哪个程序里打得多
- 每晚 22:00 弹一张卡片：今天总量、和昨天比、最忙时段、24 小时柱状图
- 托盘图标常驻，右键可以随时暂停 / 恢复、看状态、打开主界面、退出
- 关掉主界面只是收进托盘，统计照常跑
- 默认每天的数据留在本机，保留最近 400 天

## 它不做什么

- 不记录你输入的字符、密码、剪贴板、窗口标题
- 不联网、不上传、没有遥测、没有自动更新、没有广告
- 不需要管理员权限，不装服务、不装驱动、不改系统设置

## 安装（三步，不用懂编程）

1. 打开本仓库的 **Releases** 页面，下载 `TypeCount_Setup.exe`
2. 双击运行。Windows 可能弹「已保护你的电脑」——这是因为安装包目前**没有购买代码签名证书**，点「更多信息」→「仍要运行」即可（详见 [docs/INSTALL.md](docs/INSTALL.md)）
3. 一路「下一步」，装完勾选「立即启动 TypeCount」

装完就能用，**不需要另外装 Python，也不需要装任何运行库**。

详细图文步骤：[docs/INSTALL.md](docs/INSTALL.md)

## 卸载

「设置 → 应用 → 已安装的应用 → TypeCount → 卸载」。

卸载时会问你**要不要连统计数据一起删**，默认「否」——不删的话，以后装回来还能接着算。

完整说明：[docs/UNINSTALL.md](docs/UNINSTALL.md)

## 升级

直接下载新版安装包，双击覆盖安装即可。**统计数据不会被覆盖**，装完接着用。

版本兼容说明：[docs/UPGRADE.md](docs/UPGRADE.md)

## 界面语言

界面有**中文和 English**两套，装完就能切：

- 默认跟 Windows 显示语言走（中文系统 → 中文，其余 → 英文）
- 主界面右上角有个小按钮，点一下立刻换，选择记进 `settings.json`
- 想强制钉死某一种，设环境变量 `TYPECOUNT_LANG=zh` 或 `TYPECOUNT_LANG=en`
- 安装程序同样跟系统语言走，不会多弹一个语言选择框

## 你的数据在哪

| 内容 | 位置 |
| --- | --- |
| 统计数据、设置、日志 | `%LOCALAPPDATA%\TypeCount\` |
| 程序本体 | `%LOCALAPPDATA%\Programs\TypeCount\` |

两个目录是分开的：卸载程序不会碰数据目录（除非你在卸载时明确选择删除）。

想知道 `%LOCALAPPDATA%` 在哪：按 `Win + R`，输入 `%LOCALAPPDATA%`，回车，就能打开这个文件夹。

## 常见问题

**统计数怎么比我字数多？**
这里数的是**按键次数**，不是字数。打一个汉字通常要拼音加选词，算 3~6 次按键。

**一直按着不松手会算很多次吗？**
不会。按住不放时系统会不停发「按下」，但从 v1.5.1 起只有真的松手再按才算一次，一次长按只记 1 次。

**「程序」榜里为什么没有开始菜单、输入法？**
那些是 Windows 外壳自己的窗口，不算「你在哪儿打字」，所以只记按键总数，不记程序名。

**打字感觉变慢了，是它吗？**
一般不是，它是被动等系统派发按键。想确认：打开 `%LOCALAPPDATA%\TypeCount\error.log`，如果看到「钩子回调变慢」或「钩子长时间收不到按键」，那是**别的程序**的键盘钩子在拖，本程序只是被排在链上一起等；这两种日志就是给排查用的证据。

**托盘图标找不到了？**
Windows 11 可能把它收进了任务栏右下角的「^」里，拖到任务栏上就会常驻。

**暂停了还会统计吗？**
不会。暂停期间按的键不算数，也不会清空历史。恢复后接着算。

**会偷偷联网吗？**
不会。打包产物里没有网络相关的库，每次构建都会自动检查一遍。

**杀毒软件报毒怎么办？**
没有代码签名的独立小工具偶尔会被误报，处理办法见 [docs/INSTALL.md](docs/INSTALL.md) 的「杀毒软件误报」一节。

## 系统要求

- Windows 10 / 11（64 位）——安装程序会挡住 Windows 7 / 8.1
- 约 40 MB 磁盘空间
- 不需要联网，不需要 Python，不需要管理员权限

## 许可证

TypeCount 使用 **MIT License**，全文见仓库根目录 [LICENSE](LICENSE)。

> 许可变更说明：v1.4.8 起采用 MIT。v1.4.7 及更早的已发布版本仍为 GPL-3.0，收到那些版本的副本可继续按 GPL-3.0 使用。

用到的第三方组件（Python、Tcl/Tk、PyInstaller、Inno Setup、Pillow）各自的许可证与商标归属见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。第三方版权声明一律原样保留，本项目不改写。

## 开发者看这里

源码、构建、测试文档在下面这些地方：

- [docs/INSTALL.md](docs/INSTALL.md) · [docs/UNINSTALL.md](docs/UNINSTALL.md) · [docs/UPGRADE.md](docs/UPGRADE.md)
- 英文版：[docs/INSTALL.en.md](docs/INSTALL.en.md) · [docs/UNINSTALL.en.md](docs/UNINSTALL.en.md) · [docs/UPGRADE.en.md](docs/UPGRADE.en.md)
- [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) —— 发布前验收清单
- [docs/RELEASE_NOTES_DRAFT.md](docs/RELEASE_NOTES_DRAFT.md) —— 发行说明草稿
- [docs/发行能力审计-v1.4.7.md](docs/发行能力审计-v1.4.7.md) —— 发行基础设施现状与缺口
- [docs/送审须知.md](docs/送审须知.md) —— 安全审查导读
- [docs/开发历程.md](docs/开发历程.md) —— 需求、架构、踩坑记录

构建（需要 Python 3.13 + Inno Setup 6 + PyInstaller）：

```bat
pwsh -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

产物在 `dist-installer\`，附 `.sha256` 与 `SHA256SUMS.txt`。默认先跑 16 套测试，任一套失败就停止出包。