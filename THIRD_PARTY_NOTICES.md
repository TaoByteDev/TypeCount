# 第三方组件与许可证声明（TypeCount）

本文件说明 TypeCount 用到了哪些第三方组件、各自是什么许可证，以及哪些只在开发/打包时用到、不会随安装包分发。

**原则：本文件只做声明，不修改任何第三方组件的版权声明或许可证文本。** 各组件的许可证全文以各自官方发布为准，仓库里不复制、不改写。

## 一、随安装包分发（运行时存在）

### Python 解释器（python3xx.dll + 标准库）
- 项目：CPython
- 许可证：Python Software Foundation License Version 2（PSF-2.0），与 MIT 兼容
- 形式：PyInstaller 以 `_internal\` 目录随包分发
- 版权：Copyright © Python Software Foundation
- 说明：本项目不修改 CPython 源码，只做二进制打包

### Tcl/Tk（tkinter 依赖，`_tkinter.pyd` / `tcl86t.dll` / `tk86t.dll`）
- 许可证：BSD 类（Tcl/Tk License，BSD-style）
- 版权：Copyright © Scriptics Corporation / Regents of the University of California 等，具体以 Tcl/Tk 发行包内 `license.terms` 为准
- 说明：本项目不修改 Tcl/Tk 源码

### 本项目自身代码
- 许可证：MIT License（见仓库根目录 `LICENSE`；v1.4.8 起由 GPL-3.0 变更，此前版本仍为 GPL-3.0）
- 版权：Copyright © TaoByteDev

## 二、只在构建/开发时使用（不随安装包分发）

### PyInstaller
- 许可证：GPL-2.0-or-later，**带明确的打包例外**：用 PyInstaller 打包出来的可执行文件不受 GPL 约束，可以采用其他许可证
- 用途：把 Python 程序打成 `TypeCount.exe` 单目录产物
- 说明：构建工具，用户拿到的安装包里不含 PyInstaller 本体

### Inno Setup 6（ISCC.exe）
- 许可证：Inno Setup License（非自由软件许可证，但**允许免版税分发其编译生成的安装程序**）
- 用途：把 `dist\TypeCount` 打成 `TypeCount_Setup.exe`
- 说明：构建工具，安装包里不含 Inno Setup 本体；安装器里使用的 `ChineseSimplified.isl` 来自 Inno Setup 官方/社区语言包，版权归其作者，本项目未修改

### Pillow（PIL）
- 许可证：MIT-CMU（HPND 类）
- 用途：仅 `tools\make_icons.py` 生成图标、以及预览图测试
- 说明：不在运行时代码路径里，`typecount.py` 不 import PIL

## 三、许可证兼容性结论（MIT 项目本体）

| 组件 | 许可证 | 与 MIT 的关系 | 结论 |
| --- | --- | --- | --- |
| CPython | PSF-2.0 | 宽松许可，可再分发、可被 MIT 项目包含 | 无冲突 |
| Tcl/Tk | BSD 类 | 宽松许可，可再分发 | 无冲突 |
| PyInstaller | GPL-2.0-or-later + 打包例外 | 只在构建期使用，产物不受其 GPL 约束 | 无冲突 |
| Inno Setup | 专有 EULA，允许分发产物 | 只在构建期使用，产物可自由分发 | 无冲突 |
| Pillow | MIT-CMU | 仅开发期使用 | 无冲突 |

因此项目本体选择 MIT 不存在许可证冲突。MIT 比 GPL-3.0 更宽松，本表结论只会更容易满足，不会变难。

## 四、维护约定

1. 新增任何运行时依赖前，先在这里登记许可证并确认与 MIT 兼容（GPL/AGPL 类 copyleft 组件不能作为运行时依赖并入本项目）。
2. **不得修改**任何第三方组件的版权声明、许可证文本或作者署名。
3. 若将来随包分发新的二进制组件，必须同时提供其许可证文本的获取方式（仓库只放链接与说明）。
4. 本文件由 `tests\packaging_test.py::case_license_and_notices` 做存在性回归检查。