"""Red ttk checkbox indicators that work with the macOS Aqua theme."""
import tkinter as tk
from tkinter import ttk


def _indicator(master,selected,focused):
    image=tk.PhotoImage(master=master,width=16,height=16)
    border='#ffffff' if focused else '#ff7777'
    fill='#d32f2f' if selected else '#711c24'
    # Transparent corners preserve the alternating slot background.
    image.put(border,to=(2,0,14,16))
    image.put(border,to=(0,2,16,14))
    image.put(border,to=(1,1,15,15))
    image.put(fill,to=(2,2,14,14))
    if selected:
        for x,y in [(4+i,7+i) for i in range(4)]+[(7+i,10-i) for i in range(6)]:
            image.put('#ffffff',to=(x,y,x+2,y+2))
    return image


def trip_checkbox_style(widget,normal_style):
    style=ttk.Style(widget)
    root=widget.winfo_toplevel()
    theme=style.theme_use()
    if not hasattr(root,'_hv_trip_checkbox_assets'):
        root._hv_trip_checkbox_assets={}
    if theme not in root._hv_trip_checkbox_assets:
        images={key:_indicator(root,*key) for key in ((False,False),(True,False),(False,True),(True,True))}
        # Aqua's native Checkbutton.button paints its own blue indicator and
        # ignores ordinary select-color maps. Replace that element while tripped.
        style.element_create('HVTrip.indicator','image',images[(False,False)],
            ('selected focus',images[(True,True)]),('focus',images[(False,True)]),
            ('selected',images[(True,False)]),width=18,sticky='w')
        root._hv_trip_checkbox_assets[theme]=images  # Retain Tk image lifetimes.
    name='HVTrip.'+normal_style
    if not hasattr(root,'_hv_trip_checkbox_layouts'):
        root._hv_trip_checkbox_layouts=set()
    if (theme,name) not in root._hv_trip_checkbox_layouts:
        style.layout(name,[('Checkbutton.padding',{'sticky':'nswe','children':[
            ('HVTrip.indicator',{'side':'left','sticky':'w'}),
            ('Checkbutton.label',{'side':'left','sticky':'w'})]})])
        root._hv_trip_checkbox_layouts.add((theme,name))
    return name
