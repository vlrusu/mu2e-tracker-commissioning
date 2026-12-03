# Ed Callaghan
# All-in-one interface for controlling multiple power supplies
# March 2026

import argparse
import atexit
import functools
import json
import math
import os.path
import queue as pyqueue
import subprocess as sp
import sys
import threading
from time import sleep
import tkinter as tk
import tkinter.constants as tkc
from tkinter import ttk

# The client is maintained in the adjacent LVHVBox checkout. Resolve it from
# this script, rather than relying on shell PYTHONPATH or a venv .pth file.
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from tracker_mapping import load_connections
from psu_ssh import ssh_command
LVHV_CLIENT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__),
                                             '..', 'LVHVBox', 'Client'))
if os.path.isfile(os.path.join(LVHV_CLIENT_DIR, 'PowerSupplyServerConnection.py')):
    sys.path.insert(0, LVHV_CLIENT_DIR)
from PowerSupplyServerConnection import PowerSupplyServerConnection, require_trip_reset_allowed
from hv_operation import HVOperation,TripResetOperation,acquire_ramp_lock
from monitoring_recovery import MonitoringRecovery, MonitoringStopped
from lv_sequence import LVActions
from hv_profile_save import profile_from_selections, save_profile
from hv_profile_dialog import show_profile_save_dialog, show_profile_load_dialog
from hv_trip_checkbox import trip_checkbox_style

TUNNEL_PROCESSES = []
TUNNEL_LOCK = threading.Lock()

def cleanup_tunnels():
    with TUNNEL_LOCK:
        processes = list(TUNNEL_PROCESSES)
        TUNNEL_PROCESSES.clear()

    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=2.0)
        except sp.TimeoutExpired:
            process.kill()
            process.wait()

atexit.register(cleanup_tunnels)

# thank you, AI :)
def threadsafe(cls):
    for name in dir(cls):
        attr = getattr(cls, name)
        if callable(attr) and not name.startswith("__"):
            @functools.wraps(attr)
            def wrapper(self, *args, __attr=attr, **kwargs):
                with self._lock:
                    return __attr(self, *args, **kwargs)
            setattr(cls, name, wrapper)
    return cls

@threadsafe
class ThreadSafePowerSupplyServerConnection(PowerSupplyServerConnection):
    def __init__(self, *args, **kwargs):
        self._lock = threading.RLock()
        super().__init__(*args, **kwargs)
        self._monitoring = MonitoringRecovery(
            reconnect=lambda: PowerSupplyServerConnection.reestablish(self),
            disconnect=lambda: PowerSupplyServerConnection.close(self),
            label='%s (%s:%d)' % (self.psu_label, self.host, self.port))

    def WriteRead(self, command, channel=None, numeric=None):
        if command == 'reset_trip':
            require_trip_reset_allowed(self, channel)
        return self._monitoring.execute(command, lambda:
            PowerSupplyServerConnection.WriteRead(self, command, channel, numeric))

    @property
    def monitoring_state(self):
        return self._monitoring.state

    def monitoring_sample(self, query, channel):
        if query not in ('QueryPowerVoltage', 'QueryTripStatus'):
            raise ValueError('Not an approved monitoring query')
        value = getattr(self, query)(channel)
        return value, self._monitoring.state[1]

class OperationPowerSupplyConnection(PowerSupplyServerConnection):
    """Stop further IO when this operation is cancelled or loses its PSU lock."""
    def __init__(self, operation, *args, **kwargs):
        self.operation = operation
        super().__init__(*args, **kwargs)

    def WriteRead(self, *args, **kwargs):
        self.operation.check()
        return super().WriteRead(*args, **kwargs)

    def GetHVLock(self, channel):
        return self.operation.stopped.is_set() or super().GetHVLock(channel)

class ThreadSafeList(list):
    def __init__(self):
        super().__init__(self)
        self.lock = threading.Lock()

    def append(self, item):
        self.lock.acquire()
        super(ThreadSafeList, self).append(item)
        self.lock.release()

    def __len__(self):
        self.lock.acquire()
        rv = super(ThreadSafeList, self).__len__()
        self.lock.release()
        return rv

    def pop(self, *args, **kwargs):
        self.lock.acquire()
        rv = super(ThreadSafeList, self).pop(*args, **kwargs)
        self.lock.release()
        return rv

    def clear(self):
        self.lock.acquire()
        rv = super(ThreadSafeList, self).clear()
        self.lock.release()
        return rv

class App(tk.Tk):
    def __init__(self, config, header, offset, queue, hv_defaults, hv_defaults_error=None, assistant_options=None):
        super().__init__()
        self.queue = queue
        self.hv_defaults = hv_defaults
        self.lv_actions = LVActions()

        # connect to all power supplies
        self.connections = self.establish_connections(config['connections'], header, offset)

        # set up actual gui
        self.title('Tracker LVHV Control Center')
        #self.geometry('640x360+0+0')
        self.geometry('960x540+0+0')
        self.protocol('WM_DELETE_WINDOW', self.close)
        if assistant_options is None:
            self.bind('q', lambda event: self.close() if event.widget is self else None)

        self.app_toolbar = ttk.Frame(self)
        self.app_toolbar.pack(fill='x', padx=6, pady=(4, 0))
        self.exit_button = ttk.Button(self.app_toolbar, text='Exit', command=self.close)
        self.exit_button.pack(side='right')

        self.workspace = ttk.PanedWindow(self, orient='horizontal')
        self.workspace.pack(fill=tkc.BOTH, expand=True)
        self.notebook = ttk.Notebook(self.workspace)
        self.workspace.add(self.notebook, weight=3)

        self.lv_frame = ttk.Frame(self.notebook, relief=tkc.RIDGE, borderwidth=2)
        self.lv_frame.pack(fill=tkc.BOTH, expand=True)
        self.DrawLV()
        self.notebook.add(self.lv_frame, text='LV')

        self.hv_frame = ttk.Frame(self.notebook)
        self.hv_defaults_error_label = None
        if hv_defaults_error is not None:
            self.hv_defaults_error_label = ttk.Label(
                self.hv_frame, text='HV disabled: %s' % hv_defaults_error,
                foreground='red', wraplength=900)
            self.hv_defaults_error_label.pack(fill='x')
        self.hv_target_bar = ttk.Frame(self.hv_frame)
        self.hv_target_bar.pack(fill='x', padx=4, pady=4)
        ttk.Label(self.hv_target_bar, text='All HV targets (V):').pack(side='left')
        self.all_hv_target = SetpointEntry(self.hv_target_bar)
        self.all_hv_target.configure(width=8)
        self.all_hv_target.pack(side='left', padx=4)
        ttk.Button(self.hv_target_bar, text='Apply target to all (no ramp)',
                   command=self.apply_target_to_all).pack(side='left')
        self.save_hv_json_button = ttk.Button(self.hv_target_bar, text='Save HV JSON…',
                                              command=self.save_hv_json)
        self.save_hv_json_button.pack(side='left', padx=(8, 0))
        self.load_hv_json_button = ttk.Button(self.hv_target_bar, text='Load HV JSON…',
                                              command=self.load_hv_json)
        self.load_hv_json_button.pack(side='left', padx=(8, 0))
        self.all_hv_target_status = ttk.Label(self.hv_frame, text='',
                                             wraplength=900, anchor='w')
        self.all_hv_target_status.pack(fill='x', padx=4)
        self.hv_profile_status = self.all_hv_target_status
        self.hv_canvas = tk.Canvas(self.hv_frame)
        self.hv_subframe = ttk.Frame(self.hv_canvas)
        self.hv_window = self.hv_canvas.create_window((0, 0),
                                                      window=self.hv_subframe,
                                                      anchor='nw'
                         )
        self.hv_canvas.bind('<Configure>',
            lambda e: self.hv_canvas.itemconfig(self.hv_window, width=e.width)
        )
        self.hv_canvas.bind_all('<Button-4>',
            lambda e: self.hv_canvas.yview_scroll(-1, 'units')
        )
        self.hv_canvas.bind_all('<Button-5>',
            lambda e: self.hv_canvas.yview_scroll(+1, 'units')
        )
        self.hv_scrollbar = ttk.Scrollbar(self.hv_frame,
                                          orient='vertical',
                                          command=self.hv_canvas.yview
                                         )
        self.hv_canvas.configure(yscrollcommand=self.hv_scrollbar.set)
        self.DrawHV()
        self.hv_subframe.bind('<Configure>',
            lambda e: self.hv_canvas.configure(
                scrollregion=self.hv_canvas.bbox('all')
            )
        )
        self.hv_scrollbar.pack(side='right', fill='y')
        self.hv_canvas.pack(fill=tkc.BOTH, expand=True)
        self.hv_frame.pack(fill=tkc.BOTH, expand=True)
        self.notebook.add(self.hv_frame, text='HV')

        from panel_database import PanelDatabase, MemoryPanelDatabase
        from panel_register_ui import PanelRegisterTab
        self.panel_backend = MemoryPanelDatabase() if getattr(assistant_options, 'synthetic', False) else PanelDatabase()
        self.panel_register = PanelRegisterTab(self.notebook, self.panel_backend)
        self.notebook.add(self.panel_register, text='Panel Register')
        self.notebook.bind('<<NotebookTabChanged>>', lambda event:
            self.panel_register.activate() if self.notebook.select() == str(self.panel_register) else None)

        self.assistant = None
        if assistant_options is not None:
            from assistant_ui import AssistantPane
            self.geometry('1480x780+0+0')
            self.assistant = AssistantPane(self.workspace, self, assistant_options)
            self.workspace.add(self.assistant, weight=2)

        # initiate update loop
        self.after(10, self.update_loop)

    def apply_target_to_all(self):
        voltage = self.all_hv_target.Get()
        if voltage is None:
            self.all_hv_target_status.configure(text='Invalid target (0–1450 V required)')
            return
        for row in self.hv_rows:
            row.setpoint.delete(0, tkc.END)
            row.setpoint.insert(0, str(voltage))
        self.all_hv_target_status.configure(text='Target fields updated; no ramp started')

    def hv_profile_load_blocked(self):
        assistant = getattr(self, 'assistant', None)
        return (any(row.closing or row.operation is not None or
                    getattr(row, 'assistant_reserved', False) for row in self.hv_rows)
                or (assistant is not None and
                    (assistant.busy or assistant.sequence_active or assistant.closing)))

    def load_hv_json(self):
        if getattr(self, '_hv_profile_busy', False):
            return
        if self.hv_profile_load_blocked():
            self.hv_profile_status.configure(text='Wait for the current HV or assistant operation before loading.')
            return
        self._hv_profile_busy = True
        self.save_hv_json_button.configure(state='disabled')
        self.load_hv_json_button.configure(state='disabled')
        initial = getattr(self, '_hv_profile_path',
                          os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       'hv-off-defaults.json'))
        def cancelled():
            self.finish_hv_profile_load(None, 'Load cancelled; selections unchanged.')
        def chosen(path):
            try:
                path = os.path.abspath(os.path.expanduser(path))
                profile = load_hv_defaults(path)
            except Exception as error:
                self.finish_hv_profile_load(None, 'Cannot load HV JSON: %s' % error)
                return
            self.finish_hv_profile_load((path, profile), None)
        try:
            show_profile_load_dialog(self, initial, chosen, cancelled)
        except Exception as error:
            self.finish_hv_profile_load(None, 'Cannot open load window: %s' % error)

    def finish_hv_profile_load(self, result, error):
        self._hv_profile_busy = False
        self.save_hv_json_button.configure(state='normal')
        self.load_hv_json_button.configure(state='normal')
        if result is None:
            self.hv_profile_status.configure(text=error)
            return
        # The dialog is non-modal: recheck for operations started while it was open.
        if self.hv_profile_load_blocked():
            self.hv_profile_status.configure(text='Operation started while choosing a file; selections unchanged. Load again when idle.')
            return
        path, profile = result
        changes = []
        try:
            validate_hv_defaults(profile)
            for row in self.hv_rows:
                boxes = row.checkboxes.widgets
                if len(boxes) != 12:
                    raise ValueError('Expected twelve HV checkboxes per PSU')
                selected = hv_checkbox_defaults(row.subconfig, profile, 12)
                changes.extend((box.variable, box.variable.get(), value)
                               for box, value in zip(boxes, selected))
            for variable, old, new in changes:
                variable.set(new)
        except Exception as exception:
            for variable, old, new in changes:
                variable.set(old)
            self.hv_profile_status.configure(text='Cannot load HV JSON: %s' % exception)
            return
        self.hv_defaults = profile
        self._hv_profile_path = path
        for row in self.hv_rows:
            row.hv_defaults_valid = True
            row.ramp_button.configure(state='normal')
            row.down_button.configure(state='normal')
            row.status.configure(text='HV selections loaded')
            for dot in row.dots.dots:
                dot.controls_enabled = True
                dot.bind('<Button-1>', dot._on_click)
        if self.hv_defaults_error_label is not None:
            self.hv_defaults_error_label.pack_forget()
        assistant = getattr(self, 'assistant', None)
        if assistant is not None:
            assistant.pending = None
            assistant.ready.set(False)
            assistant.execute.configure(state='disabled')
            assistant.show_preview('HV JSON loaded; request a fresh HV preview.')
        self.hv_profile_status.configure(text='Loaded %s; %d HV channels checked. No ramp started.' %
                                         (path, sum(new for _, _, new in changes)))

    def save_hv_json(self):
        if getattr(self, '_hv_profile_busy', False):
            return
        # Snapshot Tk variables once, before showing the non-modal window.
        try:
            profile = profile_from_selections([
                (row.subconfig['host'], [box.variable.get() for box in row.checkboxes.widgets])
                for row in self.hv_rows])
        except (ValueError, tk.TclError) as error:
            self.hv_profile_status.configure(text='Cannot save HV JSON: %s' % error)
            return
        self._hv_profile_busy = True
        self.save_hv_json_button.configure(state='disabled')
        self.load_hv_json_button.configure(state='disabled')
        initial = getattr(self, '_hv_profile_path',
                          os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                       'hv-off-defaults-saved.json'))
        def cancelled():
            self.finish_hv_profile_save(None, 'Save cancelled; no file or hardware change.')
        def chosen(path):
            synthetic_root=getattr(self,'synthetic_workspace',None)
            if synthetic_root is not None:
                from pathlib import Path
                if not Path(path).expanduser().resolve().is_relative_to(synthetic_root):
                    self.finish_hv_profile_save(None,'Synthetic mode saves only inside '+str(synthetic_root))
                    return
            self.hv_profile_status.configure(text='Saving HV checkbox defaults...')
            def write():
                result, error = None, None
                try:
                    result = save_profile(path, profile)
                except Exception as exception:
                    error = 'HV JSON save failed: %s' % exception
                self.queue.put_nowait(((
                    lambda app, saved=result, message=error:
                        app.finish_hv_profile_save(saved, message), self),))
            threading.Thread(target=write, name='save-hv-profile', daemon=False).start()
        try:
            show_profile_save_dialog(self, initial, chosen, cancelled)
        except Exception as error:
            self.finish_hv_profile_save(None, 'Cannot open save window: %s' % error)

    def finish_hv_profile_save(self, result, error):
        self._hv_profile_busy = False
        self.save_hv_json_button.configure(state='normal')
        self.load_hv_json_button.configure(state='normal')
        if result is None:
            self.hv_profile_status.configure(text=error)
            return
        self._hv_profile_path = result['path']
        message = 'Saved %s; checkbox defaults only, not loaded.' % result['path']
        if result['backup']:
            message += ' Previous file: ' + result['backup']
        self.hv_profile_status.configure(text=message)

    def close(self):
        register = self.__dict__.get('panel_register')
        if register is not None and not register.can_close():
            return
        assistant = getattr(self, 'assistant', None)
        if assistant is not None:
            assistant.shutdown()
        self.lv_actions.shutdown()
        for _, connection in self.connections:
            connection._monitoring.stop()
        for row in self.hv_rows:
            row.closing = True
            row.ramp_button.configure(state='disabled')
            row.down_button.configure(state='disabled')
        active = [row.operation for row in self.hv_rows if row.operation is not None]
        lv_worker = self.lv_actions.thread
        if active or (lv_worker is not None and lv_worker.is_alive()) or (assistant is not None and assistant.sequence_active):
            for operation in active:
                operation.cancel('Cancelled: GUI closing')
            self.title('Tracker LVHV Control Center — waiting for workers to stop')
            self.after(100, self.close)
            return
        cleanup_tunnels()
        self.destroy()

    def establish_connections(self, subconfigs, header, offset):
        connections = []
        errors = []
        lock = threading.Lock()

        def connect_one(i, subconfig):
            try:
                connection = connect_to(subconfig, header, offset + i)
                with lock:
                    connections.append((subconfig, connection))
            except Exception as error:
                with lock:
                    errors.append((i, subconfig, error))

        threads = [threading.Thread(target=connect_one, args=(i, subconfig),
                                    daemon=True)
                   for i, subconfig in enumerate(subconfigs)]
        print('Connecting to %d power supplies in parallel...' % len(subconfigs),
              flush=True)
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        if errors:
            for _, opened in connections:
                try:
                    opened.close()
                except Exception:
                    pass
            cleanup_tunnels()
            messages = ['%s: %s' % (subconfig['host'], error)
                        for _, subconfig, error in sorted(errors,
                                                         key=lambda item: item[0])]
            raise RuntimeError('failed to establish power-supply connections:\n'
                               + '\n'.join(messages))

        return sorted(connections, key=lambda pair: pair[0]['slot'])

    def DrawLV(self):
        bar = ttk.Frame(self.lv_frame)
        bar.grid(row=0, column=0, sticky='ew', padx=4, pady=4)
        self.all_lv_on = ttk.Button(bar, text='All On',
                                   command=lambda: self.start_master_power(True))
        self.all_lv_off = ttk.Button(bar, text='All Off',
                                    command=lambda: self.start_master_power(False))
        self.all_lv_stop = ttk.Button(bar, text='Stop', state='disabled',
                                     command=self.lv_actions.cancel)
        for button in (self.all_lv_on, self.all_lv_off, self.all_lv_stop):
            button.pack(side='left', padx=2)
        self.all_lv_status = ttk.Label(bar, text='',
                                       wraplength=600, anchor='w')
        self.all_lv_status.pack(side='left', padx=8, fill='x', expand=True)
        self.lv_rows = [RowLV(self.lv_frame, self.queue, *tup, actions=self.lv_actions)
                        for tup in self.connections]
        for i,row in enumerate(self.lv_rows):
            row.grid(row=i + 1, column=0, sticky='nsew')
        self.lv_frame.columnconfigure(0, weight=1)
        self.lv_frame.pack(fill='both', expand=True)

    def start_master_power(self, enabled):
        def progress(message):
            print(message)
            self.queue.put_nowait(((
                lambda widget, text=message: widget.configure(text=text),
                self.all_lv_status),))

        def finished(message):
            print(message)
            self.queue.put_nowait(((
                lambda app, text=message: app.finish_master_power(text), self),))

        try:
            started = self.lv_actions.start(self.connections, enabled, progress, finished)
        except Exception as error:
            self.all_lv_status.configure(text='Could not start: %s' % error)
            return
        if not started:
            self.all_lv_status.configure(text='LV action busy or GUI closing; command not sent')
            return
        self.all_lv_on.configure(state='disabled')
        self.all_lv_off.configure(state='disabled')
        self.all_lv_stop.configure(state='normal')
        self.all_lv_status.configure(text='Starting All %s...' % ('On' if enabled else 'Off'))
        for row in self.lv_rows:
            row.on_button.configure(state='disabled')
            row.off_button.configure(state='disabled')
            row.station_reset_button.configure(state='disabled')

    def finish_master_power(self, message):
        self.all_lv_status.configure(text=message)
        self.all_lv_on.configure(state='normal')
        self.all_lv_off.configure(state='normal')
        self.all_lv_stop.configure(state='disabled')
        for row in self.lv_rows:
            row.on_button.configure(state='normal')
            row.off_button.configure(state='normal')
            row.station_reset_button.configure(state='normal')

    def DrawHV(self):
        self.hv_rows = [RowHV(self.hv_subframe, self.queue, self.hv_defaults, *tup, actions=self.lv_actions)
                        for tup in self.connections]
        for i,row in enumerate(self.hv_rows):
            row.apply_slot_shade(i)
            row.grid(row=i, column=0, sticky='nsew')
        self.hv_subframe.columnconfigure(0, weight=1)
        #self.hv_subframe.pack(fill='both', expand=True)

    def assistant_allowed(self, subconfig):
        return [i for i, allowed in enumerate(hv_checkbox_defaults(subconfig, self.hv_defaults, 12)) if allowed]

    def update_loop(self):
        while True:
            try:
                tups = self.queue.get_nowait()
                for f,w in tups:
                    f(w)
            except pyqueue.Empty:
                break
        self.after(100, self.update_loop)

def power_on(connection, channels):
    for channel in channels:
        print('Channel %d on' % channel)
        connection.EnableLowVoltage(channel)

def power_on_all(connection):
    # Channel 6 selects the server's all-channel power-on/discovery path.
    print('All LV channels on')
    result = connection.EnableLowVoltage(6)
    if result[0][0] != 0:
        raise RuntimeError('All-channel LV power-on failed: %s' % (result,))

def power_off(connection, channels):
    if len(channels) < 1:
        print('Global off')
        connection.DisableLowVoltage()
    else:
        for channel in channels:
            print('Channel %d off' % channel)
            connection.DisableLowVoltage(channel)

def query_power(connection, channel):
    voltage = connection.QueryPowerVoltage(channel)
    rv = (40.0 < voltage)
    if voltage < -50.0:
        rv = None
    return rv

class RowLV(ttk.Frame):
    def __init__(self, parent, queue, subconfig, connection, actions):
        super().__init__(parent)
        self.queue = queue
        self.connection = connection
        self.columns = 0

        self.slot    = ttk.Label(self,
                                 text='Slot %02d' % subconfig['slot'])
        self.station = ttk.Label(self,
                                 text='Station %02d' % subconfig['station'])
        self.host    = ttk.Label(self,
                                 text='%s' % subconfig['host'],
                                 anchor='e')
        self.dots = DotsLV(self, self.queue, self.connection, actions)
        on = lambda: power_on_all(self.connection)
        off = lambda: power_off(self.connection, [])
        self.station_reset_button = StationResetButton(self, self.connection, self.queue,
                                                       actions)
        self.on_button  = PowerControlButton(self, 'On',
                         lambda: actions.run_single(on), 'green', self.dots)
        self.off_button = PowerControlButton(self, 'Off',
                         lambda: actions.run_single(off), 'red', self.dots)

        self.columnconfigure(1, weight=1)
        self.push_grid(self.slot)
        self.push_grid(self.station)
        self.push_grid(self.host)
        self.push_grid(self.station_reset_button)
        self.push_grid(self.on_button)
        self.push_grid(self.off_button)
        self.push_grid(self.dots)

    def push_grid(self, widget):
        widget.grid(row=0, column=self.columns)
        self.columns += 1

class RowHV(ttk.Frame):
    def __init__(self, parent, queue, hv_defaults, subconfig, connection, actions=None):
        super().__init__(parent)
        self.queue = queue
        self.connection = connection
        self.hv_defaults_valid = hv_defaults is not None
        self.rows = 0
        self.columns = 0

        self.slot    = ttk.Label(self,
                                 text='Slot %02d' % subconfig['slot'])
        self.station = ttk.Label(self,
                                 text='Station %02d' % subconfig['station'])
        self.host    = ttk.Label(self,
                                 text='%s' % subconfig['host'],
                                 anchor='e')
        checkbox_labels = ['%d' % i for i in range(12)]
        checkbox_defaults = hv_checkbox_defaults(subconfig, hv_defaults, 12)
        self.checkboxes = Checkboxes(self, self.queue, checkbox_labels,
                                     checkbox_defaults)
        self.setpoint = SetpointEntry(self)
        self.operation = None
        self.closing = False
        self.subconfig = subconfig
        self.status = ttk.Label(self, text='Idle', width=12, anchor='w', wraplength=140)
        self.ramp_button = RampButton(self, 'Ramp')
        self.down_button = DownButton(self, 'Down')
        self.cancel_button = CancelButton(self, 'Cancel')
        self.dots = DotsHV(self, self.queue, self.connection,
                           controls_enabled=self.hv_defaults_valid,
                           **({'actions': actions} if actions is not None else {}))
        self.dots.link_checkboxes(self.checkboxes.widgets)
        if not self.hv_defaults_valid:
            self.ramp_button.configure(state='disabled')
            self.down_button.configure(state='disabled')
            self.status.configure(text='HV disabled: exclusion file unavailable or invalid')

        # Leave space for the station/PSU identity and keep the target compact.
        self.columnconfigure(1, weight=1)
        self.setpoint.configure(width=7, justify='right')
        for button in (self.ramp_button, self.down_button, self.cancel_button):
            button.configure(width=6)
        self.push_grid(self.slot)
        self.push_grid(self.status)
        self.station.grid(row=0, column=2, sticky='sw', padx=5)
        self.host.configure(anchor='w')
        self.host.grid(row=1, column=2, sticky='nw', padx=5)
        self.columns = 3
        self.push_grid(self.checkboxes)
        self.push_grid(self.setpoint)
        self.push_grid(self.ramp_button)
        self.push_grid(self.down_button)
        self.push_grid(self.dots, new_row=False)
        self.push_grid(self.cancel_button)

    def start_operation(self, down=False):
        # This callback runs on Tk's thread. Claim the row before spawning IO.
        if not self.hv_defaults_valid or self.closing or self.operation is not None or getattr(self, 'assistant_reserved', False):
            return
        voltage = 20.0 if down else self.setpoint.Get()
        if voltage is None:
            self.status.configure(text='Invalid voltage')
            return
        channels = tuple(i for i, checkbox in enumerate(self.checkboxes.widgets)
                         if checkbox.variable.get())
        if not channels:
            self.status.configure(text='No channels selected')
            return
        return self.start_captured_operation(channels, voltage, down)

    def start_captured_operation(self, channels, voltage, down):
        # Explicit immutable targets supplied on Tk's thread. Never change GUI
        # checkbox/target fields to smuggle a request through a button callback.
        if not self.hv_defaults_valid or self.closing or self.operation is not None:
            return None
        if not channels or any(type(c) is not int or not 0 <= c < 12 for c in channels) or len(set(channels)) != len(channels):
            raise ValueError('Invalid captured HV channels')
        if type(voltage) not in (int, float) or not math.isfinite(voltage) or not 0 <= voltage <= 1450 or (down and voltage != 20):
            raise ValueError('Invalid captured HV voltage')
        def factory(operation):
            return OperationPowerSupplyConnection(
                operation, self.connection.host, self.connection.port,
                self.connection.header, self.subconfig.get('calibration'),
                psu_label=self.subconfig['host'], trip_reset_guards=self.subconfig['trip_reset_guards'])
        lock_factory = functools.partial(acquire_ramp_lock, transport=self.subconfig)
        operation = HVOperation(self.subconfig['host'], channels, voltage, down, factory, lock_factory=lock_factory)
        self.operation = operation
        self.ramp_button.configure(state='disabled')
        self.down_button.configure(state='disabled')
        self.cancel_button.configure(state='normal')
        self.status.configure(text='HV operation active; acquiring lock')
        worker = threading.Thread(target=self.run_operation, args=(operation,), daemon=True)
        try:
            worker.start()
        except Exception as error:
            self.finish_operation(operation, str(error))
            return None
        return operation

    def start_captured_trip_reset(self,channels):
        if not self.hv_defaults_valid or self.closing or self.operation is not None:return None
        if not channels or any(type(c) is not int or not 0<=c<12 for c in channels) or len(set(channels))!=len(channels):
            raise ValueError('Invalid captured trip-reset channels')
        for channel in channels:require_trip_reset_allowed(self.connection,channel)
        def factory(operation):
            return OperationPowerSupplyConnection(operation,self.connection.host,self.connection.port,
                self.connection.header,self.subconfig.get('calibration'),psu_label=self.subconfig['host'],
                trip_reset_guards=self.subconfig['trip_reset_guards'])
        lock_factory=functools.partial(acquire_ramp_lock,transport=self.subconfig)
        operation=TripResetOperation(self.subconfig['host'],channels,factory,require_trip_reset_allowed,lock_factory=lock_factory)
        self.operation=operation
        self.ramp_button.configure(state='disabled');self.down_button.configure(state='disabled')
        self.cancel_button.configure(state='normal');self.status.configure(text='Trip reset: acquiring PSU lock')
        try:threading.Thread(target=self.run_operation,args=(operation,),daemon=True).start()
        except Exception as error:
            self.finish_operation(operation,str(error));return None
        return operation

    def run_operation(self, operation):
        try:
            result = operation.run()
        except Exception as error:
            result = 'HV operation cleanup failed: %s' % error
        if result != 'Complete':
            print('%s HV operation: %s' % (operation.host, result))
        self.queue.put_nowait(((lambda row: row.finish_operation(operation, result), self),))

    def finish_operation(self, operation, result):
        if self.operation is not operation:
            return
        self.operation = None
        state = 'disabled' if self.closing or not self.hv_defaults_valid or getattr(self, 'assistant_reserved', False) else 'normal'
        self.ramp_button.configure(state=state)
        self.down_button.configure(state=state)
        self.cancel_button.configure(state='disabled')
        self.status.configure(text=result)

    def cancel_operation(self):
        if self.operation is not None:
            self.operation.cancel()
            self.status.configure(text='Cancelling; waiting for workers')
            self.cancel_button.configure(state='disabled')

    def push_grid(self, widget, new_row=False):
        if new_row:
            self.rows += 1
            self.columns = 0
        widget.grid(row=self.rows, column=self.columns, rowspan=2, sticky='w', padx=3, pady=4)
        self.columns += 1

    def apply_slot_shade(self, index):
        """Alternate row backgrounds without changing controls or indicator colours."""
        style = ttk.Style(self)
        base = style.lookup('TFrame', 'background') or self.winfo_toplevel().cget('background')
        red, green, blue = self.winfo_rgb(base)
        dark = (red + green + blue) / 3 < 32768
        colours = ('#262626', '#383838') if dark else ('#eeeeee', '#dddddd')
        background = colours[index % 2]
        prefix = 'HVSlot%d' % (index % 2)
        for kind in ('TFrame', 'TLabel', 'TCheckbutton'):
            style.configure(prefix + '.' + kind, background=background)
        def shade(widget):
            if isinstance(widget, Checkbox):
                widget.set_row_style(prefix + '.TCheckbutton')
            elif isinstance(widget, ttk.Checkbutton):
                widget.configure(style=prefix + '.TCheckbutton')
            elif isinstance(widget, ttk.Label):
                widget.configure(style=prefix + '.TLabel')
            elif isinstance(widget, ttk.Frame):
                widget.configure(style=prefix + '.TFrame')
            elif isinstance(widget, tk.Canvas):
                widget.configure(background=background)
            for child in widget.winfo_children():
                shade(child)
        shade(self)

def hv_channels_from(value):
    rv = set()
    if value is None:
        return rv
    if isinstance(value, int):
        value = [value]
    for channel in value:
        try:
            channel = int(channel)
        except Exception:
            continue
        if 0 <= channel < 12:
            rv.add(channel)
    return rv

def hv_checkbox_defaults(subconfig, defaults, channel_count):
    if defaults is None:
        return [False] * channel_count
    off = set()
    off |= hv_channels_from(defaults.get('off'))
    off |= hv_channels_from(defaults.get('hosts', {}).get(subconfig['host']))
    off |= hv_channels_from(defaults.get('stations', {}).get(str(subconfig['station'])))
    off |= hv_channels_from(defaults.get('slots', {}).get(str(subconfig['slot'])))
    return [(i not in off) for i in range(channel_count)]

class Checkboxes(ttk.Frame):
    def __init__(self, parent, queue, labels, defaults=None):
        super().__init__(parent)
        self.columnconfigure(1, weight=1)
        self.widgets = []
        self.rows = 0
        self.columns = 0
        if defaults is None:
            defaults = [True for _ in labels]
        for i,label in enumerate(labels):
            new_row = False
            if i == 6:
                new_row = True
            widget = Checkbox(self, queue, label, defaults[i])
            self.push_grid(widget, new_row=new_row)
            self.widgets.append(widget)

        for i in range(6):
            self.columnconfigure(i, weight=1, uniform='checks')

    def push_grid(self, widget, new_row=False):
        if new_row:
            self.rows += 1
            self.columns = 0
        widget.grid(row=self.rows, column=self.columns, sticky='w')
        self.columns += 1

class Checkbox(ttk.Checkbutton):
    def __init__(self, parent, queue, label, checked=True):
        self.normal_style='TCheckbutton'
        self.tripped=False
        self.variable = tk.BooleanVar()
        self.variable.set(checked)
        super().__init__(parent, text=label, variable=self.variable)

    def set_row_style(self,normal_style):
        self.normal_style=normal_style
        self.set_tripped(self.tripped)

    def set_tripped(self,tripped):
        tripped=bool(tripped)
        desired='HVTrip.'+self.normal_style if tripped else self.normal_style
        if self.tripped==tripped and str(self.cget('style'))==desired:
            return
        self.tripped=tripped
        style=trip_checkbox_style(self,self.normal_style) if self.tripped else self.normal_style
        self.configure(style=style)

class SetpointEntry(ttk.Entry):
    def __init__(self, parent):
        super().__init__(parent)
        self.insert(0, '12.0')

    def Get(self):
        text = self.get()
        rv = None
        try:
            rv = float(text)
        except Exception as e:
            print('setpoint exception: %s' % str(e))
            rv = None

        if rv is not None:
            if not math.isfinite(rv) or rv < 0.0:
                print('invalid setpoint: %f' % rv)
                rv = None
            elif 1450.0 < rv:
                print('invalid setpoint: %f' % rv)
                rv = None

        return rv

class RampButton(ttk.Button):
    def __init__(self, parent, text):
        super().__init__(parent, text=text, command=parent.start_operation)

class DownButton(ttk.Button):
    def __init__(self, parent, text):
        super().__init__(parent, text=text,
                         command=lambda: parent.start_operation(down=True))

class CancelButton(ttk.Button):
    def __init__(self, parent, text):
        super().__init__(parent, text=text, command=parent.cancel_operation,
                         state='disabled')

class StationResetButton(ttk.Button):
    def __init__(self, parent, connection, queue, actions):
        self.connection = connection
        self.queue = queue
        self.actions = actions
        super().__init__(parent, text='Reset', command=self.press)

    def press(self):
        self.configure(state='disabled', text='Resetting...')
        try:
            threading.Thread(target=self.call, daemon=True).start()
        except Exception:
            self.configure(state='normal', text='Reset failed')

    def call(self):
        try:
            result = self.actions.run_single(self.connection.ResetStation)
            if result[0][0] != 0:
                raise RuntimeError('GPIO25 reset failed: %s' % (result,))
            text = 'Reset'
        except Exception as error:
            print('GPIO25 reset failed: %s' % error)
            text = 'Reset failed'
        self.queue.put_nowait(((lambda button: button.configure(state='normal', text=text), self),))

class PowerControlButton(ttk.Button):
    def __init__(self, parent, text, call, color, dots):
        self.call = call
        self.color = color
        self.dots = dots
        super().__init__(parent, text=text, command=self.spawn_press)

    def press(self):
        self.dots.push_recolor('yellow')
        try:
            self.call()
        except Exception as error:
            print('LV command failed (not retried): %s' % error)

    def spawn_press(self):
        thread = threading.Thread(daemon=True,
                                  target=self.press,
                                  args=()
                                 )
        thread.start()

class DotsLV(ttk.Frame):
    def __init__(self, parent, queue, connection, actions):
        super().__init__(parent)
        self.queue = queue
        self.connection = connection
        self.columns = 0

        self.dots = []
        for i in range(6):
            dot = DotLV(self, self.queue, self.connection, i, 'yellow', 16, actions)
            self.dots.append(dot)

        for dot in self.dots:
            self.push_grid(dot)

    def push_grid(self, widget):
        widget.grid(row=0, column=self.columns)
        self.columns += 1

    def push_recolor(self, color):
        f = lambda w: w.recolor(color)
        tups = [(f,dot) for dot in self.dots]
        self.queue.put_nowait(tups)

def queue_monitor_color(dot, color, generation=None):
    def apply(widget):
        # Discard readbacks queued before a connection fault/reconnect.
        if generation is None or widget.connection.monitoring_state == (True, generation):
            widget.recolor(color)
    dot.queue.put_nowait(((apply, dot),))

def poll_monitor(dot, query, color_for, interval):
    stopped = dot.connection._monitoring.stopped
    while not stopped.is_set():
        try:
            value, generation = dot.connection.monitoring_sample(query, dot.channel)
            queue_monitor_color(dot, color_for(value), generation)
        except MonitoringStopped:
            return
        except Exception:
            # Connection faults notify all dots immediately. Also handle an
            # individual malformed read without terminating its polling thread.
            queue_monitor_color(dot, 'yellow')
        if stopped.wait(interval):
            return

def poll_power_on(dot, interval):
    def color_for(voltage):
        if not math.isfinite(voltage) or voltage < -50.0:
            return 'yellow'
        return 'green' if voltage > 40.0 else 'red'
    poll_monitor(dot, 'QueryPowerVoltage', color_for, interval)

class DotLV(tk.Canvas):
    def __init__(self, parent, queue, connection, channel, color, size, actions):
        super().__init__(parent, width=size, height=size, highlightthickness=0)
        self.queue = queue
        self.connection = connection
        self.channel = channel
        self.actions = actions
        self.item = self.create_oval(2, 2, size-2, size-2, fill=color, outline='')
        self.color = color

        self.connection._monitoring.register(lambda: queue_monitor_color(self, 'yellow'))
        self.bind('<Button-1>', self._on_click)
        self.begin_polling(1.0)

    def recolor(self, color):
        self.itemconfig(self.item, fill=color)
        self.color = color

    def push_recolor(self, color):
        if color != self.color:
            f = lambda w: w.recolor(color)
            self.queue.put_nowait(((f, self),))

    def begin_polling(self, interval):
        thread = threading.Thread(daemon=True,
                                  target=poll_power_on,
                                  args=(self, interval)
                                 )
        thread.start()

    def toggle(self):
        color = self.color
        if color not in ('red', 'green'):
            return
        queue_monitor_color(self, 'yellow')
        try:
            if color == 'red':
                self.actions.run_single(lambda: power_on(self.connection, [self.channel]))
            else:
                self.actions.run_single(lambda: power_off(self.connection, [self.channel]))
        except Exception as error:
            print('LV channel %d command failed (not retried): %s' % (self.channel, error))

    def spawn_toggle(self):
        thread = threading.Thread(daemon=True,
                                  target=self.toggle,
                                  args=()
                                 )
        thread.start()

    def _on_click(self, event):
        self.spawn_toggle()

def query_hv_trip_status(connection, channel):
    rv = None
    try:
        tripped = connection.QueryTripStatus(channel)
        if tripped:
            rv = True
        else:
            rv = False
    except Exception as e:
        pass
    return rv

class DotsHV(ttk.Frame):
    def __init__(self, parent, queue, connection, controls_enabled=True, actions=None):
        super().__init__(parent)
        self.queue = queue
        self.connection = connection
        self.rows = 0
        self.columns = 0

        self.dots = []
        for i in range(12):
            dot = DotHV(self, self.queue, self.connection, i, 'yellow', 16,
                        controls_enabled=controls_enabled, actions=actions)
            self.dots.append(dot)

        for i,dot in enumerate(self.dots):
            new_row=False
            if i == 6:
                new_row = True
            self.push_grid(dot, new_row=new_row)

    def link_checkboxes(self,checkboxes):
        if len(checkboxes)!=len(self.dots):
            raise ValueError('HV checkbox and trip-indicator counts must match')
        for dot,checkbox in zip(self.dots,checkboxes):
            dot.trip_checkbox=checkbox
            checkbox.set_tripped(dot.color=='red')

    def push_grid(self, widget, new_row=False):
        if new_row:
            self.rows += 1
            self.columns = 0
        widget.grid(row=self.rows, column=self.columns)
        self.columns += 1

    def push_recolor(self, color):
        f = lambda w: w.recolor(color)
        tups = [(f,dot) for dot in self.dots]
        self.queue.put_nowait(tups)

def poll_hv_trip_status(dot, interval):
    def color_for(tripped):
        if tripped == 0:
            return 'green'
        if tripped == 1:
            return 'red'
        return 'yellow'
    poll_monitor(dot, 'QueryTripStatus', color_for, interval)

def zero_dac_and_reset_trip(connection, channels):
    channels = list(channels)
    # Validate every target before any DAC write or trip-reset command.
    for channel in channels:
        require_trip_reset_allowed(connection, channel)
    for channel in channels:
        print('Reset trip channel %d' % channel)
        connection._set_hv_by_dac(channel, 0)
        sleep(3.0)
        connection.ResetTripStatus(channel)

class DotHV(tk.Canvas):
    def __init__(self, parent, queue, connection, channel, color, size, controls_enabled=True, actions=None):
        super().__init__(parent, width=size, height=size, highlightthickness=0)
        self.queue = queue
        self.connection = connection
        self.channel = channel
        self.controls_enabled = controls_enabled
        self.actions = actions
        self.item = self.create_oval(2, 2, size-2, size-2, fill=color, outline='')
        self.color = color

        self.connection._monitoring.register(lambda: queue_monitor_color(self, 'yellow'))
        if self.controls_enabled:
            self.bind('<Button-1>', self._on_click)
        self.begin_polling(1.0)

    def recolor(self, color):
        self.itemconfig(self.item, fill=color)
        self.color = color
        checkbox=getattr(self,'trip_checkbox',None)
        if checkbox is not None:
            checkbox.set_tripped(color=='red')

    def push_recolor(self, color):
        if color != self.color:
            f = lambda w: w.recolor(color)
            self.queue.put_nowait(((f, self),))

    def begin_polling(self, interval):
        thread = threading.Thread(daemon=True,
                                  target=poll_hv_trip_status,
                                  args=(self, interval)
                                 )
        thread.start()

    def toggle(self):
        if not self.controls_enabled:
            return
        if self.color == 'red':
            try:
                require_trip_reset_allowed(self.connection, self.channel)
            except PermissionError as error:
                print(str(error))
                return
            queue_monitor_color(self, 'yellow')
            try:
                action = lambda: zero_dac_and_reset_trip(self.connection, [self.channel])
                actions = getattr(self, 'actions', None)
                if actions is None:
                    action()
                else:
                    actions.run_single(action)
            except Exception as error:
                print('HV trip reset failed (not retried): %s' % error)
        elif self.color == 'green':
            # TODO force trip
            '''

            self.push_recolor('red')
            force_trip(self.connection, [self.channel])
            '''
            pass

    def spawn_toggle(self):
        thread = threading.Thread(daemon=True,
                                  target=self.toggle,
                                  args=()
                                 )
        thread.start()

    def _on_click(self, event):
        self.spawn_toggle()

def ssh_tunnel(transport, local_port, remote_port):
    tok = ssh_command(transport, options=[
           '-NT',
           '-o', 'ServerAliveInterval=30',
           '-o', 'ServerAliveCountMax=3',
           '-o', 'ExitOnForwardFailure=yes',
           '-L', '127.0.0.1:%d:localhost:%d' % (local_port, remote_port),
          ])
    process = sp.Popen(tok)
    with TUNNEL_LOCK:
        TUNNEL_PROCESSES.append(process)
    return process

def load_config(path):
    return load_connections(path)

def strip_json_comments(text):
    rv = []
    i = 0
    in_string = False
    escaped = False
    while i < len(text):
        c = text[i]
        n = text[i + 1] if i + 1 < len(text) else ''

        if in_string:
            rv.append(c)
            if escaped:
                escaped = False
            elif c == '\\':
                escaped = True
            elif c == '"':
                in_string = False
            i += 1
        elif c == '"':
            in_string = True
            rv.append(c)
            i += 1
        elif c == '#':
            while i < len(text) and text[i] != '\n':
                i += 1
        elif c == '/' and n == '/':
            i += 2
            while i < len(text) and text[i] != '\n':
                i += 1
        elif c == '/' and n == '*':
            i += 2
            while i + 1 < len(text) and not (text[i] == '*' and text[i + 1] == '/'):
                i += 1
            if i + 1 >= len(text):
                raise ValueError('Unterminated block comment')
            i += 2
        else:
            rv.append(c)
            i += 1

    return ''.join(rv)

def merge_json_value(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        rv = dict(a)
        for key,value in b.items():
            if key in rv:
                rv[key] = merge_json_value(rv[key], value)
            else:
                rv[key] = value
        return rv
    if isinstance(a, list) and isinstance(b, list):
        return a + b
    return b

def additive_json_object(pairs):
    rv = {}
    for key,value in pairs:
        if key in rv:
            rv[key] = merge_json_value(rv[key], value)
        else:
            rv[key] = value
    return rv

def load_json_with_comments(path):
    with open(path, 'r') as f:
        text = f.read()
    return json.loads(strip_json_comments(text),
                      object_pairs_hook=additive_json_object)

def load_hv_defaults(path):
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'hv-off-defaults.json')
    path = os.path.abspath(path)
    try:
        defaults = load_json_with_comments(path)
        validate_hv_defaults(defaults)
    except (OSError, ValueError, TypeError) as error:
        raise ValueError('Cannot load HV exclusions from %s: %s' % (path, error)) from error
    return defaults

def validate_hv_defaults(defaults):
    fields = {'off', 'hosts', 'stations', 'slots'}
    if not isinstance(defaults, dict) or set(defaults) != fields:
        raise ValueError('Expected exactly off, hosts, stations and slots fields')
    def channels(value, label):
        if not isinstance(value, list) or any(type(ch) is not int or not 0 <= ch < 12 for ch in value):
            raise ValueError('%s must be a list of integer HV channels 0–11' % label)
    channels(defaults['off'], 'off')
    for field in ('hosts', 'stations', 'slots'):
        if not isinstance(defaults[field], dict):
            raise ValueError('%s must be an object' % field)
        for key, value in defaults[field].items():
            if field == 'hosts':
                valid_key = (isinstance(key, str) and key.startswith('psu')
                             and key[3:].isdigit() and 0 <= int(key[3:]) < 18
                             and key == 'psu%d' % int(key[3:]))
            else:
                valid_key = (isinstance(key, str) and key.isdigit()
                             and 0 <= int(key) < 18 and key == str(int(key)))
            if not valid_key:
                raise ValueError('Invalid %s exclusion key: %s' % (field, key))
            channels(value, '%s.%s' % (field, key))


def connect_to(subconfig, header, offset):
    if not subconfig['tunnel']:
        host = subconfig['hostname']
        port = subconfig['port']
    else:
        remote = subconfig['hostname']
        remote_port = subconfig['port']
        local_port = remote_port + offset
        host = 'localhost'
        port = local_port

        tunnel = ssh_tunnel(subconfig, local_port, remote_port)
        sleep(3.0)
        if tunnel.poll() is not None:
            raise RuntimeError(
                'failed to open ssh tunnel %s:%d -> localhost:%d'
                % (remote, remote_port, local_port)
            )

    cpath = None
    if 'calibration' in subconfig.keys():
        cpath = subconfig['calibration']

    rv = ThreadSafePowerSupplyServerConnection(host, port, header, cpath,
                                              psu_label=subconfig['host'],
                                              trip_reset_guards=subconfig['trip_reset_guards'])
    return rv

def main(args):
    if getattr(args,'synthetic',False):
        from synthetic_mode import run_synthetic
        return run_synthetic(sys.modules[__name__],args)
    config = load_config(args.cpath)
    hv_defaults_error = None
    try:
        hv_defaults = load_hv_defaults(args.hv_defaults)
    except ValueError as error:
        hv_defaults = None
        hv_defaults_error = str(error)
        print('HV disabled: %s' % error)
    queue = pyqueue.Queue()
    app = App(config, args.header, args.offset, queue, hv_defaults, hv_defaults_error,
              **({'assistant_options': args} if getattr(args, 'assistant', False) else {}))
    app.mainloop()
    exit(0)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('-c', type=str, dest='cpath')
    parser.add_argument('--header', type=str, dest='header')
    parser.add_argument('--synthetic', action='store_true',help='Hardware-free simulator, fixture data and isolated agent; implies --assistant')
    parser.add_argument('--synthetic-dir',help='Folder for synthetic fixtures, scripts and results; defaults to a separate folder in the OS temporary directory')
    parser.add_argument('--port-offset', type=int, dest='offset', default=0)
    parser.add_argument('--hv-off-defaults', type=str, dest='hv_defaults',
                        default=None,
                        help='HV exclusion profile; default is hv-off-defaults.json beside this script')
    parser.add_argument('--assistant', action='store_true', help='Show the OpenAI assistant beside the existing LV/HV display')
    parser.add_argument('--key-file',help='Read the API key from this env file; overrides the selected profile key file')
    parser.add_argument('--api-key-env',default='OPENAI_API_KEY',help='Name of the key variable inside --key-file (default OPENAI_API_KEY)')
    parser.add_argument('--api-base-url',help='Model API base URL, including /v1 where required')
    parser.add_argument('--work',action='store_true',help='FNAL LiteLLM profile: .env.work, litellm.fnal.gov/v1, azure/gpt-6.1-sol')
    parser.add_argument('--model',help='Model name/alias; overrides the selected profile model')
    parser.add_argument('--assistant-engine', choices=('project','tools'),default='project',
                        help='project uses the installed Codex agent with Mu2e project tools; tools uses the original fixed-tool assistant')
    parser.add_argument('--ots-instance', choices=('ots_trk','ots_ops'), default='ots_trk', help='OTS instance used for hardware-action preflight')
    parser.add_argument('--ots-ssh', default='mu2eshift@mu2e-cfo-01.fnal.gov')
    parser.add_argument('--ots-jump', default='mu2eshift@mu2egateway01.fnal.gov')

    args = parser.parse_args()
    from model_gateway import configure_profile
    try:configure_profile(args)
    except ValueError as error:parser.error(str(error))
    if not args.synthetic and (not args.cpath or not args.header):
        parser.error('-c and --header are required for the live GUI; use --synthetic for hardware-free mode')
    if args.synthetic_dir and not args.synthetic:
        parser.error('--synthetic-dir requires --synthetic')
    main(args)
