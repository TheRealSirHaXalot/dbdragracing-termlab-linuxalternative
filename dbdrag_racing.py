#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Two-lane measurement interface and competition controls."""
import json
import math
import argparse
import logging
import faulthandler
import sys
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

from acquisition import capture_progressive
from spectrum_analysis import Spectrum
from input_sources import PROFILES, describe_capture
import sensor_config
from display_refresh import DisplayRefresh, UPDATE_RATES, DEFAULT_UPDATE_HZ
from instrument_widgets import InstrumentDisplay, SPLMeter
from plot_model import band_levels, dominant_frequency
import plot_widgets
from live_analysis import RollingAnalyzer
from hold_processing import HoldProcessor
from pressure_processing import PressureProcessor


def _plot_channels(block):
    """Draw the two operator inputs from each six-input acquisition scan."""
    mapping=block.get('pressure_measurement',{}).get('context',{}).get('adc_channels',block.get('display_channels'))
    return list(mapping) if mapping is not None else sorted(block['channels'])[:2]


class DBdragRacing(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('DBdrag Racing — two-sensor engineering view')
        self.geometry(f'{min(1100, self.winfo_screenwidth()-40)}x{min(760, self.winfo_screenheight()-100)}')
        self.minsize(850, 600)
        self.configure(bg='#111923')
        self._closing=False
        self.events = queue.Queue(maxsize=3)
        self.scope_preview_packet = None
        self.scope_display = None
        self.workspaces = {}
        self.competition_measurement_mode = False
        self._competition_capture_pending = False
        self.competition_controller = None
        self.setup_help_window = None
        self.about_window = None
        self._last_verified_spl_frame_id = None
        self._last_pressure_frame_id = None
        self.hold_processors = {p:HoldProcessor() for p in PROFILES}
        self.hold_payload = {p:None for p in PROFILES}
        self.hold_input_refs = {p:None for p in PROFILES}
        self.frozen_scopes = {p:None for p in PROFILES}
        self.pre_freeze_modes = {p:'Live' for p in PROFILES}
        self.hold_modes = {p:tk.StringVar(value='Live') for p in PROFILES}
        self.hold_averages = {p:tk.StringVar(value='Off') for p in PROFILES}
        self.auto_clear_intervals = {p:10 for p in PROFILES}
        self.auto_clear_profiles = {p:False for p in PROFILES}
        self.auto_clear_enabled = tk.BooleanVar(value=False)
        self.stop_event = threading.Event()
        self.worker = None
        self.latest = None
        self.analysis = None
        self.capture_snapshot = None
        self.live_analyzer = None
        try:
            self.sensor_settings = sensor_config.load()
        except (ValueError, OSError) as exc:
            messagebox.showerror('Sensor configuration error', str(exc), parent=self)
            raise
        self.display_refresh=DisplayRefresh(self.sensor_settings.get('display_update_hz',DEFAULT_UPDATE_HZ))
        self._display_dirty=False
        self.profile = self.sensor_settings.get('preferred_view','pressure')
        if self.profile not in PROFILES:
            self.profile = 'pressure'
        profile = PROFILES[self.profile]
        self.first = tk.IntVar(value=profile['first'])
        self.gain = tk.IntVar(value=profile['gain'])
        self.rate = tk.IntVar(value=profile['rate'])
        self.reference = tk.StringVar(value=profile['reference'])
        preferred_rta=self.sensor_settings.get('rta_channel',self.sensor_settings.get('front_rta_ports',{}).get('connected_port',2))
        self.rta_channel=tk.IntVar(value=1 if preferred_rta==1 else 2)
        self.profile_switching = False
        self.subtitle = tk.StringVar()
        self.status = tk.StringVar(value='Ready')
        self.lanes = []
        self.fullscreen = tk.BooleanVar(value=False)
        self.fullscreen_label = tk.StringVar(value='Fullscreen')
        from audio_generator import GeneratorOutput, GeneratorSettings
        from rta_response import validate, ResponseReference, DisplayDecay, SpectrumPeaks
        self.generator=GeneratorOutput()
        try:self.generator.configure(GeneratorSettings(**self.sensor_settings.get('generator',{})))
        except (ValueError,TypeError):pass
        try:self.rta_options=validate(self.sensor_settings.get('rta_analysis',{}))
        except (ValueError,TypeError):self.rta_options=validate({})
        self.rta_reference=ResponseReference()
        self.rta_decay=DisplayDecay()
        self.rta_peaks=SpectrumPeaks()
        self.rta_frozen_peaks={}
        self.rta_show_peaks=tk.BooleanVar(value=False)
        self.rta_peak_text=tk.StringVar(value='')
        self.rta_difference=tk.BooleanVar(value=False)
        self.rta_tools_window=None
        self.generator_status=tk.StringVar(value='Generator OFF')
        self.rta_view_text=tk.StringVar(value='Spectrum · input')
        self.build_ui()
        self.update_heading()
        if self.sensor_settings.get('fullscreen',False):
            self.after(150,lambda:self.set_fullscreen(True))
        self.protocol('WM_DELETE_WINDOW', self.close)
        self.bind('<F11>', self.toggle_fullscreen)
        self.bind('<F6>', lambda event: self.show_competition())
        self.bind('<F7>', lambda event: self.show_scoreboard())
        self.bind('<F5>', lambda event:self.show_rta_tools())
        self.bind('<F8>', lambda event: self.toggle_peak_hold())
        self.bind('<F9>', lambda event: self.toggle_freeze())
        self.bind('<Control-k>', lambda event: self.clear_holds())
        self.bind('<Escape>', lambda event: self.set_fullscreen(False))
        self.after(50, self.drain)

    def build_ui(self):
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('.', background='#111923', foreground='#dce6ee',
                        font=('DejaVu Sans', 10), bordercolor='#293747',
                        lightcolor='#293747', darkcolor='#111923')
        style.configure('TButton', background='#243243', borderwidth=1, padding=(9,4))
        style.map('TButton', background=[('active','#32465c'),('disabled','#19232f')],
                  foreground=[('disabled','#607080')])
        style.configure('Accent.TButton', background='#f4ff00', foreground='#191b00')
        style.map('Accent.TButton', background=[('active','#fbff70'),('disabled','#343619')],
                  foreground=[('disabled','#92985e')])
        style.configure('TEntry',fieldbackground='#0b1118',insertcolor='#dce6ee')
        style.configure('TSpinbox',fieldbackground='#0b1118',arrowcolor='#8da0b3')
        style.configure('TCombobox',fieldbackground='#0b1118',arrowcolor='#8da0b3')
        style.map('TCombobox',fieldbackground=[('readonly','#0b1118')],foreground=[('readonly','#dce6ee')],selectbackground=[('readonly','#243243')],selectforeground=[('readonly','#dce6ee')])
        menu = tk.Menu(self, bg='#182330', fg='#dce6ee',activebackground='#304458',
                       activeforeground='white', borderwidth=0)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label='Save Capture…', command=self.save_capture)
        file_menu.add_separator()
        file_menu.add_command(label='Exit', command=self.close)
        menu.add_cascade(label='File', menu=file_menu)
        view_menu = tk.Menu(menu, tearoff=False)
        view_menu.add_command(label='SPL · pressure inputs',command=lambda:self.select_profile('pressure'))
        view_menu.add_command(label='RTA · microphone inputs',command=lambda:self.select_profile('rta'))
        view_menu.add_separator()
        view_menu.add_checkbutton(label='Fullscreen', accelerator='F11',variable=self.fullscreen,
                                  command=lambda:self.set_fullscreen(self.fullscreen.get()))
        menu.add_cascade(label='View',menu=view_menu)
        tools_menu = tk.Menu(menu, tearoff=False)
        tools_menu.add_command(label='RTA & signal generator…',accelerator='F5',command=self.show_rta_tools)
        tools_menu.add_command(label='Display settings…',command=self.show_display_settings)
        tools_menu.add_command(label='Acquisition settings…',command=self.show_acquisition)
        tools_menu.add_command(label='Sensor calibration…', command=self.show_sensors)
        hold_menu = tk.Menu(tools_menu, tearoff=False)
        hold_menu.add_command(label='Peak hold / Live', accelerator='F8', command=self.toggle_peak_hold)
        hold_menu.add_command(label='Freeze / Release', accelerator='F9', command=self.toggle_freeze)
        hold_menu.add_command(label='Clear peaks', accelerator='Ctrl+K', command=self.clear_holds)
        hold_menu.add_separator()
        hold_menu.add_checkbutton(label='Auto clear peaks',variable=self.auto_clear_enabled,command=self.toggle_auto_clear)
        hold_menu.add_command(label='Auto clear interval…',command=self.show_auto_clear)
        tools_menu.add_cascade(label='Peak hold',menu=hold_menu)
        menu.add_cascade(label='Tools',menu=tools_menu)
        competition_menu = tk.Menu(menu, tearoff=False)
        competition_menu.add_command(label='Competition control desk…', accelerator='F6', command=self.show_competition)
        competition_menu.add_command(label='Audience display…', accelerator='F7', command=self.show_scoreboard)
        competition_menu.add_command(label='Audience display · Lane 1…',command=lambda:self.show_lane_scoreboard(0))
        competition_menu.add_command(label='Audience display · Lane 2…',command=lambda:self.show_lane_scoreboard(1))
        menu.add_cascade(label='Competition', menu=competition_menu)
        help_menu = tk.Menu(menu, tearoff=False)
        help_menu.add_command(label='Sensor setup…',command=self.show_setup_help)
        help_menu.add_separator()
        help_menu.add_command(label='About DBdrag Racing…',command=self.show_about)
        menu.add_cascade(label='Help',menu=help_menu)
        self.config(menu=menu)
        outer = tk.Frame(self,bg='#111923',padx=6,pady=4)
        outer.pack(fill='both',expand=True)
        header = tk.Frame(outer,bg='#111923')
        header.pack(fill='x',pady=(0,3))
        logo_source=tk.PhotoImage(file=str(Path(__file__).resolve().parent/'assets/dbdrag-racing.png'))
        self.brand_logo=tk.PhotoImage()
        # Fit the generated artwork's alpha bounds to the header; keep the source asset intact.
        self.tk.call(self.brand_logo,'copy',logo_source,'-from',0,218,2164,537,'-subsample',10,10)
        tk.Label(header,image=self.brand_logo,bg='#111923',bd=0).pack(side='left',padx=(0,18))
        ttk.Button(header,text='Save capture',command=self.save_capture).pack(side='right')
        ttk.Button(header,text='Stop',command=self.stop).pack(side='right',padx=8)
        self.start_button=ttk.Button(header,text='Start measurement',command=self.request_measurement,style='Accent.TButton')
        self.start_button.pack(side='right')
        navigation = tk.Frame(outer,bg='#111923')
        navigation.pack(fill='x',pady=(0,4))
        self.fullscreen_button=ttk.Button(navigation,textvariable=self.fullscreen_label,command=self.toggle_fullscreen)
        self.fullscreen_button.pack(side='right')
        self.profile_buttons={}
        for profile,label in [('pressure','SPL'),('rta','RTA')]:
            button=tk.Button(navigation,text=label,command=lambda p=profile:self.select_profile(p),
                             font=('DejaVu Sans',11,'bold'),width=8,bd=0,highlightthickness=0,pady=3,cursor='hand2',
                             activebackground='#353820',activeforeground='#f4ff00')
            button.pack(side='left',padx=(0,4))
            self.profile_buttons[profile]=button
        ttk.Button(navigation,text='Competition',command=self.show_competition).pack(side='left',padx=(4,0))
        ttk.Button(navigation,text='Audience display ↗',command=self.show_scoreboard).pack(side='left',padx=(4,0))
        hold_controls=tk.Frame(navigation,bg='#111923')
        hold_controls.pack(side='left',padx=(12,0))
        self.hold_mode_box=ttk.Combobox(hold_controls,values=['Live','Peak hold','Freeze'],
                                      state='readonly',width=9,font=('DejaVu Sans',9))
        self.hold_mode_box.pack(side='left')
        self.hold_mode_box.bind('<<ComboboxSelected>>',self.change_hold_mode)
        ttk.Button(hold_controls,text='Clear',command=self.clear_holds).pack(side='left',padx=4)
        self.average_label=tk.Label(hold_controls,text='Avg',bg='#111923',fg='#91a5b8',font=('DejaVu Sans',9))
        self.average_box=ttk.Combobox(hold_controls,values=['Off','4 frames','8 frames','16 frames'],
                                    state='readonly',width=8,font=('DejaVu Sans',9))
        self.average_box.bind('<<ComboboxSelected>>',self.change_averaging)
        self.workspace_host=tk.Frame(outer,bg='#111923')
        self.workspace_host.pack(fill='both',expand=True)
        for profile in ('pressure','rta'):
            self.build_workspace(profile)
        footer=tk.Frame(outer,bg='#111923')
        footer.pack(fill='x',pady=(3,0))
        tk.Label(footer,text='●',bg='#111923',fg='#f4ff00',font=('DejaVu Sans',9)).pack(side='left',padx=(0,5))
        tk.Label(footer,textvariable=self.status,bg='#111923',fg='#91a5b8',font=('DejaVu Sans',8)).pack(side='left')
        self.generator_indicator=tk.Button(footer,textvariable=self.generator_status,command=self.show_rta_tools,
            bg='#182330',fg='#91a5b8',bd=0,padx=8,font=('DejaVu Sans',9,'bold'))
        self.generator_indicator.pack(side='right')
        self.activate_workspace()

    def show_rta_tools(self):
        if self.rta_tools_window is not None and self.rta_tools_window.winfo_exists():
            self.rta_tools_window.deiconify();self.rta_tools_window.lift();return
        from rta_tools import RTATools
        self.rta_tools_window=RTATools(self)

    def show_about(self):
        if self.about_window is not None and self.about_window.winfo_exists():
            self.about_window.deiconify();self.about_window.lift()
            return
        from about_ui import AboutWindow
        self.about_window=AboutWindow(self)

    def show_setup_help(self):
        if self.setup_help_window is not None and self.setup_help_window.winfo_exists():
            self.setup_help_window.deiconify();self.setup_help_window.lift()
            return
        from setup_help import SetupHelpWindow
        self.setup_help_window=SetupHelpWindow(self)

    def get_competition_controller(self):
        if self.competition_controller is None:
            from competition_ui import CompetitionController
            self.competition_controller = CompetitionController(self, measurement_active=lambda:bool(self.worker and self.worker.is_alive()), round_state_changed=self.competition_round_changed)
            self.competition_controller.operator_note='SPL feed connected · Physical reference verification pending.'
        return self.competition_controller

    def show_competition(self):
        controller=self.get_competition_controller()
        self.competition_measurement_mode=True
        controller.show_controls()
        self.competition_round_changed(controller.state.snapshot(),controller.state.round_measurement_only)

    def competition_round_changed(self,snapshot,round_only):
        if snapshot['state'] in ('countdown','running'):self.competition_measurement_mode=True
        if not self.competition_measurement_mode:return
        self.start_button.configure(text='Start measurement')
        if round_only and snapshot['state']!='running':
            self.stop()
            if snapshot['state']=='ready':self.status.set('Ready · Press Start round to measure')
            return
        if self.worker and self.worker.is_alive() and not self.stop_event.is_set() and self.profile=='pressure':return
        if self._competition_capture_pending:return
        # Wait for the previous capture to cancel before reusing the device.
        self._competition_capture_pending=True
        self.stop()
        def start_when_stopped():
            controller=self.competition_controller
            if controller is None or controller.closed or not self.competition_measurement_mode:
                self._competition_capture_pending=False;return
            if controller.state.round_measurement_only and controller.state.state!='running':
                self._competition_capture_pending=False;return
            if self.profile_switching or (self.worker and self.worker.is_alive()):
                self.after(50,start_when_stopped);return
            if self.profile!='pressure':
                self.select_profile('pressure')
                self.after(50,start_when_stopped);return
            self._competition_capture_pending=False
            self.start()
        self.after(0,start_when_stopped)


    def show_lane_scoreboard(self,index):
        self.get_competition_controller().show_lane_display(index)

    def show_scoreboard(self):
        self.get_competition_controller().show_dashboard()

    def change_hold_mode(self,event=None):
        profile=self.profile
        mode=self.hold_modes[profile].get()
        processor=self.hold_processors[profile]
        previous=processor.mode
        if mode=='Freeze' and previous!='Freeze':
            self.pre_freeze_modes[profile]=previous
            self.frozen_scopes[profile]=self.scope_display
            if profile=='rta' and self.latest:
                self.rta_frozen_peaks={c:self.rta_peaks.snapshot(c) for c in self.latest['channels']}
        elif mode!='Freeze':self.frozen_scopes[profile]=None
        if mode=='Peak hold' and previous not in ('Peak hold','Freeze'):processor.clear()
        processor.set_mode(mode)
        self.hold_payload[profile]=processor.snapshot()
        self.redraw()

    def toggle_peak_hold(self):
        variable=self.hold_modes[self.profile]
        variable.set('Live' if variable.get()=='Peak hold' else 'Peak hold')
        self.change_hold_mode()
        return 'break'

    def toggle_freeze(self):
        variable=self.hold_modes[self.profile]
        variable.set(self.pre_freeze_modes[self.profile] if variable.get()=='Freeze' else 'Freeze')
        self.change_hold_mode()
        return 'break'

    def change_averaging(self,event=None):
        choice=self.hold_averages[self.profile].get()
        self.hold_processors[self.profile].set_averaging(0 if choice=='Off' else int(choice.split()[0]))
        self.hold_payload[self.profile]=self.hold_processors[self.profile].snapshot()
        self.redraw()

    def clear_holds(self):
        self.hold_processors[self.profile].clear()
        self.hold_payload[self.profile]=self.hold_processors[self.profile].snapshot()
        if self.profile=='rta':
            self.rta_peaks.clear()
            self.rta_peaks.set_recording(True)
            self.rta_frozen_peaks={}
        self.redraw()
        return 'break'

    def toggle_auto_clear(self):
        enabled=self.auto_clear_enabled.get()
        self.auto_clear_profiles[self.profile]=enabled
        self.hold_processors[self.profile].set_auto_reset(self.auto_clear_intervals[self.profile] if enabled else 0)

    def show_auto_clear(self):
        seconds=simpledialog.askinteger('Auto clear peaks','Interval in seconds (1–300):',
            initialvalue=self.auto_clear_intervals[self.profile],minvalue=1,maxvalue=300,parent=self)
        if seconds is not None:
            self.auto_clear_intervals[self.profile]=seconds
            if self.auto_clear_profiles[self.profile]:self.toggle_auto_clear()

    def accept_display_analysis(self):
        if not self.latest or not self.analysis:return
        refs=self.hold_input_refs[self.profile]
        if refs is not None and refs[0] is self.latest and refs[1] is self.analysis:return
        block=self.latest
        meta=block['metadata']
        frame_id=(meta.get('capture_session_id',id(block)),block.get('first_scan',0),meta.get('scans'))
        self.hold_payload[self.profile]=self.hold_processors[self.profile].update(
            self.profile,frame_id,meta,self.analysis)
        self.hold_input_refs[self.profile]=(self.latest,self.analysis)
        if self.profile=='pressure':
            measurement=block.get('pressure_measurement')
            if measurement is not None and frame_id!=self._last_pressure_frame_id:
                self._last_pressure_frame_id=frame_id
                context=measurement['context']
                levels=[];frequencies=[]
                for lane,result in enumerate(measurement['lanes']):
                    channel=context['adc_channels'][lane]
                    frame={'analysis':self.analysis[channel],
                           'scope_packet':{'metadata':meta,'channels':{channel:block['channels'][channel][-1024:]}},
                           'measurement_context':context,'measurement':result}
                    self.hold_processors['pressure'].publish_estimate(lane,result,frame_id,frame)
                    levels.append(result['display_db']);frequencies.append(result['peak_hz'])
                if self.competition_controller is not None:
                    self.competition_controller.publish_scores(levels,frequencies,measurement_context=context)
            if self.competition_controller is not None:
                self.competition_controller.publish_live_frequencies(
                    [lane['peak_hz'] for lane in measurement['lanes']] if measurement is not None else
                    [dominant_frequency(self.analysis[channel]) for channel in _plot_channels(block)])

    def publish_spl_frame(self,levels,frequencies,*,verified=False,frames=None,frame_id=None):
        """Atomic calibrated backend entry: scoring continues during display Freeze.

        Each pair must represent one new, verified two-channel measurement.
        The acquisition backend is not yet producing calibrated SPL frames.
        """
        if verified is not True:raise ValueError('SPL scoring requires verified calibrated readings')
        if frame_id is None:raise ValueError('A verified SPL frame needs a unique identifier')
        try:hash(frame_id)
        except TypeError:raise ValueError('SPL frame identifier must be hashable') from None
        if not isinstance(levels,(list,tuple)) or not isinstance(frequencies,(list,tuple)) or len(levels)!=2 or len(frequencies)!=2:
            raise ValueError('Expected two SPL levels and associated frequencies')
        if frames is not None and (not isinstance(frames,(list,tuple)) or len(frames)!=2):
            raise ValueError('Expected two measurement frame contexts')
        normalized=[]
        for level,hz in zip(levels,frequencies):
            if level is None:
                if hz is not None:raise ValueError('A missing level must have no frequency')
                normalized.append(None)
            else:
                if (isinstance(level,bool) or isinstance(hz,bool) or not isinstance(level,(int,float)) or
                    not isinstance(hz,(int,float)) or not math.isfinite(level) or not math.isfinite(hz) or hz<0):
                    raise ValueError('SPL levels and frequencies must be finite; frequencies nonnegative')
                normalized.append(float(level))
        if frame_id==self._last_verified_spl_frame_id:return False
        for lane,(level,hz) in enumerate(zip(normalized,frequencies)):
            self.hold_processors['pressure'].publish_spl(lane,level,hz,verified=True,
                frame_id=frame_id,frame=None if frames is None else frames[lane])
        self._last_verified_spl_frame_id=frame_id
        if self.competition_controller is not None:self.competition_controller.publish_scores(normalized,frequencies)
        if self.profile=='pressure':self.redraw()
        return True

    def publish_spl_result(self,lane,value,hz,*,verified=False,frame=None,frame_id=None):
        """Future calibrated backend hook; no ADC magnitude is an SPL reading.

        frame may contain the exact winning 'analysis' and 'scope_packet'.
        Calls belong on the Tk thread and must identify a new measurement.
        """
        self.hold_processors['pressure'].publish_spl(lane,value,hz,verified=verified,
            frame=frame,frame_id=frame_id)
        if self.profile=='pressure':self.redraw()

    def build_workspace(self,profile):
        rta=profile=='rta'
        frame=tk.Frame(self.workspace_host,bg='#111923')
        frame.rowconfigure(0,weight=1)
        lanes=[];meters=[];bands=[];zooms=[];ranges=[];labels=[];cards=[];selectors=[];scale_selectors=[]
        for column in range(2):
            frame.columnconfigure(column,weight=1,uniform='lane')
            lane=tk.Frame(frame,bg='#182330',highlightbackground='#2a3949',highlightthickness=1,padx=5,pady=4)
            lane.grid(row=0,column=column,sticky='nsew',padx=(0,3) if column==0 else (3,0))
            cards.append(lane)
            lane.columnconfigure(0,weight=1)
            for row,weight in ((1,4),(3,3),(5,3)):lane.rowconfigure(row,weight=weight,minsize=65 if row!=1 else 125)
            heading=tk.Frame(lane,bg='#182330')
            heading.grid(row=0,column=0,sticky='ew',pady=(0,3))
            title=tk.StringVar(value=f'RTA {column+1}' if rta else f'Channel {"AB"[column]} · Lane {column+1}')
            tk.Label(heading,textvariable=title,bg='#182330',fg='#e4edf5',font=('DejaVu Sans',10,'bold')).pack(side='left')
            frequency=tk.StringVar(value='')
            if not rta:
                tk.Label(heading,textvariable=frequency,bg='#182330',fg='#eaba66',font=('DejaVu Sans',9)).pack(side='right')
            if rta:
                ttk.Button(heading,text='Setup / Generator',command=self.show_rta_tools).pack(side='right',padx=(8,0))
                selector=ttk.Combobox(heading,textvariable=self.rta_channel,values=[1,2],
                                      state='readonly',width=3,font=('DejaVu Sans',9))
                selector.pack(side='right',padx=(5,0))
                selector.bind('<<ComboboxSelected>>',self.select_rta_channel)
                selectors.append(selector)
                tk.Label(heading,text='Channel',bg='#182330',fg='#91a5b8',font=('DejaVu Sans',9)).pack(side='right',padx=(12,0))
                tk.Label(heading,textvariable=frequency,bg='#182330',fg='#eaba66',font=('DejaVu Sans',9)).pack(side='right',padx=(8,8))
                tk.Label(heading,textvariable=self.rta_view_text,bg='#182330',fg='#91a5b8',font=('DejaVu Sans',8)).pack(side='right')
            reading=tk.StringVar(value='000.0')
            reading_label=tk.StringVar(value=sensor_config.spl_status(self.sensor_settings,column))
            band=None;meter=None
            if rta:
                band=tk.Canvas(lane,bg='#0b1118',highlightthickness=0,height=150)
                band.grid(row=1,column=0,sticky='nsew')
                band.bind('<Configure>',lambda event:self.redraw())
            else:
                display=tk.Frame(lane,bg='#0b1118')
                display.grid(row=1,column=0,sticky='nsew')
                meter=SPLMeter(display)
                meter.pack(side='right',fill='y')
                InstrumentDisplay(display,reading,reading_label,height=160).pack(side='left',fill='both',expand=True)
            bands.append(band);meters.append(meter)
            zoom=tk.IntVar(value=1 if rta else (4 if column==0 else 2))
            amplitude=tk.StringVar(value='±50 mV' if rta else '2 Vpp')
            zooms.append(zoom);ranges.append(amplitude)
            scope_header=tk.Frame(lane,bg='#182330')
            # SPL: readout / scope / spectrum. RTA: octave / hi-res / scope.
            scope_row,spec_row=(4,2) if rta else (2,4)
            scope_header.grid(row=scope_row,column=0,sticky='ew',pady=(4,2))
            tk.Label(scope_header,text='Oscilloscope · AC',bg='#182330',fg='#a5b6c6',font=('DejaVu Sans',9,'bold')).pack(side='left')
            z=ttk.Combobox(scope_header,textvariable=zoom,values=[1,2,4,8,16],state='readonly',width=2,font=('DejaVu Sans',8))
            z.pack(side='right')
            tk.Label(scope_header,text='Zoom ×',bg='#182330',fg='#91a5b8',font=('DejaVu Sans',8)).pack(side='right',padx=(4,2))
            scales=['±50 mV','±100 mV','±500 mV','±1000 mV'] if rta else ['Auto','2 Vpp','4 Vpp','6 Vpp','8 Vpp','10 Vpp']
            a=ttk.Combobox(scope_header,textvariable=amplitude,values=scales,state='readonly',width=7,font=('DejaVu Sans',8))
            a.pack(side='right')
            scale_selectors.append(a)
            for combo in (z,a):combo.bind('<<ComboboxSelected>>',lambda event:self.redraw_scopes())
            wave=tk.Canvas(lane,bg='#0b1118',height=105,highlightthickness=0)
            wave.grid(row=scope_row+1,column=0,sticky='nsew')
            spec_label=tk.StringVar(value='Hi-res spectrum' if rta else 'Spectrum Analyzer')
            spectrum_header=tk.Frame(lane,bg='#182330')
            spectrum_header.grid(row=spec_row,column=0,sticky='ew',pady=(4,2))
            tk.Label(spectrum_header,textvariable=spec_label,bg='#182330',fg='#a5b6c6',font=('DejaVu Sans',9,'bold')).pack(side='left')
            if rta:
                tk.Label(spectrum_header,textvariable=self.rta_peak_text,bg='#182330',fg='#eaba66',font=('DejaVu Sans',12,'bold')).pack(side='right')
            spectrum=tk.Canvas(lane,bg='#0b1118',height=105,highlightthickness=0)
            spectrum.grid(row=spec_row+1,column=0,sticky='nsew')
            detail=tk.StringVar(value='')
            for canvas in (wave,spectrum):canvas.bind('<Configure>',lambda event:self.redraw())
            labels.append(spec_label)
            lanes.append((title,detail,frequency,wave,spectrum,reading,reading_label))
        self.workspaces[profile]={'frame':frame,'lanes':lanes,'meters':meters,'bands':bands,
                                   'zooms':zooms,'ranges':ranges,'labels':labels,'cards':cards,'channel_selectors':selectors,'scale_selectors':scale_selectors}

    def activate_workspace(self):
        self.hold_mode_box.configure(textvariable=self.hold_modes[self.profile])
        self.average_box.configure(textvariable=self.hold_averages[self.profile])
        self.auto_clear_enabled.set(self.auto_clear_profiles[self.profile])
        if self.profile=='rta':
            self.average_label.pack(side='left',padx=(5,3))
            self.average_box.pack(side='left')
        else:
            self.average_label.pack_forget();self.average_box.pack_forget()
        for profile,workspace in self.workspaces.items():
            if profile==self.profile:workspace['frame'].pack(fill='both',expand=True)
            else:workspace['frame'].pack_forget()
        current=self.workspaces[self.profile]
        self.lanes,self.meters=current['lanes'],current['meters']
        self.band_canvases,self.scope_zooms=current['bands'],current['zooms']
        self.scope_ranges,self.spectrum_labels=current['ranges'],current['labels']
        self.arrange_rta_channel()
        self.arrange_rta_layout()
        self.after_idle(self.redraw)

    def arrange_rta_layout(self):
        show_bands=self.rta_options['view_mode']=='30-band + spectrum + scope' or self.rta_difference.get()
        self.rta_view_text.set('⅓ octave · input' if show_bands else 'Spectrum · input')
        for card,canvas in zip(self.workspaces['rta']['cards'],self.workspaces['rta']['bands']):
            if show_bands:canvas.grid()
            else:canvas.grid_remove()
            card.rowconfigure(1,weight=4 if show_bands else 0,minsize=125 if show_bands else 0)
            card.rowconfigure(3,weight=3 if show_bands else 4)

    def arrange_rta_channel(self):
        selected=self.rta_channel.get()-1
        for index,card in enumerate(self.workspaces['rta']['cards']):
            if index==selected:
                card.grid(row=0,column=0,columnspan=2,sticky='nsew',padx=0)
            else:card.grid_remove()

    def select_rta_channel(self,event=None):
        self.arrange_rta_channel()
        self.redraw()
        self.sensor_settings['rta_channel']=self.rta_channel.get()
        try:sensor_config.save(self.sensor_settings)
        except OSError:self.status.set('Unable to save channel preference')

    def set_fullscreen(self, enabled):
        enabled=bool(enabled)
        self.attributes('-fullscreen',enabled)
        self.fullscreen.set(enabled)
        self.fullscreen_label.set('Exit fullscreen' if enabled else 'Fullscreen')
        if self.sensor_settings.get('fullscreen',False)!=enabled:
            self.sensor_settings['fullscreen']=enabled
            try:sensor_config.save(self.sensor_settings)
            except OSError:self.status.set('Unable to save display preference')
        return 'break'

    def toggle_fullscreen(self, event=None):
        return self.set_fullscreen(not self.fullscreen.get())

    def update_heading(self):
        rta=self.profile=='rta'
        self.title('DBdrag Racing — RTA' if rta else 'DBdrag Racing — SPL')
        self.subtitle.set('Real-time analysis · input view' if rta else 'Sound pressure level')
        for profile,button in self.profile_buttons.items():
            active=profile==self.profile
            button.configure(bg='#34381b' if active else '#182330',fg='#f4ff00' if active else '#7f95a8')

    def set_display_update_rate(self,hz):
        updated=dict(self.sensor_settings,display_update_hz=hz)
        sensor_config.save(updated)
        self.sensor_settings=updated
        self.display_refresh.set_rate(hz)
        if self.competition_controller is not None:self.competition_controller.display_refresh.set_rate(hz)
        self._display_dirty=True

    def show_display_settings(self):
        dialog=tk.Toplevel(self)
        dialog.title('Display settings');dialog.transient(self)
        body=ttk.Frame(dialog,padding=20);body.pack(fill='both',expand=True)
        ttk.Label(body,text='Reading updates per second').grid(row=0,column=0,sticky='w',pady=6)
        value=tk.StringVar(value=str(self.display_refresh.hz))
        ttk.Combobox(body,textvariable=value,values=UPDATE_RATES,state='readonly',width=8).grid(row=0,column=1,padx=(18,0))
        ttk.Label(body,text='Lower rates give calmer readings. Try 2 or 5 updates per second.\nApplies to instruments, competition readings and audience display.\nMeasurement, peak capture and round timers keep running normally.',
                  font=('DejaVu Sans',9)).grid(row=1,column=0,columnspan=2,pady=14,sticky='w')
        def apply():
            try:self.set_display_update_rate(int(value.get()))
            except (ValueError,OSError) as exc:
                messagebox.showerror('Display settings',str(exc),parent=dialog);return
            dialog.destroy()
        ttk.Button(body,text='Apply',command=apply,style='Accent.TButton').grid(row=2,column=1,sticky='e')
        dialog.grab_set()

    def show_acquisition(self):
        dialog=tk.Toplevel(self)
        dialog.title('Acquisition settings')
        dialog.transient(self)
        body=ttk.Frame(dialog,padding=20)
        body.pack(fill='both',expand=True)
        fields=[]
        for row,(label,current,low,high) in enumerate([
                ('First ADC channel',self.first,0,14),('Range index',self.gain,0,3),
                ('Total conversions / second',self.rate,100,100000)]):
            ttk.Label(body,text=label).grid(row=row,column=0,sticky='w',pady=6)
            value=tk.StringVar(value=str(current.get()))
            ttk.Spinbox(body,textvariable=value,from_=low,to=high,width=12).grid(row=row,column=1,padx=(20,0))
            fields.append((current,value))
        reference=tk.StringVar(value=self.reference.get())
        ttk.Label(body,text='Electrical reference').grid(row=3,column=0,sticky='w',pady=6)
        ttk.Combobox(body,textvariable=reference,values=['ground','diff'],state='readonly',width=10).grid(row=3,column=1,padx=(20,0))
        ttk.Label(body,text='Changes apply to the next measurement.\nSPL and RTA tabs restore their default acquisition settings.',font=('DejaVu Sans',9)).grid(row=4,column=0,columnspan=2,pady=14)
        def apply():
            try:
                values=[int(value.get()) for _,value in fields]
                if not 0<=values[0]<=(6 if reference.get()=='diff' else 14) or not 0<=values[1]<=3 or not 100<=values[2]<=100000:
                    raise ValueError('Check channel pair, range (0–3) and rate (100–100000).')
                for (current,_),value in zip(fields,values): current.set(value)
                self.reference.set(reference.get())
                dialog.destroy()
            except ValueError as exc:
                messagebox.showerror('Invalid acquisition settings',str(exc),parent=dialog)
        ttk.Button(body,text='Apply',command=apply,style='Accent.TButton').grid(row=5,column=1,sticky='e')
        dialog.grab_set()

    def select_profile(self, profile):
        if self.competition_controller is not None and self.competition_controller.state.state in ('countdown','running','paused'):
            if profile!='pressure':
                messagebox.showinfo('Competition active','Finish or reset the round before changing measurement input.',parent=self)
                return
            if not self._competition_capture_pending:return
        if not self._competition_capture_pending:
            self.competition_measurement_mode=False
            self.start_button.configure(text='Start measurement')
        if self.profile_switching:
            return
        self.profile_switching = True
        resume = bool(self.worker and self.worker.is_alive())
        self.stop()
        self.start_button.state(['disabled'])
        def apply_when_stopped():
            if self.worker and self.worker.is_alive():
                self.after(50,apply_when_stopped)
                return
            # Discard old blocks only after the previous producer has stopped.
            while not self.events.empty():
                self.events.get_nowait()
            values = PROFILES[profile]
            self.first.set(values['first'])
            self.gain.set(values['gain'])
            self.rate.set(values['rate'])
            self.reference.set(values['reference'])
            self.profile = profile
            self.latest = self.analysis = None
            self.capture_snapshot = None
            self.scope_display = self.scope_preview_packet = None
            self.activate_workspace()
            for title,detail,frequency,wave,spectrum,reading,label in self.lanes:
                title.set('Waiting for capture')
                detail.set('')
                frequency.set('')
                reading.set('000.0')
                wave.delete('all')
                spectrum.delete('all')
                label.set('Waiting for capture')
            for meter in self.meters:
                if meter is not None:meter.set_level(None)
            self.update_heading()
            self.sensor_settings['preferred_view'] = profile
            try:
                sensor_config.save(self.sensor_settings)
            except OSError as exc:
                messagebox.showerror('Cannot save view preference',str(exc),parent=self)
            self.profile_switching = False
            self.start_button.state(['!disabled'])
            self.status.set('Stopped — press Start to capture')
            if resume:
                self.start()
        self.after(50,apply_when_stopped)

    def show_sensors(self):
        dialog = tk.Toplevel(self)
        dialog.title('Sensor calibration')
        dialog.transient(self)
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill='both', expand=True)
        fields = []
        for row, sensor in enumerate(self.sensor_settings['sensors']):
            ttk.Label(body, text=sensor['name']).grid(row=row, column=0, sticky='w', pady=6)
            value = tk.StringVar(value='' if sensor['k_factor'] is None else str(sensor['k_factor']))
            ttk.Entry(body, textvariable=value, width=12).grid(row=row, column=1, padx=8)
            fields.append(value)
        ttk.Label(body, text='Enter the K-factor printed on each sensor.\n'
                  'Saved K-factors are retained. Pressure-input mapping and\n'
                  'physical SPL reference still require verification.').grid(row=2, column=0, columnspan=2, pady=10)
        def save():
            try:
                updated = json.loads(json.dumps(self.sensor_settings))
                for sensor, value in zip(updated['sensors'], fields):
                    sensor['k_factor'] = float(value.get())
                    sensor['k_factor_source'] = 'Entered from sensor label in calibration settings'
                # Editing a calibration value invalidates any previous comparison.
                updated['measurement_verified'] = False
                sensor_config.save(updated)
                was_running=bool(self.worker and self.worker.is_alive())
                if was_running:self.stop()
                self.sensor_settings = updated
                if was_running:
                    def restart_calibrated():
                        if self.worker and self.worker.is_alive():self.after(50,restart_calibrated)
                        else:self.start()
                    self.after(50,restart_calibrated)
                self.hold_processors['pressure'].reset()
                self.hold_payload['pressure']=None
                self.hold_input_refs['pressure']=None
                self.redraw()
                dialog.destroy()
            except (ValueError, OSError) as exc:
                messagebox.showerror('Cannot save', str(exc), parent=dialog)
        ttk.Button(body, text='Save', command=save).grid(row=3, column=1, sticky='e')
        dialog.grab_set()

    def request_measurement(self):
        """Explicit standalone measurement; competition rounds have their own Start."""
        controller=self.competition_controller
        if controller is not None and controller.state.state in ('countdown','running','paused'):
            self.show_competition()
            self.status.set('Competition active · Finish or reset the round before a standalone measurement')
            return
        # Preserve the competition preference and saved result while leaving its
        # acquisition gate. A later Start round takes control again normally.
        self.competition_measurement_mode=False
        self.start_button.configure(text='Start measurement')
        self.start()

    def capture_stopped(self,worker):
        if self._closing or self.worker is not worker:return
        if worker is not None and worker.is_alive():
            self.after(25,lambda:self.capture_stopped(worker))
            return
        self.start_button.state(['!disabled'])
        if self.stop_event.is_set():self.status.set('Stopped')
        logging.getLogger('dbdrag-racing').info('Capture stopped; restart available')

    def start(self):
        logging.getLogger('dbdrag-racing').info('Start requested profile=%s round_mode=%s worker_alive=%s',self.profile,self.competition_measurement_mode,bool(self.worker and self.worker.is_alive()))
        controller=self.competition_controller
        if (self.competition_measurement_mode and controller is not None and controller.state.round_measurement_only and controller.state.state!='running'):
            self.status.set('Ready · Press Start round to measure')
            return
        if self.profile_switching or (self.worker and self.worker.is_alive()):
            return
        try:
            first, gain, rate = self.first.get(), self.gain.get(), self.rate.get()
            reference = self.reference.get()
            if self.profile=='rta':
                audio=self.rta_options['input_source']=='Soundcard'
                first,gain,rate,reference=(0,0,self.rta_options['sample_rate_hz']*2,'audio') if audio else (4,2,self.rta_options['sample_rate_hz']*2,'diff')
                self.first.set(first);self.gain.set(gain);self.rate.set(rate);self.reference.set(reference)
                for combo,value in zip(self.workspaces['rta']['scale_selectors'],self.workspaces['rta']['ranges']):
                    combo.configure(values=['Auto','±0.05 FS','±0.1 FS','±0.5 FS','±1 FS'] if audio else ['Auto','±50 mV','±100 mV','±500 mV','±1000 mV'])
                    if (audio and not value.get().endswith('FS')) or (not audio and value.get().endswith('FS')):
                        value.set('±0.5 FS' if audio else '±50 mV')
            if not 0 <= first <= (6 if reference == 'diff' else 14) or not 0 <= gain <= 3 or not 100 <= rate <= 100000:
                raise ValueError('Check channel pair, range (0–3) and total sample rate (100–100000 Hz).')
            if self.profile=='pressure' and (first!=0 or gain!=1 or rate!=3072 or reference!='diff'):
                raise ValueError('SPL requires ADC 0–5, range 1 (+/-5 V), 3072 total samples/s and differential reference. Select the SPL tab to restore these settings.')
            pressure_processor=PressureProcessor.from_card(self.sensor_settings) if self.profile=='pressure' else None
            analyzer = RollingAnalyzer(self.profile,pressure_processor=pressure_processor,rta_options=self.rta_options,
                                       spectrum_peaks=self.rta_peaks if self.profile=='rta' else None)
            self.live_analyzer=analyzer
        except (ValueError, tk.TclError, OSError) as exc:
            messagebox.showerror('Cannot start', str(exc), parent=self)
            return
        while not self.events.empty():self.events.get_nowait()
        self.hold_processors[self.profile].reset()
        if self.profile=='rta':
            self.rta_decay.clear()
            self.rta_peaks.clear()
            self.rta_peaks.set_frequency_range(20,20000)
            self.rta_peaks.set_recording(True)
        if self.profile=='pressure':
            self._last_verified_spl_frame_id=None
            self._last_pressure_frame_id=None
        self.latest=self.analysis=None
        self.scope_display=self.scope_preview_packet=None
        for widgets in self.lanes:
            widgets[5].set('000.0');widgets[2].set('');widgets[3].delete('all')
        self.hold_payload[self.profile]=None
        self.hold_input_refs[self.profile]=None
        self.frozen_scopes[self.profile]=None
        self.hold_modes[self.profile].set('Live')
        self.hold_processors[self.profile].set_mode('Live')
        self.stop_event.clear()
        self.start_button.state(['disabled'])
        self.last_error=None
        self.status.set('Starting measurement…')
        self.worker = threading.Thread(target=self.acquire, args=(first, gain, rate, reference, analyzer, self.profile, pressure_processor), daemon=True)
        self.worker.start()

    def acquire(self, first, gain, rate, reference, analyzer, profile, pressure_processor=None):
        last=PROFILES[profile].get('last',first+1) if profile=='pressure' else first+1
        rolling={channel:[] for channel in range(first,last+1)}
        session_id=None
        def preview(packet):
            packet['metadata']=dict(packet['metadata'],capture_session_id=session_id)
            analyzer.submit(packet)
            for channel,values in packet['channels'].items():
                rolling[channel]=(rolling[channel]+values)[-(2048 if profile=='rta' else min(1024,window)):]
            self.scope_preview_packet={'metadata':packet['metadata'],
                                       'display_channels':pressure_processor.mapping if pressure_processor is not None else [first,first+1],
                                       'channels':{c:list(v) for c,v in rolling.items()},'received_at':time.monotonic()}
        window=analyzer.window_size
        capture_scans=window
        completed_analyzer=Spectrum()
        try:
            while not self.stop_event.is_set():
                analyzer.reset()
                session_id=time.monotonic_ns()
                if profile=='rta' and analyzer.rta_options['input_source']=='Soundcard':
                    from audio_capture import capture_soundcard
                    block=capture_soundcard(first,gain,rate,scans=capture_scans,reference=reference,
                        cancel=self.stop_event,on_chunk=preview,last=last,device=analyzer.rta_options['input_device'])
                else:
                    block=capture_progressive(first,gain,rate,scans=capture_scans,
                                               reference=reference,cancel=self.stop_event,on_chunk=preview,last=last)
                # Only completed helper sessions can supply saved raw captures.
                # Keep a bounded final FFT window plus the full session metadata.
                from datetime import datetime,timezone
                block['metadata']['capture_session_id']=session_id
                block['capture_completed_utc']=datetime.now(timezone.utc).isoformat()
                block['capture_session_metadata']=dict(block['metadata'])
                block['first_scan']=capture_scans-window
                block['channels']={c:values[-window:] for c,values in block['channels'].items()}
                block['metadata']=dict(block['metadata'],scans=window,samples=window*len(block['channels']))
                if capture_scans!=window:
                    del block['metadata']['host_elapsed_s']
                block['display_processing']={'window':analyzer.window,
                    'fft_samples_per_channel':window,'scope_samples_max':min(1024,window),
                    'scope_frames_provisional':True,'spectrum_provisional':False,'response_measurement':False}
                peak_epoch=self.rta_peaks.epoch() if profile=='rta' else None
                analyses={c:completed_analyzer.analyze(values,block['metadata']['per_channel_rate_hz'],
                            window=analyzer.window) for c,values in block['channels'].items()}
                if pressure_processor is not None:pressure_processor.process(block,analyses)
                if profile=='rta':
                    for result in analyses.values():
                        result['band_levels']=band_levels(result['magnitudes'],result['bin_hz'],result['window_energy_factor'])
                    self.rta_peaks.update(block['metadata'],analyses,peak_epoch)
                if not self.stop_event.is_set():self.events.put(('validated_capture',(block,analyses)))
                # Long finite sessions allow overlapping spectra between boundaries.
                # Never form an FFT window by joining samples across a restart gap.
                capture_scans=1048576 if profile=='rta' else 131072
                rolling={channel:[] for channel in range(first,last+1)}
        except Exception as exc:
            if not self.stop_event.is_set():self.events.put(('error',str(exc)))
        finally:
            analyzer.close()
            self.events.put(('stopped',threading.current_thread()))

    def prepare_capture(self,block):
        block.update(sensor_config.capture_context(self.sensor_settings))
        source=describe_capture(block['metadata'],self.sensor_settings)
        block['input_source']=source
        block['measurement_mode']=source['measurement_mode']
        if block.get('pressure_measurement'):
            block['measurement_mode']='SPL estimate; physical reference comparison pending'
        return source

    def drain(self):
        if self._closing:return
        try:self._drain_once()
        except Exception:
            logging.getLogger('dbdrag-racing').exception('Display update failed; stopping capture')
            self.stop_event.set()
            self.status.set('Measurement stopped after an error · Press Start to retry')
        finally:
            if not self._closing:self.after(25,self.drain)

    def _drain_once(self):
        generator_state,generator_error,_=self.generator.snapshot()
        self.generator_status.set('Generator ERROR' if generator_error else 'Generator '+generator_state.upper())
        self.generator_indicator.configure(fg='#ff7777' if generator_error else '#f4ff00' if generator_state=='On' else '#91a5b8')
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'validated_capture':
                    block,analyses=value
                    source=self.prepare_capture(block)
                    self.capture_snapshot=block
                    self.latest,self.analysis=block,analyses
                    self.status.set('Live · RTA' if source['kind']=='rta' else 'Live · SPL estimate · reference check pending' if self.latest.get('pressure_measurement') else 'Live · '+sensor_config.spl_status(self.sensor_settings))
                    self.accept_display_analysis()
                    self._display_dirty=True
                elif kind == 'error':
                    self.scope_preview_packet = self.scope_display = None
                    self.last_error = str(value)
                    self.status.set(('RTA input error · '+str(value)) if self.profile=='rta' else 'Unable to read input · Check hardware connection')
                else:
                    self.capture_stopped(value)
        except queue.Empty:
            pass
        if self.live_analyzer is not None and not self.stop_event.is_set():
            try:
                result=self.live_analyzer.poll()
                if result is not None:
                    self.latest,self.analysis=result
                    source=self.prepare_capture(self.latest)
                    self.status.set('Live · RTA' if source['kind']=='rta' else 'Live · SPL estimate · reference check pending' if self.latest.get('pressure_measurement') else 'Live · '+sensor_config.spl_status(self.sensor_settings))
                    self.accept_display_analysis()
                    self._display_dirty=True
            except RuntimeError as exc:
                self.last_error=str(exc)
                self.stop_event.set()
                self.status.set('Unable to analyse input')
        packet=self.scope_preview_packet
        if packet is not None:
            self.scope_preview_packet=None
            self.scope_display=packet
            if self.hold_modes[self.profile].get()!='Freeze':self._display_dirty=True
        auto_cleared=False
        for profile,processor in self.hold_processors.items():
            if processor.tick():
                self.hold_payload[profile]=processor.snapshot()
                auto_cleared=auto_cleared or profile==self.profile
        if auto_cleared:self._display_dirty=True
        if self._display_dirty and self.display_refresh.due():
            self._display_dirty=False
            self.redraw()

    def stop(self):
        logging.getLogger('dbdrag-racing').info('Stop requested worker_alive=%s',bool(self.worker and self.worker.is_alive()))
        self.stop_event.set()
        if self.worker and self.worker.is_alive():
            self.status.set('Stopping…')

    def redraw_scopes(self):
        packet=(self.frozen_scopes[self.profile] if self.hold_modes[self.profile].get()=='Freeze' else self.scope_display)
        if packet is None:return
        meta=packet['metadata']
        # A stopped/changed profile must never inherit a stale scope packet.
        if meta['first_channel']!=self.first.get() or meta['reference']!=self.reference.get():return
        mode=self.hold_modes[self.profile].get()
        presentation=self.pre_freeze_modes[self.profile] if mode=='Freeze' else mode
        for index,(widgets,channel) in enumerate(zip(self.lanes,_plot_channels(packet))):
            if self.profile=='rta' and index!=self.rta_channel.get()-1:continue
            lane_packet=packet
            if self.profile=='pressure' and presentation=='Peak hold':
                held_frame=self.hold_processors['pressure'].spl_snapshot(index).get('peak_frame')
                if isinstance(held_frame,dict) and held_frame.get('scope_packet'):
                    lane_packet=held_frame['scope_packet']
            values=lane_packet['channels'].get(channel,[])
            if not values:continue
            lane_meta=lane_packet['metadata']
            full_scale=1.0 if lane_meta.get('source')=='soundcard' else [10,5,2.5,1.25][lane_meta['range']]
            if self.profile=='rta':
                from rta_response import align_scope
                values=align_scope(values,self.rta_options['trigger'],self.rta_options['trigger_level_fs'],
                                   length=max(2,math.ceil(1024/self.scope_zooms[index].get())))
            mean=sum(values)/len(values)
            result={'waveform':[v-mean for v in values]}
            scale=self.scope_ranges[index].get()
            rta=self.profile=='rta'
            factor=full_scale*1000 if rta and lane_meta.get('source')!='soundcard' else full_scale
            if scale=='Auto':
                peak=max(max(abs(v-mean) for v in values)*factor/32768*1.1,1e-6)
                decade=10**math.floor(math.log10(peak))
                limit=next(v*decade for v in (1,2,5,10) if v*decade>=peak)
            else:limit=float(scale.split()[0].lstrip('±')) if rta else float(scale.split()[0])/2
            plot_widgets.scope(widgets[3],result,lane_meta['per_channel_rate_hz'],self.scope_zooms[index].get(),
                               full_scale=factor,limit=limit,
                               unit=('FS' if lane_meta.get('source')=='soundcard' else 'mV') if rta else 'V',base_samples=1024 if rta else 512)

    def redraw(self):
        self.accept_display_analysis()
        if not self.latest or not self.analysis:
            if self.profile=='rta':self.rta_peak_text.set('Peak response —' if self.rta_show_peaks.get() else '')
            for index,widgets in enumerate(self.lanes):
                if self.profile=='rta' and index!=self.rta_channel.get()-1:continue
                if self.band_canvases[index] is not None:plot_widgets.bands(self.band_canvases[index])
                empty={'magnitudes':[0]*257,'bin_hz':1,'waveform':[0]*512}
                plot_widgets.spectrum(widgets[4],empty,512,pressure=self.profile=='pressure')
            self.redraw_scopes()
            return
        meta=self.latest['metadata']
        if self.profile=='rta':self.latest.setdefault('display_processing',{})['selected_rta_channel']=self.rta_channel.get()
        source=describe_capture(meta,self.sensor_settings)
        payload=self.hold_payload[self.profile] or {}
        mode=self.hold_modes[self.profile].get()
        presentation=self.pre_freeze_modes[self.profile] if mode=='Freeze' else mode
        display_analyses=payload.get('display') or ({} if mode=='Freeze' else self.analysis)
        held_analyses=payload.get('held') or {}
        for index,(widgets,channel) in enumerate(zip(self.lanes,_plot_channels(self.latest))):
            if self.profile=='rta' and index!=self.rta_channel.get()-1:continue
            title,detail,frequency,wave,spectrum,reading,label=widgets
            result=display_analyses.get(channel)
            if result is None:
                result={'magnitudes':[0]*len(self.analysis[channel]['magnitudes']),
                        'bin_hz':self.analysis[channel]['bin_hz'],'waveform':[]}
            held=held_analyses.get(channel) if presentation=='Peak hold' else None
            title.set(f'RTA {index+1}' if self.profile=='rta' else f'Channel {"AB"[index]} · Lane {index+1}')
            if self.profile=='pressure':
                spl=self.hold_processors['pressure'].spl_snapshot(index)
                value=spl.get('peak_level') if presentation=='Peak hold' else spl.get('current_level')
                hz=spl.get('peak_hz') if presentation=='Peak hold' else spl.get('current_hz')
                reading.set('000.0' if value is None else f'{value:05.1f}')
                frequency.set('' if hz is None else f'{"Peak " if presentation=="Peak hold" else ""}{hz:.1f} Hz')
                if presentation=='Peak hold' and isinstance(spl.get('peak_frame'),dict):
                    result=spl['peak_frame'].get('analysis',result)
                held=None  # SPL holds one winning frame, never mixed-bin maxima.
            else:
                frequency_result=held if held is not None else result
                magnitudes=frequency_result.get('magnitudes',[])
                delta=frequency_result['bin_hz']
                first=max(1,math.ceil(20/delta));last=min(len(magnitudes)-1,math.floor(20000/delta))
                peak=max(range(first,last+1),key=magnitudes.__getitem__) if first<=last else None
                frequency.set('' if peak is None or magnitudes[peak]<=0 else
                              f'{"Peak " if presentation=="Peak hold" else ""}{peak*delta:.1f} Hz')
            label.set(sensor_config.spl_status(self.sensor_settings,index))
            plot_result=result
            peak_marker=None
            if self.profile=='rta':
                plot_result=self.rta_decay.apply(channel,result,
                    (meta.get('capture_session_id',id(self.latest)),self.latest.get('first_scan',0)),time.monotonic(),
                    self.rta_options['decay_mode'],self.rta_options['decay_seconds'])
                if self.rta_show_peaks.get():
                    held=self.rta_frozen_peaks.get(channel) if mode=='Freeze' else self.rta_peaks.snapshot(channel)
                    from rta_response import peak_response
                    response=peak_response(held)
                    self.rta_peak_text.set('Peak response —' if response is None else
                                          f'Peak response {response["frequency_hz"]:.1f} Hz · {response["level_dbfs"]:.1f} dBFS')
                    if response is not None:peak_marker=response['frequency_hz']
                else:self.rta_peak_text.set('')
            if self.band_canvases[index] is not None:
                levels=plot_result.get('band_levels')
                baseline=None if held is None else held.get('band_levels')
                unit='dBFS';top=self.rta_options['axis_top_db'];bottom=top-self.rta_options['axis_span_db']
                if self.rta_difference.get() and levels is not None:
                    from rta_response import signature
                    try:
                        context=signature(meta,self.rta_options,channel)
                        levels=self.rta_reference.compare(result.get('band_levels'),context)
                        baseline=None
                        unit='dB relative';top=20;bottom=-20
                    except ValueError as exc:
                        levels=None;baseline=None
                        unit='Reference unavailable'
                        self.status.set(str(exc))
                plot_widgets.bands(self.band_canvases[index],levels,held=baseline,
                                   top=top,bottom=bottom,unit=unit)
                self.latest.setdefault('display_processing',{}).update(
                    rta_options=dict(self.rta_options),reference_comparison=self.rta_difference.get())
            self.spectrum_labels[index].set(f'{"Spectrum" if self.profile=="rta" else "Spectrum Analyzer"} · {result["bin_hz"]:.3f} Hz / bin')
            plot_widgets.spectrum(spectrum,plot_result,meta['per_channel_rate_hz'],pressure=self.profile=='pressure',held=held,
                top=self.rta_options['axis_top_db'],bottom=self.rta_options['axis_top_db']-self.rta_options['axis_span_db'],
                amplitude_scale=self.rta_options['amplitude_scale'],linear_top=self.rta_options['linear_top_mv'],
                full_scale=1.0 if meta.get('source')=='soundcard' else [10,5,2.5,1.25][meta['range']],
                linear_unit='mFS' if meta.get('source')=='soundcard' else 'mV',
                log_frequency=self.rta_options['frequency_scale']=='Log',peak_marker=peak_marker)
        self.redraw_scopes()

    def save_capture(self):
        if not self.capture_snapshot:
            messagebox.showinfo('No capture', 'Capture a block first.', parent=self)
            return
        name = filedialog.asksaveasfilename(defaultextension='.json', filetypes=[('Capture JSON', '*.json')], parent=self)
        if name:
            try:
                with open(name, 'w', encoding='utf-8') as handle:
                    if self.profile=='rta':self.capture_snapshot['display_processing']['selected_rta_channel']=self.rta_channel.get()
                    json.dump(self.capture_snapshot, handle, indent=2)
            except OSError as exc:
                messagebox.showerror('Cannot save', str(exc), parent=self)

    def close(self):
        logging.getLogger('dbdrag-racing').info('Application close requested')
        self._closing=True
        self.generator.close()
        if self.rta_tools_window is not None and self.rta_tools_window.winfo_exists():self.rta_tools_window.destroy()
        if self.competition_controller is not None:
            self.competition_controller.close()
        self.stop_event.set()
        if self.worker:
            self.worker.join(timeout=0.3)
        self.destroy()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--start', action='store_true', help='Start two-channel capture after opening')
    args = parser.parse_args()
    from logging.handlers import RotatingFileHandler
    import os
    log_root=Path(os.environ.get('XDG_STATE_HOME',Path.home()/'.local/state'))/'dbdrag-racing'
    log_root.mkdir(parents=True,exist_ok=True)
    handler=RotatingFileHandler(log_root/'application.log',maxBytes=1024*1024,backupCount=3)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(threadName)s %(message)s'))
    logger=logging.getLogger('dbdrag-racing');logger.setLevel(logging.INFO);logger.addHandler(handler)
    faulthandler.enable()
    logger.info('Application starting')
    app = DBdragRacing()
    def report_callback_error(kind,value,tb):
        logger.error('Tk callback failed',exc_info=(kind,value,tb))
        sys.__excepthook__(kind,value,tb)
    app.report_callback_exception=report_callback_error
    if args.start:
        app.after(200, app.start)
    app.mainloop()
    logger.info("Application main loop ended")
