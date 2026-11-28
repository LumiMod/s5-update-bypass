# S5UpdateBypass

> **本分支新增 S5 安装助手 0.2.1**：中文引导 SD 卡准备、跳验签和机内更新，集成下述 0.1.2 核心。默认启动安装向导，原 RAM 工具界面可用 `--advanced` 打开。使用说明、自动化范围与验证边界见 [安装助手说明](docs/S5_SETUP.md)。下载见 [固件 RC2 Release](https://github.com/LumiMod/lumix-s5-v29-firmware/releases/tag/control-center-input-fix-20261128-rc2)。下文保留独立 RAM 工具 0.1.2 的说明。

Panasonic DC-S5（MC801，V2.9）服务模式 RAM 工具：通过 USB 写 RAM，临时关闭固件更新器的 ECDSA 验签。

> **只写 RAM，不刷 ROM、不改 `.upd`、不碰 NAND。** 仅修改临时 RAM；保留电池的正常重启不能当成恢复验签。
> 实验性工具，未做真机批量验证。用前先读状态，确认地址值再写。

## 两种模式

| 模式 | 写哪里 | 效果 |
|---|---|---|
| `full`（默认） | `0x8631801A: 0x0000 -> 0x0001` | 官方跳签开关，跳过 ECDSA + 逐组件 SHA-256 |
| `ecdsa` | `0x868C704E: 0xD021 -> 0xE023` | 所有容器跳过 ECDSA，保留 SHA-256/CRC32 |

`ecdsa` 模式改的是指令内存，可能受 I-cache 影响；`full` 只写数据，最稳。

## v0.1.2：原地清除服务模式菜单锁

两种应用模式都会读改写 `0x88AA0DE4` 的半字，只清低字节，保留 `0x88AA0DE5`。写前复查，写后核对完整半字；失败时不显示成功。界面显示服务锁状态。

**实机流程更正：完成后点「断开」、拔掉 USB，保留电池正常关机再开机，退出工程模式后进入「版本显示」。** 开机不要按 PLAY + AF-ON。用户反馈工程模式下不能直接更新，不拔电池的正常重启可保留跳验签所需状态。清除服务标志不等于退出工程模式；若拔过电池或断电，请重新执行跳验签。

## 下载

在 [v0.1.2 Release](https://github.com/LumiMod/s5-update-bypass/releases/tag/v0.1.2) 下载：

- `S5UpdateBypass-macOS-arm64.zip` — macOS Apple Silicon
- `S5UpdateBypass.exe` — Windows x86-64 单文件 EXE（已在 Windows runner 上构建并自检）
- `SHA256SUMS.txt` — 两个平台下载文件的 SHA-256 校验值

需要自行构建时，下载同一 Release 的源码包。macOS 包为 Apple Silicon arm64；Windows 包为 x86-64。

## 使用

1. 相机进服务模式：`PLAY + AF-ON` 同时按住开机；
2. USB 连接电脑；
3. 打开工具，点「连接相机」；
4. 确认状态：`layout = V2.9`、`code = 0xD021`、`switch = 0x0000`；
5. 选模式，点「关闭验签并解除服务锁」；
6. 确认日志中验签设置和服务锁完整半字回读通过；
7. 点「断开」，拔掉 USB 线；**保留电池，正常关机再开机**，开机不要按 PLAY + AF-ON；
8. 退出工程模式后进入「版本显示」，选择固件更新；刷写过程中不要关机、取卡或拔电池；
9. 若取消操作，可以在更新前重新连接并点「恢复验签」，回读确认；不要把普通重启当成已经恢复验签。

## 从源码构建

### macOS

```bash
cd s5_update_bypass
python3 -m venv .build-venv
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
