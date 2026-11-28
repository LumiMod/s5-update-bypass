"""Real Tk mainloop checks with fake worker operations; no disk or camera I/O."""
from pathlib import Path
import tempfile
import io
import sys
import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from setup_core import Card
from setup_gui import SetupApp


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.session = Mock()
        self.session.dev = None
        self.app = SetupApp(self.root, self.session, discover=lambda: [])
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.app.busy = False
        if not self.app.closed: self.app.on_close()

    def wait(self):
        deadline = time.monotonic() + 5
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(self.app.busy, 'worker did not complete')

    def test_start_requires_model_and_battery_confirmation(self):
        with patch('setup_gui.messagebox.showinfo') as info:
            self.app.start()
        self.assertTrue(info.called)
        self.assertEqual(self.app.step, 0)
        self.app.model_ok.set(True)
        self.app.battery_ok.set(True)
        self.app.start()
        self.wait()
        self.assertEqual(self.app.step, 1)
        self.assertEqual(self.app.combo.current(), -1)

    def test_cards_are_never_silently_preselected(self):
        card = Card('/test/card', 'id', 'SD', 'exfat', 64_000_000_000, 8_000_000_000, '/dev/disk9')
        self.app.discover = lambda: [card]
        self.app.render(1)
        self.app.refresh()
        self.wait()
        self.assertEqual(len(self.app.cards), 1)
        self.assertEqual(self.app.combo.current(), -1)
        with patch('setup_gui.messagebox.showinfo'):
            self.app.prepare()
        self.session.prepare.assert_not_called()

    def test_successful_workers_advance_in_main_thread(self):
        card = Card('/test/card', 'id', 'SD', 'exfat', 64_000_000_000, 8_000_000_000, '/dev/disk9')
        self.session.card = card
        self.session.prepare.return_value = ''
        self.app.cards = [card]
        self.app.render(1)
        self.app.combo.current(0)
        with patch('setup_gui.messagebox.askyesno', return_value=True), patch('setup_gui.ensure_package', return_value=Path('fake.zip')):
            self.app.prepare()
            self.wait()
        self.assertEqual(self.app.step, 2)
        self.app.manual_ejected()
        self.wait()
        self.assertEqual(self.app.step, 3)
        def connected(): self.session.dev = object()
        self.session.connect.side_effect = connected
        self.app.connect()
        self.wait()
        self.assertIsNotNone(self.session.dev)
        self.app.apply()
        self.wait()
        self.assertEqual(self.app.step, 4)
        # Applying RAM changes must stop at the engineering-mode exit step.
        # Only explicit user confirmations can advance to flashing/completion.
        self.assertFalse(any('更新完成' in btn.cget('text') for btn, _ in self.app.actions))
        restart = next(btn for btn, _ in self.app.actions if '已保留电池重启' in btn.cget('text'))
        restart.invoke()
        self.assertEqual(self.app.step, 5)
        self.session.apply.assert_called_once()
        done = next(btn for btn, _ in self.app.actions if '看到更新完成' in btn.cget('text'))
        done.invoke()
        self.assertEqual(self.app.step, 6)

    def test_failure_does_not_advance_and_allows_reconnect(self):
        self.app.render(3)
        self.session.apply.side_effect = RuntimeError('readback failed')
        with patch('setup_gui.messagebox.showerror') as error:
            self.app.apply()
            self.wait()
        self.assertTrue(error.called)
        self.assertEqual(self.app.step, 3)
        self.assertTrue(any('检测相机' in btn.cget('text') for btn, _ in self.app.actions))

    def test_window_cannot_close_mid_operation(self):
        self.app.busy = True
        with patch('setup_gui.messagebox.showinfo'):
            self.app.on_close()
        self.assertFalse(self.app.closed)
        self.session.close_camera.assert_not_called()


def run_gui_tests():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GuiTests)
    result = unittest.TextTestRunner(stream=sys.stderr or io.StringIO(), verbosity=2).run(suite)
    if not result.wasSuccessful(): raise RuntimeError('Installer GUI tests failed')
    return result.testsRun


if __name__ == '__main__': unittest.main()
