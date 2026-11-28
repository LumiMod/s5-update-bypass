"""Offline release tests: no S5ServiceUSB constructor or hardware access."""
import unittest
from unittest.mock import Mock

from bypass_core import (BypassError, CODE_ADDR, CODE_STOCK, CODE_ECDSA_ONLY,
                         SWITCH_ADDR, SVC_LOCK_ADDR, FakeDevice, UpdateBypass)


class RecordingDevice(FakeDevice):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.writes = []

    def write_u16(self, addr, value, verify=True):
        self.writes.append((addr, value, verify))
        super().write_u16(addr, value, verify)


class BypassTests(unittest.TestCase):
    def test_every_halfword_preserves_neighbor_and_only_clears_low_byte(self):
        # All 65,536 initial words, including every high-byte value and no-op.
        for original in range(0x10000):
            dev = RecordingDevice(svc_lock=original)
            before_other = {a: bytes(v) for a, v in dev.mem.items() if a != SVC_LOCK_ADDR}
            got = UpdateBypass(dev).unlock_update_menu()
            expected = original & 0xFF00
            self.assertEqual(got, expected)
            self.assertEqual(dev.read_mem(SVC_LOCK_ADDR, 2), bytes((0, original >> 8)))
            self.assertEqual(dev.writes, [(SVC_LOCK_ADDR, expected, True)] if original & 255 else [])
            self.assertEqual({a: bytes(v) for a, v in dev.mem.items() if a != SVC_LOCK_ADDR}, before_other)

    def test_apply_modes_and_idempotence(self):
        for mode in ('full', 'switch', 'ecdsa'):
            with self.subTest(mode=mode):
                dev = RecordingDevice(svc_lock=0xA581)
                bypass = UpdateBypass(dev)
                after = bypass.apply(mode)
                target = CODE_ADDR if mode == 'ecdsa' else SWITCH_ADDR
                value = CODE_ECDSA_ONLY if mode == 'ecdsa' else 1
                self.assertEqual(dev.writes, [(target, value, True), (SVC_LOCK_ADDR, 0xA500, True)])
                self.assertEqual(after.svc_lock_word, 0xA500)
                self.assertEqual(after.svc_lock_byte, 0)
                dev.writes.clear()
                bypass.apply(mode)
                self.assertEqual(dev.writes, [])

    def test_already_enabled_still_clears_menu_gate(self):
        for mode, kwargs in [('full', {'switch': 1}), ('ecdsa', {'code': CODE_ECDSA_ONLY})]:
            dev = RecordingDevice(**kwargs)
            UpdateBypass(dev).apply(mode)
            self.assertEqual(dev.writes, [(SVC_LOCK_ADDR, 0x5A00, True)])

    def test_dry_run_and_restore_do_not_clear_service_gate(self):
        for mode in ('full', 'ecdsa'):
            dev = RecordingDevice()
            self.assertEqual(UpdateBypass(dev).apply(mode, dry_run=True).svc_lock_word, 0x5A01)
            self.assertEqual(dev.writes, [])
        dev = RecordingDevice(code=CODE_ECDSA_ONLY, switch=1)
        after = UpdateBypass(dev).restore()
        self.assertEqual(after.svc_lock_word, 0x5A01)
        self.assertEqual(after.code_raw, CODE_STOCK)
        self.assertEqual(after.switch_raw, 0)

    def test_unknown_layout_rejects_all_write_entrypoints(self):
        for action in ('full', 'ecdsa', 'unlock'):
            dev = RecordingDevice(code=0x1234)
            b = UpdateBypass(dev)
            with self.assertRaises(BypassError):
                b.unlock_update_menu() if action == 'unlock' else b.apply(action)
            self.assertEqual(dev.writes, [])

    def test_unknown_switch_rejects_full_without_writes(self):
        dev = RecordingDevice(switch=0x1234)
        with self.assertRaises(BypassError):
            UpdateBypass(dev).apply('full')
        self.assertEqual(dev.writes, [])

    def test_preflight_failed_or_short_read_causes_no_writes(self):
        for reply in (b'', b'\x01', RuntimeError('USB disconnected')):
            dev = RecordingDevice()
            real_read = dev.read_mem
            def read(addr, size):
                if addr == SVC_LOCK_ADDR:
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
                return real_read(addr, size)
            dev.read_mem = read
            with self.assertRaises((BypassError, RuntimeError)):
                UpdateBypass(dev).apply('full')
            self.assertEqual(dev.writes, [])

    def test_change_between_reads_refused_without_write(self):
        dev = RecordingDevice()
        read = dev.read_mem
        replies = iter((b'\x01\x5a', b'\x01\x6b'))
        dev.read_mem = lambda a, n: next(replies) if a == SVC_LOCK_ADDR else read(a, n)
        with self.assertRaisesRegex(BypassError, '发生变化'):
            UpdateBypass(dev).unlock_update_menu()
        self.assertEqual(dev.writes, [])

    def test_full_halfword_readback_rejects_either_corrupted_byte(self):
        for corrupt in (0x5A01, 0x6B00):
            dev = RecordingDevice()
            def write(addr, value, verify=True):
                # A deliberately broken transport which ignores verify=True.
                dev.mem[addr][:] = corrupt.to_bytes(2, 'little')
            dev.write_u16 = write
            with self.assertRaisesRegex(BypassError, '完整半字回读不符'):
                UpdateBypass(dev).unlock_update_menu()

    def test_write_failure_reports_possible_partial_apply(self):
        dev = RecordingDevice()
        write = dev.write_u16
        def failing_write(addr, value, verify=True):
            if addr == SVC_LOCK_ADDR:
                raise RuntimeError('injected USB write failure')
            write(addr, value, verify)
        dev.write_u16 = failing_write
        with self.assertRaisesRegex(BypassError, '可能已经写入'):
            UpdateBypass(dev).apply('full')
        self.assertEqual(dev.read_mem(SWITCH_ADDR, 2), b'\x01\x00')
        self.assertEqual(dev.read_mem(SVC_LOCK_ADDR, 2), b'\x01\x5a')

    def test_real_usb_packet_encodes_exact_halfword_and_readback(self):
        from s5_unlock_core import S5ServiceUSB
        # Construct only the protocol object; do not discover or open a camera.
        for high in range(256):
            dev = S5ServiceUSB.__new__(S5ServiceUSB)
            dev._ctrl = Mock()
            dev._write = Mock()
            ack = bytearray(16)
            ack[3] = 1
            ack[14] = sum(ack[1:14]) & 255
            dev._read = Mock(side_effect=[b'\x08', bytes(ack)])
            dev.read_mem = Mock(return_value=bytes((0, high)))
            dev.write_u16(SVC_LOCK_ADDR, high << 8, delay=0, verify=True)
            packet = dev._write.call_args.args[0]
            self.assertEqual(len(packet), 16)
            self.assertEqual(packet[3], 0x9C)
            self.assertEqual(int.from_bytes(packet[4:8], 'little'), SVC_LOCK_ADDR)
            self.assertEqual(packet[8:10], bytes((0, high)))
            self.assertEqual(packet[10:14], bytes(4))
            self.assertEqual(packet[14], sum(packet[1:14]) & 255)
            dev.read_mem.assert_called_once_with(SVC_LOCK_ADDR, 2)


if __name__ == '__main__':
    unittest.main()
