"""Check the actual double-click route, without discovering a camera."""
import contextlib
import io
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

import bypass_gui
from bypass_core import VERSION
import s5_unlock_core as transport


class EntrypointTests(unittest.TestCase):
    def test_default_launch_opens_bypass_window_without_usb_or_installer(self):
        # Keep a real Tk root so we verify the rendered product, its controls
        # and a complete mainloop, not just which constructor was called.
        root = tk.Tk()
        root.withdraw()
        created = []
        app_class = bypass_gui.App

        def create_app(window):
            app = app_class(window)
            created.append(app)
            window.after(50, app.on_close)
            return app

        try:
            with patch.object(sys, "argv", ["S5UpdateBypass"]), \
                    patch.object(bypass_gui.tk, "Tk", return_value=root), \
                    patch.object(bypass_gui, "App", side_effect=create_app), \
                    patch.object(transport.usb.core, "find", side_effect=AssertionError("startup must not access a camera")), \
                    patch.dict(sys.modules, setup_gui=None, setup_core=None):
                # Capture values before the scheduled close destroys widgets.
                captured = {}
                root.after(10, lambda: captured.update(
                    title=root.title(),
                    mode=created[0].mode_var.get(),
                    button=created[0].btn_apply.cget("text"),
                    connected=created[0].dev is not None,
                ))
                self.assertEqual(bypass_gui.main(), 0)
                self.assertEqual(captured, {
                    "title": f"S5 更新验签 RAM 工具 v{VERSION}",
                    "mode": "full",
                    "button": "关闭验签并解除服务锁",
                    "connected": False,
                })
                self.assertTrue(created[0]._closed)
        finally:
            try:
                root.destroy()
            except tk.TclError:
                pass

    def test_version_does_not_open_window_or_camera(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["S5UpdateBypass", "--version"]), \
                patch.object(bypass_gui.tk, "Tk") as make_window, \
                patch.object(transport.usb.core, "find") as find, \
                contextlib.redirect_stdout(output):
            self.assertEqual(bypass_gui.main(), 0)
        self.assertEqual(output.getvalue().strip(), VERSION)
        make_window.assert_not_called()
        find.assert_not_called()


def run_entrypoint_tests():
    # Windowed Windows executables have no stderr console stream.
    result = unittest.TextTestRunner(stream=sys.stderr or io.StringIO(), verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(EntrypointTests))
    if not result.wasSuccessful():
        raise RuntimeError("Default GUI entrypoint tests failed")


if __name__ == "__main__":
    unittest.main()
