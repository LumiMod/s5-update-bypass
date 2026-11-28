"""USB dependency regression checks; never discover or open a camera."""
import contextlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import bypass_core  # Sets up the sibling transport module's source path.
import bypass_gui
import s5_unlock_core as transport


class LibusbLoadingTests(unittest.TestCase):
    def test_package_path_reaches_pyusb_as_a_string(self):
        # libusb-package returns Path. Windows ctypes in Python 3.11 checks
        # '/' in name, which raises TypeError for Path before loading a DLL.
        with tempfile.TemporaryDirectory() as folder:
            dll = Path(folder) / "USB 库" / "libusb-1.0.dll"
            dll.parent.mkdir()
            dll.touch()
            package = SimpleNamespace(get_library_path=lambda: dll)
            backend = object()

            def load(*, find_library):
                path = find_library("usb-1.0")
                self.assertIsInstance(path, str)
                self.assertEqual(path, str(dll))
                self.assertTrue('/' in path or '\\' in path)
                return backend

            with patch.dict(sys.modules, libusb_package=package), \
                    patch.object(transport.usb.backend.libusb1, "get_backend", side_effect=load):
                self.assertIs(transport.get_backend(), backend)

    def test_frozen_bundle_fallback_finds_dll_without_package(self):
        with tempfile.TemporaryDirectory() as folder:
            dll = Path(folder) / "lib" / "libusb-1.0.dll"
            dll.parent.mkdir()
            dll.touch()
            with patch.dict(sys.modules, libusb_package=None), \
                    patch.object(sys, "platform", "win32"), \
                    patch.object(sys, "_MEIPASS", folder, create=True):
                self.assertEqual(transport._find_libusb(), str(dll))

    def test_load_failure_names_platform_library_and_never_finds_device(self):
        for platform, filename in (
                ("win32", "libusb-1.0.dll"),
                ("darwin", "libusb-1.0.dylib"),
                ("linux", "libusb-1.0.so.0")):
            with self.subTest(platform=platform), \
                    patch.object(sys, "platform", platform), \
                    patch.object(transport, "get_backend", return_value=None), \
                    patch.object(transport.usb.core, "find") as find:
                with self.assertRaises(RuntimeError) as error:
                    transport.S5ServiceUSB()
                self.assertIn(filename, str(error.exception))
                if platform == "win32":
                    self.assertNotIn("dylib", str(error.exception))
                find.assert_not_called()

    def test_self_test_rejects_existing_but_unloadable_library(self):
        with patch.object(sys, "argv", ["S5UpdateBypass", "--self-test"]), \
                patch.object(transport, "_find_libusb", return_value="libusb-1.0.dll"), \
                patch.object(transport, "get_backend", return_value=None) as load, \
                patch.object(transport.usb.core, "find") as find, \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "backend could not be loaded"):
                bypass_gui.main()
            load.assert_called_once_with()
            find.assert_not_called()

    def test_self_test_loads_backend_without_opening_camera(self):
        with patch.object(sys, "argv", ["S5UpdateBypass", "--self-test"]), \
                patch.object(sys, "stderr", None), \
                patch.object(transport, "_find_libusb", return_value="libusb-1.0.dll"), \
                patch.object(transport, "get_backend", return_value=Mock()) as load, \
                patch.object(transport.usb.core, "find") as find, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bypass_gui.main(), 0)
            load.assert_called_once_with()
            find.assert_not_called()


if __name__ == "__main__":
    unittest.main()
