#!/usr/bin/env python3
"""S5 更新验签 RAM 工具 —— Windows / macOS 图形界面

不刷 ROM、不改 .upd，只通过服务模式 USB 写相机 RAM。
"""
from __future__ import annotations

import queue
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, scrolledtext

from bypass_core import (
    BypassError,
    CODE_ADDR,
    SWITCH_ADDR,
    VERSION,
    S5ServiceUSB,
    UpdateBypass,
)
from inplace_update import InPlaceUpdate

BG = "#1e1e1e"
FG = "#e0e0e0"
DIM = "#888888"
ACCENT = "#4a9eff"
WARN = "#ff9f43"
OK = "#2ecc71"
ERR = "#e74c3c"
RED = "#c0392b"
GREEN = "#27ae60"


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.dev = None
        self.bypass = None
        self.busy = False
        self._closed = False
        self.ui_queue = queue.Queue()

        root.title(f"S5 更新验签 RAM 工具 v{VERSION}")
        root.geometry(f"780x{min(820, max(680, root.winfo_screenheight() - 100))}")
        root.configure(bg=BG)
        root.resizable(True, True)
        root.minsize(720, 680)

        self._build()
        self.log("就绪。相机进入服务模式（PLAY + AF-ON 同时按住开机），点「连接相机」。")
        self.log("本工具只写 RAM，不刷 ROM、不改升级包；保留电池的正常重启不等于断电。")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(30, self._drain_ui)

    def _build(self):
        r = self.root
        for c in range(3):
            r.grid_columnconfigure(c, weight=1)

        tk.Label(r, text="S5 更新验签 RAM 工具", font=("Helvetica", 20, "bold"),
                 bg=BG, fg=FG).grid(row=0, column=0, columnspan=3, pady=(16, 2))
        tk.Label(r, text=f"code 0x{CODE_ADDR:08X}   switch 0x{SWITCH_ADDR:08X}",
                 font=("Menlo", 10), bg=BG, fg=DIM).grid(row=1, column=0, columnspan=3, pady=(0, 12))

        # status block
        self.status_var = tk.StringVar(value="未连接")
        self.layout_var = tk.StringVar(value="—")
        self.code_var = tk.StringVar(value="—")
        self.switch_var = tk.StringVar(value="—")
        self.eff_var = tk.StringVar(value="—")
        self.menu_var = tk.StringVar(value="—")

        def row(label, var, row_idx, mono=False, color=FG):
            tk.Label(r, text=label, font=("Helvetica", 11), bg=BG, fg=DIM,
                     anchor="w").grid(row=row_idx, column=0, sticky="w", padx=(24, 0), pady=2)
            lab = tk.Label(r, textvariable=var, font=("Menlo" if mono else "Helvetica", 11, "bold"),
                           bg=BG, fg=color, anchor="e")
            lab.grid(row=row_idx, column=1, columnspan=2, sticky="e", padx=(0, 24), pady=2)
            return lab

        self.status_label = row("相机", self.status_var, 2)
        row("布局", self.layout_var, 3)
        self.code_label = row("代码", self.code_var, 4, mono=True)
        self.switch_label = row("开关", self.switch_var, 5, mono=True)
        row("RAM 回读推断", self.eff_var, 6)
        row("服务模式菜单锁", self.menu_var, 7)

        # connection buttons
        self.btn_connect = self._btn(r, "连接相机", self.on_connect, ACCENT)
        self.btn_connect.grid(row=8, column=0, sticky="ew", padx=(24, 4), pady=(14, 4))
        self.btn_read = self._btn(r, "读取状态", self.on_read, "#555")
        self.btn_read.grid(row=8, column=1, sticky="ew", padx=4, pady=(14, 4))
        self.btn_disconnect = self._btn(r, "断开", self.on_disconnect, "#555")
        self.btn_disconnect.grid(row=8, column=2, sticky="ew", padx=(4, 24), pady=(14, 4))

        # mode
        mode_frame = tk.Frame(r, bg=BG)
        mode_frame.grid(row=9, column=0, columnspan=3, sticky="ew", padx=24, pady=(10, 2))
        tk.Label(mode_frame, text="模式", font=("Helvetica", 11), bg=BG, fg=DIM).pack(side="left")
        self.mode_var = tk.StringVar(value="full")
        tk.Radiobutton(mode_frame, text="全部跳过（固件开关，ECDSA + SHA）",
                       variable=self.mode_var, value="full", bg=BG, fg=FG,
                       selectcolor=BG, activebackground=BG, activeforeground=FG,
                       font=("Helvetica", 11)).pack(side="left", padx=(12, 8))
        tk.Radiobutton(mode_frame, text="仅关 ECDSA（保留 SHA/CRC）",
                       variable=self.mode_var, value="ecdsa", bg=BG, fg=FG,
                       selectcolor=BG, activebackground=BG, activeforeground=FG,
                       font=("Helvetica", 11)).pack(side="left")

        # action buttons
        self.btn_apply = self._btn(r, "关闭验签并解除服务锁", self.on_apply, RED,
                                   font=("Helvetica", 15, "bold"))
        self.btn_apply.grid(row=10, column=0, columnspan=2, sticky="ew",
                            padx=(24, 4), pady=(8, 4), ipady=8)
        self.btn_restore = self._btn(r, "恢复验签", self.on_restore, GREEN,
                                     font=("Helvetica", 13, "bold"))
        self.btn_restore.grid(row=10, column=2, sticky="ew", padx=(4, 24), pady=(8, 4), ipady=8)

        self.btn_inplace = self._btn(r, "实验：全跳签 + 不重启原地解灰", self.on_inplace, "#8e5b13")
        self.btn_inplace.grid(row=11, column=0, columnspan=3, sticky="ew", padx=24, pady=(4, 8))

        # log
        tk.Label(r, text="日志", font=("Helvetica", 10), bg=BG, fg=DIM,
                 anchor="w").grid(row=12, column=0, columnspan=3, sticky="w", padx=24)
        self.log_box = scrolledtext.ScrolledText(r, height=10, bg="#111", fg="#ccc",
                                                 font=("Menlo", 10), insertbackground=FG,
                                                 bd=0, wrap="word")
        self.log_box.grid(row=13, column=0, columnspan=3, sticky="nsew", padx=24, pady=(4, 8))
        self.log_box.configure(state="disabled")
        r.grid_rowconfigure(13, weight=1)

        self.guidance_var = tk.StringVar(value=
            "标准流程：完成后断开工具、拔 USB，保留电池正常重启退出工程模式，再进入版本显示。"
            "实验按钮使用单独的不重启步骤，尚待实机验证。RAM 回读不能证明更新瞬间的状态。")

        tk.Label(
            r,
            textvariable=self.guidance_var,
            font=("Helvetica", 9), bg=BG, fg=DIM, wraplength=660, justify="left",
        ).grid(row=14, column=0, columnspan=3, pady=(0, 10), padx=24, sticky="w")

        self._set_buttons(False)

    def _btn(self, parent, text, cmd, color, font=("Helvetica", 11, "bold")):
        if sys.platform == "darwin":
            return tk.Button(parent, text=text, command=cmd,
                             highlightbackground=color, fg="#111111",
                             activeforeground="#111111",
                             bd=0, font=font, cursor="hand2")
        return tk.Button(parent, text=text, command=cmd, bg=color, fg="white",
                         activebackground=color, activeforeground="white",
                         bd=0, font=font, cursor="hand2")

    def _set_buttons(self, connected: bool):
        state = "normal" if connected else "disabled"
        for b in (self.btn_read, self.btn_disconnect, self.btn_apply, self.btn_restore, self.btn_inplace):
            b.configure(state=state)
        self.btn_connect.configure(state="disabled" if connected else "normal")

    def _post(self, fn, *args):
        if not self._closed:
            self.ui_queue.put((fn, args))

    def _drain_ui(self):
        if self._closed:
            return
        try:
            while True:
                fn, args = self.ui_queue.get_nowait()
                fn(*args)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        if not self._closed:
            self.root.after(30, self._drain_ui)

    def log(self, msg: str):
        self._post(self._append_log, msg)

    def _append_log(self, msg: str):
        if self._closed:
            return
        try:
            self.log_box.configure(state="normal")
            self.log_box.insert("end", msg + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        except tk.TclError:
            pass

    def _run(self, fn, *args):
        if self.busy:
            return
        self.busy = True
        self._set_buttons(False)

        def worker():
            try:
                fn(*args)
            except Exception as e:
                msg = str(e)
                self.log(f"✗ 错误：{msg}")
                self._post(lambda m=msg: messagebox.showerror("错误", m))
            finally:
                self.busy = False
                self._post(self._set_buttons, self.dev is not None)

        threading.Thread(target=worker, daemon=True).start()

    # --- actions -------------------------------------------------------
    def on_connect(self):
        self._run(self._do_connect)

    def _do_connect(self):
        if S5ServiceUSB is None:
            raise BypassError(
                "无法导入 s5_unlock_core（pyusb/libusb 不可用）。"
                "请确认已安装 pyusb 与 libusb。"
            )
        self.log("正在查找相机（04DA:2370）…")
        dev = S5ServiceUSB()
        bypass = UpdateBypass(dev)
        try:
            self.dev = dev
            self.bypass = bypass
            self._do_read()
        except Exception:
            try:
                dev.close()
            except Exception:
                pass
            self.dev = None
            self.bypass = None
            self._post(self._set_status, "未连接", WARN)
            raise
        self.log("✓ 已连接")
        self._post(self._set_status, "已连接", OK)

    def on_disconnect(self):
        if self.busy:
            return
        if self.dev:
            try:
                self.dev.close()
            except Exception:
                pass
        self.dev = None
        self.bypass = None
        self._set_status("未连接", WARN)
        for var in (self.layout_var, self.code_var, self.switch_var, self.eff_var, self.menu_var):
            var.set("—")
        self._set_buttons(False)
        self.log("已断开")

    def on_read(self):
        self._run(self._do_read)

    def _do_read(self):
        if not self.bypass:
            return
        st = self.bypass.status()
        self._post(self._show_status, st)
        self.log(
            f"code=0x{st.code_raw:04X} switch=0x{st.switch_raw:04X} "
            f"layout={st.layout} service_word=0x{st.svc_lock_word:04X} effective={st.effective}"
        )

    def _show_status(self, st):
        self.layout_var.set(st.layout)
        self.code_var.set(f"0x{st.code_raw:04X}  {st.code_state}")
        self.switch_var.set(f"0x{st.switch_raw:04X}  {st.switch_state}")
        self.eff_var.set(st.effective)
        self.menu_var.set("已清除（不等于确认退出工程模式）" if st.svc_lock_byte == 0
                          else f"未清除 0x{st.svc_lock_byte:02X}")

        color = OK if st.effective.startswith(("full-skip", "ecdsa-skip")) else (
            WARN if st.code_state == "stock" else ERR
        )
        self.code_label.configure(fg=color)
        self.switch_label.configure(fg=color)

    def on_apply(self):
        mode = self.mode_var.get()
        if mode == "full":
            text = (
                "将写 0x8631801A = 1：关闭 ECDSA 和逐组件 SHA-256。\n\n"
                "这是固件内置跳签开关，只写数据。\n"
                "同时清除服务模式菜单锁，并保留相邻字节。\n"
                "完成后断开工具、拔掉 USB，保留电池正常重启退出工程模式，再进入版本显示。继续？"
            )
        else:
            text = (
                "将写 0x868C704E = 0xE023：跳过 ECDSA，但保留 SHA-256/CRC32。\n\n"
                "这是指令内存修改，可能受 I-cache 影响；重启后的代码补丁保留情况未验证。\n"
                "同时清除服务模式菜单锁，并保留相邻字节。\n"
                "完成后断开工具、拔掉 USB，保留电池正常重启退出工程模式，再进入版本显示。继续？"
            )
        if not messagebox.askyesno("确认", text):
            return
        # Capture the Tk variable on the UI thread; worker threads must not touch Tk.
        self._run(self._do_apply, mode)

    def _do_apply(self, mode: str):
        if not self.bypass:
            return
        before = self.bypass.status()
        self.log(f"写入前：code=0x{before.code_raw:04X} switch=0x{before.switch_raw:04X}")
        after = self.bypass.apply(mode)
        self._post(self._show_status, after)
        if mode == "full":
            ok = after.switch_raw == 1
            expected = "0x8631801A = 1"
        else:
            ok = after.code_raw == 0xE023
            expected = "0x868C704E = 0xE023"
        if ok:
            self.log(f"✓ 已写入 {expected}；服务锁完整半字回读 0x{after.svc_lock_word:04X}，相邻字节保持。")
            self.log("下一步：点「断开」→ 拔掉 USB → 保留电池正常关机再开机（不要按 PLAY + AF-ON）→ 退出工程模式后进入「版本显示」更新。")
            self._post(self.guidance_var.set, "标准流程：断开工具 → 拔 USB → 保留电池正常关机再开机 → 普通模式进入版本显示。")
        else:
            self.log(f"✗ 写入后读回不符（code=0x{after.code_raw:04X} switch=0x{after.switch_raw:04X}）")

    def on_inplace(self):
        if not messagebox.askyesno("不重启实验", (
            "准备全跳签，并尝试在当前开机状态解除菜单灰显。此流程尚未实机验证。\n\n"
            "完成后：断开工具 → 拔 USB → 不关机、不拔电池 → 重新进入版本显示。\n"
            "若仍灰显或报错，记录现象，不反复强刷。\n\n"
            "只改RAM数据；保留USB、网络和供电检查，不改固件文件或启动代码。继续？")):
            return
        self.mode_var.set('full')
        self._run(self._do_inplace)

    def _do_inplace(self):
        if not self.bypass:
            return
        self._post(self.guidance_var.set, '原地实验正在检查，尚未完成；请等待结果。')
        try:
            report = InPlaceUpdate(self.dev).prepare()
        except Exception:
            self._post(self.guidance_var.set, '原地实验准备失败；部分RAM设置可能已写入，请按错误信息排查，不开始更新。')
            raise
        self._post(self._show_status, self.bypass.status())
        steps = "实验步骤：点「断开」→ 拔 USB → 不关机、不拔电池 → 退出并重新进入「版本显示」。若仍灰显，记录现象。"
        self._post(self.guidance_var.set, steps)
        self.log("✓ 实验准备的当前回读通过：跳签=1，服务锁=0，菜单状态=4；两处相邻字节均保留。")
        self.log(steps)
        self.log("尚未确认拔线后菜单状态或更新时跳签；这不是刷机成功证明。")
        try:
            folder = Path.home() / 'Downloads' / 'S5UpdateBypass-diagnostics'
            folder.mkdir(parents=True, exist_ok=True)
            name = 'no-reboot-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ') + '.json'
            path = folder / name
            path.write_text(json.dumps(report.as_dict(), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            self.log(f"诊断记录已保存：{path}")
        except OSError as exc:
            self.log(f"RAM回读已完成，但诊断文件保存失败：{exc}")

    def on_restore(self):
        if not messagebox.askyesno("确认", "恢复 RAM 里的验签状态？\n（开关写 0，代码写回 0xD021）"):
            return
        self._run(self._do_restore)

    def _do_restore(self):
        if not self.bypass:
            return
        after = self.bypass.restore("all")
        self._post(self._show_status, after)
        self.log(f"✓ 已恢复：code=0x{after.code_raw:04X} switch=0x{after.switch_raw:04X}")

    def on_close(self):
        self._closed = True
        if self.dev is not None:
            try:
                self.dev.close()
            except Exception:
                pass
            self.dev = None
            self.bypass = None
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _set_status(self, text: str, color: str):
        if self._closed:
            return
        self.status_var.set(text)
        self.status_label.configure(fg=color)


def main() -> int:
    if "--version" in sys.argv:
        print(VERSION)
        return 0

    # Dependency/frozen smoke test: works without a display or a camera.
    if "--self-test" in sys.argv:
        from bypass_core import (
            CODE_ECDSA_ONLY,
            CODE_STOCK,
            FakeDevice,
            SWITCH_OFF,
            UpdateBypass,
        )

        b = UpdateBypass(FakeDevice())
        assert b.status().code_raw == CODE_STOCK
        b.apply("ecdsa")
        assert b.status().code_raw == CODE_ECDSA_ONLY
        assert b.status().svc_lock_word == 0x5A00
        b.apply("full")
        assert b.status().switch_raw == 1
        assert b.status().svc_lock_word == 0x5A00
        b.restore("all")
        assert b.status().switch_raw == SWITCH_OFF
        from test_inplace_update import RecordingMemory
        assert InPlaceUpdate(RecordingMemory()).prepare().prepared

        # A path existing does not prove ctypes can load it (notably on
        # Windows). Initialize the real backend without opening a camera.
        try:
            import s5_unlock_core

            lib = s5_unlock_core._find_libusb()
        except Exception as e:  # pragma: no cover
            lib = None
            print(f"libusb check failed: {e}", file=sys.stderr)
        assert lib, "bundled libusb not found"
        print(f"libusb: {lib}")
        if s5_unlock_core.get_backend() is None:
            raise RuntimeError(f"libusb backend could not be loaded: {lib}")

        # Exercise the same no-argument entrypoint a double-click uses,
        # with a real Tk window and with USB discovery forbidden.
        from test_gui_entrypoint import run_entrypoint_tests
        run_entrypoint_tests()
        print(f"S5UpdateBypass v{VERSION} self-test OK")
        return 0

    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
