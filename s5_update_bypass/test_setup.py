"""Offline installer fault tests. Temporary directories and fake USB only."""
import hashlib
import json
import io
import os
from pathlib import Path
import plistlib
import tempfile
import sys
import unittest
from unittest.mock import patch
import zipfile

import setup_core as core
from bypass_core import FakeDevice, CODE_ADDR, SWITCH_ADDR, SVC_LOCK_ADDR


class Camera(FakeDevice):
    def __init__(self):
        super().__init__()
        self.closed = False
        self.bad_anchor = False
        self.writes = []

    def read_mem(self, address, size):
        if address in core.LAYOUT_ANCHORS:
            return b'\0' * size if self.bad_anchor else core.LAYOUT_ANCHORS[address]
        return super().read_mem(address, size)

    def write_u16(self, address, value, verify=True):
        self.writes.append((address, value))
        return super().write_u16(address, value, verify=verify)

    def close(self):
        self.closed = True


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.root, self.source = base / 'card', base / 'source'
        self.root.mkdir()
        self.source.mkdir()
        self.card = core.Card(str(self.root), 'volume-A', 'CAMERA', 'exfat', 32_000_000_000,
                              10_000_000_000, '/dev/disk99')
        self.available = [self.card]
        self.discover = lambda: self.available
        self.payloads = {}
        for name, data in [('S5_MOD.BIN', b'module-v2'), ('S5___V30.bin', b'firmware-v2')]:
            p = self.source / name
            p.write_bytes(data)
            self.payloads[name] = (p, len(data), hashlib.sha256(data).hexdigest())
        self.camera = Camera()
        self.session = core.SetupSession(self.discover, lambda: self.camera)

    def install(self, **kwargs):
        return core.install_payload(self.card, self.payloads, discover=self.discover, **kwargs)

    def ready_usb(self):
        self.session.card = self.card
        self.session.prepared = self.session.ejected = True

    def test_copy_and_rename_preserves_photos_and_backs_up_existing_pair(self):
        (self.root / 'DCIM').mkdir()
        (self.root / 'DCIM/photo.jpg').write_bytes(b'photo')
        for name in self.payloads:
            (self.root / name).write_bytes(b'old-' + name.encode())
        backup = Path(self.install())
        for name, (src, _, _) in self.payloads.items():
            self.assertEqual((self.root / name).read_bytes(), src.read_bytes())
            self.assertEqual((backup / name).read_bytes(), b'old-' + name.encode())
        self.assertEqual((self.root / 'DCIM/photo.jpg').read_bytes(), b'photo')
        self.assertFalse(list(self.root.glob('.S5Setup-stage-*')))

    def test_fresh_install_and_repeated_install(self):
        self.assertEqual(self.install(), '')
        self.assertTrue(Path(self.install()).is_dir())

    def test_changed_volume_identity_is_rejected_without_writes(self):
        self.available = [core.Card(self.card.root, 'other', 'OTHER', 'exfat', self.card.capacity,
                                    self.card.free, self.card.device)]
        with self.assertRaises(core.SetupError): self.install()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_card_removed_between_stage_and_commit_does_not_claim_success(self):
        calls = []
        def progress(text, pct):
            calls.append(pct)
            if pct == 45: self.available = []
        with self.assertRaises(core.SetupError): self.install(progress=progress)
        self.assertNotIn(100, calls)
        self.assertFalse((self.root / 'S5___V30.bin').exists())

    def test_low_space_rejected_without_writes(self):
        self.available = [core.Card(self.card.root, self.card.identity, '', 'exfat', 100, 0, self.card.device)]
        with self.assertRaises(core.SetupError): self.install()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_bad_payload_rejected_before_replacing_old_files(self):
        (self.root / 'S5_MOD.BIN').write_bytes(b'old')
        (self.source / 'S5_MOD.BIN').write_bytes(b'corrupt')
        with self.assertRaises(core.SetupError): self.install()
        self.assertEqual((self.root / 'S5_MOD.BIN').read_bytes(), b'old')

    def test_second_commit_failure_rolls_back_both_files(self):
        for name in self.payloads: (self.root / name).write_bytes(b'old')
        def fail_second(src, dst):
            if Path(src).parent.name.startswith('.S5Setup-stage-') and Path(src).name == 'S5___V30.bin':
                raise OSError('injected write failure')
            os.replace(src, dst)
        with self.assertRaises(core.SetupError): self.install(replace=fail_second)
        for name in self.payloads: self.assertEqual((self.root / name).read_bytes(), b'old')

    def test_fresh_partial_install_is_removed_on_failure(self):
        def fail_second(src, dst):
            if Path(src).name == 'S5___V30.bin': raise OSError('injected')
            os.replace(src, dst)
        with self.assertRaises(core.SetupError): self.install(replace=fail_second)
        self.assertFalse((self.root / 'S5_MOD.BIN').exists())

    def test_failed_rollback_keeps_backup_and_reports_incomplete(self):
        for name in self.payloads: (self.root / name).write_bytes(b'old')
        def fail(src, dst):
            if Path(src).parent.name.startswith('S5Setup-backup-'):
                raise OSError('injected rollback failure')
            if Path(src).parent.name.startswith('.S5Setup-stage-') and Path(src).name == 'S5___V30.bin':
                raise OSError('injected commit failure')
            os.replace(src, dst)
        with self.assertRaisesRegex(core.SetupError, '自动恢复未完成'):
            self.install(replace=fail)
        backup = next(self.root.glob('S5Setup-backup-*'))
        self.assertEqual((backup / 'S5_MOD.BIN').read_bytes(), b'old')

    def test_readback_corruption_rolls_back(self):
        for name in self.payloads: (self.root / name).write_bytes(b'old')
        def corrupt(src, dst):
            os.replace(src, dst)
            if Path(src).parent.name.startswith('.S5Setup-stage-'):
                Path(dst).write_bytes(b'bad')
        with self.assertRaises(core.SetupError): self.install(replace=corrupt)
        for name in self.payloads: self.assertEqual((self.root / name).read_bytes(), b'old')

    def test_directory_target_rejected(self):
        (self.root / 'S5_MOD.BIN').mkdir()
        with self.assertRaises(core.SetupError): self.install()

    @unittest.skipIf(os.name == 'nt', 'Windows symlinks require extra privilege')
    def test_symlink_target_does_not_write_outside_card(self):
        outside = Path(self.temp.name) / 'outside'
        outside.write_bytes(b'keep')
        (self.root / 'S5_MOD.BIN').symlink_to(outside)
        with self.assertRaises(core.SetupError): self.install()
        self.assertEqual(outside.read_bytes(), b'keep')

    def test_invalid_destination_name_is_rejected(self):
        self.payloads['../escape'] = next(iter(self.payloads.values()))
        with self.assertRaises(core.SetupError): self.install()

    def test_usb_is_gated_by_card_preparation_and_removal(self):
        with self.assertRaises(core.SetupError): self.session.connect()
        self.session.prepared = True
        with self.assertRaises(core.SetupError): self.session.connect()
        with self.assertRaises(core.SetupError): self.session.apply()
        self.assertFalse(self.camera.writes)

    def test_connect_is_read_only_and_apply_preserves_adjacent_byte(self):
        self.ready_usb()
        self.session.connect()
        self.assertFalse(self.camera.writes)
        result = self.session.apply()
        self.assertTrue(self.session.applied)
        self.assertTrue(self.camera.closed)
        self.assertIsNone(self.session.dev)
        self.assertEqual(result.switch_raw, 1)
        self.assertEqual(result.svc_lock_word, 0x5a00)
        self.assertEqual({a for a, _ in self.camera.writes}, {SWITCH_ADDR, SVC_LOCK_ADDR})

    def test_unknown_anchor_is_rejected_and_usb_closed(self):
        self.ready_usb()
        self.camera.bad_anchor = True
        with self.assertRaises(core.SetupError): self.session.connect()
        self.assertFalse(self.camera.writes)
        self.assertTrue(self.camera.closed)

    def test_layout_rechecked_immediately_before_writes(self):
        self.ready_usb()
        self.session.connect()
        self.camera.bad_anchor = True
        with self.assertRaises(core.SetupError): self.session.apply()
        self.assertFalse(self.camera.writes)
        self.assertTrue(self.camera.closed)
        self.assertFalse(self.session.applied)

    def test_usb_write_failure_never_marks_update_ready(self):
        self.ready_usb()
        self.session.connect()
        with patch.object(self.camera, 'write_u16', side_effect=OSError('USB disconnected')):
            with self.assertRaises(Exception): self.session.apply()
        self.assertFalse(self.session.applied)
        self.assertTrue(self.camera.closed)

    def test_manual_eject_requires_card_to_be_gone(self):
        self.session.card = self.card
        self.session.prepared = True
        with self.assertRaises(core.SetupError): self.session.confirm_removed()
        self.root.rmdir()
        self.session.confirm_removed()
        self.assertTrue(self.session.ejected)

    def test_failed_package_does_not_mark_card_prepared(self):
        bad = Path(self.temp.name) / 'bad.zip'
        bad.write_bytes(b'not a zip')
        with self.assertRaises(core.SetupError): self.session.prepare(self.card, bad)
        self.assertFalse(self.session.prepared)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_archive_only_extracts_pinned_members(self):
        archive = Path(self.temp.name) / 'sample.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for name, (src, _, _) in self.payloads.items(): z.write(src, name)
            z.writestr('../outside', b'bad')
        manifest = {n: (n, size, digest) for n, (_, size, digest) in self.payloads.items()}
        with patch.object(core, 'PACKAGE_SIZE', archive.stat().st_size), patch.object(core, 'PACKAGE_SHA256', core.sha256(archive)):
            result = core.extract_payload(archive, Path(self.temp.name) / 'extract', manifest)
        self.assertEqual(set(result), set(self.payloads))
        self.assertFalse((Path(self.temp.name) / 'outside').exists())

    def test_windows_discovery_preserves_volume_identity(self):
        item = dict(root='E:\\', identity='usb:volume:offset', label='SD', filesystem='exFAT',
                    capacity=1000, free=900, device='E:')
        cards = core.windows_cards(lambda _: json.dumps([item]).encode())
        self.assertEqual(cards, [core.Card(**item)])

    @unittest.skipUnless(sys.platform in ('darwin', 'win32'), 'native disk discovery platform')
    def test_native_disk_discovery_read_only(self):
        # Actual diskutil / PowerShell parsing, never any writes or ejection.
        for card in core.list_cards():
            self.assertTrue(Path(card.root).is_dir())
            self.assertIn(card.filesystem.lower(), ('fat', 'fat32', 'msdos', 'exfat'))
            self.assertTrue(card.identity)

    def test_macos_discovery_excludes_internal_and_apfs(self):
        disklist = {'AllDisksAndPartitions': [
            {'DeviceIdentifier': 'disk0', 'Partitions': [{'DeviceIdentifier': 'disk0s1'}]},
            {'DeviceIdentifier': 'disk9', 'Partitions': [{'DeviceIdentifier': 'disk9s1'}, {'DeviceIdentifier': 'disk9s2'}]}]}
        info = {'/dev/disk0': {'Internal': True}, '/dev/disk9': {'Internal': False},
                '/dev/disk9s1': {'MountPoint': self.card.root, 'FilesystemType': 'exfat', 'VolumeUUID': 'uuid', 'Writable': True},
                '/dev/disk9s2': {'MountPoint': self.card.root, 'FilesystemType': 'apfs', 'VolumeUUID': 'uuid2', 'Writable': True}}
        cards = core.mac_cards(lambda args: plistlib.dumps(disklist if args[1] == 'list' else info[args[-1]]))
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].identity, 'uuid:disk9s1')


def run_offline_tests():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SetupTests)
    result = unittest.TextTestRunner(stream=sys.stderr or io.StringIO(), verbosity=2).run(suite)
    if not result.wasSuccessful(): raise RuntimeError('Installer offline tests failed')
    return result.testsRun


if __name__ == '__main__':
    unittest.main()
