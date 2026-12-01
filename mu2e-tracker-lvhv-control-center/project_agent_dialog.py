"""Nonmodal, explicit app-server approval/input prompts on Tk's main thread."""
import json
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText


def default_response(method):
    if 'requestUserInput' in method:return {'answers':{}}
    if 'permissions/' in method:return {'permissions':{},'scope':'turn'}
    return {'decision':'decline'}


def request_dialog(parent,method,params,complete):
    window=tk.Toplevel(parent)
    window.title('Mu2e project agent — request')
    window.geometry('780x570')
    window.transient(parent.winfo_toplevel())
    finished=False
    def finish(value):
        nonlocal finished
        if finished:return
        finished=True
        window.destroy()
        complete(value)
    cancel=lambda:finish(default_response(method))
    window.protocol('WM_DELETE_WINDOW',cancel)
    window.bind('<Escape>',lambda event:cancel())
    frame=ttk.Frame(window,padding=12);frame.pack(fill='both',expand=True)
    if 'requestUserInput' in method:
        ttk.Label(frame,text='The project agent needs your input.',wraplength=730).pack(anchor='w')
        entries=[]
        for question in params.get('questions',[]):
            ttk.Label(frame,text=question.get('question',''),wraplength=730).pack(anchor='w',pady=(10,3))
            variable=tk.StringVar()
            for option in question.get('options') or []:
                text=option.get('label','')
                ttk.Radiobutton(frame,text=text+' — '+option.get('description',''),
                                variable=variable,value=text).pack(anchor='w')
            ttk.Entry(frame,textvariable=variable).pack(fill='x')
            entries.append((question['id'],variable))
        def accept():
            if any(not value.get().strip() for _,value in entries):return
            finish({'answers':{key:{'answers':[value.get().strip()]} for key,value in entries}})
        ttk.Button(frame,text='Send answer',command=accept).pack(side='right',pady=12)
    else:
        ttk.Label(frame,text='The project agent is requesting an action outside its current permissions. '
                  'Review the exact request below. Approval applies only to this request.',
                  wraplength=730).pack(anchor='w',pady=(0,8))
        text=ScrolledText(frame,wrap='word',height=22)
        text.pack(fill='both',expand=True)
        text.insert('1.0',method+'\n\n'+json.dumps(params,indent=2))
        text.configure(state='disabled')
        buttons=ttk.Frame(frame);buttons.pack(fill='x',pady=(12,0))
        def accept():
            if 'permissions/' in method:
                # No persistent or session-wide permission changes.
                finish({'permissions':params.get('permissions',{}),'scope':'turn'})
            else:finish({'decision':'accept'})
        ttk.Button(buttons,text='Approve this request',command=accept).pack(side='right')
    ttk.Button(frame,text='Decline / cancel',command=cancel).pack(side='left',pady=12)
    window.lift()
    return cancel
