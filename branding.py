# SPDX-License-Identifier: GPL-3.0-or-later
"""Cached native-size variants of the application's yellow wordmark."""
import math
from pathlib import Path
import tkinter as tk


def audience_logo(master,width):
    root=master._root()
    if not hasattr(root,'_audience_logo_source'):
        root._audience_logo_source=tk.PhotoImage(master=root,file=str(Path(__file__).resolve().parent/'assets/dbdrag-racing.png'))
        root._audience_logo_cache={}
    factor=max(1,math.ceil(2164/max(80,width)))
    if factor not in root._audience_logo_cache:
        logo=tk.PhotoImage(master=root)
        root.tk.call(logo,'copy',root._audience_logo_source,'-from',0,218,2164,537,'-subsample',factor,factor)
        root._audience_logo_cache[factor]=logo
    return root._audience_logo_cache[factor]
