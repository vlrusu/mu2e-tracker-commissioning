"""Small non-modal Tk profile windows, avoiding the macOS native file picker."""
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk


def show_profile_save_dialog(parent, initial_path, on_save, on_cancel):
    return _show_profile_dialog(parent, initial_path, on_save, on_cancel, loading=False)


def show_profile_load_dialog(parent, initial_path, on_load, on_cancel):
    return _show_profile_dialog(parent, initial_path, on_load, on_cancel, loading=True)


def _show_profile_dialog(parent, initial_path, on_choose, on_cancel, *, loading):
    window = tk.Toplevel(parent)
    action = 'Load' if loading else 'Save'
    window.title(action + ' HV checkbox defaults')
    window.transient(parent)
    window.resizable(True, False)
    body = ttk.Frame(window, padding=14)
    body.pack(fill='both', expand=True)
    ttk.Label(body, text='JSON file path:').grid(row=0, column=0, sticky='w')
    path = tk.StringVar(window, value=initial_path)
    if loading:
        try:
            choices = sorted(str(p) for p in Path(initial_path).expanduser().parent.glob('*.json') if p.is_file())
        except OSError:
            choices = []
        entry = ttk.Combobox(body, textvariable=path, values=choices, width=70)
    else:
        entry = ttk.Entry(body, textvariable=path, width=70)
    entry.grid(row=1, column=0, sticky='ew', pady=(5, 8))
    explanation = ('Choose a JSON file from this folder or enter a full path.\n'
                   'Loads checkbox selections only; does not change hardware.' if loading else
                   'Edit the filename or enter a full path. Existing files get a backup.\n'
                   'Saves checkbox selections only; does not change hardware.')
    ttk.Label(body, text=explanation).grid(
                            row=2, column=0, sticky='w')
    body.columnconfigure(0, weight=1)
    buttons = ttk.Frame(body)
    buttons.grid(row=3, column=0, sticky='e', pady=(12, 0))
    def cancel():
        window.destroy()
        on_cancel()
    def save():
        filename = path.get().strip()
        if not filename:
            entry.focus_set()
            return
        if not os.path.splitext(filename)[1]:
            filename += '.json'
        window.destroy()
        on_choose(filename)
    ttk.Button(buttons, text='Cancel', command=cancel).pack(side='left', padx=4)
    ttk.Button(buttons, text=action, command=save).pack(side='left')
    window.protocol('WM_DELETE_WINDOW', cancel)
    window.bind('<Escape>', lambda event: cancel())
    window.bind('<Return>', lambda event: save())
    def focus():
        entry.focus_set()
        entry.selection_range(initial_path.rfind(os.sep) + 1, 'end')
        entry.xview_moveto(1)
    window.after_idle(focus)
    return window
