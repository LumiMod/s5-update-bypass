"""Chinese step-by-step RC2 installer. Worker threads never touch Tk."""
from __future__ import annotations

import datetime
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import webbrowser

from setup_core import SETUP_VERSION, RELEASE_URL, SetupSession, SetupError, ensure_package, list_cards

DRIVER_HELP = '''Windows USB 驱动安装

1. 相机进入服务模式，连接 USB，只保留一台相机。
2. 从 Zadig 官网下载并运行工具。
3. 在 Options 中勾选 List All Devices。
4. 只选择 USB ID 为 04DA : 2370 的相机服务接口，核对无误后选择 WinUSB，点击 Install / Replace Driver。
5. 回到安装助手，重新点击“检测相机”。

不要选择键盘、鼠标、读卡器或 USB 集线器。软件不会自动替换其他设备的驱动。'''


class SetupApp:
    def __init__(self, root, session=None, discover=list_cards):
        self.root = root
        self.session = session or SetupSession()
        self.discover = discover
        self.events = queue.Queue()
        self.busy = self.closed = False
        self.step = 0
        self.cards = []
        self.lines = []
        self.actions = []
        self.model_ok = tk.BooleanVar(root, False)
        self.battery_ok = tk.BooleanVar(root, False)
        self.status = tk.StringVar(root, '准备开始')
        self.card_choice = tk.StringVar(root, '')
        self.backup = ''
        root.title(f'S5 安装助手 {SETUP_VERSION} · RC2')
        root.geometry('940x780')
        root.minsize(850, 730)
        root.configure(bg='#edf2f8')
        style = ttk.Style(root)
        if 'clam' in style.theme_names():
            style.theme_use('clam')
        self.font = 'Microsoft YaHei UI' if sys.platform == 'win32' else 'PingFang SC'
        style.configure('TButton', font=(self.font, 11), padding=(14, 9))
        style.configure('Primary.TButton', background='#1f5fe0', foreground='white', font=(self.font, 12, 'bold'))
        style.map('Primary.TButton', background=[('active', '#174cb5'), ('disabled', '#b6c3d9')],
                  foreground=[('disabled', '#f6f8fb')])
        style.configure('TCombobox', padding=8, font=(self.font, 11))
        style.configure('TCheckbutton', background='white', font=(self.font, 12))

        header = tk.Frame(root, bg='#12223c', padx=28, pady=16)
        header.pack(fill='x')
        tk.Label(header, text='LUMIMOD  /  S5 安装助手', font=(self.font, 21, 'bold'),
                 bg='#12223c', fg='white').pack(anchor='w')
        tk.Label(header, text='准备 SD 卡、启用相机更新，一步一步完成。', font=(self.font, 11),
                 bg='#12223c', fg='#b8c9e1').pack(anchor='w', pady=(4, 0))
        self.steps = tk.Label(root, font=(self.font, 11), bg='#edf2f8', fg='#31517e', pady=14)
        self.steps.pack(fill='x')
        self.content = tk.Frame(root, bg='white', padx=26, pady=22)
        self.content.pack(fill='both', expand=True, padx=22)
        self.footer = tk.Frame(root, bg='#edf2f8', padx=22, pady=10)
        self.footer.pack(fill='x')
        self.progress = ttk.Progressbar(self.footer, mode='determinate', maximum=100)
        self.progress.pack(fill='x', pady=(0, 7))
        tk.Label(self.footer, textvariable=self.status, font=(self.font, 10), bg='#edf2f8',
                 fg='#31517e', anchor='w', wraplength=860, justify='left').pack(fill='x')
        bar = tk.Frame(self.footer, bg='#edf2f8')
        bar.pack(fill='x', pady=(8, 0))
        ttk.Button(bar, text='查看 / 保存日志', command=self.show_log).pack(side='left')
        ttk.Button(bar, text='版本说明', command=lambda: webbrowser.open(RELEASE_URL)).pack(side='left', padx=8)
        tk.Label(bar, text='S5 一代 · RC2 测试版 · 未完成实机验证', font=(self.font, 10),
                 fg='#7c5726', bg='#edf2f8').pack(side='right')
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        root.after(40, self.drain)
        self.render(0)

    def log(self, text):
        self.lines.append(datetime.datetime.now().strftime('%H:%M:%S') + '  ' + str(text))

    def title(self, text):
        tk.Label(self.content, text=text, font=(self.font, 20, 'bold'),
                 bg='white', fg='#152740', anchor='w').pack(fill='x', pady=(0, 14))

    def text(self, text, strong=False, color='#364960'):
        tk.Label(self.content, text=text, font=(self.font, 12, 'bold' if strong else 'normal'),
                 bg='white', fg=color, wraplength=790, justify='left', anchor='w').pack(fill='x', pady=(0, 12))

    def button(self, label, fn, primary=False, enabled=True):
        btn = ttk.Button(self.content, text=label, command=fn, style='Primary.TButton' if primary else 'TButton')
        btn.pack(anchor='w', pady=5)
        self.actions.append((btn, enabled))
        btn.configure(state='normal' if enabled and not self.busy else 'disabled')
        return btn

    def render(self, step):
        self.step = step
        for widget in self.content.winfo_children():
            widget.destroy()
        self.actions = []
        names = ['准备', 'SD 卡', '弹出', '连接相机', '退出工程模式', '机内更新', '完成']
        self.steps.configure(text='   →   '.join(('● ' if i == step else '') + f'{i+1} {name}' for i, name in enumerate(names)))
        if step == 0:
            self.title('先准备好这三样')
            self.text('① Lumix DC-S5 一代相机，电池已充满。\n② 在相机中格式化过的 SD 卡和读卡器。\n③ 能传输数据的 USB 线。')
            self.text('本向导安装 RC2 控制中心测试版。已修复三项操作问题；ALL-I 和码率实机问题仍在核查。', color='#80561f')
            self.text('软件会准备升级文件，并引导你完成相机操作。SD 卡里的照片不会被清空，同名升级文件会先备份。')
            ttk.Checkbutton(self.content, text='已核对：S5 一代，当前为官方 V2.9 或本项目 V2.9 底座', variable=self.model_ok).pack(anchor='w', pady=6)
            ttk.Checkbutton(self.content, text='相机电池已充满，SD 卡已有重要文件已另行备份', variable=self.battery_ok).pack(anchor='w', pady=6)
            self.button('开始：准备 SD 卡', self.start, primary=True)
        elif step == 1:
            self.title('把 SD 卡插到电脑，选择它')
            self.text('只列出可写的外接 FAT / FAT32 / exFAT 存储卡或磁盘。请核对名称、盘符和容量，选择相机的 SD 卡。')
            self.combo = ttk.Combobox(self.content, textvariable=self.card_choice, state='readonly',
                                      values=[c.display() for c in self.cards], width=65)
            self.combo.pack(fill='x', pady=(4, 12))
            self.button('刷新存储卡列表', self.refresh)
            self.text('将自动校验 RC2 包，复制底座与模块到卡根目录，并核对写入结果。无需自己解压固件或修改文件名。')
            self.button('一键准备选中的 SD 卡', self.prepare, primary=True)
            self.button('返回', lambda: self.render(0))
        elif step == 2:
            self.title('SD 卡已准备好')
            self.text(self.session.card.display(), strong=True)
            self.text('✓ 底座已命名为 S5___V30.bin\n✓ S5_MOD.BIN 已放在根目录\n✓ 两个文件的完整回读校验通过')
            if self.backup:
                self.text('旧文件已备份到卡上的 ' + Path(self.backup).name, color='#80561f')
            self.text('点击安全弹出。成功后取下 SD 卡，插入处于关机状态的相机。')
            self.button('安全弹出 SD 卡', lambda: self.run(self.session.eject, lambda _: self.render(3)), primary=True)
            self.button('已通过系统安全移除并取下读卡器', self.manual_ejected)
        elif step == 3:
            self.title('让相机进入服务模式')
            self.text('1. 先将准备好的 SD 卡插入关机的相机，建议使用卡槽 1。\n2. 同时按住 PLAY（回放）和 AF-ON，保持按住并开机。\n3. 用 USB 线连接电脑，然后点击下方检测。')
            if self.session.dev:
                self.text('✓ 服务接口已连接，支持的 V2.9 固件特征检查通过。', strong=True, color='#1c7957')
                self.text('下一步会临时启用更新并解除服务模式菜单锁，回读成功后自动断开工具连接。')
                self.button('一键启用更新并断开', self.apply, primary=True)
            else:
                self.button('已插好卡和 USB，检测相机', self.connect, primary=True)
            if sys.platform == 'win32':
                self.button('检测不到？查看 Windows 驱动指引', self.driver_help)
            self.text('这里不会替你执行机内刷写。请继续保留电池，等待下一步指引。', color='#64748b')
        elif step == 4:
            self.title('拔掉 USB，保留电池重启')
            self.text('✓ 跳验签与服务锁回读通过，工具已释放相机连接。', strong=True, color='#1c7957')
            self.text('工程模式下无法直接更新，请先退出工程模式。', strong=True)
            self.text('1. 拔掉相机上的 USB 线，SD 卡留在相机中。\n2. 电池保持装在相机里，使用电源开关正常关机再开机。\n3. 开机时不要按 PLAY + AF-ON，回到正常拍摄模式。')
            self.text('按用户实机反馈：不拔电池的正常重启可保留跳验签所需状态。不要拔电池或切断供电；若已断电，请重新执行跳验签。', color='#80561f')
            self.button('已保留电池重启，回到正常模式', lambda: self.render(5), primary=True)
            self.button('已拔电池 / 需要重新启用更新', self.retry_camera)
        elif step == 5:
            self.title('在正常模式下进行固件更新')
            self.text('确认 USB 已拔掉，并已保留电池重启退出工程模式。', strong=True)
            self.text('1. 进入 MENU → 设置（扳手）→ 其他 → 版本显示。\n2. 选择“固件更新”，在相机上确认，等待相机自行完成。\n3. 刷写过程中不要关机、取卡或断开电池。')
            self.text('电脑端无法确认重启后的 RAM 状态或相机是否已经刷入；请以相机上的更新结果为准。', color='#80561f')
            self.button('我已在相机上看到更新完成', lambda: self.render(6), primary=True)
            self.button('更新菜单仍是灰色 / 找不到文件', self.update_help)
            self.button('重新检测相机并启用更新', self.retry_camera)
        else:
            self.title('完成向导，开始检查控制中心')
            self.text('你已确认相机更新完成。请保留 SD 卡根目录的 S5_MOD.BIN，它是控制中心运行所需的模块。', strong=True)
            self.text('在相机上打开控制中心，依次检查：\n• 方向键、摇杆是否只移动控制中心。\n• 在“恢复默认”“保存并退出”行按左右，是否不触发动作。\n• 按 SET 保存，重启后首次按键是否恢复设置。')
            self.text('程序没有自动验证相机固件或 ALL-I 实拍结果。遇到问题，可保存日志并附上相机画面。', color='#64748b')
            self.button('关闭安装助手', self.on_close, primary=True)

    def start(self):
        if not self.model_ok.get() or not self.battery_ok.get():
            messagebox.showinfo('先核对准备事项', '请核对机型、当前固件和电池后勾选准备事项。', parent=self.root)
            return
        self.render(1)
        self.refresh()

    def refresh(self):
        def ready(cards):
            self.cards = cards
            self.card_choice.set('')  # never silently select the first drive
            self.combo.configure(values=[c.display() for c in cards])
            if not cards:
                self.status.set('未找到可写 SD 卡。检查读卡器与写保护开关；格式化请在相机内完成。')
        self.run(self.discover, ready)

    def prepare(self):
        index = self.combo.current()
        if index < 0 or index >= len(self.cards):
            messagebox.showinfo('请选择 SD 卡', '请从列表中选择相机使用的 SD 卡。', parent=self.root)
            return
        card = self.cards[index]
        if not messagebox.askyesno('准备这张 SD 卡', card.display() + '\n\n将复制 RC2 底座与模块，已有同名文件会先备份。确认这就是相机的 SD 卡？', parent=self.root):
            return
        def work():
            package = ensure_package(self.report)
            return self.session.prepare(card, package, self.report)
        def ready(backup):
            self.backup = backup
            self.render(2)
        self.run(work, ready)

    def manual_ejected(self):
        self.run(self.session.confirm_removed, lambda _: self.render(3))

    def connect(self):
        self.run(self.session.connect, lambda _: self.render(3))

    def apply(self):
        self.run(self.session.apply, lambda _: self.render(4))

    def retry_camera(self):
        self.session.applied = False
        self.render(3)

    def driver_help(self):
        messagebox.showinfo('Windows 驱动指引', DRIVER_HELP, parent=self.root)
        webbrowser.open('https://zadig.akeo.ie/')

    def update_help(self):
        messagebox.showinfo('更新准备排查',
            '确认 USB 已拔掉，并已保留电池正常关机再开机，退出工程模式。开机不要按 PLAY + AF-ON。\n\n'
            '若跳验签后拔过电池或切断供电：回到检测步骤重新操作；不要把保留电池的正常重启当作失败。\n\n'
            '若提示找不到文件：确认准备好的 SD 卡仍在机内、底座文件在根目录。'
            '不要在此时格式化 SD 卡。\n\n'
            '仍失败时，请保存日志，并拍下版本显示与错误提示。', parent=self.root)

    def report(self, text, pct):
        self.events.put(('progress', text, pct))

    def run(self, work, success):
        if self.busy or self.closed:
            return
        self.busy = True
        for btn, _ in self.actions:
            btn.configure(state='disabled')
        if self.step == 1:
            self.combo.configure(state='disabled')
        self.status.set('正在处理，请稍候…')
        def worker():
            try:
                result = work()
                self.events.put(('done', success, result))
            except Exception as exc:
                self.events.put(('error', str(exc), None))
        threading.Thread(target=worker, daemon=True).start()

    def drain(self):
        if self.closed:
            return
        try:
            while True:
                kind, value, detail = self.events.get_nowait()
                if kind == 'progress':
                    self.status.set(value)
                    self.progress['value'] = detail
                    self.log(value)
                    continue
                self.busy = False
                for btn, enabled in self.actions:
                    if btn.winfo_exists():
                        btn.configure(state='normal' if enabled else 'disabled')
                if self.step == 1:
                    self.combo.configure(state='readonly')
                if kind == 'done':
                    self.log('步骤完成：' + str(self.step + 1))
                    self.status.set('当前步骤已完成')
                    value(detail)
                else:
                    self.log('未完成：' + value)
                    self.status.set('未完成，请按提示处理后重试')
                    # A failed apply always closes USB. Render the connection
                    # page again so retry cannot click a stale apply button.
                    if self.step == 3:
                        self.render(3)
                    messagebox.showerror('这一步尚未完成', value, parent=self.root)
        except queue.Empty:
            pass
        self.root.after(40, self.drain)

    def show_log(self):
        window = tk.Toplevel(self.root)
        window.title('S5 安装日志')
        window.geometry('800x420')
        box = tk.Text(window, wrap='word', font=(self.font, 10))
        box.pack(fill='both', expand=True, padx=12, pady=12)
        box.insert('end', '\n'.join(self.lines) or '还没有执行操作。')
        box.configure(state='disabled')
        def save():
            path = filedialog.asksaveasfilename(parent=window, defaultextension='.txt',
                                               initialfile='S5Setup-log.txt', filetypes=[('文本日志', '*.txt')])
            if path:
                try:
                    Path(path).write_text(f'S5Setup {SETUP_VERSION} / RC2\n' + '\n'.join(self.lines), encoding='utf-8')
                except OSError as exc:
                    messagebox.showerror('日志保存失败', str(exc), parent=window)
        ttk.Button(window, text='保存日志', command=save).pack(pady=(0, 12))

    def on_close(self):
        if self.busy:
            messagebox.showinfo('操作尚未结束', '正在执行文件或相机操作，请等待本步骤完成后再关闭。', parent=self.root)
            return
        try:
            self.session.close_camera()
        finally:
            self.closed = True
            self.root.destroy()


def main():
    root = tk.Tk()
    SetupApp(root)
    root.mainloop()
    return 0
