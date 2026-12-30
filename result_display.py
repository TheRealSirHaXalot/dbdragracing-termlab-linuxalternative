# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent lane outputs and silent, native Deathmatch result animations."""
import math
import time
import tkinter as tk
from tkinter import font as tkfont

from instrument_widgets import InstrumentDisplay, FrequencyReadout
from branding import audience_logo
from timer_effects import RoundStartPulse
from competition import peak_frequency_label, audience_frequency

BG='#02050b'
YELLOW='#f4ff00'
TEXT='#e9edf4'
MUTED='#9baabb'
RESULT_COLORS={'WINNER':YELLOW,'DEFEATED':'#ff5252','DRAW':'#ffe16b','NO RESULT':MUTED}


def _set(variable,value):
    if variable.get()!=value:variable.set(value)


def _elide(text,font,width):
    if font.measure(text)<=width:return text
    low,high=0,len(text)
    while low<high:
        middle=(low+high+1)//2
        if font.measure(text[:middle]+'…')<=width:low=middle
        else:high=middle-1
    return text[:low]+'…'


class IdleResultsPolicy:
    """Keep the completed round visible for ten seconds before idle results."""
    def __init__(self,clock=None):
        self.clock=clock or time.monotonic
        self.finished_key=None
        self.finished_at=None

    def visible(self,snapshot,enabled,measurement_active):
        status=snapshot['state']
        key=(snapshot.get('mode'),snapshot.get('round_title'),snapshot.get('elapsed')) if status=='finished' else None
        if key!=self.finished_key:
            self.finished_key=key
            self.finished_at=self.clock() if key is not None else None
        if not enabled or measurement_active or status in ('countdown','running','paused'):return False
        return self.finished_at is None or self.clock()-self.finished_at>=10


class CountdownOverlay(tk.Toplevel):
    """Opaque countdown above a translucent black shade over its audience window."""
    def __init__(self,parent):
        self.parent=parent
        self.shade=tk.Toplevel(parent,bg='#000000')
        self.shade.title('Countdown dim layer')
        self.shade.withdraw();self.shade.overrideredirect(True)
        self.shade.transient(parent)
        self.shade.attributes('-alpha',.72)
        super().__init__(parent,bg=BG)
        self.title('Get ready countdown')
        self.withdraw();self.overrideredirect(True);self.transient(parent)
        self._visible=False;self._geometry=None;self._layout_after=None
        self.value=tk.StringVar(value='-10')
        self.caption=tk.StringVar(value='')
        self.title_font=tkfont.Font(self,family='DejaVu Sans',size=48,weight='bold')
        self.canvas=tk.Canvas(self,bg=BG,highlightthickness=3,highlightbackground=YELLOW,bd=0)
        self.canvas.pack(fill='both',expand=True)
        self.readout=InstrumentDisplay(self.canvas,self.value,self.caption,bg=BG,segment_color=YELLOW,inactive_color='#141900')
        self.canvas.bind('<Configure>',lambda event:self._draw())
        self.bind('<Configure>',lambda event:self._queue_layout() if self._visible and event.widget is self else None)
        self.shade.bind('<Map>',lambda event:self.shade.attributes('-alpha',.72))
        self._configure_binding=parent.bind('<Configure>',self._parent_configured,add='+')
        self._unmap_binding=parent.bind('<Unmap>',self._parent_unmapped,add='+')
        for window in (self,self.shade):
            window.bind('<Escape>',lambda event:parent.event_generate('<Escape>'))
            window.bind('<F11>',lambda event:parent.event_generate('<F11>'))

    def _parent_configured(self,event):
        if event.widget is self.parent and self._visible:
            self._layout()
            self._queue_layout()

    def _queue_layout(self):
        if self._layout_after is None:self._layout_after=self.after_idle(self._layout_idle)

    def _layout_idle(self):
        self._layout_after=None
        if self._visible:self._layout()

    def _parent_unmapped(self,event):
        if event.widget is self.parent:self.hide()

    def _layout(self):
        width,height=max(1,self.parent.winfo_width()),max(1,self.parent.winfo_height())
        x,y=self.parent.winfo_rootx(),self.parent.winfo_rooty()
        self._geometry=(x,y,width,height)
        if (self.shade.winfo_width(),self.shade.winfo_height(),self.shade.winfo_rootx(),self.shade.winfo_rooty())!=(width,height,x,y):
            self.shade.geometry(f'{width}x{height}{x:+d}{y:+d}')
        box_w,box_h=max(1,round(width*.64)),max(1,round(height*.54))
        box_x,box_y=x+(width-box_w)//2,y+(height-box_h)//2
        if (self.winfo_width(),self.winfo_height(),self.winfo_rootx(),self.winfo_rooty())!=(box_w,box_h,box_x,box_y):
            self.geometry(f'{box_w}x{box_h}{box_x:+d}{box_y:+d}')

    def show(self,seconds):
        _set(self.value,f'-{max(1,math.ceil(seconds))}')
        self._layout()
        if not self._visible:
            self._visible=True
            self.shade.deiconify();self.deiconify()
        self.shade.lift();self.lift()

    def hide(self):
        if self._layout_after is not None:
            self.after_cancel(self._layout_after);self._layout_after=None
        if self._visible:
            self.withdraw()
            try:self.shade.withdraw()
            except tk.TclError:pass
        self._visible=False

    def _draw(self):
        if not self._visible:return
        width,height=max(1,self.canvas.winfo_width()),max(1,self.canvas.winfo_height())
        size=max(12,int(min(height*.17,width*.12)))
        self.title_font.configure(size=size)
        while self.title_font.measure('GET READY')>width*.88 and size>10:
            size-=1;self.title_font.configure(size=size)
        self.canvas.delete('all')
        self.canvas.create_text(width/2,height*.19,text='GET READY',font=self.title_font,fill=YELLOW)
        self.readout.place(relx=.1,rely=.34,relwidth=.8,relheight=.58)

    def destroy(self):
        self.hide()
        try:
            self.parent.unbind('<Configure>',self._configure_binding)
            self.parent.unbind('<Unmap>',self._unmap_binding)
        except tk.TclError:pass
        try:self.shade.destroy()
        except tk.TclError:pass
        super().destroy()


class OverlayAnimation(tk.Canvas):
    """Idempotent result overlay: four-second intro, then a stable result."""
    def __init__(self,parent):
        super().__init__(parent,bg=BG,highlightthickness=0,bd=0)
        self._key=None;self._visible=False;self._after=None;self._started=0
        self.title_font=tkfont.Font(self,family='DejaVu Sans',weight='bold',size=48)
        self.name_font=tkfont.Font(self,family='DejaVu Sans',size=20)
        self.score_value=tk.StringVar(value='000.0')
        self.score_unit=tk.StringVar(value='dB SPL')
        self.readout=InstrumentDisplay(self,self.score_value,self.score_unit,
            segment_color=YELLOW,inactive_color='#141900',bg=BG,height=140)
        self.bind('<Configure>',lambda event:self._draw())

    def show(self,outcome,name,score=None,peak_hz=None,estimated=False):
        if outcome not in RESULT_COLORS:raise ValueError('Unknown result outcome')
        if score is not None and (isinstance(score,bool) or not isinstance(score,(int,float)) or not math.isfinite(score)):
            raise ValueError('Result SPL must be finite or missing')
        if peak_hz is not None and (score is None or isinstance(peak_hz,bool) or not isinstance(peak_hz,(int,float)) or not math.isfinite(peak_hz) or peak_hz<0):
            raise ValueError('Peak frequency requires a measured SPL and must be finite and nonnegative')
        _set(self.score_unit,'dB SPL est.' if estimated else 'dB SPL')
        key=(outcome,str(name),None if score is None else float(score),peak_hz)
        if self._visible and key==self._key:return
        self._cancel()
        self._key=key;self._visible=True;self._started=time.monotonic()
        _set(self.score_value,'000.0' if score is None else f'{score:05.1f}')
        self.place(x=0,y=0,relwidth=1,relheight=1)
        self.tk.call('raise',self._w)
        self._animate()

    def hide(self):
        self._cancel();self._visible=False;self._key=None
        self.place_forget()

    def _cancel(self):
        if self._after is not None:
            try:self.after_cancel(self._after)
            except tk.TclError:pass
            self._after=None

    def _animate(self):
        self._after=None
        if not self._visible:return
        self._draw()
        if self._key[0] in ('WINNER','DEFEATED') and time.monotonic()-self._started<4:
            self._after=self.after(50,self._animate)

    def _draw(self):
        if not self._visible or self._key is None:return
        self.delete('all')
        width=max(1,self.winfo_width());height=max(1,self.winfo_height())
        outcome,name,score,peak_hz=self._key;color=RESULT_COLORS[outcome]
        age=max(0,time.monotonic()-self._started)
        animated=outcome in ('WINNER','DEFEATED') and age<4
        entrance=1-(1-min(age/.65,1))**3 if animated else 1
        size=max(16,int(min(height*.21,width/(max(len(outcome),1)*.83))))
        self.title_font.configure(size=size)
        while self.title_font.measure(outcome)>width*.88 and size>12:
            size-=1;self.title_font.configure(size=size)
        self.title_font.configure(size=max(12,int(size*(.68+.32*entrance))))
        self.name_font.configure(size=max(12,min(34,int(height*.055))))
        cx,cy=width/2,height*.28
        self.create_rectangle(0,0,width,height,fill=BG,outline='')
        # Restrained moving streaks/confetti; no sound or generated audio.
        if animated:
            for index in range(20):
                px=((index*.173+age*(.04 if outcome=='WINNER' else -.025))%1)*width
                py=((index*.293+age*.13)%1)*height
                radius=2+(index%3)
                self.create_line(px,py,px+radius*2,py+radius*4,fill=color,width=1)
        margin=width*.11
        self.create_image(cx,height*.065,image=audience_logo(self,min(420,width*.55)))
        self.create_line(margin,height*.12,width-margin,height*.12,fill=color,width=2)
        self.create_line(margin,height*.96,width-margin,height*.96,fill=color,width=2)
        self.create_text(cx+3,cy+3,text=outcome,fill='#26301b' if outcome=='WINNER' else '#301719',font=self.title_font)
        self.create_text(cx,cy,text=outcome,fill=color,font=self.title_font)
        self.create_text(cx,height*.46,text=_elide(name,self.name_font,width*.86),fill=TEXT,font=self.name_font)
        self.readout.place(x=int(width*.12),y=int(height*.55),width=max(1,int(width*.76)),height=max(1,int(height*(.27 if peak_hz is not None else .31))))
        self.create_text(cx,height*(.86 if peak_hz is not None else .92),text='PEAK SPL · dB',fill=MUTED,font=self.name_font)
        if peak_hz is not None:self.create_text(cx,height*.92,text=f'AT {peak_hz:.1f} Hz',fill=YELLOW,font=self.name_font)

    def destroy(self):
        self._cancel()
        super().destroy()


class LaneDisplay(tk.Toplevel):
    """One lane per movable monitor window, sharing the competition snapshot."""
    def __init__(self,root,lane_index):
        if type(lane_index) is not int or lane_index not in (0,1):raise ValueError('Lane must be0 or1')
        super().__init__(root)
        self.lane_index=lane_index
        self.title(f'DBdrag Racing · Audience display · Lane {lane_index+1}')
        self.configure(bg=BG)
        self.geometry(f'{min(1000,self.winfo_screenwidth()-40)}x{min(720,self.winfo_screenheight()-90)}')
        self.minsize(640,440)
        self.fullscreen=False;self._result_key=None;self._snapshot=None
        self.timer_pulse=RoundStartPulse()
        self.event=tk.StringVar();self.round=tk.StringVar();self.clock=tk.StringVar()
        self.name=tk.StringVar();self.system=tk.StringVar();self.class_name=tk.StringVar()
        self.score=tk.StringVar(value='000.0');self.unit=tk.StringVar(value='dB SPL')
        self.event_font=tkfont.Font(self,family='DejaVu Sans',weight='bold',size=20)
        self.name_font=tkfont.Font(self,family='DejaVu Sans',weight='bold',size=26)
        self.info_font=tkfont.Font(self,family='DejaVu Sans',size=13)
        self.system_font=tkfont.Font(self,family='DejaVu Sans',size=25,weight='bold')
        self.columnconfigure(0,weight=1);self.rowconfigure(4,weight=1)
        heading=tk.Frame(self,bg=BG)
        heading.grid(row=0,column=0,sticky='ew',padx=22,pady=(16,8));heading.columnconfigure(0,weight=1)
        self.event_label=tk.Label(heading,textvariable=self.event,bg=BG,fg=TEXT,font=self.event_font,anchor='w')
        self.event_label.grid(row=0,column=0,sticky='ew')
        tk.Label(heading,text=f'LANE {lane_index+1}',bg=BG,fg=YELLOW,font=('DejaVu Sans',24,'bold')).grid(row=0,column=1,padx=(14,0))
        meta=tk.Frame(self,bg=BG)
        meta.grid(row=1,column=0,sticky='ew',padx=22,pady=(0,10));meta.columnconfigure((0,2),weight=1,uniform='timer-sides')
        self.round_label=tk.Label(meta,textvariable=self.round,bg=BG,fg=MUTED,font=self.info_font,anchor='w')
        self.round_label.grid(row=0,column=0,sticky='ew')
        self.clock_label=tk.Label(meta,textvariable=self.clock,bg=BG,fg=YELLOW,font=('DejaVu Sans Mono',25,'bold'))
        self.clock_label.grid(row=0,column=2,sticky='e')
        self.brand_label=tk.Label(meta,image=audience_logo(self,540),bg=BG,bd=0)
        self.brand_label.grid(row=0,column=1,padx=12)
        self.name_label=tk.Label(self,textvariable=self.name,bg=YELLOW,fg=BG,font=self.name_font,anchor='w',padx=12,pady=7)
        self.name_label.grid(row=2,column=0,sticky='ew',padx=20)
        self.system_label=tk.Label(self,textvariable=self.system,bg=BG,fg=TEXT,font=self.system_font,anchor='w')
        self.system_label.grid(row=3,column=0,sticky='ew',padx=24,pady=(7,5))
        InstrumentDisplay(self,self.score,self.unit,segment_color=YELLOW,inactive_color='#141900',bg='#000000',height=240).grid(row=4,column=0,sticky='nsew',padx=20,pady=(4,0))
        tk.Label(self,textvariable=self.unit,bg=BG,fg=MUTED,font=self.info_font).grid(row=5,column=0,pady=(4,8))
        self.class_label=tk.Label(self,textvariable=self.class_name,bg=BG,fg=TEXT,font=self.info_font,anchor='w')
        self.class_label.grid(row=8,column=0,sticky='ew',padx=24,pady=(0,14))
        self.frequency_readout=FrequencyReadout(self,bg=BG)
        self.frequency_readout.grid(row=6,column=0,sticky='w',padx=20)
        self.peak_frequency=tk.StringVar()
        self.peak_font=tkfont.Font(self,family='DejaVu Sans',size=22,weight='bold')
        self.peak_label=tk.Label(self,textvariable=self.peak_frequency,bg=BG,fg=YELLOW,font=self.peak_font,anchor='w')
        self.peak_label.grid(row=7,column=0,sticky='ew',padx=24,pady=(0,8))
        self.overlay=OverlayAnimation(self)
        from audience_results import ResultsList
        self.results_list=ResultsList(self)
        self.countdown_overlay=CountdownOverlay(self)
        self.bind('<Configure>',self._resized)
        self.bind('<F11>',self._toggle_fullscreen)
        self.bind('<Escape>',self._exit_fullscreen)
        self.protocol('WM_DELETE_WINDOW',self._hide)

    def _resized(self,event=None):
        if event is not None and event.widget is not self:return
        if self._snapshot is not None:self._text(self._snapshot)

    def _text(self,snapshot):
        lane=snapshot['lanes'][self.lane_index]
        active=self.lane_index<snapshot.get('lane_count',2)
        width=max(160,self.winfo_width()-48)
        self.name_font.configure(size=max(18,min(40,int(self.winfo_width()/30))))
        _set(self.event,_elide(snapshot.get('event_title') or 'DBdrag Racing',self.event_font,max(100,width-180)))
        self.brand_image=audience_logo(self,min(720,max(100,self.winfo_width()-2*(self.clock_label.winfo_reqwidth()+24)-44)))
        self.brand_label.configure(image=self.brand_image)
        _set(self.round,_elide(' · '.join(filter(None,(snapshot.get('round_title'),snapshot['mode'],snapshot['state'].upper()))),self.info_font,max(40,(width-24-self.brand_image.width())/2-12)))
        _set(self.name,_elide(lane['name'] if active else f'Lane {self.lane_index+1} inactive',self.name_font,width-24))
        self.system_font.configure(size=max(20,min(42,int(self.winfo_width()/40))))
        _set(self.system,_elide(lane['system'] if active else '',self.system_font,width))
        self.frequency_readout.set_frequency(*audience_frequency(snapshot,self.lane_index))
        peak_text=peak_frequency_label(lane,snapshot['mode']) if active else ''
        _set(self.peak_frequency,_elide(peak_text,self.peak_font,width))
        if peak_text:self.peak_label.grid()
        else:self.peak_label.grid_remove()
        _set(self.class_name,_elide(lane['class'] if active else '',self.info_font,width))
        value=lane['score'] if active else None
        _set(self.score,'000.0' if value is None else f'{value:05.1f}')
        tenths=max(0,math.ceil((snapshot.get('countdown_remaining',0) if snapshot['state']=='countdown' else snapshot['remaining'])*10))
        _set(self.clock,f'{tenths//600:02}:{tenths//10%60:02}.{tenths%10}')

    def render(self,snapshot):
        self._snapshot=snapshot
        estimated=bool(snapshot.get('measurement_context') and not snapshot['measurement_context'].get('physical_spl_verified'))
        _set(self.unit,'dB SPL est.' if estimated else 'dB SPL')
        self._text(snapshot)
        self.clock_label.configure(fg=self.timer_pulse.color(snapshot))
        if snapshot['state']=='countdown':self.countdown_overlay.show(snapshot['countdown_remaining'])
        else:self.countdown_overlay.hide()
        lane=snapshot['lanes'][self.lane_index]
        active=self.lane_index<snapshot.get('lane_count',2)
        if snapshot['mode']=='Deathmatch' and snapshot['state']=='finished' and active:
            outcome=lane.get('result','NO RESULT')
            self.overlay.show(outcome,lane['name'],lane.get('peak'),lane.get('peak_hz'),estimated=estimated)
            key=(outcome,lane['name'],snapshot.get('round_title'),snapshot.get('elapsed'))
            if key!=self._result_key:
                self._result_key=key;self.fullscreen=True
                self.attributes('-fullscreen',True)
        else:
            self._result_key=None;self.overlay.hide()

    def _toggle_fullscreen(self,event=None):
        self.fullscreen=not self.fullscreen;self.attributes('-fullscreen',self.fullscreen)
        return 'break'

    def _exit_fullscreen(self,event=None):
        self.fullscreen=False;self.attributes('-fullscreen',False)
        return 'break'

    def _hide(self):
        self._exit_fullscreen();self.overlay.hide();self.results_list.hide();self.countdown_overlay.hide();self.withdraw()

    def close(self):
        self.destroy()
