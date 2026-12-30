# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent operator desk and detachable one- or two-lane audience scoreboard."""
import json
import copy
import math
import os
from datetime import datetime, timezone
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from competition import CompetitionState, HISTORICAL_MODES, MODES, peak_frequency_label, audience_frequency
from competition_exports import export_results
from display_refresh import DisplayRefresh, DEFAULT_UPDATE_HZ
from instrument_widgets import InstrumentDisplay, FrequencyReadout
from branding import audience_logo
from timer_effects import RoundStartPulse

BG = '#101822'
CARD = '#182330'
PLOT = '#0b1118'
TEXT = '#e4edf5'
MUTED = '#91a5b8'
YELLOW = '#f4ff00'
AUDIENCE_BG = '#030812'
AUDIENCE_CARD = '#07101c'
AUDIENCE_YELLOW = '#f4ff00'


def _set(variable, value):
    if variable.get() != value:
        variable.set(value)


def _time_label(seconds):
    tenths = max(0, math.ceil(seconds*10))
    return f'{tenths//600:02}:{(tenths//10)%60:02}.{tenths%10}'


class CompetitionController:
    """One state shared by both windows; only publish_scores supplies readings.

    UI methods, including publish_scores, are called from the Tk thread.
    Acquisition callers must supply verified dB SPL, never raw ADC values.
    """
    def __init__(self, root, settings_path=None, measurement_active=None, round_state_changed=None):
        self.round_state_changed=round_state_changed
        self._notified_round_state=None
        self.root = root
        self.display_refresh=DisplayRefresh(getattr(getattr(root,"display_refresh",None),"hz",DEFAULT_UPDATE_HZ))
        self._reading_snapshot=None
        self.measurement_active=measurement_active or (lambda:False)
        from result_display import IdleResultsPolicy
        self.idle_policy=IdleResultsPolicy()
        self.results_list=None
        self.dashboard_countdown=None
        config_root=Path(os.environ.get('XDG_CONFIG_HOME',Path.home()/'.config'))
        self.path = Path(settings_path or config_root/'dbdrag-racing/competition.json')
        self.load_error = ''
        self._preserve_existing = False
        self.recovery_path = None
        try:
            self.state = CompetitionState.load(self.path)
        except FileNotFoundError:
            self.state = CompetitionState()
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            self.state = CompetitionState()
            self.load_error = 'Saved competition settings could not be loaded.'
            self._preserve_existing = True
        self.controls = self.dashboard = None
        self.lane_displays = {}
        self.live_frequencies=[None,None]
        self.result_overlays = []
        self._dashboard_result_shown = False
        self.closed = False
        self.after_id = None
        self.timer_pulse=RoundStartPulse()
        self.fullscreen = False
        self.controls_fullscreen=False
        self._last_history = None
        self._text_cache = {}
        self._schedule()

    def _window(self, title, width, height):
        window = tk.Toplevel(self.root)
        window.title(title)
        window.configure(bg=BG)
        window.geometry(f'{min(width,window.winfo_screenwidth()-40)}x{min(height,window.winfo_screenheight()-90)}')
        return window

    def show_controls(self):
        if self.controls is not None and self.controls.winfo_exists():
            self.controls.deiconify(); self.controls.lift()
            return
        window = self.controls = self._window('DBdrag Racing · Competition desk', 900, 675)
        window.minsize(780, 600)
        window.bind('<F11>',self._toggle_controls_fullscreen)
        window.bind('<Escape>',self._exit_controls_fullscreen)
        window.protocol('WM_DELETE_WINDOW', self._hide_controls)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(5, weight=1)
        snapshot = self.state.snapshot()
        heading = tk.Frame(window,bg=BG)
        heading.grid(row=0,column=0,sticky='ew',padx=18,pady=(14,10))
        tk.Label(heading,text='Competition desk',bg=BG,fg=TEXT,font=('DejaVu Sans',17,'bold')).pack(side='left')
        self.controls_fullscreen_button=ttk.Button(heading,text='Fullscreen',command=self._toggle_controls_fullscreen)
        self.controls_fullscreen_button.pack(side='right',padx=(5,0))
        for index in (1,0):
            ttk.Button(heading,text=f'Lane {index+1} ↗',command=lambda i=index:self.show_lane_display(i)).pack(side='right',padx=(5,0))
        ttk.Button(heading,text='Audience display ↗',command=self.show_dashboard).pack(side='right',padx=(5,0))
        options = tk.Frame(window,bg=CARD,padx=12,pady=10)
        options.grid(row=1,column=0,sticky='ew',padx=18)
        for column in (1,3):options.columnconfigure(column,weight=1)
        self.event = tk.StringVar(value=snapshot.get('event_title',''))
        self.round = tk.StringVar(value=snapshot.get('round_title',''))
        self.mode = tk.StringVar(value=snapshot['mode'])
        self.duration = tk.StringVar(value=f'{snapshot["duration"]:g}')
        self.lane_count = tk.IntVar(value=snapshot.get('lane_count',2))
        self.detail_entries=[]
        for row,column,label,variable in [(0,0,'Event',self.event),(0,2,'Round',self.round)]:
            tk.Label(options,text=label,bg=CARD,fg=MUTED,font=('DejaVu Sans',9)).grid(row=row,column=column,sticky='w',padx=(0,8))
            entry=ttk.Entry(options,textvariable=variable,width=23)
            entry.grid(row=row,column=column+1,sticky='ew',padx=(0,12),pady=3)
            self.detail_entries.append(entry)
        tk.Label(options,text='Scoring',bg=CARD,fg=MUTED,font=('DejaVu Sans',9)).grid(row=1,column=0,sticky='w')
        self.mode_box=ttk.Combobox(options,textvariable=self.mode,values=MODES,state='readonly',width=23)
        self.mode_box.grid(row=1,column=1,sticky='ew',padx=(0,12),pady=3)
        self.mode_box.bind('<<ComboboxSelected>>',self._mode_changed)
        tk.Label(options,text='Seconds',bg=CARD,fg=MUTED,font=('DejaVu Sans',9)).grid(row=1,column=2,sticky='w')
        timing=tk.Frame(options,bg=CARD)
        timing.grid(row=1,column=3,sticky='ew',pady=3)
        self.duration_entry=ttk.Entry(timing,textvariable=self.duration,width=7)
        self.duration_entry.pack(side='left')
        tk.Label(timing,text='Lanes',bg=CARD,fg=MUTED,font=('DejaVu Sans',9)).pack(side='left',padx=(14,6))
        self.lanes_box=ttk.Combobox(timing,textvariable=self.lane_count,values=(1,2),state='readonly',width=3)
        self.lanes_box.pack(side='left')
        self.lanes_box.bind('<<ComboboxSelected>>',self._lane_count_changed)
        lanes=tk.Frame(window,bg=BG)
        lanes.grid(row=2,column=0,sticky='ew',padx=18,pady=10)
        lanes.columnconfigure((0,1),weight=1,uniform='operator-lanes')
        self.lane_fields=[]
        self.operator_cards=[]
        self.dq_buttons=[]
        self.operator_readouts=[]
        for index,lane in enumerate(snapshot['lanes']):
            card=tk.Frame(lanes,bg=CARD,padx=12,pady=10)
            card.grid(row=0,column=index,sticky='nsew',padx=(0,5) if index==0 else (5,0))
            self.operator_cards.append(card)
            card.columnconfigure(1,weight=1)
            tk.Label(card,text=f'LANE {index+1}',bg=CARD,fg=YELLOW,font=('DejaVu Sans',10,'bold')).grid(row=0,column=0,columnspan=2,sticky='w',pady=(0,7))
            fields={}
            editors=[]
            for row,(key,label,value) in enumerate([
                    ('name','Competitor',lane['name']),('system','System',lane['system']),
                    ('class_name','Class',lane['class']),
                    ('class_ceiling','Ceiling dB','' if lane.get('class_ceiling') is None else f'{lane["class_ceiling"]:g}')],1):
                variable=fields[key]=tk.StringVar(value=value)
                field_label=tk.Label(card,text=label,bg=CARD,fg=MUTED,font=('DejaVu Sans',9))
                field_label.grid(row=row,column=0,sticky='w',padx=(0,8),pady=3)
                editors.append(field_label)
                entry=ttk.Entry(card,textvariable=variable,width=25)
                entry.grid(row=row,column=1,sticky='ew',pady=3)
                self.detail_entries.append(entry)
                editors.append(entry)
            view=tk.Frame(card,bg=CARD)
            view.columnconfigure((0,1),weight=1,uniform="judge-readings")
            variables={key:tk.StringVar() for key in ("name","system","current","score","result_label","status")}
            labels={}
            for row,key in enumerate(("name","system")):
                labels[key]=tk.Label(view,textvariable=variables[key],bg=CARD,fg=TEXT,anchor="w",font=("DejaVu Sans",12 if key=="name" else 10,"bold"))
                labels[key].grid(row=row,column=0,columnspan=2,sticky="ew")
            tk.Label(view,text="LIVE SPL",bg=CARD,fg=MUTED,font=("DejaVu Sans",8,"bold")).grid(row=2,column=0,sticky="w",pady=(6,0))
            variables["result_label"].set("ROUND RESULT")
            tk.Label(view,textvariable=variables["result_label"],bg=CARD,fg=MUTED,font=("DejaVu Sans",8,"bold")).grid(row=2,column=1,sticky="w",pady=(6,0))
            unit=variables['unit']=tk.StringVar(value="dB SPL")
            for column,key in enumerate(("current","score")):
                InstrumentDisplay(view,variables[key],unit,height=65,width=130).grid(row=3,column=column,sticky="ew",padx=(0,4) if column==0 else (4,0))
            labels["status"]=tk.Label(view,textvariable=variables["status"],bg=CARD,fg=MUTED,anchor="w",font=("DejaVu Sans",9))
            labels["status"].grid(row=4,column=0,columnspan=2,sticky="ew",pady=(4,0))
            self.operator_readouts.append({"view":view,"variables":variables,"labels":labels,"editors":editors})
            button=ttk.Button(card,text='Disqualify lane…',command=lambda i=index:self._disqualify(i))
            button.grid(row=5,column=0,columnspan=2,sticky='e',pady=(8,0))
            self.dq_buttons.append(button)
            self.lane_fields.append(fields)
        self.round_measurement_only=tk.BooleanVar(value=self.state.round_measurement_only)
        preferences=tk.Frame(options,bg=CARD)
        preferences.grid(row=2,column=0,columnspan=4,sticky="ew",pady=(3,0))
        ttk.Checkbutton(preferences,text="Measure only during rounds",variable=self.round_measurement_only,command=self._measurement_option_changed).pack(side='left')
        self.countdown_enabled=tk.BooleanVar(value=self.state.countdown_enabled)
        self.countdown_toggle=ttk.Checkbutton(preferences,text="10-second countdown",variable=self.countdown_enabled,command=self._countdown_option_changed)
        self.countdown_toggle.pack(side='left',padx=(14,0))
        self.update_audience_button=ttk.Button(preferences,text="Update audience display",command=self._update_audience)
        self.update_audience_button.pack(side='right')
        action=tk.Frame(window,bg=BG)
        action.grid(row=3,column=0,sticky='ew',padx=18,pady=(0,8))
        self.apply_button=ttk.Button(action,text='Apply details',command=self._apply_details)
        self.apply_button.pack(side='left')
        start_style=ttk.Style(window)
        start_style.configure('StartRound.TButton',background=YELLOW,foreground=PLOT,font=('DejaVu Sans',10,'bold'))
        start_style.map('StartRound.TButton',
                        background=[('disabled',CARD),('pressed','#c4cc00'),('active','#fbff70')],
                        foreground=[('disabled',MUTED),('!disabled',PLOT)])
        self.start_button=ttk.Button(action,text='Start round',command=self._start,style='StartRound.TButton')
        self.start_button.pack(side='left',padx=(14,5))
        self.pause_button=ttk.Button(action,text='Pause',command=self._pause)
        self.pause_button.pack(side='left',padx=5)
        self.finish_button=ttk.Button(action,text='Finish',command=self._finish)
        self.finish_button.pack(side='left',padx=5)
        self.reset_button=ttk.Button(action,text='Reset',command=self._reset)
        self.reset_button.pack(side='left',padx=5)
        self.control_status=tk.StringVar()
        self.control_clock_label=tk.Label(action,textvariable=self.control_status,bg=BG,fg=YELLOW,font=('DejaVu Sans Mono',13,'bold'))
        self.control_clock_label.pack(side='right')
        self.operator_note=self.load_error or getattr(self,'operator_note','Scores accept verified SPL readings only. No measurement feed is connected.')
        self.note=tk.StringVar(value=self.operator_note)
        tk.Label(window,textvariable=self.note,bg=BG,fg=MUTED,font=('DejaVu Sans',8),anchor='w',justify='left',wraplength=740).grid(row=4,column=0,sticky='ew',padx=18,pady=(0,8))
        history=tk.Frame(window,bg=CARD,padx=10,pady=8)
        history.grid(row=5,column=0,sticky='nsew',padx=18,pady=(0,14))
        history.columnconfigure(0,weight=1);history.rowconfigure(1,weight=1)
        tk.Label(history,text='Completed rounds',bg=CARD,fg=MUTED,font=('DejaVu Sans',9,'bold')).grid(row=0,column=0,sticky='w')
        history_actions=tk.Frame(history,bg=CARD)
        history_actions.grid(row=0,column=1,sticky='e')
        self.history_buttons={}
        for key,label,command in [('rerun','Rerun round',self._rerun_history),('dq','Disqualify…',self._disqualify_history),('restore','Restore…',self._restore_history),('clear','Clear list…',self._clear_history)]:
            button=ttk.Button(history_actions,text=label,command=command)
            button.pack(side='left',padx=(4,0))
            self.history_buttons[key]=button
        self.export_button=ttk.Menubutton(history_actions,text='Export ▾')
        self.export_button.pack(side='left',padx=(4,0))
        self.export_menu=tk.Menu(self.export_button,tearoff=False)
        for label,scope in [('Selected round…','round'),('Selected competitor…','single'),('All results…','all')]:
            self.export_menu.add_command(label=label,command=lambda value=scope:self._export_result(value))
        self.export_button.configure(menu=self.export_menu)
        style=ttk.Style(window)
        style.configure('Results.Treeview',background=PLOT,fieldbackground=PLOT,foreground=TEXT,rowheight=24,font=('DejaVu Sans',9),borderwidth=0)
        style.map('Results.Treeview',background=[('selected','#353c1b')],foreground=[('selected',YELLOW)])
        style.configure('Results.Treeview.Heading',background=CARD,foreground=MUTED,font=('DejaVu Sans',9,'bold'))
        columns=[('competitor','Competitor',155,100),('system','System',145,80),('spl','SPL',68,56),('hz','Peak Hz',68,56),('status','Status',95,75)]
        self.history_table=ttk.Treeview(history,columns=[item[0] for item in columns],show='tree headings',selectmode='browse',height=2,style='Results.Treeview')
        self.history_table.heading('#0',text='Run / lane')
        self.history_table.column('#0',width=180,minwidth=125,stretch=True)
        for key,label,width,minimum in columns:
            self.history_table.heading(key,text=label)
            self.history_table.column(key,width=width,minwidth=minimum,anchor='e' if key in ('spl','hz') else 'w',stretch=key in ('round','competitor','system','status'))
        self.history_table.grid(row=1,column=0,columnspan=2,sticky='nsew',pady=(7,0))
        history_scroll=ttk.Scrollbar(history,orient='vertical',command=self.history_table.yview)
        history_scroll.grid(row=1,column=2,sticky='ns',pady=(7,0))
        self.history_table.configure(yscrollcommand=history_scroll.set)
        self.history_table.tag_configure('dq',foreground='#ff8b70')
        self.history_table.tag_configure('run',background='#2c301b',foreground=YELLOW,font=('DejaVu Sans',9,'bold'))
        self.history_table.bind('<<TreeviewSelect>>',lambda event:self._history_selection_changed())
        self.history_detail=tk.StringVar(value='Select a run to rerun/export, or a lane result to disqualify/restore.')
        tk.Label(history,textvariable=self.history_detail,bg=CARD,fg=MUTED,font=('DejaVu Sans',8),anchor='w',wraplength=700).grid(row=2,column=0,columnspan=3,sticky='ew',pady=(3,0))
        self.idle_results=tk.BooleanVar(value=self.state.idle_results)
        ttk.Checkbutton(history,text='Show results when idle (10 s after finish)',variable=self.idle_results,command=self._idle_results_changed).grid(row=3,column=0,columnspan=2,sticky='w',pady=(6,0))
        self._last_history=None
        self._mode_changed();self._lane_count_changed();self._refresh()
        try:window.attributes('-zoomed',True)
        except tk.TclError:window.geometry(f'{window.winfo_screenwidth()}x{max(600,window.winfo_screenheight()-80)}+0+0')

    def _countdown_option_changed(self):
        if self.state.state in ('countdown','running','paused'):
            self.countdown_enabled.set(self.state.countdown_enabled)
            return
        self.state.countdown_enabled=self.countdown_enabled.get()
        self._save();self._refresh()

    def _update_audience(self):
        if self.state.state not in ('countdown','running','paused'):
            if not self._apply_details():return
        self._refresh()

    def _measurement_option_changed(self):
        self.state.round_measurement_only=self.round_measurement_only.get()
        self._save();self._refresh()

    def _idle_results_changed(self):
        self.state.idle_results=self.idle_results.get()
        self._save();self._refresh()

    def show_lane_display(self,index):
        if index not in (0,1):raise ValueError('Lane index must be 0 or 1.')
        from result_display import LaneDisplay
        window=self.lane_displays.get(index)
        if window is None or not window.winfo_exists():
            window=self.lane_displays[index]=LaneDisplay(self.root,index)
        window.deiconify()
        window.render(self.state.snapshot())
        window.lift()
        return window

    def show_dashboard(self):
        if self.dashboard is not None and self.dashboard.winfo_exists():
            self.dashboard.deiconify();self.dashboard.lift()
            return
        window=self.dashboard=self._window('DBdrag Racing · Audience display',1024,720)
        window.minsize(720,480)
        window.configure(bg=AUDIENCE_BG)
        # Intentionally no transient() binding: drag this window to any monitor.
        window.protocol('WM_DELETE_WINDOW',self._hide_dashboard)
        window.bind('<F11>',self._toggle_fullscreen)
        window.bind('<Escape>',self._exit_fullscreen)
        window.columnconfigure(0,weight=1);window.rowconfigure(2,weight=1)
        heading=tk.Frame(window,bg=AUDIENCE_BG)
        heading.grid(row=0,column=0,sticky='ew',padx=24,pady=(18,10))
        heading.columnconfigure(0,weight=1)
        self.audience_event=tk.StringVar()
        self.event_label=tk.Label(heading,textvariable=self.audience_event,bg=AUDIENCE_BG,fg=TEXT,font=('DejaVu Sans',22,'bold'),anchor='w')
        self.event_label.grid(row=0,column=0,sticky='ew')
        meta=tk.Frame(window,bg=AUDIENCE_BG)
        meta.grid(row=1,column=0,sticky='ew',padx=24,pady=(0,14));meta.columnconfigure((0,2),weight=1,uniform='timer-sides')
        self.audience_round=tk.StringVar();self.audience_state=tk.StringVar();self.audience_clock=tk.StringVar()
        self.round_label=tk.Label(meta,textvariable=self.audience_round,bg=AUDIENCE_BG,fg=MUTED,font=('DejaVu Sans',13),anchor='w')
        self.round_label.grid(row=0,column=0,sticky='w')
        tk.Label(meta,textvariable=self.audience_state,bg=AUDIENCE_BG,fg=AUDIENCE_YELLOW,font=('DejaVu Sans',12,'bold')).grid(row=1,column=0,sticky='w',pady=(6,0))
        self.clock_label=tk.Label(meta,textvariable=self.audience_clock,bg=AUDIENCE_BG,fg=AUDIENCE_YELLOW,font=('DejaVu Sans Mono',36,'bold'))
        self.clock_label.grid(row=0,column=2,rowspan=2,sticky='e')
        self.brand_label=tk.Label(meta,image=audience_logo(window,480),bg=AUDIENCE_BG,bd=0)
        self.brand_label.grid(row=0,column=1,rowspan=2,padx=12)
        panels=tk.Frame(window,bg=AUDIENCE_BG)
        panels.grid(row=2,column=0,sticky='nsew',padx=20,pady=(0,20))
        panels.columnconfigure((0,1),weight=1,uniform='audience-lanes');panels.rowconfigure(0,weight=1)
        from result_display import OverlayAnimation
        self.result_overlays=[]
        self.audience_lanes=[]
        self.audience_peak_labels=[]
        self.audience_frequency_readouts=[]
        for index in range(2):
            card=tk.Frame(panels,bg=AUDIENCE_CARD,padx=14,pady=14,highlightthickness=1,highlightbackground='#26301b')
            card.grid(row=0,column=index,sticky='nsew',padx=(0,6) if index==0 else (6,0))
            card.columnconfigure(0,weight=1);card.rowconfigure(3,weight=1)
            tk.Label(card,text=f'LANE {index+1}',bg=AUDIENCE_CARD,fg=AUDIENCE_YELLOW,font=('DejaVu Sans',24,'bold')).grid(row=0,column=0,sticky='w')
            variables={key:tk.StringVar() for key in ('name','system','class','score','unit','dq','peak_frequency')}
            name=tk.Label(card,textvariable=variables['name'],bg=AUDIENCE_YELLOW,fg=AUDIENCE_BG,font=('DejaVu Sans',26,'bold'),anchor='w',padx=10,pady=5)
            name.grid(row=1,column=0,sticky='ew',pady=(10,2))
            system=tk.Label(card,textvariable=variables['system'],bg=AUDIENCE_CARD,fg=TEXT,font=('DejaVu Sans',22,'bold'),anchor='w')
            system.grid(row=2,column=0,sticky='ew',pady=(0,12))
            reading=InstrumentDisplay(card,variables['score'],variables['unit'],height=180,
                                      bg='#000000',segment_color=AUDIENCE_YELLOW,inactive_color='#141900')
            reading.grid(row=3,column=0,sticky='nsew')
            tk.Label(card,textvariable=variables['unit'],bg=AUDIENCE_CARD,fg=MUTED,font=('DejaVu Sans',12)).grid(row=4,column=0,pady=(5,14))
            frequency_readout=FrequencyReadout(card,bg=AUDIENCE_CARD)
            frequency_readout.grid(row=5,column=0,sticky='w')
            self.audience_frequency_readouts.append(frequency_readout)
            peak_label=tk.Label(card,textvariable=variables['peak_frequency'],bg=AUDIENCE_CARD,fg=AUDIENCE_YELLOW,font=('DejaVu Sans',18,'bold'),anchor='w')
            peak_label.grid(row=6,column=0,sticky='ew',pady=(0,5))
            self.audience_peak_labels.append(peak_label)
            class_label=tk.Label(card,textvariable=variables['class'],bg=AUDIENCE_CARD,fg=TEXT,font=('DejaVu Sans',13,'bold'),anchor='w')
            class_label.grid(row=7,column=0,sticky='ew')
            tk.Label(card,textvariable=variables['dq'],bg=AUDIENCE_CARD,fg='#f0ba65',font=('DejaVu Sans',12,'bold'),anchor='w').grid(row=8,column=0,sticky='ew',pady=(6,0))
            self.audience_lanes.append((variables,name,system,card,class_label))
            self.result_overlays.append(OverlayAnimation(card))
        from audience_results import ResultsList
        self.results_list=ResultsList(window)
        from result_display import CountdownOverlay
        self.dashboard_countdown=CountdownOverlay(window)
        window.bind('<Configure>',self._resize_dashboard)
        self._refresh();window.focus_set()

    def _resize_dashboard(self,event=None):
        if self.dashboard is None:return
        if event is not None and event.widget is not self.dashboard:return
        width,height=self.dashboard.winfo_width(),self.dashboard.winfo_height()
        for _,name,system,card,_ in self.audience_lanes:
            name.configure(font=('DejaVu Sans',max(16,min(34,int(width/40))),'bold'),wraplength=0)
            system.configure(wraplength=0,font=('DejaVu Sans',max(16,min(36,int(width/46))),'bold'))
        self.clock_label.configure(font=('DejaVu Sans Mono',max(26,min(54,int(height/17))),'bold'))
        self.brand_image=audience_logo(self.dashboard,min(720,max(100,width-2*(self.clock_label.winfo_reqwidth()+24)-48)))
        self.brand_label.configure(image=self.brand_image)
        self._text_cache.clear()
        self._refresh()

    def _fit(self,widget,text,width):
        text=' '.join(text.split())
        font=widget.cget('font');width=max(20,int(width))
        key=(str(font),text,width)
        if key in self._text_cache:return self._text_cache[key]
        def measure(value):return int(widget.tk.call('font','measure',font,value))
        if measure(text)<=width:result=text
        else:
            low,high=0,len(text)
            while low<high:
                middle=(low+high+1)//2
                if measure(text[:middle]+'…')<=width:low=middle
                else:high=middle-1
            result=text[:low].rstrip()+'…'
        self._text_cache[key]=result
        return result

    def _lane_count_changed(self,event=None):
        count=self.lane_count.get()
        self._arrange_cards(self.operator_cards,count)

    @staticmethod
    def _arrange_cards(cards,count):
        cards[0].grid_configure(columnspan=2 if count==1 else 1,padx=0 if count==1 else (0,6))
        if count==1:cards[1].grid_remove()
        else:cards[1].grid()

    def _mode_changed(self,event=None):
        historical=self.mode.get() in HISTORICAL_MODES
        if self.mode.get()=='Deathmatch':
            self.lane_count.set(2);self._lane_count_changed()
        self.lanes_box.configure(state='disabled' if self.mode.get()=='Deathmatch' or self.state.state in ('countdown','running','paused') else 'readonly')
        if hasattr(self,'note'):
            suffix=' Deathmatch uses two competitors; open split or separate lane displays.' if self.mode.get()=='Deathmatch' else ''
            self.note.set(self.operator_note+suffix)
        if historical:self.duration.set('30')
        self.duration_entry.configure(state='disabled' if historical else 'normal')

    def _apply_details(self,notify=True):
        try:
            duration=float(self.duration.get())
            lanes=[]
            for fields in self.lane_fields:
                lane={key:value.get().strip() for key,value in fields.items()}
                lane['class_ceiling']=float(lane['class_ceiling']) if lane['class_ceiling'] else None
                lanes.append(lane)
            # Validate the complete edit before changing the shared live state.
            candidate=CompetitionState(mode=self.mode.get(),duration=duration,lanes=lanes,
                                       lane_count=self.lane_count.get(),
                                       event_title=self.event.get().strip(),round_title=self.round.get().strip(),idle_results=self.state.idle_results,round_measurement_only=self.state.round_measurement_only,countdown_enabled=self.state.countdown_enabled)
            if self.state.state in ('countdown','running','paused'):
                raise ValueError('Finish or reset the round before editing its details.')
            if self.state.state=='finished' and candidate.settings()!=self.state.settings():
                self.state.reset()
            self.state.configure(mode=candidate.mode,duration=candidate.duration,lane_count=candidate.lane_count)
            for index,lane in enumerate(lanes):self.state.set_lane(index,**lane)
            self.state.event_title=candidate.event_title;self.state.round_title=candidate.round_title
            self._persist()
            self._refresh()
            return True
        except (ValueError,TypeError,OSError) as exc:
            if notify:messagebox.showerror('Competition details',str(exc),parent=self.controls)
            return False

    def _start(self):
        if not self._apply_details():return
        try:
            if self.state.countdown_enabled:self.state.begin_countdown(10)
            else:self.state.start()
            if self.state.mode=='Deathmatch':
                displays=[self.dashboard,*self.lane_displays.values()]
                if not any(window is not None and window.winfo_exists() and window.state()!='withdrawn' for window in displays):
                    self.show_dashboard()
            self._refresh()
        except ValueError as exc:messagebox.showerror('Start round',str(exc),parent=self.controls)

    def _pause(self):
        try:
            if self.state.state=='paused':self.state.resume()
            else:self.state.pause()
        except ValueError:
            # The clock can complete the round between rendering and clicking.
            pass
        if self.state.state=='finished':self._save()
        self._refresh()

    def _finish(self):
        self.state.finish();self._save();self._refresh()

    def _reset(self):
        if self.state.state=='finished':
            try:self._commit_history_change(self.state.reset)
            except (ValueError,OSError) as exc:
                messagebox.showerror('New round',str(exc),parent=self.controls)
                return
            self._refresh()
            self.note.set('New round ready. Edit the competitors, then press Start round. Completed results remain saved.')
        else:self.state.reset();self._refresh()

    def _disqualify(self,index):
        reason=simpledialog.askstring('Disqualify lane',f'Reason for lane {index+1}:',parent=self.controls)
        if reason is not None:
            try:self.state.disqualify(index,reason.strip() or 'Operator decision')
            except ValueError as exc:
                messagebox.showinfo('Round completed',str(exc),parent=self.controls)
            self._refresh()

    def publish_live_frequencies(self,frequencies):
        if not isinstance(frequencies,(list,tuple)) or len(frequencies)!=2:
            raise ValueError('Expected two live frequencies')
        if any(value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or value<0) for value in frequencies):
            raise ValueError('Live frequencies must be finite and nonnegative')
        if self.state.state!='running' and (self.state.round_measurement_only or not self.measurement_active()):return False
        self.live_frequencies=[value if index<self.state.lane_count else None for index,value in enumerate(frequencies)]
        self._refresh(force_readings=False)
        return True

    def publish_scores(self,scores,frequencies=None,measurement_context=None):
        if self.state.state!='running':return False
        previous=self.state.state
        self.state.feed(scores,frequencies,measurement_context=measurement_context)
        if frequencies is not None:self.live_frequencies=list(frequencies)+[None]*(2-len(frequencies))
        if previous!='finished' and self.state.state=='finished':self._save()
        self._refresh(force_readings=False)

    def _save(self):
        try:self._persist()
        except (OSError,ValueError):
            if self.controls is not None:self.note.set('Competition settings could not be saved.')

    def _persist(self):
        if self._preserve_existing:
            original=self.path.read_bytes()
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            backup=self.path.with_name(self.path.name+'.recovery-'+stamp+'.bak')
            # Never overwrite a recovery file or the unreadable original.
            fd=os.open(backup,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            try:
                with os.fdopen(fd,'wb') as stream:
                    stream.write(original);stream.flush();os.fsync(stream.fileno())
            except BaseException:
                backup.unlink(missing_ok=True)
                raise
            self.recovery_path=backup
            self._preserve_existing=False
        self.state.save(self.path)

    def _refresh(self,force_readings=True):
        snapshot=self.state.snapshot()
        status=snapshot['state']
        snapshot['live_frequencies']=list(self.live_frequencies)
        changed=self._reading_snapshot is None or self._reading_snapshot['state']!=status
        if self.display_refresh.due(force=force_readings or changed):
            self._reading_snapshot=copy.deepcopy(snapshot)
        else:
            snapshot['lanes']=self._reading_snapshot['lanes']
            snapshot['live_frequencies']=self._reading_snapshot['live_frequencies']
        estimated=bool(snapshot.get('measurement_context') and not snapshot['measurement_context'].get('physical_spl_verified'))
        spl_unit='dB SPL est.' if estimated else 'dB SPL'
        if status=='ready' and self.state.round_measurement_only:self.live_frequencies=[None,None]
        state_key=(status,self.state.round_measurement_only)
        if state_key!=self._notified_round_state:
            self._notified_round_state=state_key
            if self.round_state_changed is not None:self.round_state_changed(snapshot,self.state.round_measurement_only)
        if status!='finished':self._dashboard_result_shown=False
        show_results=self.idle_policy.visible(snapshot,self.state.idle_results,bool(self.measurement_active()))
        clock=_time_label(snapshot.get('countdown_remaining',0) if status=='countdown' else snapshot['remaining'])
        if self.controls is not None and self.controls.winfo_exists():
            _set(self.control_status,f'{status.upper()}  {clock}')
            self.control_clock_label.configure(fg=self.timer_pulse.color(snapshot))
            running=status in ('countdown','running','paused')
            measuring=status in ('running','paused')
            self.start_button.configure(state='disabled' if running else 'normal')
            self.reset_button.configure(text='New round' if status=='finished' else 'Reset')
            self.pause_button.configure(state='normal' if measuring else 'disabled',text='Resume' if status=='paused' else 'Pause')
            self.finish_button.configure(state='normal' if measuring else 'disabled')
            self.apply_button.configure(state='disabled' if running else 'normal')
            self.countdown_toggle.configure(state='disabled' if running else 'normal')
            self.mode_box.configure(state='disabled' if running else 'readonly')
            self.lanes_box.configure(state='disabled' if running or self.mode.get()=='Deathmatch' else 'readonly')
            for entry in self.detail_entries:entry.configure(state='disabled' if running else 'normal')
            self.duration_entry.configure(state='disabled' if running or self.mode.get() in HISTORICAL_MODES else 'normal')
            for button in self.dq_buttons:button.configure(state='normal' if measuring else 'disabled')
            for index,(readout,lane) in enumerate(zip(self.operator_readouts,snapshot['lanes'])):
                view=readout['view'];variables=readout['variables']
                _set(variables['unit'],spl_unit)
                displaying=status in ('countdown','running','paused','finished')
                for editor in readout['editors']:
                    if displaying:editor.grid_remove()
                    else:editor.grid()
                if displaying:view.grid(row=1,column=0,columnspan=2,rowspan=4,sticky='nsew')
                else:view.grid_remove()
                available=max(120,self.operator_cards[index].winfo_width()-30)
                for key in ('name','system'):
                    _set(variables[key],self._fit(readout['labels'][key],lane[key],available))
                for key in ('current','score'):
                    value=lane[key]
                    _set(variables[key],'000.0' if value is None else f'{value:05.1f}')
                _set(variables['result_label'],'FINAL RESULT' if status=='finished' else 'ROUND RESULT')
                if status=='countdown':detail='Get ready · Starting in '+str(math.ceil(snapshot['countdown_remaining']))+' seconds'
                elif lane.get('disqualified'):detail='DISQUALIFIED'
                elif not lane.get('sample_count'):detail='Awaiting measurements' if status!='finished' else 'No measured result'
                else:
                    detail=f'Peak {lane["peak"]:.1f} dB SPL'
                    if lane.get('peak_hz') is not None:detail+=f' · {lane["peak_hz"]:.1f} Hz'
                    if lane.get('result') in ('WINNER','DEFEATED','DRAW'):detail+=' · '+lane['result']
                    elif status=='paused':detail+=' · PAUSED'
                    elif status=='finished':detail+=' · FINISHED'
                    if lane['current'] is None:detail+=' · Signal unavailable'
                _set(variables['status'],self._fit(readout['labels']['status'],detail,available))

            history=self.state.history
            if history!=self._last_history:
                selected=self.history_table.selection()
                expanded={iid:self.history_table.item(iid,'open') for iid in self.history_table.get_children()}
                self.history_table.delete(*self.history_table.get_children())
                for record_index in reversed(range(len(history))):
                    record=history[record_index]
                    run_id=f'r{record_index}'
                    opponents=' vs '.join(lane['name'] for lane in record['lanes'])
                    self.history_table.insert('','end',iid=run_id,text=f'Run {record_index+1} · {record.get("round_title") or record["mode"]}',values=(opponents,'','','','COMPLETED'),open=expanded.get(run_id,True),tags=('run',))
                    for lane_index,lane in enumerate(record['lanes']):
                        score=lane.get('measured_score',lane.get('score'))
                        hz=lane.get('peak_hz')
                        result='DQ' if lane.get('disqualified') else ('NO RESULT' if score is None else lane.get('result','SAVED'))
                        if result=='NO RESULT' and score is not None and record['mode']!='Deathmatch':result='SAVED'
                        if record.get('measurement_context') and not record['measurement_context'].get('physical_spl_verified'):result+=' · EST.'
                        values=(lane['name'],lane['system'],'000.0' if score is None else f'{score:.1f}','' if hz is None else f'{hz:.1f}',result)
                        self.history_table.insert(run_id,'end',iid=f'r{record_index}:l{lane_index}',text=f'Lane {lane_index+1}',values=values,tags=('dq',) if lane.get('disqualified') else ())
                if selected and self.history_table.exists(selected[0]):self.history_table.selection_set(selected[0])
                self._last_history=history
            self._history_selection_changed()
        for window in self.lane_displays.values():
            if window.winfo_exists() and window.state()!='withdrawn':
                window.render(snapshot)
                if show_results:window.results_list.show(self.state.history,snapshot.get('event_title',''))
                else:window.results_list.hide()
        if self.dashboard is not None and self.dashboard.winfo_exists():
            width=self.dashboard.winfo_width()
            count=snapshot.get('lane_count',2)
            self._arrange_cards([lane[3] for lane in self.audience_lanes],count)
            _set(self.audience_event,self._fit(self.event_label,snapshot.get('event_title') or 'Competition',width-70))
            round_text=' · '.join(filter(None,(snapshot.get('round_title'),snapshot['mode'])))
            _set(self.audience_round,self._fit(self.round_label,round_text,max(40,(width-72-self.brand_label.winfo_reqwidth())/2-12)))
            self.clock_label.configure(fg=self.timer_pulse.color(snapshot))
            _set(self.audience_state,'GET READY' if status=='countdown' else status.upper());_set(self.audience_clock,clock)
            for index,((variables,name,system,card,class_label),lane) in enumerate(zip(self.audience_lanes,snapshot['lanes'])):
                available=max(60,(width-52)/count-48)
                for key,label in [('name',name),('system',system),('class',class_label)]:
                    _set(variables[key],self._fit(label,lane[key],available))
                _set(variables['score'],'000.0' if lane['score'] is None else f'{lane["score"]:05.1f}')
                peak_text=peak_frequency_label(lane,snapshot['mode'])
                _set(variables['peak_frequency'],self._fit(self.audience_peak_labels[index],peak_text,available))
                if peak_text:self.audience_peak_labels[index].grid()
                else:self.audience_peak_labels[index].grid_remove()
                self.audience_frequency_readouts[index].set_frequency(*audience_frequency(snapshot,index))
                _set(variables['unit'],spl_unit)
                _set(variables['dq'],'DISQUALIFIED' if lane.get('disqualified') else '')
                result=lane.get('result')
                if snapshot['mode']=='Deathmatch' and status=='finished' and result in ('WINNER','DEFEATED','DRAW','NO RESULT') and lane.get('active',True):
                    self.result_overlays[index].show(result,lane['name'],lane.get('peak'),lane.get('peak_hz'),estimated=estimated)
                else:self.result_overlays[index].hide()
            if snapshot['mode']=='Deathmatch' and status=='finished' and not self._dashboard_result_shown and self.dashboard.state()!='withdrawn':
                self._dashboard_result_shown=True
                self.fullscreen=True
                self.dashboard.attributes('-fullscreen',True)

        if self.results_list is not None:
            if show_results and self.dashboard.state()!='withdrawn':self.results_list.show(self.state.history,snapshot.get('event_title',''))
            else:self.results_list.hide()

        if self.dashboard_countdown is not None:
            if status=='countdown' and self.dashboard.state()!='withdrawn':self.dashboard_countdown.show(snapshot['countdown_remaining'])
            else:self.dashboard_countdown.hide()

    def _selected_history(self,notify=False):
        selected=self.history_table.selection()
        if not selected:
            if notify:messagebox.showinfo('Completed rounds','Select a run or competitor result first.',parent=self.controls)
            return None
        try:
            record_text,separator,lane_text=selected[0].partition(':')
            record_index=int(record_text[1:])
            lane_index=int(lane_text[1:]) if separator else None
            record=self.state.history[record_index]
            return record_index,lane_index,record
        except (ValueError,IndexError):return None

    def _history_selection_changed(self):
        selected=self._selected_history()
        busy=self.state.state in ('countdown','running','paused')
        dq=bool(selected and selected[1] is not None and selected[2]['lanes'][selected[1]].get('disqualified'))
        for key,button in self.history_buttons.items():
            enabled=selected is not None and (key=='export' or not busy)
            if key=='clear':enabled=bool(self.state.history) and not busy
            if key in ('dq','restore') and selected and selected[1] is None:enabled=False
            if key=='dq' and dq:enabled=False
            if key=='restore' and not dq:enabled=False
            button.configure(state='normal' if enabled else 'disabled')
        self.export_menu.entryconfigure(0,state='normal' if selected else 'disabled')
        self.export_menu.entryconfigure(1,state='normal' if selected and selected[1] is not None else 'disabled')
        self.export_menu.entryconfigure(2,state='normal' if self.state.history else 'disabled')
        if not selected:_set(self.history_detail,'Select a run or expand it to select a competitor. Export also offers all results.')
        if selected:
            record=selected[2];lane=record['lanes'][selected[1]] if selected[1] is not None else {}
            detail=' · '.join(filter(None,(record.get('event_title'),record['mode'],lane.get('class'),lane.get('disqualification_reason') if dq else '')))
            if selected[1] is None:detail+=' · '+' vs '.join(item['name'] for item in record['lanes'])
            if busy:detail='Finish or reset the active round before changing results. '+detail
            _set(self.history_detail,detail)

    def _commit_history_change(self,change):
        previous=copy.deepcopy(self.state.__dict__)
        try:
            result=change()
            self._persist()
            return result
        except (ValueError,OSError):
            self.state.__dict__.clear();self.state.__dict__.update(previous)
            raise

    def _change_history_dq(self,restore=False):
        selected=self._selected_history(notify=True)
        if not selected:return
        index,lane_index,record=selected
        if lane_index is None:
            messagebox.showinfo('Select competitor','Expand the run and select a lane result to change its qualification.',parent=self.controls)
            return
        lane=record['lanes'][lane_index]
        title='Restore result' if restore else 'Disqualify result'
        reason=simpledialog.askstring(title,f'Reason for {"restoring" if restore else "disqualifying"} {lane["name"]}:',parent=self.controls)
        if reason is None:return
        try:
            if index>=len(self.state.history) or self.state.history[index]!=record:
                raise ValueError('Results changed. Select the result again.')
            method=self.state.restore_history_lane if restore else self.state.disqualify_history
            self._commit_history_change(lambda:method(index,lane_index,reason.strip() or 'Operator decision'))
            self._refresh()
        except (ValueError,OSError) as exc:messagebox.showerror(title,str(exc),parent=self.controls)

    def _disqualify_history(self):self._change_history_dq()

    def _restore_history(self):self._change_history_dq(restore=True)

    def _rerun_history(self):
        selected=self._selected_history(notify=True)
        if not selected:return
        try:
            snapshot=self._commit_history_change(lambda:self.state.prepare_rerun(selected[0]))
            self.event.set(snapshot['event_title']);self.round.set(snapshot['round_title'])
            self.mode.set(snapshot['mode']);self.duration.set(f'{snapshot["duration"]:g}')
            self.lane_count.set(snapshot['lane_count'])
            for fields,lane in zip(self.lane_fields,snapshot['lanes']):
                for key,variable in fields.items():
                    value=lane['class'] if key=='class_name' else lane[key]
                    variable.set('' if value is None else str(value))
            self._mode_changed();self._lane_count_changed();self._refresh()
            self.note.set('Rerun loaded. Press Start round when ready; the original result remains saved.')
        except (ValueError,OSError) as exc:messagebox.showerror('Rerun round',str(exc),parent=self.controls)

    def _clear_history(self):
        if self.state.state in ('countdown','running','paused') or not self.state.history:return
        if not messagebox.askyesno('Clear competition list',
                'Delete all completed rounds from the competition list? A recovery backup will be kept. Event and competitor details will remain.',
                parent=self.controls):return
        try:
            # Preserve an exact copy before committing the destructive change.
            self._persist()
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            backup=self.path.with_name(self.path.name+'.before-clear-'+stamp+'.bak')
            with backup.open('xb') as stream:stream.write(self.path.read_bytes())
            self._commit_history_change(self.state.clear_history)
            self._refresh()
            self.note.set('Competition list cleared. Recovery backup: '+str(backup))
        except (ValueError,OSError) as exc:messagebox.showerror('Clear competition list',str(exc),parent=self.controls)

    def _export_result(self,scope='round'):
        selected=None if scope=='all' else self._selected_history(notify=True)
        if scope!='all' and not selected:return
        if scope=='single' and selected[1] is None:return
        records=self.state.history
        if not records:return
        record_index=None if selected is None else selected[0]
        lane_index=selected[1] if scope=='single' else None
        name=filedialog.asksaveasfilename(parent=self.controls,title='Export '+{'round':'round','single':'competitor result','all':'all results'}[scope],
            defaultextension='.csv',filetypes=[('Spreadsheet CSV','*.csv'),('Full result JSON','*.json')])
        if not name:return
        try:
            export_results(name,records,record_index,lane_index)
            self.note.set('Results exported to '+name)
        except (OSError,ValueError) as exc:messagebox.showerror('Export results',str(exc),parent=self.controls)

    def _schedule(self):
        if self.closed:return
        previous=self.state.state
        self.state.tick();self._refresh(force_readings=False)
        if previous!='finished' and self.state.state=='finished':self._save()
        self.after_id=self.root.after(100,self._schedule)

    def _toggle_controls_fullscreen(self,event=None):
        self.controls_fullscreen=not self.controls_fullscreen
        self.controls.attributes('-fullscreen',self.controls_fullscreen)
        self.controls_fullscreen_button.configure(text='Windowed' if self.controls_fullscreen else 'Fullscreen')
        return 'break'

    def _exit_controls_fullscreen(self,event=None):
        self.controls_fullscreen=False
        self.controls.attributes('-fullscreen',False)
        self.controls_fullscreen_button.configure(text='Fullscreen')
        return 'break'

    def _toggle_fullscreen(self,event=None):
        self.fullscreen=not self.fullscreen
        self.dashboard.attributes('-fullscreen',self.fullscreen)
        return 'break'

    def _exit_fullscreen(self,event=None):
        self.fullscreen=False;self.dashboard.attributes('-fullscreen',False)
        return 'break'

    def _hide_dashboard(self):
        self._exit_fullscreen();self.dashboard.withdraw()
        if self.results_list is not None:self.results_list.hide()
        if self.dashboard_countdown is not None:self.dashboard_countdown.hide()

    def _hide_controls(self):
        if self.state.state not in ('countdown','running','paused'):self._apply_details(notify=False)
        self._save();self.controls.withdraw()

    def close(self):
        if self.closed:return
        self.closed=True
        if self.after_id is not None:
            try:self.root.after_cancel(self.after_id)
            except tk.TclError:pass
            self.after_id=None
        self._save()
        for window in self.lane_displays.values():
            try:window.close()
            except tk.TclError:pass
        self.lane_displays.clear()
        for overlay in self.result_overlays:
            try:overlay.hide()
            except tk.TclError:pass
        for window in (self.controls,self.dashboard):
            if window is not None:
                try:window.destroy()
                except tk.TclError:pass
        self.controls=self.dashboard=None
