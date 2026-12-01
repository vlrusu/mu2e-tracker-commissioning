"""Read-only local result previews; clicking code never executes it."""
from pathlib import Path
import re
import subprocess
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from assistant_sources import private_local_path

IMAGE_EXTENSIONS=frozenset(('.png','.jpg','.jpeg','.gif','.webp'))


def resolve_artifact(name,roots,base=None):
    if not isinstance(name,str) or not name or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:',name):
        raise ValueError('Select a local result file')
    path=Path(name)
    if not path.is_absolute():
        if base is None:raise ValueError('Relative result needs a workspace')
        path=Path(base)/path
    try:path=path.resolve(strict=True)
    except OSError:raise ValueError('Result file is unavailable') from None
    root=next((Path(root).resolve() for root in roots if path.is_relative_to(Path(root).resolve())),None)
    if root is None or private_local_path(path.relative_to(root)) or not path.is_file():
        raise ValueError('Result must be a nonprivate file inside the workspace')
    return path


def local_artifact_links(text,roots,base=None):
    output=[]
    for match in re.finditer(r'\[[^\]\n]+\]\(<?([^\n)]+?)>?\)',text):
        name=match.group(1)
        if re.search(r':\d+$',name):name=name.rsplit(':',1)[0]
        if re.match(r'^[A-Za-z][A-Za-z0-9+.-]*:',name):continue
        try:
            path=resolve_artifact(name,roots,base)
        except (OSError,ValueError):continue
        output.append((match.start(),match.end(),path))
    return output


def answer_images(text,roots,base=None):
    """Explicit image references only; never scan unrelated folders or fetch URLs."""
    candidates=[path for _,_,path in local_artifact_links(text,roots,base)]
    candidates.extend(match.group(1) for match in re.finditer(r'`([^`\n]+\.(?:png|jpe?g|gif|webp))`',text,re.I))
    result=[]
    for candidate in candidates:
        try:path=resolve_artifact(str(candidate),roots,base)
        except (OSError,ValueError):continue
        if path.suffix.lower() in IMAGE_EXTENSIONS and path not in result:result.append(path)
    return result


def preview_artifact(parent,path):
    path=Path(path)
    window=tk.Toplevel(parent);window.title(path.name);window.geometry('1000x750')
    window.preview_kind='file'
    window.transient(parent.winfo_toplevel())
    frame=ttk.Frame(window,padding=10);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text=str(path),wraplength=960).pack(anchor='w')
    try:
        if path.suffix.lower() in IMAGE_EXTENSIONS and path.stat().st_size<=32000000:
            from PIL import Image,ImageTk
            try:original=Image.open(path)
            except Image.DecompressionBombError:
                raise ValueError('Image exceeds preview pixel limit') from None
            with original:
                if original.width*original.height>32000000:raise ValueError('Image exceeds preview pixel limit')
                original.thumbnail((960,650))
                rendered=ImageTk.PhotoImage(original.copy(),master=window)
            label=ttk.Label(frame,image=rendered);label.image=rendered
            label.pack(fill='both',expand=True)
            window.preview_kind='image'
        elif path.suffix.lower() in ('.json','.csv','.tsv','.txt','.md','.py','.cc','.cpp','.c','.h','.fcl','.xml','.yaml','.yml','.toml','.cfg','.v','.sv','.sh','.command'):
            with path.open('rb') as stream:raw=stream.read(200001)
            text=raw[:200000].decode('utf-8',errors='replace')
            if len(raw)>200000:text+='\n\n[Preview limited to the first 200 KB; full file retained.]'
            box=ScrolledText(frame,wrap='none');box.pack(fill='both',expand=True,pady=8)
            box.insert('1.0',text);box.configure(state='disabled')
            window.preview_kind='text'
        else:
            ttk.Label(frame,text='Result saved: %s bytes. Use Show in Finder to locate it.'%path.stat().st_size).pack(pady=20)
    except (OSError,ValueError,tk.TclError):
        window.preview_kind='error'
        ttk.Label(frame,text='Cannot preview this result. Use Show in Finder to locate the file.').pack(pady=20)
    buttons=ttk.Frame(frame);buttons.pack(fill='x',pady=(8,0))
    def reveal():
        # Reveal in Finder; do not open/execute arbitrary script or document types.
        subprocess.Popen(['/usr/bin/open','-R',str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    ttk.Button(buttons,text='Show in Finder',command=reveal).pack(side='left')
    ttk.Button(buttons,text='Close',command=window.destroy).pack(side='right')
    return window
