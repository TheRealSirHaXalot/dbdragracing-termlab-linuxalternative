# SPDX-License-Identifier: GPL-3.0-or-later
"""Branded application information, independent of measurement controls."""
import tkinter as tk
from tkinter import ttk
from branding import audience_logo

APP_NAME='DBdrag Racing'
EDITION='Native Linux edition'
BUILD='2026.12.31'


class AboutWindow(tk.Toplevel):
    def __init__(self,parent):
        super().__init__(parent)
        self.title('About DBdrag Racing')
        self.transient(parent)
        self.configure(bg='#101822')
        self.resizable(False,False)
        body=tk.Frame(self,bg='#101822',padx=30,pady=24)
        body.pack(fill='both',expand=True)
        self.logo=audience_logo(self,460)
        tk.Label(body,image=self.logo,bg='#101822').pack(pady=(0,18))
        tk.Label(body,text='SPL measurement & competition software',bg='#101822',fg='#e4edf5',
                 font=('DejaVu Sans',13,'bold')).pack()
        tk.Label(body,text=f'{EDITION}  ·  Development build {BUILD}',bg='#101822',fg='#f4ff00',
                 font=('DejaVu Sans',10)).pack(pady=(8,16))
        tk.Label(body,text='Sound-pressure measurement\nRTA analysis and audio signal generator\nCompetition desk, saved results and exports\nDetachable audience display',
                 bg='#101822',fg='#e4edf5',font=('DejaVu Sans',10),justify='center').pack()
        self.close_button=ttk.Button(body,text='Close',command=self.destroy)
        self.close_button.pack(pady=(20,0))
        self.bind('<Escape>',lambda event:self.destroy())
        self.protocol('WM_DELETE_WINDOW',self.destroy)
        self.update_idletasks()
        x=max(0,parent.winfo_rootx()+(parent.winfo_width()-self.winfo_reqwidth())//2)
        y=max(0,parent.winfo_rooty()+(parent.winfo_height()-self.winfo_reqheight())//2)
        self.geometry(f'+{x}+{y}')
        self.close_button.focus_set()
