"""Experimental data-only preparation for updating without a power cycle.

Only SWITCH_ADDR, SVC_LOCK_ADDR and MENU_STATE_ADDR may be written, as u16.
No USB/network/power flag, availability bitmap, instruction or flash write.
Snapshots are not proof of the state after unplugging or at validation time.
"""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from bypass_core import BypassError, UpdateBypass, SWITCH_ADDR, SVC_LOCK_ADDR, VERSION

MENU_ADDR = 0x88A749BC
MENU_STATE_ADDR = MENU_ADDR + 2
USB_ADDR = 0x88CC0DCB
NETWORK_ADDR = 0x88CC1C7C
OTHER_GATE_ADDR = 0x88CC1DA0
POWER_ADDR = 0x88CA96AC
BITMAP_ADDR = 0x88AA0DF4
BODY_VERSION_ADDR = 0x863B0000

# Exact original functions, unchanged in the audited published BASE/EXP1.
# The mutable ECDSA branch itself is checked by UpdateBypass's existing guard.
GUARDS = {
    0x866924F2: bytes.fromhex(
        '4d4a0221002010b5bff7d1fce2f5c0fd002826d13d4890f82c10002921d1'
        '90f82b0000281dd13848d0f8e00e002818d13648d0f8dc0e002813d1'
        'aff749fa30b12df035fcc0b2aff7c6f8002809d03a480078002805d1'
        'bde81040364a0421bff7a6bc10bd'),
    0x86475082: bytes.fromhex('c64800787047'),
    0x868238D2: bytes.fromhex('d94890f82c1011b990f82b0040b3bde8f0477ae5'),
    0x868C7044: bytes.fromhex('01203e906048408b0128'),
}


@dataclass
class Preparation:
    tool_version: str
    captured_at: str
    experiment: str
    prepared: bool
    before: dict
    after: dict
    status: dict
    low_view_readback: dict
    limitations: str = (
        '实验：仅确认当前USB回读。尚未验证拔线后的菜单、工程模式退出或更新时跳签；'
        '低/高地址回读相同也不证明CPU缓存或未来读取状态。'
    )

    def as_dict(self):
        return asdict(self)


class InPlaceUpdate:
    def __init__(self, dev):
        self.dev = dev
        self.bypass = UpdateBypass(dev)

    def read(self, address, length):
        value = self.dev.read_mem(address, length)
        if len(value) != length:
            raise BypassError(f'原地解灰预检短读 @0x{address:08X}：{len(value)}/{length}')
        return value

    def number(self, address, length):
        return int.from_bytes(self.read(address, length), 'little')

    def snapshot(self):
        entry = self.read(MENU_ADDR, 8)
        return dict(
            menu_id=int.from_bytes(entry[:2], 'little'),
            menu_state=entry[2], menu_neighbor=entry[3], menu_entry=entry.hex(),
            switch=self.number(SWITCH_ADDR, 2), service_word=self.number(SVC_LOCK_ADDR, 2),
            usb_cb=self.number(USB_ADDR, 1), usb_cc=self.number(USB_ADDR + 1, 1),
            network_7c=self.number(NETWORK_ADDR, 4), network_80=self.number(NETWORK_ADDR + 4, 4),
            other_gate=self.number(OTHER_GATE_ADDR, 1), power_word=self.number(POWER_ADDR, 2),
            update_bitmap=self.number(BITMAP_ADDR, 4), body_version=self.number(BODY_VERSION_ADDR, 2),
        )

    def preflight(self):
        self.bypass._require_v29_layout()
        for address, expected in GUARDS.items():
            if self.read(address, len(expected)) != expected:
                raise BypassError(f'原地解灰代码指纹不符 @0x{address:08X}，未确认已知布局。')
        state = self.snapshot()
        if state['menu_id'] != 0 or state['menu_state'] not in (2, 4):
            raise BypassError('固件更新菜单项不是已知的 ID 0 / 状态 2 或 4，拒绝原地解灰。')
        if state['switch'] not in (0, 1):
            raise BypassError('跳签数据开关不是 0 或 1，拒绝原地解灰。')
        if state['network_7c'] or state['network_80'] or state['other_gate']:
            raise BypassError('还有网络或其他菜单门控未解除；请先在机内结束相关功能。本实验不改这些标志。')
        # This is deliberately narrower than the complete native power branch:
        # if its special condition applies, leave native validation in control.
        if state['power_word'] & 0x300:
            raise BypassError('供电状态需要原厂额外检查，本实验不强制解灰；请使用标准流程。')
        return state

    def prepare(self, dry_run=False):
        before = self.preflight()  # ALL preflight reads precede the first write.
        if dry_run:
            return Preparation(VERSION, datetime.now(timezone.utc).isoformat(),
                               'no-reboot-exp1', False, before, before,
                               self.bypass.status().as_dict(), {})
        try:
            self.bypass.apply('full')
            current = self.preflight()  # Refuse a blocker which appeared during writes.
            word = self.number(MENU_STATE_ADDR, 2)
            if word != (current['menu_neighbor'] << 8 | current['menu_state']):
                raise BypassError('菜单状态在读取期间发生变化。')
            expected = (word & 0xFF00) | 4
            if word != expected:
                if self.number(MENU_STATE_ADDR, 2) != word:
                    raise BypassError('菜单状态在写入前发生变化。')
                self.dev.write_u16(MENU_STATE_ADDR, expected, verify=True)
            if self.number(MENU_STATE_ADDR, 2) != expected:
                raise BypassError('菜单完整半字回读不符，未确认相邻字节保留。')
            status = self.bypass.status()
            after = self.preflight()
            if (after['switch'] != 1 or after['service_word'] & 255 or after['menu_state'] != 4 or
                    after['menu_neighbor'] != current['menu_neighbor'] or
                    after['service_word'] >> 8 != before['service_word'] >> 8):
                raise BypassError('操作后状态再次变化，未确认原地准备完成。')
            low = {}
            for address, expected_value in [(SWITCH_ADDR, 1), (SVC_LOCK_ADDR, after['service_word']),
                                            (MENU_STATE_ADDR, expected)]:
                value = self.number(address - 0x80000000, 2)
                low[f'0x{address - 0x80000000:08X}'] = value
                if value != expected_value:
                    raise BypassError(f'低/高地址回读不一致 @0x{address:08X}，不能确认准备完成。')
            return Preparation(VERSION, datetime.now(timezone.utc).isoformat(),
                               'no-reboot-exp1', True, before, after, status.as_dict(), low)
        except Exception as exc:
            raise BypassError('原地准备未完成，部分RAM设置可能已经写入；请重新读取状态。详情：' + str(exc)) from exc
