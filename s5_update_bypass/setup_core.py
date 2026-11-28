"""Pinned RC2 package, removable-card transaction and guided USB operations.

No disk formatting, raw disk writes, reboot command or automatic camera flash.
Disk discovery and USB constructors are injectable for offline fault tests.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass

from bypass_core import UpdateBypass, S5ServiceUSB

SETUP_VERSION = '0.2.0'
PACKAGE_NAME = 'S5_ControlCenter_RC2_20261128.zip'
PACKAGE_SIZE = 87902854
PACKAGE_SHA256 = 'affb759d6cd3d5c2c95ab9f6827ad652f40bf80ef478d195b7ae07522425295a'
RELEASE_URL = 'https://github.com/LumiMod/lumix-s5-v29-firmware/releases/tag/control-center-input-fix-20261128-rc2'
PACKAGE_URL = RELEASE_URL.replace('/tag/', '/download/') + '/' + PACKAGE_NAME
# Archive member -> (card filename, byte length, SHA-256). Module is installed
# first; the camera-visible update container is installed last.
PAYLOADS = {
    'S5_MOD.BIN': ('S5_MOD.BIN', 32396, 'd44d1048329d2759a533868e9da0dae964fe711f922a86d55d691e6ef6562bbe'),
    'S5___V29_BASE_LOADER_RC2.bin': ('S5___V30.bin', 90238464, 'f94fca5d63ffba5a4ef2d6f55c8828b93b20f740ed586d9f102b8a402ffd0e5d'),
}
# Unmodified V2.9 anchors also present in the RC1/RC2 base. A VID/PID or one
# halfword alone is not a reliable model/firmware identification.
LAYOUT_ANCHORS = {0x866B493A: bytes.fromhex('012809d0e0b2'),
                  0x868C704A: bytes.fromhex('408b0128')}


class SetupError(RuntimeError):
    pass


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def check_file(path, size, digest):
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.stat().st_size != size or sha256(p) != digest:
        raise SetupError(f'文件校验失败：{p.name}。请重新下载完整安装包。')


def cache_dir():
    if sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData/Local'))
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library/Caches'
    else:
        base = Path.home() / '.cache'
    return base / 'LumiMod/S5Setup' / PACKAGE_SHA256[:16]


def distribution_dirs():
    if getattr(sys, 'frozen', False):
        exe = Path(sys.executable).resolve()
        yield exe.parent
        if sys.platform == 'darwin' and exe.parent.name == 'MacOS':
            yield exe.parents[3]  # directory beside the .app
        yield Path(getattr(sys, '_MEIPASS', exe.parent))
    else:
        yield Path(__file__).resolve().parent


def ensure_package(progress=lambda text, pct: None):
    for directory in distribution_dirs():
        candidate = directory / PACKAGE_NAME
        if candidate.exists():
            progress('正在校验随附的 RC2 安装包…', 0)
            check_file(candidate, PACKAGE_SIZE, PACKAGE_SHA256)
            return candidate
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / PACKAGE_NAME
    if dest.exists():
        check_file(dest, PACKAGE_SIZE, PACKAGE_SHA256)
        return dest
    progress('正在从 GitHub 下载固定版本 RC2…', 0)
    fd, tmp = tempfile.mkstemp(prefix='download-', suffix='.part', dir=cache)
    try:
        req = urllib.request.Request(PACKAGE_URL, headers={'User-Agent': 'LumiMod-S5Setup/' + SETUP_VERSION})
        with os.fdopen(fd, 'wb') as out, urllib.request.urlopen(req, timeout=30) as response:
            if not response.geturl().startswith('https://'):
                raise SetupError('下载被重定向到非 HTTPS 地址，已停止。')
            total = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > PACKAGE_SIZE:
                    raise SetupError('下载大小与固定 RC2 包不符。')
                out.write(chunk)
                progress(f'下载 RC2：{total // 1048576} / {PACKAGE_SIZE // 1048576} MB', int(total * 100 / PACKAGE_SIZE))
            out.flush()
            os.fsync(out.fileno())
        check_file(tmp, PACKAGE_SIZE, PACKAGE_SHA256)
        os.replace(tmp, dest)
        return dest
    finally:
        Path(tmp).unlink(missing_ok=True)


def extract_payload(package, dest, payloads=PAYLOADS):
    """Only read the two allowlisted flat members; never extractall."""
    check_file(package, PACKAGE_SIZE, PACKAGE_SHA256)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    result = {}
    with zipfile.ZipFile(package) as z:
        names = z.namelist()
        for member, (target, size, digest) in payloads.items():
            if names.count(member) != 1 or z.getinfo(member).file_size != size:
                raise SetupError('安装包内容与 RC2 清单不符。')
            out = dest / target
            with z.open(member) as src, out.open('xb') as f:
                shutil.copyfileobj(src, f, 1024 * 1024)
            check_file(out, size, digest)
            result[target] = (out, size, digest)
    return result


@dataclass(frozen=True)
class Card:
    root: str
    identity: str
    label: str
    filesystem: str
    capacity: int
    free: int
    device: str

    def display(self):
        return f'{self.label or "未命名"}  ·  {self.root}  ·  {self.capacity / 1e9:.1f} GB（空闲 {self.free / 1e9:.1f} GB）'


def run_command(args):
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        return subprocess.check_output(args, stderr=subprocess.PIPE, timeout=30, **options)
    except (subprocess.SubprocessError, OSError) as exc:
        raise SetupError('系统存储设备操作未完成。请检查读卡器，关闭占用 SD 卡的窗口后重试。') from exc


def mac_cards(run=run_command):
    listing = plistlib.loads(run(['diskutil', 'list', '-plist', 'physical']))
    cards = []
    for disk in listing.get('AllDisksAndPartitions', []):
        whole = disk.get('DeviceIdentifier', '')
        if not re.fullmatch(r'disk\d+', whole):
            continue
        parent = plistlib.loads(run(['diskutil', 'info', '-plist', '/dev/' + whole]))
        if parent.get('Internal', True) and not parent.get('RemovableMedia', False):
            continue
        for partition in disk.get('Partitions', []) + [disk]:
            device = partition.get('DeviceIdentifier', '')
            if not re.fullmatch(r'disk\d+(s\d+)?', device):
                continue
            info = plistlib.loads(run(['diskutil', 'info', '-plist', '/dev/' + device]))
            root = info.get('MountPoint')
            fs = info.get('FilesystemType', '').lower()
            identity = info.get('VolumeUUID')
            if (not root or root == '/' or not identity or fs not in ('msdos', 'exfat')
                    or not info.get('Writable', False) or info.get('ReadOnlyMedia', False)):
                continue
            usage = shutil.disk_usage(root)
            cards.append(Card(root, identity + ':' + device, info.get('VolumeName', ''), fs,
                              usage.total, usage.free, '/dev/' + whole))
    return cards


WINDOWS_CARDS_SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
$items = @(Get-Disk | Where-Object { -not $_.IsBoot -and -not $_.IsSystem -and -not $_.IsOffline -and -not $_.IsReadOnly -and $_.BusType -in @('USB','SD','MMC') } | ForEach-Object {
  $disk = $_
  Get-Partition -DiskNumber $disk.Number | Where-Object { $_.DriveLetter -and -not $_.IsBoot -and -not $_.IsSystem -and -not $_.IsReadOnly } | ForEach-Object {
    $partition = $_
    $volume = $_ | Get-Volume
    if ($volume.FileSystem -in @('FAT','FAT32','exFAT') -and $volume.UniqueId) {
      [pscustomobject]@{root=([string]$partition.DriveLetter + ':\'); identity=($disk.UniqueId + ':' + $volume.UniqueId + ':' + $partition.Offset); label=$volume.FileSystemLabel; filesystem=$volume.FileSystem; capacity=[long]$volume.Size; free=[long]$volume.SizeRemaining; device=([string]$partition.DriveLetter + ':')}
    }
  }
})
ConvertTo-Json -InputObject $items -Compress
'''


def windows_cards(run=run_command):
    raw = run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', WINDOWS_CARDS_SCRIPT])
    data = json.loads(raw.decode('utf-8-sig'))
    return [Card(**item) for item in (data or [])]


def list_cards():
    if sys.platform == 'darwin':
        return mac_cards()
    if sys.platform == 'win32':
        return windows_cards()
    raise SetupError('此安装向导支持 Windows 和 macOS。')


def validate_card(card, discover=list_cards):
    current = next((c for c in discover() if c.root == card.root and c.identity == card.identity), None)
    if current is None or Path(card.root).is_symlink():
        raise SetupError('SD 卡已移除或盘符对应的设备发生变化。请重新选择 SD 卡。')
    if Path(card.root).resolve() == Path(Path(card.root).anchor) and sys.platform != 'win32':
        raise SetupError('不能选择系统根目录。')
    return current


def install_payload(card, payloads, progress=lambda text, pct: None, discover=list_cards, replace=os.replace):
    """Stage+hash both files before replacing either. Preserve old files on-card.

    Individual renames are atomic; the pair is not. On an exception restore
    the previous pair where the volume remains reachable; retain backup on a
    failed rollback, and never report success. No photos or DCIM are touched.
    """
    current = validate_card(card, discover)
    root = Path(card.root)
    required = sum(size for _, size, _ in payloads.values()) + 16 * 1024 * 1024
    if current.free < required:
        raise SetupError('SD 卡可用空间不足；请至少留出 120 MB，再重试。')
    for name, (src, size, digest) in payloads.items():
        if name not in ('S5_MOD.BIN', 'S5___V30.bin'):
            raise SetupError('文件名不在安装清单中。')
        check_file(src, size, digest)
        target = root / name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise SetupError(f'{name} 不是普通文件；未覆盖。')
    stage = Path(tempfile.mkdtemp(prefix='.S5Setup-stage-', dir=root))
    # A unique backup directory avoids following an existing directory link.
    backup = None
    moved, installed = [], []
    try:
        for index, (name, (src, size, digest)) in enumerate(payloads.items()):
            validate_card(card, discover)
            progress(f'正在复制并校验 {name}…', index * 35 + 10)
            with Path(src).open('rb') as source, (stage / name).open('xb') as out:
                shutil.copyfileobj(source, out, 1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
            check_file(stage / name, size, digest)
        validate_card(card, discover)
        for name in payloads:
            target = root / name
            if target.is_symlink() or (target.exists() and not target.is_file()):
                raise SetupError('目标文件在准备期间发生变化，已停止。')
        backup = Path(tempfile.mkdtemp(prefix='S5Setup-backup-', dir=root))
        for name in payloads:  # caller supplies module before firmware
            validate_card(card, discover)
            target = root / name
            if target.exists():
                replace(target, backup / name)
                moved.append(name)
            replace(stage / name, target)
            installed.append(name)
        for name, (_, size, digest) in payloads.items():
            validate_card(card, discover)
            check_file(root / name, size, digest)
        progress('两个文件已复制到 SD 卡根目录，回读校验通过。', 100)
        if not moved:
            backup.rmdir()
            backup = None
        return str(backup) if backup else ''
    except Exception as exc:
        errors = []
        try:
            validate_card(card, discover)
            for name in reversed(installed):
                (root / name).unlink(missing_ok=True)
            for name in reversed(moved):
                replace(backup / name, root / name)
        except Exception as rollback_error:
            errors.append(str(rollback_error))
        suffix = f' 旧文件备份位置：{backup}。' if backup and moved else ''
        if errors:
            suffix += ' 自动恢复未完成；不要开始相机更新，请重新准备此卡。'
        raise SetupError(f'SD 卡准备未完成：{exc}。{suffix}') from exc
    finally:
        # Never remove anything on a different volume that reused this path.
        try:
            validate_card(card, discover)
            shutil.rmtree(stage)
        except Exception:
            pass


def eject_card(card, discover=list_cards, run=run_command):
    validate_card(card, discover)
    if sys.platform == 'darwin' and re.fullmatch(r'/dev/disk\d+', card.device):
        run(['diskutil', 'eject', card.device])
    elif sys.platform == 'win32' and re.fullmatch(r'[A-Z]:', card.device, re.I):
        # Fixed drive-letter grammar; no user-supplied shell text is interpolated.
        run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command',
             f"$s=New-Object -ComObject Shell.Application; $i=$s.NameSpace(17).ParseName('{card.device}'); if ($null -eq $i) {{exit 2}}; $i.InvokeVerb('Eject')"])
    else:
        raise SetupError('无法自动弹出，请通过系统“安全移除”弹出后取下读卡器。')
    for _ in range(20):
        if not Path(card.root).exists():
            return
        time.sleep(0.25)
    raise SetupError('系统尚未完成弹出。关闭占用 SD 卡的窗口，通过系统安全移除后取下读卡器。')


def open_camera():
    if S5ServiceUSB is None:
        raise SetupError('USB 组件无法加载。请重新下载完整安装助手。')
    import s5_unlock_core
    devices = list(s5_unlock_core.usb.core.find(find_all=True, idVendor=0x04DA, idProduct=0x2370,
                                               backend=s5_unlock_core.get_backend()))
    if len(devices) != 1:
        raise SetupError('未检测到唯一的 S5 服务接口。请只连接一台相机，按指引进入服务模式后重试。')
    return S5ServiceUSB()


class SetupSession:
    def __init__(self, discover=list_cards, camera_factory=open_camera):
        self.discover, self.camera_factory = discover, camera_factory
        self.card = None
        self.prepared = self.ejected = self.applied = False
        self.dev = None

    def prepare(self, card, package, progress=lambda text, pct: None):
        self.close_camera()
        self.prepared = self.ejected = self.applied = False
        self.card = card
        validate_card(card, self.discover)
        with tempfile.TemporaryDirectory(prefix='s5setup-payload-') as temp:
            files = extract_payload(package, temp)
            backup = install_payload(card, files, progress, self.discover)
        self.prepared = True
        return backup

    def eject(self):
        if not self.prepared:
            raise SetupError('请先完成 SD 卡准备。')
        eject_card(self.card, self.discover)
        self.ejected = True

    def confirm_removed(self):
        if not self.prepared or Path(self.card.root).exists():
            raise SetupError('仍能访问 SD 卡。请先通过系统安全移除，再取下读卡器。')
        self.ejected = True

    def verify_layout(self):
        status = UpdateBypass(self.dev).status()
        if status.layout != 'V2.9' or status.switch_state == 'unknown':
            raise SetupError('相机布局不符合已支持的 S5 V2.9；未写入。')
        for address, expected in LAYOUT_ANCHORS.items():
            if self.dev.read_mem(address, len(expected)) != expected:
                raise SetupError('固件特征与支持的 S5 V2.9 不符；未写入。请核对机型和版本。')
        return status

    def connect(self):
        if not self.prepared or not self.ejected:
            raise SetupError('请先准备并安全弹出 SD 卡。')
        self.close_camera()
        self.applied = False
        try:
            self.dev = self.camera_factory()
            return self.verify_layout()
        except Exception:
            self.close_camera()
            raise

    def apply(self):
        if not self.dev or not self.prepared or not self.ejected:
            raise SetupError('请先完成 SD 卡准备并检测相机。')
        self.applied = False
        try:
            self.verify_layout()
            status = UpdateBypass(self.dev).apply('full')
            if status.switch_raw != 1 or status.svc_lock_byte != 0:
                raise SetupError('相机回读未通过；不要开始更新，请重新检测。')
        finally:
            self.close_camera()
        self.applied = True
        return status

    def close_camera(self):
        if self.dev is not None:
            dev, self.dev = self.dev, None
            dev.close()
