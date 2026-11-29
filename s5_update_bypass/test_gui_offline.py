#!/usr/bin/env python3
"""Offline GUI smoke test: no camera, no USB.

Verifies that the GUI can read/apply/restore against an in-memory FakeDevice,
and that logging after the window is destroyed does not raise TclError.
"""
from __future__ import annotations

import tkinter as tk
import tempfile
from pathlib import Path
from unittest.mock import patch

from bypass_core import CODE_ECDSA_ONLY, CODE_STOCK, SVC_LOCK_ADDR, FakeDevice, UpdateBypass
from bypass_gui import App
from test_inplace_update import RecordingMemory


def drain(app: App) -> None:
    app._drain_ui()


def main() -> int:
    root = tk.Tk()
    app = App(root)
    root.geometry('780x680')
    root.update_idletasks()
    assert app.btn_inplace.winfo_y() + app.btn_inplace.winfo_height() <= root.winfo_height()

    app.dev = FakeDevice()
    app.bypass = UpdateBypass(app.dev)

    app._do_read()
    drain(app)
    assert app.bypass.status().code_raw == CODE_STOCK
    print("read ok:", app.code_var.get(), "|", app.switch_var.get())

    app._do_apply("ecdsa")
    drain(app)
    st = app.bypass.status()
    assert st.code_raw == CODE_ECDSA_ONLY, st
    assert st.svc_lock_word == 0x5A00, st
    assert "已清除" in app.menu_var.get()
    assert "保留电池正常关机再开机" in app.log_box.get("1.0", "end")
    print("apply ecdsa ok:", app.code_var.get())

    app._do_restore()
    drain(app)
    assert app.bypass.status().code_raw == CODE_STOCK
    print("restore ok:", app.code_var.get())

    app.dev.mem[SVC_LOCK_ADDR][:] = bytes.fromhex("01a5")
    app._do_apply("full")
    drain(app)
    assert app.bypass.status().switch_raw == 1
    assert app.bypass.status().svc_lock_word == 0xA500
    print("apply full ok:", app.switch_var.get())

    app._do_restore()
    drain(app)
    assert app.bypass.status().switch_raw == 0
    print("restore full ok:", app.switch_var.get())

    app.dev = RecordingMemory()
    app.bypass = UpdateBypass(app.dev)
    with tempfile.TemporaryDirectory() as temp, patch('bypass_gui.Path.home', return_value=Path(temp)):
        app._do_inplace()
        drain(app)
        assert '不关机、不拔电池' in app.guidance_var.get()
        assert '再开机' not in app.guidance_var.get()
        assert len(list(Path(temp).rglob('no-reboot-*.json'))) == 1
        assert app.bypass.status().switch_raw == 1
    print('in-place experimental flow ok; separate no-reboot instructions')

    # Simulate the user closing the window while a worker is still logging.
    app.on_close()
    app.log("this must not raise after destroy")
    app._post(app._set_status, "x", "#fff")
    drain(app)
    print("post-close logging ok")

    print("GUI OFFLINE TEST PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
