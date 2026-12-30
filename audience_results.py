# SPDX-License-Identifier: GPL-3.0-or-later
"""Responsive audience results list shared by split and individual lane outputs."""
import math
import tkinter as tk
from tkinter import font as tkfont
from branding import audience_logo
from competition import peak_frequency_label

BG = '#02050b'
CARD = '#09111d'
YELLOW = '#f4ff00'
TEXT = '#e9edf4'
MUTED = '#9baabb'


class ResultsList(tk.Frame):
    """Place over a spectator window; repeated show calls preserve paging.

    ``history`` is the competition model's completed-round list, oldest first.
    Every page remains visible for eight seconds. hide/destroy cancel paging.
    """
    def __init__(self, parent):
        super().__init__(parent,bg=BG,bd=0,highlightthickness=0)
        self.canvas=tk.Canvas(self,bg=BG,highlightthickness=0,bd=0)
        self.canvas.pack(fill='both',expand=True)
        self._rows=();self._event='';self._visible=False
        self._page=0;self._page_size=1;self._after=None
        self.title_font=tkfont.Font(self,family='DejaVu Sans',size=24,weight='bold')
        self.name_font=tkfont.Font(self,family='DejaVu Sans',size=18,weight='bold')
        self.info_font=tkfont.Font(self,family='DejaVu Sans',size=12)
        self.system_font=tkfont.Font(self,family='DejaVu Sans',size=21,weight='bold')
        self.small_font=tkfont.Font(self,family='DejaVu Sans',size=10)
        self.score_font=tkfont.Font(self,family='DejaVu Sans Mono',size=28,weight='bold')
        self.canvas.bind('<Configure>',lambda event:self._draw())

    @staticmethod
    def _text(value):
        return ' '.join(str(value or '').split())

    def show(self, history, event_title=''):
        rows=[]
        for record in reversed(history):
            estimated=bool(record.get('measurement_context') and not record['measurement_context'].get('physical_spl_verified'))
            subtitle=' · '.join(filter(None,(self._text(record.get('mode')),
                                             self._text(record.get('round_title')),'ESTIMATED SPL' if estimated else '')))
            for lane in record.get('lanes',()):
                score=lane.get('score')
                valid=isinstance(score,(int,float)) and not isinstance(score,bool) and math.isfinite(score)
                rows.append((self._text(lane.get('name')) or 'Competitor',
                             self._text(lane.get('system')),
                             f'{score:05.1f}' if valid else '000.0',
                             ' · '.join(filter(None,(peak_frequency_label(lane,record.get('mode')),subtitle))),bool(lane.get('disqualified'))))
        rows=tuple(rows);event=self._text(event_title)
        changed=rows!=self._rows or event!=self._event
        if changed:
            self._cancel();self._rows=rows;self._event=event;self._page=0
        if not self._visible:
            self._visible=True
            self.place(x=0,y=0,relwidth=1,relheight=1)
            changed=True
        self.tk.call('raise',self._w)
        if changed:self._draw()
        self._schedule()

    def hide(self):
        self._visible=False;self._cancel();self.place_forget()

    def _cancel(self):
        if self._after is not None:
            try:self.after_cancel(self._after)
            except tk.TclError:pass
            self._after=None

    def _schedule(self):
        if self._visible and self._after is None and len(self._rows)>self._page_size:
            self._after=self.after(8000,self._next_page)

    def _next_page(self):
        self._after=None
        if not self._visible:return
        pages=max(1,math.ceil(len(self._rows)/self._page_size))
        self._page=(self._page+1)%pages
        self._draw();self._schedule()

    @staticmethod
    def _fit(text,font,width):
        if font.measure(text)<=width:return text
        low,high=0,len(text)
        while low<high:
            middle=(low+high+1)//2
            if font.measure(text[:middle]+'…')<=width:low=middle
            else:high=middle-1
        return text[:low].rstrip()+'…'

    def _draw(self):
        if not self._visible:return
        canvas=self.canvas;canvas.delete('all')
        width,height=canvas.winfo_width(),canvas.winfo_height()
        if width<80 or height<80:return
        margin=max(16,min(40,int(width*.025)))
        content=width-2*margin
        self.title_font.configure(size=max(17,min(34,int(width/32))))
        self.name_font.configure(size=max(12,min(24,int(width/48))))
        self.info_font.configure(size=max(10,min(18,int(width/70))))
        self.system_font.configure(size=max(14,min(28,int(width/48))))
        self.small_font.configure(size=max(9,min(14,int(width/90))))
        self.score_font.configure(size=max(22,min(42,int(width/25))))
        logo=audience_logo(self,min(420,content*.5))
        canvas.create_image(width/2,margin,image=logo,anchor='n')
        title_top=margin+logo.height()+12
        title=self._fit(self._event or 'DBdrag Racing',self.title_font,content*.70)
        canvas.create_text(margin,title_top,text=title,font=self.title_font,fill=TEXT,anchor='nw')
        canvas.create_text(width-margin,title_top+4,text='RESULTS',font=self.info_font,fill=YELLOW,anchor='ne')
        header=title_top+max(45,self.title_font.metrics('linespace')+15)
        top=header+self.info_font.metrics('linespace')+14
        bottom=height-margin-25
        minimum=max(62,self.name_font.metrics('linespace')+self.small_font.metrics('linespace')+20)
        self._page_size=max(1,int((bottom-top)/minimum))
        pages=max(1,math.ceil(len(self._rows)/self._page_size))
        self._page=min(self._page,pages-1)
        name_x=margin+12;system_x=margin+content*.37;score_x=width-margin-12
        canvas.create_text(name_x,header,text='COMPETITOR',font=self.small_font,fill=MUTED,anchor='nw')
        canvas.create_text(system_x,header,text='SYSTEM',font=self.small_font,fill=MUTED,anchor='nw')
        canvas.create_text(score_x,header,text='dB SPL',font=self.small_font,fill=MUTED,anchor='ne')
        if not self._rows:
            canvas.create_text(width/2,(top+bottom)/2,text='No completed rounds',font=self.info_font,fill=MUTED)
        else:
            row_height=min(100,(bottom-top)/self._page_size)
            start=self._page*self._page_size
            for offset,(name,system,score,subtitle,dq) in enumerate(self._rows[start:start+self._page_size]):
                y=top+offset*row_height
                canvas.create_rectangle(margin,y,width-margin,y+row_height-5,fill=CARD,outline='')
                canvas.create_text(name_x,y+9,text=self._fit(name,self.name_font,content*.34-20),font=self.name_font,fill=TEXT,anchor='nw')
                canvas.create_text(system_x,y+12,text=self._fit(system,self.system_font,content*.34-16),font=self.system_font,fill=TEXT,anchor='nw')
                canvas.create_text(score_x,y+5,text=score,font=self.score_font,fill=YELLOW,anchor='ne')
                canvas.create_text(name_x,y+row_height-14,text=self._fit(subtitle,self.small_font,content*.76-20),font=self.small_font,fill=MUTED,anchor='sw')
                if dq:canvas.create_text(score_x-self.score_font.measure(score)-10,y+12,text='DQ',font=self.small_font,fill='#ff5252',anchor='ne')
        footer=f'Completed rounds · {len(self._rows)} results'
        canvas.create_text(margin,height-margin,text=footer,font=self.small_font,fill=MUTED,anchor='sw')
        if pages>1:canvas.create_text(width-margin,height-margin,text=f'{self._page+1} / {pages}',font=self.small_font,fill=YELLOW,anchor='se')
        if len(self._rows)<=self._page_size:self._cancel()
        else:self._schedule()

    def destroy(self):
        self._cancel()
        super().destroy()
