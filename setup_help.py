# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensor placement reference for installation help."""
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk


class SetupHelpWindow(tk.Toplevel):
    def __init__(self,parent):
        super().__init__(parent)
        self.title('DBdrag Racing · Sensor setup')
        self.configure(bg='#111923')
        self.geometry(f'{min(940,self.winfo_screenwidth()-40)}x{min(690,self.winfo_screenheight()-90)}')
        self.minsize(600,420)
        self.fit=True
        self.resize_id=None
        header=tk.Frame(self,bg='#111923',padx=14,pady=10)
        header.pack(fill='x')
        tk.Label(header,text='SPL sensor placement',bg='#111923',fg='#e4edf5',
                 font=('DejaVu Sans',16,'bold')).pack(side='left')
        ttk.Button(header,text='100%',command=self.actual_size).pack(side='right')
        ttk.Button(header,text='Fit image',command=self.fit_image).pack(side='right',padx=6)
        tk.Label(self,text='12 in (30.5 cm) horizontally · 4 in (10.2 cm) vertically, as shown.',
                 bg='#111923',fg='#91a5b8',font=('DejaVu Sans',10),anchor='w').pack(fill='x',padx=14,pady=(0,10))
        body=tk.Frame(self,bg='#0b1118')
        body.pack(fill='both',expand=True,padx=12,pady=(0,12))
        body.rowconfigure(0,weight=1);body.columnconfigure(0,weight=1)
        self.canvas=tk.Canvas(body,bg='#0b1118',highlightthickness=0)
        self.canvas.grid(row=0,column=0,sticky='nsew')
        vertical=ttk.Scrollbar(body,orient='vertical',command=self.canvas.yview)
        vertical.grid(row=0,column=1,sticky='ns')
        horizontal=ttk.Scrollbar(body,orient='horizontal',command=self.canvas.xview)
        horizontal.grid(row=1,column=0,sticky='ew')
        self.canvas.configure(xscrollcommand=horizontal.set,yscrollcommand=vertical.set)
        self.source_image=tk.PhotoImage(file=str(Path(__file__).resolve().parent/'assets/sensor-placement.png'))
        self.display_image=None
        self.canvas.bind('<Configure>',self._resized)
        self.canvas.bind('<Button-4>',lambda event:self.canvas.yview_scroll(-2,'units'))
        self.canvas.bind('<Button-5>',lambda event:self.canvas.yview_scroll(2,'units'))
        self.canvas.bind('<MouseWheel>',lambda event:self.canvas.yview_scroll(-int(event.delta/120),'units'))
        self.protocol('WM_DELETE_WINDOW',self.destroy)
        self.resize_id=self.after_idle(self._draw)

    def fit_image(self):
        self.fit=True;self._draw()

    def actual_size(self):
        self.fit=False;self._draw()

    def _resized(self,event=None):
        if self.resize_id is not None:self.after_cancel(self.resize_id)
        self.resize_id=self.after(80,self._draw)

    def _draw(self):
        if self.resize_id is not None:self.after_cancel(self.resize_id)
        self.resize_id=None
        width=max(1,self.canvas.winfo_width());height=max(1,self.canvas.winfo_height())
        factor=max(1,math.ceil(max(self.source_image.width()/width,self.source_image.height()/height))) if self.fit else 1
        self.display_image=self.source_image.subsample(factor) if factor>1 else self.source_image
        image_width=self.display_image.width();image_height=self.display_image.height()
        self.canvas.delete('all')
        self.canvas.create_image(max(0,(width-image_width)//2),max(0,(height-image_height)//2),
                                 image=self.display_image,anchor='nw')
        self.canvas.configure(scrollregion=(0,0,max(width,image_width),max(height,image_height)))
        self.canvas.xview_moveto(0);self.canvas.yview_moveto(0)

    def destroy(self):
        if self.resize_id is not None:
            self.after_cancel(self.resize_id);self.resize_id=None
        super().destroy()
