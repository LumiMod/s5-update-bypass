"""No USB/device access: write-boundary, guard and failure-path tests."""
import unittest

from bypass_core import BypassError, CODE_ADDR, CODE_STOCK, SWITCH_ADDR, SVC_LOCK_ADDR
from inplace_update import (InPlaceUpdate, GUARDS, MENU_ADDR, MENU_STATE_ADDR, USB_ADDR,
                            NETWORK_ADDR, OTHER_GATE_ADDR, POWER_ADDR, BITMAP_ADDR, BODY_VERSION_ADDR)


class RecordingMemory:
    def __init__(self, neighbor=0xA5, service_neighbor=0x5A, state=2):
        self.memory = {}
        self.writes = []
        for address, raw in GUARDS.items():
            self.put(address, raw)
        self.put(CODE_ADDR, CODE_STOCK.to_bytes(2, 'little'))
        self.put(SWITCH_ADDR, b'\x00\x00')
        self.put(SVC_LOCK_ADDR, bytes([1, service_neighbor]))
        self.put(MENU_ADDR, bytes([0, 0, state, neighbor, 0, 0, 0, 0]))
        self.put(USB_ADDR, b'\x01\x01')
        self.put(NETWORK_ADDR, bytes(8))
        self.put(OTHER_GATE_ADDR, bytes(1))
        self.put(POWER_ADDR, bytes(2))
        self.put(BITMAP_ADDR, bytes.fromhex('03000000'))
        self.put(BODY_VERSION_ADDR, bytes.fromhex('9002'))

    def put(self, address, raw):
        self.memory.update({address + i: b for i, b in enumerate(raw)})

    def read_mem(self, address, length):
        if address < 0x20000000:  # Explicit coherent-alias TEST FIXTURE, not hardware evidence.
            address += 0x80000000
        return bytes(self.memory[address + i] for i in range(length))

    def write_u16(self, address, value, verify=True):
        self.writes.append((address, value, verify))
        if address not in (SWITCH_ADDR, SVC_LOCK_ADDR, MENU_STATE_ADDR):
            raise AssertionError(f'Forbidden write: {address:08X}')
        self.put(address, value.to_bytes(2, 'little'))
        if verify and self.read_mem(address, 2) != value.to_bytes(2, 'little'):
            raise BypassError('injected verify failure')


class InPlaceTests(unittest.TestCase):
    def test_all_menu_neighbors_preserved_and_no_other_writes(self):
        for neighbor in range(256):
            for state in (2, 4):
                d = RecordingMemory(neighbor, 255 - neighbor, state)
                original = dict(d.memory)
                report = InPlaceUpdate(d).prepare()
                self.assertTrue(report.prepared)
                self.assertEqual(report.after['menu_neighbor'], neighbor)
                self.assertEqual(report.after['service_word'], (255 - neighbor) << 8)
                self.assertEqual(d.read_mem(USB_ADDR, 2), b'\x01\x01')
                self.assertEqual(report.after['update_bitmap'], 3)
                expected = [(SWITCH_ADDR, 1, True), (SVC_LOCK_ADDR, (255-neighbor)<<8, True)]
                if state == 2:
                    expected.append((MENU_STATE_ADDR, (neighbor << 8) | 4, True))
                self.assertEqual(d.writes, expected)
                changed = {a for a in original if original[a] != d.memory[a]}
                self.assertLessEqual(changed, {SWITCH_ADDR, SVC_LOCK_ADDR, MENU_STATE_ADDR})
                d.writes.clear()
                InPlaceUpdate(d).prepare()
                self.assertEqual(d.writes, [])

    def test_preflight_blockers_and_unknown_menu_are_read_only(self):
        for address, raw in [(NETWORK_ADDR, b'\x01'), (NETWORK_ADDR+4, b'\x01'),
                             (OTHER_GATE_ADDR, b'\x01'), (POWER_ADDR, b'\x00\x01'),
                             (MENU_ADDR, b'\x01'), (MENU_STATE_ADDR, b'\x00'),
                             (MENU_STATE_ADDR, b'\x03'), (SWITCH_ADDR, b'\x02'),
                             (CODE_ADDR, b'\x34\x12')]:
            d = RecordingMemory(); d.put(address, raw)
            with self.assertRaises(BypassError):
                InPlaceUpdate(d).prepare()
            self.assertEqual(d.writes, [])
        for address in GUARDS:
            d = RecordingMemory(); d.put(address, bytes([d.memory[address] ^ 1]))
            with self.assertRaisesRegex(BypassError, '指纹'):
                InPlaceUpdate(d).prepare()
            self.assertEqual(d.writes, [])

    def test_short_preflight_read_and_dry_run_never_write(self):
        for address in [*GUARDS, MENU_ADDR, USB_ADDR, NETWORK_ADDR, BODY_VERSION_ADDR]:
            d = RecordingMemory(); read = d.read_mem
            d.read_mem = lambda a, n: b'' if a == address else read(a, n)
            with self.assertRaises(BypassError):
                InPlaceUpdate(d).prepare()
            self.assertEqual(d.writes, [])
        d = RecordingMemory()
        self.assertFalse(InPlaceUpdate(d).prepare(dry_run=True).prepared)
        self.assertEqual(d.writes, [])

    def test_menu_race_is_not_reported_as_prepared(self):
        d = RecordingMemory(); read = d.read_mem
        calls = 0
        def raced(a, n):
            nonlocal calls
            if a == MENU_STATE_ADDR:
                calls += 1
                if calls == 2:
                    d.put(a, b'\x02\x6b')
            return read(a, n)
        d.read_mem = raced
        with self.assertRaisesRegex(BypassError, '可能已经写入'):
            InPlaceUpdate(d).prepare()
        self.assertNotIn(MENU_STATE_ADDR, [x[0] for x in d.writes])

    def test_corruption_and_view_mismatch_reject_completion(self):
        for corrupt in (b'\x02\xa5', b'\x04\x6b'):
            d = RecordingMemory(); write = d.write_u16
            def bad(a, v, verify=True):
                write(a, v, verify)
                if a == MENU_STATE_ADDR:
                    d.put(a, corrupt)
            d.write_u16 = bad
            with self.assertRaisesRegex(BypassError, '完整半字'):
                InPlaceUpdate(d).prepare()
        d = RecordingMemory(); read = d.read_mem
        d.read_mem = lambda a, n: bytes(n) if a == SWITCH_ADDR - 0x80000000 else read(a, n)
        with self.assertRaisesRegex(BypassError, '低/高地址'):
            InPlaceUpdate(d).prepare()


if __name__ == '__main__':
    unittest.main()
