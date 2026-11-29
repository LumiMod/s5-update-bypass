# S5UpdateBypass

> **标准流程：刷机前完成一次不拔电池的正常重启。** 跳签回读成功 → 点「断开」→ 拔 USB → 电池留在机身内，使用电源开关关机再开机一次（不按 PLAY + AF-ON）→ 退出工程模式 → 进入「版本显示」更新。工程模式下不能直接更新。此流程依据用户实机反馈；若拔过电池或断电，请重新跳签。

> **本分支新增 v0.1.4-exp1 实验按钮：不重启原地解灰。** 此按钮按[独立实验步骤](docs/NO_REBOOT_EXPERIMENT.md)操作；未完成实机验证，不替代标准流程，也不证明已修复更新失败。

> **v0.1.3 独立跳签工具**：直接双击 EXE / app 打开跳签界面，无需 CMD 启动器或 `--advanced`。已包含 Windows libusb 路径修复、平台正确的报错和保留电池正常重启指引。本工具不再启动 RC2 安装向导，不负责向 SD 卡复制固件。

Panasonic DC-S5（MC801，V2.9）服务模式 RAM 工具：通过 USB 写 RAM，临时关闭固件更新器的 ECDSA 验签。

> **只写 RAM，不刷 ROM、不改 `.upd`、不碰 NAND。** 仅修改临时 RAM；保留电池的正常重启不能当成恢复验签。
> 实验性工具，未做真机批量验证。用前先读状态，确认地址值再写。

## 两种模式

| 模式 | 写哪里 | 效果 |
|---|---|---|
| `full`（默认） | `0x8631801A: 0x0000 -> 0x0001` | 官方跳签开关，跳过 ECDSA + 逐组件 SHA-256 |
| `ecdsa` | `0x868C704E: 0xD021 -> 0xE023` | full 开关为 0 时，通过指令补丁跳过 ECDSA，保留 SHA-256/CRC32 路径 |

本页安装流程使用默认 `full` 数据模式。`ecdsa` 修改指令内存，可能受 I-cache 影响，其重启后保留情况未完成实机确认。已执行 full 后只选择 ecdsa 不会自动清除 full 开关，不能据此声称已恢复 SHA 检查；应以工具回读的“当前效果”为准。

## v0.1.2：原地清除服务模式菜单锁

两种应用模式都会读改写 `0x88AA0DE4` 的半字，只清低字节，保留 `0x88AA0DE5`。写前复查，写后核对完整半字；失败时不显示成功。界面显示服务锁状态。

这里保留的是读到的相邻字节。两次 USB 事务不是相机侧原子操作，离线回归不能证明相机并发修改该字节时也绝无影响。

**实机流程更正：完成后点「断开」、拔掉 USB，保留电池正常关机再开机，退出工程模式后进入「版本显示」。** 开机不要按 PLAY + AF-ON。用户反馈工程模式下不能直接更新，不拔电池的正常重启可保留跳验签所需状态。清除服务标志不等于退出工程模式；若拔过电池或断电，请重新执行跳验签。

## 下载

在 [v0.1.3 Release](https://github.com/LumiMod/s5-update-bypass/releases/tag/v0.1.3) 下载：

- `S5UpdateBypass-macOS-arm64.zip` — macOS Apple Silicon
- `S5UpdateBypass.exe` — Windows x86-64 单文件 EXE，直接双击运行
- `SHA256SUMS.txt` — 两个平台下载文件的 SHA-256 校验值

需要自行构建时，下载同一 Release 的源码包。macOS 包为 Apple Silicon arm64；Windows 包为 x86-64。

Windows 的 DLL 随程序打包，无需自行补充 `.dylib`。v0.1.2 的 Windows 旧包可能因 `Path` 未转为字符串而加载失败；v0.1.3 发布检查会实际初始化打包后的 libusb 后端，并运行无参数启动界面测试。测试不连接相机。

## 使用

1. 核对为一代 DC-S5 的已知 V2.9 同源固件；左肩驱动模式拨盘拨到**单拍**，`PLAY + AF-ON` 同时按住开机进入 USB 服务模式；
2. USB 连接电脑；
3. 打开工具，点「连接相机」；
4. 读取状态。原厂未跳签时通常为 `layout = V2.9`、`code = 0xD021`、`switch = 0x0000`；已跳签或装有永久跳签版本时值可能不同。`layout` 根据少数地址值判断，不是完整固件哈希或机型鉴定；出现 unknown / 报错时先排查；
5. 保留默认 **full／全部跳过（固件开关，ECDSA + SHA）**，点「关闭验签并解除服务锁」；
6. 确认日志中验签设置和服务锁完整半字回读通过；
7. 点「断开」，拔掉 USB 线；**保留电池，正常关机再开机**，开机不要按 PLAY + AF-ON；
8. 退出工程模式后进入「版本显示」，选择固件更新；刷写过程中不要关机、取卡或拔电池；
9. 若取消操作，可以在更新前重新连接并点「恢复验签」，回读确认；不要把普通重启当成已经恢复验签。

## USB 连接与应用打开

Windows 上，已内置的 libusb DLL 与设备的 WinUSB 驱动是两件事。若服务模式接口未配置驱动，先核对设备 ID 为 `04DA:2370`，再按 [Zadig 官方说明](https://github.com/pbatard/libwdi/wiki/Zadig)选择该接口和 WinUSB。需要显示已有驱动的接口时使用 Options → List All Devices；不要给键盘、鼠标或读卡器替换驱动。配置后重新连接工具。

macOS 发布包为 arm64、ad-hoc 签名且未公证。如果系统因开发者身份未验证而阻止打开，先核对来源和哈希，再按 [Apple 官方说明](https://support.apple.com/en-us/102445)在「隐私与安全性」中为此应用选择「仍要打开」。

## 从源码构建

### macOS

使用带 Tk 8.6 或更高版本的 Python；v0.1.3 发布包使用 Python 3.12 / Tk 9.0 构建。系统自带旧 Tk 8.5 会被打包脚本拒绝。

```bash
cd s5_update_bypass
python3.12 -m venv .build-venv
.build-venv/bin/pip install pyinstaller pyusb libusb-package
PYINSTALLER_CONFIG_DIR="$PWD/.pyinstaller-cache" \
  .build-venv/bin/python -m PyInstaller --noconfirm --clean S5UpdateBypass.spec
```

产物：`dist/S5UpdateBypass.app`

### Windows

在 Windows 上解压源码，进入 `s5_update_bypass`，双击 `build_windows.bat`。
产物：`dist\S5UpdateBypass.exe`

## 离线自检

不需要相机：

```bash
cd s5_update_bypass
python3 -m unittest -v test_bypass_core.py
python3 bypass_cli.py self-test
python3 test_gui_offline.py
python3 test_gui_mainloop.py
```

打包后的 app 也可以：

```bash
./dist/S5UpdateBypass.app/Contents/MacOS/S5UpdateBypass --self-test
```

详细实现、原厂地址核对与测试范围见 [v0.1.2 验证说明](docs/v0.1.2-validation.md)。

## 边界

- 只覆盖 program 更新器这一层；如果 bootloader/loader 还有独立验签，管不到。
- 外层 CRC32 不是签名，工具不关它；改包后仍要重算 CRC32。
- 只写 RAM，不持久化到 NAND；普通重启是否保留状态与启动路径有关，不能用其代替恢复验签。
- 不包含任何 Panasonic 固件、密钥或签名材料。

## 目录

```text
s5_update_bypass/   工具源码、GUI、CLI、macOS spec、Windows 构建脚本
s5_unlock/          服务模式 USB 传输层（s5_unlock_core.py）
ci/                 GitHub Actions 构建模板（启用时复制到 .github/workflows/）
```

## 说明

- 协议和地址来自对官方固件和真机 RAM 的静态分析；工具只做 RAM 读写。
- 与 Panasonic 无关，非官方工具。
- 使用风险自负；请先备份、先只读、再写。
