> v0.1.4-exp1 新增“实验：全跳签 + 不重启原地解灰”，按[独立步骤](../docs/NO_REBOOT_EXPERIMENT.md)操作。下文重启要求适用于标准按钮；实验尚待实机验证。

# S5 更新验签 RAM 工具

不刷 ROM、不改 `.upd`、不碰 NAND。  
只通过服务模式 USB 读写相机 RAM，把 program 更新器的验签关掉。

> 实验性工具。写 RAM 有风险，先确认相机型号/版本，先用 `status` 读，再写。

## 两种模式

### full / 官方数据开关（本安装流程使用）

```text
物理地址 0x8631801A
0x0000 -> 0x0001
```

这是固件自带的跳签开关。program 更新器读到 1 后：

- 跳过 ECDSA；
- 跳过逐组件 SHA-256；
- 外层 CRC32 仍由包本身决定，不在这个开关里。

只写数据，不涉及修改指令后的缓存同步；这不代表写 RAM 或后续刷机没有风险。

### ecdsa / 只关 ECDSA（保留 SHA-256 + CRC32）

```text
物理地址 0x868C704E
0xD021 -> 0xE023
```

反汇编：

```asm
; 原始
068c704e: 21 d0    beq #0x068c7094
; 修改后
068c704e: 23 e0    b   #0x068c7098
```

效果：

- 在已知 program 更新器路径中跳过 ECDSA；
- `verify_enabled` 仍为 1；
- 逐组件 SHA-256 继续强制校验；
- 外层 CRC32 路径不动。

注意：这是改指令内存。如果 CPU 已经缓存了那一行，可能受指令缓存影响。重启后的代码补丁保留情况未验证；不能假定重启会刷新缓存并保留补丁。full 模式只改数据。

上述保留 SHA 检查的前提是 full 数据开关为 0。`apply --mode ecdsa` 不会清除先前的 full 开关；若该开关仍为 1，工具状态仍会显示 full-skip。安装流程使用 full，不将 ecdsa 作为已验证的重启替代方案。

## v0.1.3 独立启动与 USB 加载修复

双击 `S5UpdateBypass.exe` / `S5UpdateBypass.app` 直接打开跳签界面，无需启动脚本或命令行参数；不会打开 RC2 安装向导。Windows 已内置 `libusb-1.0.dll`，库路径交给加载器前统一转成字符串。报错按系统显示 DLL / dylib 名称，打包自检实际加载 USB 后端并验证默认界面。

## v0.1.2 引入的服务锁处理

应用 full 或 ecdsa 时，同时处理 `0x88AA0DE4`：读取完整两字节，以 `old & 0xFF00` 只清低字节，保留相邻的 `0x88AA0DE5`。写前复查状态、写后回读完整半字；已清零则不重复写。dry-run 不写。

应用成功后，**必须先断开工具 → 拔掉 USB → 电池留在机身内，正常关机再开机一次（不按 PLAY + AF-ON）→ 退出工程模式 → 版本显示更新**。工程模式下不能直接更新。用户实机反馈该重启方式保留跳验签所需状态。服务锁清除不等于退出工程模式；若拔过电池或断电，请重新执行跳验签。详见 [验证说明](../docs/v0.1.2-validation.md)。

## 连接

1. 核对为一代 DC-S5 的已知 V2.9 同源固件。左肩驱动模式拨盘拨到单拍，按住 `PLAY + AF-ON` 开机进入 USB 服务模式；
2. USB 连接 Windows 或 Mac；
3. 确认系统能看到 `04DA:2370`；
4. 运行工具。

Windows 服务接口驱动和 macOS 打开限制见[仓库首页说明](../README.md)。下面源码命令假设已进入装有 `pyusb`、`libusb-package` 且提供 Tk 8.6 或更新版本的 Python 环境；普通使用直接下载发布版。

## GUI

发布版直接双击 Windows EXE，或解压后打开 macOS app，无需 CMD / command 启动脚本。下面是从仓库根目录运行源码的方式：

```bash
cd s5_update_bypass
python3 bypass_gui.py
```

## CLI

```bash
cd s5_update_bypass

# 读状态
python3 bypass_cli.py status

# 彻底关闭：官方开关（ECDSA + SHA）
python3 bypass_cli.py apply --mode full

# 只关 ECDSA，保留 SHA/CRC
python3 bypass_cli.py apply --mode ecdsa

# 恢复
python3 bypass_cli.py restore

# 看地址上下文
python3 bypass_cli.py dump

# 离线自检，不需要相机
python3 bypass_cli.py self-test
```

写之前会确认；脚本里可以加 `--yes`。`--dry-run` 只读不写。

## 恢复

```bash
python3 bypass_cli.py restore
```

等价于：

- `0x8631801A` 写回 `0x0000`；
- `0x868C704E` 写回 `0xD021`。

普通重启不能作为已恢复验签的依据。使用上述恢复操作并回读确认。

## 版本保护

工具会先读目标地址：

- `0x868C704E` 不是 `0xD021` / `0xE021` / `0xE023` 时，两种应用模式及恢复操作都会拒绝写入；
- `0x8631801A` 不是 `0x0000` / `0x0001` 时，拒绝写 `full` 模式。

这是对几个已知地址值的检查，不是完整固件版本或机型鉴定，不能保证识别所有不兼容固件。仍需用户核对相机型号和当前固件来源。

## 边界

- 只覆盖 **program 更新器** 这一层；
- 如果 bootloader/loader 还有独立验签，本工具管不到；
- 外层 CRC32 不是签名，工具不关它；改包后仍要重算 CRC32；
- `full` 模式连逐组件 SHA-256 一起跳过，`ecdsa` 模式保留；
- 只写 RAM，不会持久化到 NAND；用户实测保留电池的正常重启可保留跳验签所需状态，不代表全部 RAM 或代码补丁均被保留。

## 文件

| 文件 | 用途 |
|---|---|
| `bypass_core.py` | 地址、状态、读写逻辑 |
| `bypass_cli.py` | 命令行工具 |
| `bypass_gui.py` | 图形界面 |
| `run_gui.command` | macOS 双击启动 GUI |
| `README.md` | 本文件 |

## 自检

```bash
python3 bypass_cli.py self-test
```

不连接相机，用内存假设备验证状态机、写入、恢复、版本拒绝。

## 离线测试

不需要相机：

```bash
cd s5_update_bypass
python3 bypass_cli.py self-test
python3 test_gui_offline.py
python3 test_gui_mainloop.py
```

三个都通过才说明状态机、GUI 读写、关窗后日志都正常。

## 打包

### macOS .app

需要 Tk 8.6 或更新版本；当前发布包采用 Python 3.12 / Tk 9.0。

```bash
cd s5_update_bypass
python3.12 -m venv .build-venv
.build-venv/bin/pip install pyinstaller pyusb libusb-package
PYINSTALLER_CONFIG_DIR="$PWD/.pyinstaller-cache" \
  .build-venv/bin/python -m PyInstaller --noconfirm --clean S5UpdateBypass.spec
```

产物：`dist/S5UpdateBypass.app`

### Windows .exe

不能在 macOS 上交叉编译。把 `s5_update_bypass/` 和 `s5_unlock/` 一起放到 Windows，双击：

```text
s5_update_bypass\build_windows.bat
```

产物：`s5_update_bypass\dist\S5UpdateBypass.exe`

或者用 GitHub Actions：`.github/workflows/build-s5-update-bypass.yml`，手动运行后下载 `S5UpdateBypass-Windows` artifact。

### 发布包

下载以 [v0.1.3 Release](https://github.com/LumiMod/s5-update-bypass/releases/tag/v0.1.3) 附件为准。仓库的 `release/` 是本地构建目录，源码 ZIP 不包含这些可执行文件：

- `S5UpdateBypass-macOS-arm64.zip`（内含 app）
- `S5UpdateBypass.exe`（Windows x86-64 单文件）
- `SHA256SUMS.txt`（下载校验值）
- `VALIDATION.json`（构建和验证记录）
