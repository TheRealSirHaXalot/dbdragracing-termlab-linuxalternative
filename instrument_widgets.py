# SPDX-License-Identifier: GPL-3.0-or-later
"""Resizable instrument readout for SPL measurements and audience displays."""
import tkinter as tk

BG = '#0b1118'
YELLOW = '#f4ff00'

class InstrumentDisplay(tk.Canvas):
    SEGMENTS = {'0':'ab cdef'.replace(' ',''), '1':'bc', '2':'abdeg',
                '3':'abcdg', '4':'bcfg', '5':'acdfg', '6':'acdefg',
                '7':'abc', '8':'abcdefg', '9':'abcdfg', '—':'g', '-':'g'}

    def __init__(self, parent, value, caption, *, segment_color=YELLOW,
                 inactive_color='#202300', **kwargs):
        kwargs.setdefault('bg',BG)
        kwargs.setdefault('highlightthickness',0)
        super().__init__(parent, **kwargs)
        self.segment_color = segment_color
        self.inactive_color = inactive_color
        self.value, self.caption = value, caption
        self.trace_ids = [value.trace_add('write',self.redraw), caption.trace_add('write',self.redraw)]
        self.bind('<Configure>',self.redraw)
        self.redraw()

    def redraw(self, *_):
        self.delete('all')
        w,h = self.winfo_width(),self.winfo_height()
        if w<20 or h<20: return
        text = self.value.get()
        chars = list(text)
        units = sum(.28 if c=='.' else 1.18 for c in chars)
        size = min((w-40)/max(units,1), (h-16)/1.9)
        x = (w-size*units)/2
        y = max(8,(h-size*1.8)/2)
        for c in chars:
            if c=='.':
                self.create_oval(x,y+size*1.67,x+size*.14,y+size*1.81,fill=self.segment_color,outline='')
                x+=size*.28
                continue
            # Bevelled seven-segment polygons in normalized instrument coordinates.
            polygons = {
                'a':[(.12,0),(.88,0),(.76,.12),(.24,.12)],
                'g':[(.12,.84),(.24,.76),(.76,.76),(.88,.84),(.76,.92),(.24,.92)],
                'd':[(.12,1.8),(.24,1.68),(.76,1.68),(.88,1.8)],
                'f':[(.08,.04),(.2,.16),(.2,.7),(.08,.82)],
                'b':[(.92,.04),(.92,.82),(.8,.7),(.8,.16)],
                'e':[(.08,.88),(.2,1),(.2,1.64),(.08,1.76)],
                'c':[(.92,.88),(.92,1.76),(.8,1.64),(.8,1)]}
            active=self.SEGMENTS.get(c,'')
            for name, points in polygons.items():
                coords=[coord for px,py in points for coord in (x+px*size,y+py*size)]
                self.create_polygon(*coords,fill=self.segment_color if name in active else self.inactive_color,outline='')
            x+=size*1.18

class LevelMeter(tk.Canvas):
    """Shows uncalibrated ADC RMS against full-scale sine RMS; never SPL."""
    def __init__(self,parent,**kwargs):
        super().__init__(parent,bg=BG,highlightthickness=0,width=48,height=150,**kwargs)
        self.level=None
        self.bind('<Configure>',self.redraw)

    def set_level(self,counts):
        self.level=counts
        self.redraw()

    def redraw(self,*_):
        self.delete('all')
        w,h=self.winfo_width(),self.winfo_height()
        self.create_text(w/2,12,text='REL',fill='#6f8191',font=('DejaVu Sans',7))
        for i in range(24):
            y=h-25-i*(h-51)/24
            on=self.level is not None and self.level/23170.475*24>i
            color=('#f0ba65' if i>19 else YELLOW) if on else '#182631'
            self.create_rectangle(10,y,w-14,y+max(2,(h-51)/24-2),fill=color,outline='')
        self.create_text(w/2,h-10,text='LEVEL',fill='#6f8191',font=('DejaVu Sans',7))

class SPLMeter(tk.Canvas):
    """Photographed SPL scale; no needle until a calibrated value is available."""
    def __init__(self,parent,**kwargs):
        super().__init__(parent,bg=BG,highlightthickness=0,width=66,height=150,**kwargs)
        self.bind('<Configure>',self.redraw)
    def set_level(self,value): self.redraw()
    def redraw(self,*_):
        self.delete('all')
        w,h=self.winfo_width(),self.winfo_height()
        top,bottom=12,h-17
        for value in range(120,171,2):
            y=bottom-(value-120)/50*(bottom-top)
            major=value%10==0
            self.create_line(29,y,39 if major else 34,y,fill='#738b9f')
            if major:self.create_text(25,y,text=str(value),anchor='e',fill='#91a5b8',font=('DejaVu Sans',8))
        self.create_rectangle(41,top,w-4,bottom,outline='#304352')
        self.create_text(w/2,h-6,text='dB SPL',fill='#91a5b8',font=('DejaVu Sans',7))


class FrequencyReadout(tk.Frame):
    """Small digital frequency readout, separate from the large SPL score."""
    def __init__(self,parent,**kwargs):
        kwargs.setdefault('bg',BG)
        super().__init__(parent,**kwargs)
        self.value=tk.StringVar(value='000')
        self.caption=tk.StringVar(value='Hz')
        InstrumentDisplay(self,self.value,self.caption,width=165,height=62,bg=self.cget('bg')).pack(side='left')
        tk.Label(self,textvariable=self.caption,bg=self.cget('bg'),fg=YELLOW,font=('DejaVu Sans',11,'bold')).pack(side='left',padx=(0,8))

    def set_frequency(self,value,caption='Hz'):
        text='000' if value is None else f'{value:05.1f}'
        if self.value.get()!=text:self.value.set(text)
        if self.caption.get()!=caption:self.caption.set(caption)
