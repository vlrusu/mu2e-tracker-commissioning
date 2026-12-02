"""Clickable source URLs without changing the editable/stored note text."""
import re
from urllib.parse import urlsplit
from tkinter import ttk


def source_links(text):
    links = []
    for match in re.finditer(r'https?(?:\\)?:/{2}[^\s<>"\']+', text, re.IGNORECASE):
        raw = match.group().rstrip('.,;!')
        for left, right in (('(', ')'), ('[', ']')):
            while raw.endswith(right) and raw.count(right) > raw.count(left):
                raw = raw[:-1]
        url = raw.replace('\\:', ':')
        try:
            parts = urlsplit(url)
            if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
                continue
        except ValueError:
            continue
        prefix = text[text.rfind('\n', 0, match.start()) + 1:match.start()]
        title = re.search(r'\[([^]\n]+)\]\($', prefix)
        if title is None:
            title = re.search(r'^(.+?)\s+[—–-]\s*$', prefix)
        links.append(dict(url=url, title=title.group(1).strip() if title else url,
                          start=match.start(), end=match.start() + len(raw)))
    return links


class TextSourceLinks:
    def __init__(self, widget, open_link):
        self.widget, self.open_link, self.tags = widget, open_link, []
        widget.tag_configure('source-url', foreground='#2684e8', underline=True)
        cursor = widget.cget('cursor')
        widget.tag_bind('source-url', '<Enter>', lambda event:widget.configure(cursor='hand2'))
        widget.tag_bind('source-url', '<Leave>', lambda event:widget.configure(cursor=cursor))
        widget.bind('<<Modified>>', self.refresh, add='+')
        self.refresh()

    def refresh(self, event=None):
        widget = self.widget
        if event is not None and not widget.edit_modified():
            return
        for tag in self.tags:
            widget.tag_delete(tag)
        self.tags = []
        widget.tag_remove('source-url', '1.0', 'end')
        for index, link in enumerate(source_links(widget.get('1.0', 'end-1c'))):
            tag = 'source-url-%d' % index
            start, end = ('1.0 + %d chars' % link[key] for key in ('start', 'end'))
            widget.tag_add('source-url', start, end)
            widget.tag_add(tag, start, end)
            def clicked(event, url=link['url']):
                self.open_link(url)
                return 'break'
            widget.tag_bind(tag, '<Button-1>', clicked)
            self.tags.append(tag)
        widget.edit_modified(False)


class SourceLinkList(ttk.Frame):
    def __init__(self, parent, variable, open_link):
        super().__init__(parent)
        self.variable, self.open_link = variable, open_link
        variable.trace_add('write', self.refresh)
        self.refresh()

    def refresh(self, *args):
        for child in self.winfo_children():
            child.destroy()
        seen = set()
        for link in source_links(self.variable.get()):
            if link['url'] in seen:
                continue
            seen.add(link['url'])
            label = ttk.Label(self, text=link['title'] + ' ↗', foreground='#2684e8',
                              cursor='hand2', takefocus=True, wraplength=570)
            label.pack(anchor='w', pady=2)
            def clicked(event, url=link['url']):
                self.open_link(url)
                return 'break'
            for event in ('<Button-1>', '<Return>', '<space>'):
                label.bind(event, clicked)
