"""Native register tab: explicit saves, immutable history, per-revision images."""
import base64
import copy
import io
import queue
import threading
import webbrowser
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText

from panel_database import MAX_IMAGE, image_type
from panel_source_links import TextSourceLinks, SourceLinkList


class PanelRegisterTab(ttk.Frame):
    def __init__(self, parent, backend):
        super().__init__(parent, padding=6)
        self.backend = backend
        self.busy = False
        self.record = None
        self.rows = {}
        self.attachments = []
        self.baseline = None
        self.events = queue.Queue()
        self.loaded = False
        self.edit_widgets = []
        synthetic = getattr(backend, 'synthetic', False)
        ttk.Label(self, text='SYNTHETIC — memory only' if synthetic else
                  'PostgreSQL · run_info.panel_register · saved locations are snapshots',
                  font=('', 12, 'bold')).pack(anchor='w')
        bar = ttk.Frame(self); bar.pack(fill='x', pady=5)
        ttk.Label(bar, text='Search').pack(side='left')
        self.query = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.query, width=28); entry.pack(side='left', fill='x', expand=True, padx=5)
        entry.bind('<Return>', lambda e: self.filter_rows())
        self.query.trace_add('write', lambda *a: self.filter_rows())
        self.only_notes = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text='With notes', variable=self.only_notes, command=self.filter_rows).pack(side='left')
        ttk.Button(bar, text='Refresh', command=self.refresh).pack(side='left', padx=5)
        panes = ttk.PanedWindow(self, orient='horizontal'); panes.pack(fill='both', expand=True)
        left = ttk.Frame(panes); panes.add(left, weight=1)
        self.tree = ttk.Treeview(left, columns=('mn', 'state', 'label'), show='headings', selectmode='browse')
        for name, label, width in (('mn', 'Panel', 65), ('state', 'Status', 85), ('label', 'Label', 165)):
            self.tree.heading(name, text=label); self.tree.column(name, width=width, minwidth=45)
        scroll = ttk.Scrollbar(left, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y'); self.tree.pack(fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', self.choose_panel)
        right = ttk.Frame(panes); panes.add(right, weight=2)
        self.heading = ttk.Label(right, text='Choose a panel', font=('', 14, 'bold')); self.heading.pack(anchor='w')
        self.location = ttk.Label(right, text='', wraplength=580); self.location.pack(anchor='w', pady=3)
        pages = ttk.Notebook(right); pages.pack(fill='both', expand=True)
        editor = ttk.Frame(pages, padding=5); pages.add(editor, text='Note')
        row = ttk.Frame(editor); row.pack(fill='x')
        ttk.Label(row, text='Status').pack(side='left')
        self.state = tk.StringVar(value='reported')
        status = ttk.Combobox(row, textvariable=self.state, values=('reported', 'confirmed', 'resolved', 'unknown'),
                              state='readonly', width=12); status.pack(side='left', padx=5)
        self.edit_widgets.append((status, 'readonly'))
        self.stamp = ttk.Label(row); self.stamp.pack(side='left')
        ttk.Label(editor, text='Short label').pack(anchor='w', pady=(5, 0))
        self.label = tk.StringVar()
        label = ttk.Entry(editor, textvariable=self.label); label.pack(fill='x'); self.edit_widgets.append((label, 'normal'))
        ttk.Label(editor, text='Note').pack(anchor='w', pady=(5, 0))
        self.note = ScrolledText(editor, height=7, width=45, wrap='word'); self.note.pack(fill='both', expand=True)
        self.note_links = TextSourceLinks(self.note, self.open_source)
        self.edit_widgets.append((self.note, 'normal'))
        ttk.Label(editor, text='Source / evidence').pack(anchor='w', pady=(5, 0))
        self.source = tk.StringVar()
        source = ttk.Entry(editor, textvariable=self.source); source.pack(fill='x'); self.edit_widgets.append((source, 'normal'))
        self.source_links = SourceLinkList(editor, self.source, self.open_source)
        self.source_links.pack(fill='x')
        self.instruction = ttk.Label(editor, text='', wraplength=570); self.instruction.pack(anchor='w', pady=5)
        history = ttk.Frame(pages, padding=5); pages.add(history, text='History')
        self.history = ttk.Treeview(history, columns=('time', 'status', 'author'), show='headings', height=5)
        for col, title, width in (('time', 'Archived at', 210), ('status', 'Status', 85), ('author', 'Author', 140)):
            self.history.heading(col, text=title); self.history.column(col, width=width)
        self.history.pack(fill='x')
        self.history.bind('<<TreeviewSelect>>', self.show_history)
        self.history_text = ScrolledText(history, height=9, width=45, wrap='word', state='disabled')
        self.history_text.pack(fill='both', expand=True, pady=4)
        self.history_links = TextSourceLinks(self.history_text, self.open_source)
        ttk.Button(history, text='View selected revision images', command=self.history_images).pack(anchor='w')
        images = ttk.Frame(pages, padding=5); pages.add(images, text='Images')
        ttk.Label(images, text='Up to 8 images · PNG, JPEG, WebP · 5 MiB each').pack(anchor='w')
        self.image_list = tk.Listbox(images, height=7, exportselection=False); self.image_list.pack(fill='both', expand=True, pady=4)
        self.image_list.bind('<<ListboxSelect>>', self.select_image)
        self.caption = tk.StringVar()
        ttk.Label(images, text='Caption (applied when saved)').pack(anchor='w')
        caption = ttk.Entry(images, textvariable=self.caption); caption.pack(fill='x')
        self.edit_widgets.append((caption, 'normal'))
        self.caption.trace_add('write', self.change_caption)
        buttons = ttk.Frame(images); buttons.pack(fill='x', pady=5)
        for text, callback in (('Add image…', self.add_image), ('Remove from note', self.remove_image), ('View image', self.view_image)):
            button = ttk.Button(buttons, text=text, command=callback); button.pack(side='left', padx=(0, 5))
            self.edit_widgets.append((button, 'normal'))
        bottom = ttk.Frame(self); bottom.pack(fill='x', pady=(6, 0))
        self.save_button = ttk.Button(bottom, text='Save note', command=self.save, state='disabled'); self.save_button.pack(side='left')
        ttk.Button(bottom, text='Reload panel', command=self.reload).pack(side='left', padx=5)
        self.status = ttk.Label(bottom, text='Open this tab to connect. Saves are explicit; closing does not auto-save.', wraplength=650)
        self.status.pack(side='left', fill='x', expand=True)
        self._poll_id = self.after(80, self.poll)
        self._editable(False)

    def open_source(self, url):
        try:
            if webbrowser.open(url, new=2):
                return
        except (OSError, webbrowser.Error):
            pass
        self.status.configure(text='Could not open the source link. Copy its URL into your browser.')

    def activate(self):
        if not self.loaded and not self.busy: self.refresh()

    def _editable(self, enabled):
        for widget, normal in self.edit_widgets: widget.configure(state=normal if enabled else 'disabled')
        self.save_button.configure(state='normal' if enabled else 'disabled')

    def run(self, job, success, message):
        if self.busy: return
        self.busy = True; self._editable(False); self.status.configure(text=message)
        def worker():
            try: self.events.put((success, job(), None))
            except Exception as error: self.events.put((success, None, str(error)))
        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        try:
            while True:
                callback, result, error = self.events.get_nowait()
                self.busy = False; self._editable(self.record is not None)
                if error: self.status.configure(text=error)
                else:
                    try: callback(result)
                    except Exception as failure: self.status.configure(text='Cannot display response: ' + str(failure))
        except queue.Empty: pass
        self._poll_id = self.after(80, self.poll)

    def draft(self):
        return dict(plot_label=self.label.get().strip(), note=self.note.get('1.0', 'end-1c'),
                    state=self.state.get(), source=self.source.get().strip(), attachments=copy.deepcopy(self.attachments))

    def dirty(self):
        return self.record is not None and self.baseline != self.draft()

    def discard_ok(self):
        return not self.dirty() or messagebox.askyesno('Unsaved panel note',
            'Discard unsaved changes to this panel? Use Save note to keep them.', parent=self)

    def can_close(self):
        if self.busy:
            messagebox.showinfo('Panel Register busy', 'Wait for the database request to finish before closing.', parent=self)
            return False
        if not self.discard_ok(): return False
        self.baseline = self.draft() if self.record else None
        return True

    def refresh(self):
        if self.busy or not self.discard_ok(): return
        def show(reply):
            data = reply['result']; self.rows = {row['mnid']: row for row in data['panels']}
            self.loaded = True; self.filter_rows()
            self.status.configure(text=f"{len(self.rows)} panels loaded. Select a panel to read its current note.")
            if self.record: self.load_panel(self.record['mnid'])
        self.run(lambda: self.backend.panel('search_panels', dict(query='', limit=216)), show, 'Connecting to Panel Register…')

    def filter_rows(self):
        selected = self.record['mnid'] if self.record else None
        self.tree.delete(*self.tree.get_children())
        terms = self.query.get().casefold().split()
        for mnid, row in self.rows.items():
            entry = row.get('entry') or {}
            if self.only_notes.get() and not row.get('entry'): continue
            haystack = ('MN' + mnid + ' ' + str(row)).casefold()
            if not all(term in haystack for term in terms): continue
            self.tree.insert('', 'end', iid=mnid, values=(mnid if mnid.startswith('SIM') else 'MN'+mnid,
                                                        entry.get('state', ''), entry.get('plot_label', '')))
        if selected and self.tree.exists(selected): self.tree.selection_set(selected)

    def choose_panel(self, event=None):
        selection = self.tree.selection()
        if not selection: return
        mnid = selection[0]
        if self.record and self.record['mnid'] == mnid: return
        if self.busy or not self.discard_ok():
            self.tree.selection_remove(mnid)
            if self.record and self.tree.exists(self.record['mnid']): self.tree.selection_set(self.record['mnid'])
            return
        self.load_panel(mnid)

    def load_panel(self, mnid):
        self.run(lambda: self.backend.panel('get_panel', dict(mnid=mnid)), lambda reply: self.render(reply['result']), 'Reading current note and history…')

    def reload(self):
        if self.record and not self.busy and self.discard_ok(): self.load_panel(self.record['mnid'])

    def render(self, record):
        self.record = record
        entry = record.get('entry') or {}
        self._editable(True)
        self.heading.configure(text=f"{record['mnid'] if record['mnid'].startswith('SIM') else 'MN'+record['mnid']} · revision {record['version']}")
        loc = record.get('location') or {}
        self.location.configure(text=' · '.join(f'{key}: {loc[key]}' for key in ('host', 'slot', 'psu', 'hv_channel', 'dtc', 'roc', 'offline_plane', 'offline_panel') if key in loc))
        self.label.set(entry.get('plot_label', '')); self.state.set(entry.get('state', 'reported'))
        self.note.delete('1.0', 'end'); self.note.insert('1.0', entry.get('note', ''))
        self.source.set(entry.get('source', 'Operator report'))
        self.stamp.configure(text=str(entry.get('updated', 'No note yet')))
        self.instruction.configure(text=entry.get('operational_instruction', ''))
        self.attachments = copy.deepcopy(entry.get('attachments', [])); self.refresh_images()
        self.history.delete(*self.history.get_children())
        for index in reversed(range(len(record.get('history', [])))):
            event = record['history'][index]; old = event.get('entry') or {}
            self.history.insert('', 'end', iid=str(index), values=(event.get('archived_at', 'Not recorded'), old.get('state', ''), old.get('author', 'Not recorded')))
        self._history_text('Select an earlier revision. Previous notes and images are retained.')
        self.baseline = self.draft()
        self.rows[record['mnid']] = {k: record.get(k) for k in ('mnid', 'version', 'entry', 'location')}
        self.filter_rows()
        if self.tree.exists(record['mnid']): self.tree.see(record['mnid'])
        self.status.configure(text='Loaded. Use Save note to commit changes; closing does not auto-save.')

    def save(self):
        if self.busy or not self.record: return
        draft = self.draft()
        if not draft['note'].strip() or not draft['source'].strip():
            self.status.configure(text='Enter a note and source before saving.'); return
        args = dict(draft, mnid=self.record['mnid'], expected_version=self.record['version'])
        def done(reply):
            if reply.get('verified') is not True: raise RuntimeError('Save was not verified')
            self.render(reply['result']['panel'])
            self.status.configure(text='Saved and verified. Previous note is in History.' if reply['result']['changed'] else 'No changes to save.')
        self.run(lambda: self.backend.update_panel_note(**args), done, 'Saving once, then verifying the committed note…')

    def _history_text(self, text):
        self.history_text.configure(state='normal'); self.history_text.delete('1.0', 'end')
        self.history_text.insert('1.0', text); self.history_text.configure(state='disabled')

    def selected_history(self):
        selection = self.history.selection()
        return self.record['history'][int(selection[0])] if selection and self.record else None

    def show_history(self, event=None):
        event = self.selected_history()
        if not event: return
        entry = event.get('entry') or {}
        text = '\n\n'.join(str(entry.get(key, '')) for key in ('plot_label', 'note', 'operational_instruction'))
        text += '\n\n' + '\n'.join(f'{key}: {entry.get(key, "Not recorded")}' for key in ('source', 'state', 'author', 'updated'))
        text += '\n\nArchived at: ' + str(event.get('archived_at', 'Not recorded'))
        text += '\nReason: ' + str(event.get('reason', 'Not recorded'))
        text += '\nImages: ' + str(len(entry.get('attachments', [])))
        self._history_text(text)

    def refresh_images(self):
        self.image_list.delete(0, 'end')
        for attachment in self.attachments: self.image_list.insert('end', attachment.get('filename', attachment.get('id', 'Image')))
        self.caption.set('')

    def select_image(self, event=None):
        selected = self.image_list.curselection()
        self.caption.set(self.attachments[selected[0]].get('caption', '') if selected else '')

    def change_caption(self, *args):
        selected = self.image_list.curselection()
        if selected and not self.busy: self.attachments[selected[0]]['caption'] = self.caption.get()

    def add_image(self):
        if self.busy or not self.record: return
        if len(self.attachments) >= 8:
            self.status.configure(text='At most eight images per note.'); return
        path = filedialog.askopenfilename(parent=self, title='Attach panel image', filetypes=[('Images', '*.png *.jpg *.jpeg *.webp')])
        if not path: return
        try:
            from PIL import Image
            with open(path, 'rb') as stream: data = stream.read(MAX_IMAGE + 1)
            if not 1 <= len(data) <= MAX_IMAGE: raise ValueError('Image must be at most 5 MiB')
            image_type(data)
            with Image.open(io.BytesIO(data)) as image:
                if image.width * image.height > 25000000: raise ValueError('Image exceeds 25 megapixels')
                image.verify()
            from pathlib import Path
            self.attachments.append(dict(filename=Path(path).name, caption='', data_base64=base64.b64encode(data).decode()))
            self.refresh_images(); self.image_list.selection_set(len(self.attachments)-1); self.select_image()
        except Exception as error: messagebox.showerror('Cannot attach image', str(error), parent=self)

    def remove_image(self):
        if self.busy: return
        selection = self.image_list.curselection()
        if selection:
            del self.attachments[selection[0]]; self.refresh_images()

    def display_image(self, attachment):
        if self.busy or not self.record: return
        def read():
            return base64.b64decode(attachment['data_base64']) if 'data_base64' in attachment else self.backend.get_image(self.record['mnid'], attachment['id'])
        def show(data):
            from PIL import Image, ImageTk
            with Image.open(io.BytesIO(data)) as image:
                image.thumbnail((950, 700)); picture = ImageTk.PhotoImage(image.copy())
            window = tk.Toplevel(self); window.title(attachment.get('filename', 'Panel image'))
            label = ttk.Label(window, image=picture); label.image = picture; label.pack()
            ttk.Label(window, text=attachment.get('caption', ''), wraplength=900).pack(pady=5)
            self.status.configure(text='Image loaded.')
        self.run(read, show, 'Loading image…')

    def view_image(self):
        selection = self.image_list.curselection()
        if selection: self.display_image(self.attachments[selection[0]])

    def history_images(self):
        event = self.selected_history()
        attachments = (event.get('entry') or {}).get('attachments', []) if event else []
        if not attachments:
            self.status.configure(text='No images in this revision.'); return
        window = tk.Toplevel(self); window.title('Historical images · ' + self.record['mnid'])
        for attachment in attachments:
            ttk.Button(window, text=attachment.get('filename', 'Image') + ' · ' + attachment.get('caption', ''),
                       command=lambda a=attachment: self.display_image(a)).pack(fill='x', padx=10, pady=5)


def main():
    """Standalone shortcut to the same database, without importing PSU controls."""
    from panel_database import PanelDatabase
    root = tk.Tk()
    root.title('Mu2e Panel Register · PostgreSQL')
    root.geometry('1080x700')
    tab = PanelRegisterTab(root, PanelDatabase())
    tab.pack(fill='both', expand=True)
    root.protocol('WM_DELETE_WINDOW', lambda: root.destroy() if tab.can_close() else None)
    tab.activate()
    root.mainloop()


if __name__ == '__main__':
    main()
