# SPDX-License-Identifier: GPL-3.0-or-later
"""RTA measurement controls, reference management and independent test-signal output."""
from dataclasses import asdict
import json
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog

from audio_generator import GeneratorSettings, SweepSettings, WAVEFORMS, ROUTES, output_devices
from rta_response import FFT_SIZES, WINDOWS, signature, validate


class RTATools(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app)
        self.app=app
        self.title('RTA & signal generator')
        self.transient(app)
        self.configure(bg='#111923')
        self.protocol('WM_DELETE_WINDOW',self.dismiss)
        self.bind('<Escape>',lambda event:self.dismiss())
        self._after=None
        self._signal_after=None
        self._sweep_after=None
        self._sweep_waiting=False
        self._sweep_finished=False
        style=ttk.Style(self)
        style.configure('RTA.TNotebook',background='#111923',borderwidth=0)
        style.configure('RTA.TNotebook.Tab',background='#243243',foreground='#91a5b8',padding=(10,6))
        style.map('RTA.TNotebook.Tab',background=[('selected','#34381b'),('active','#32465c')],
                  foreground=[('selected','#f4ff00'),('active','#e4edf5')])
        style.configure('RTA.Horizontal.TScale',background='#f4ff00',troughcolor='#0b1118',bordercolor='#293747')
        style.configure('RTA.Horizontal.TProgressbar',background='#f4ff00',troughcolor='#0b1118',bordercolor='#293747')
        notebook=ttk.Notebook(self,style='RTA.TNotebook')
        notebook.pack(fill='both',expand=True,padx=10,pady=10)
        body=ttk.Frame(notebook,padding=14)
        notebook.add(body,text='Generator')
        body.columnconfigure(1,weight=1)
        ttk.Label(body,text='SIGNAL GENERATOR',foreground='#f4ff00',font=('DejaVu Sans',12,'bold')).grid(row=0,column=0,columnspan=2,sticky='w')
        ttk.Label(body,text='PC line output → sound system input. Output is independent of RTA capture.\nStart at a low level; dBFS is a digital level, not an output voltage.',font=('DejaVu Sans',9)).grid(row=1,column=0,columnspan=2,sticky='w',pady=(5,10))
        _,_,settings=app.generator.snapshot()
        self.waveform=tk.StringVar(value=settings.waveform)
        self.frequency=tk.StringVar(value=str(settings.frequency_hz))
        self.level=tk.StringVar(value=str(settings.level_dbfs))
        self.route=tk.StringVar(value=settings.route)
        self.device=tk.StringVar(value=settings.device)
        self.rate=tk.StringVar(value=str(settings.sample_rate))
        self._combo(body,2,'Waveform',self.waveform,WAVEFORMS).bind('<<ComboboxSelected>>',self.waveform_changed)
        ttk.Label(body,text='Frequency (Hz)').grid(row=3,column=0,sticky='w',padx=(0,15))
        frequency_row=ttk.Frame(body);frequency_row.grid(row=3,column=1,sticky='ew',pady=3)
        frequency_row.columnconfigure(0,weight=1)
        self.frequency_entry=ttk.Spinbox(frequency_row,textvariable=self.frequency,from_=1,to=20000,increment=1,
                                        command=self.schedule_signal,width=18)
        self.frequency_entry.grid(row=0,column=0,sticky='ew')
        self.frequency_entry.bind('<Return>',lambda event:self.output_on(start=False))
        self.multiplier=tk.StringVar(value='×1k')
        self.range_box=ttk.Combobox(frequency_row,textvariable=self.multiplier,values=('×1','×10','×100','×1k','×10k'),state='readonly',width=7)
        self.range_box.grid(row=0,column=1,padx=(8,0))
        self.coarse=ttk.Scale(frequency_row,from_=0,to=10,command=self.coarse_changed,style='RTA.Horizontal.TScale')

        self.coarse.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(5,0))
        from instrument_widgets import InstrumentDisplay
        self.frequency_digits=tk.StringVar(value=f'{settings.frequency_hz:06.1f}')
        self.frequency_unit=tk.StringVar(value='Hz')
        self.frequency_display=InstrumentDisplay(frequency_row,self.frequency_digits,self.frequency_unit,height=80,
                                                bg='#0b1118',segment_color='#f4ff00',inactive_color='#141900')
        self.frequency_display.grid(row=2,column=0,columnspan=2,sticky='ew',pady=(5,0))
        self.frequency.trace_add('write',self.update_frequency_digits)
        self.range_box.bind('<<ComboboxSelected>>',lambda event:self.coarse_changed(self.coarse.get()))
        ttk.Label(body,text='Level (dBFS peak, −80 … 0)').grid(row=4,column=0,sticky='w',padx=(0,15))
        level_row=ttk.Frame(body);level_row.grid(row=4,column=1,sticky='ew',pady=3)
        level_row.columnconfigure(0,weight=1)
        self.level_slider=ttk.Scale(level_row,from_=-80,to=0,style='RTA.Horizontal.TScale')
        self.level_slider.set(settings.level_dbfs)
        self.level_slider.configure(command=self.level_changed)
        self.level_slider.grid(row=0,column=0,sticky='ew',padx=(0,10))
        self.level_entry=ttk.Entry(level_row,textvariable=self.level,width=8)
        self.level_entry.grid(row=0,column=1)
        self.level_entry.bind('<Return>',lambda event:self.output_on(start=False))
        self._combo(body,5,'Output channels',self.route,ROUTES)
        device_row=ttk.Frame(body);device_row.grid(row=6,column=1,sticky='ew',pady=3)
        ttk.Label(body,text='ALSA output device').grid(row=6,column=0,sticky='w',padx=(0,15))
        self.device_box=ttk.Combobox(device_row,textvariable=self.device,values=['default'],width=26)
        self.device_box.pack(side='left',fill='x',expand=True)
        ttk.Button(device_row,text='Refresh',command=self.refresh_devices).pack(side='left',padx=(5,0))
        self._combo(body,7,'Output sample rate',self.rate,(44100,48000))
        buttons=ttk.Frame(body);buttons.grid(row=8,column=0,columnspan=2,sticky='ew',pady=8)
        self.on_button=ttk.Button(buttons,text='Output ON',style='Accent.TButton',command=self.output_on)
        self.on_button.pack(side='left')
        ttk.Button(buttons,text='Apply signal',command=lambda:self.output_on(start=False)).pack(side='left',padx=5)
        ttk.Button(buttons,text='Output OFF',command=self.stop_sweep).pack(side='left')
        self.output_status=tk.StringVar(value='Output OFF')
        ttk.Label(buttons,textvariable=self.output_status).pack(side='right',padx=(12,0))
        self.error=tk.StringVar()
        ttk.Label(body,textvariable=self.error,foreground='#ff7777',wraplength=560).grid(row=9,column=0,columnspan=2,sticky='w')
        self.options={key:tk.StringVar(value=str(value)) for key,value in app.rta_options.items()}
        body=ttk.Frame(notebook,padding=14)
        notebook.add(body,text='Sweep')
        body.columnconfigure(1,weight=1)
        ttk.Label(body,text='FREQUENCY SWEEP',foreground='#f4ff00',font=('DejaVu Sans',12,'bold')).grid(row=0,column=0,columnspan=2,sticky='w')
        ttk.Label(body,text='One sine sweep through the selected frequency range.\nUses the Generator tab’s level, channels and ALSA output device.',font=('DejaVu Sans',9)).grid(row=1,column=0,columnspan=2,sticky='w',pady=(6,10))
        stored=app.sensor_settings.get('generator_sweep',{})
        try:sweep=SweepSettings(**stored).validated()
        except (ValueError,TypeError):sweep=SweepSettings()
        self.sweep_start=tk.StringVar(value=str(sweep.start_hz))
        self.sweep_end=tk.StringVar(value=str(sweep.end_hz))
        self.sweep_duration=tk.StringVar(value=str(sweep.duration_s))
        self.sweep_spacing=tk.StringVar(value=sweep.spacing)
        self._entry(body,2,'Start frequency (Hz)',self.sweep_start)
        self._entry(body,3,'End frequency (Hz)',self.sweep_end)
        self._entry(body,4,'Duration (seconds)',self.sweep_duration)
        self._combo(body,5,'Frequency spacing',self.sweep_spacing,('Logarithmic','Linear'))
        actions=ttk.Frame(body);actions.grid(row=6,column=0,columnspan=2,sticky='ew',pady=10)
        self.sweep_button=ttk.Button(actions,text='Start sweep',style='Accent.TButton',command=self.start_sweep)
        self.sweep_button.pack(side='left')
        ttk.Button(actions,text='Stop sweep',command=self.stop_sweep).pack(side='left',padx=5)
        self.sweep_status=tk.StringVar(value='Ready · Output OFF until Start sweep is pressed')
        ttk.Label(body,textvariable=self.sweep_status,wraplength=550).grid(row=7,column=0,columnspan=2,sticky='w',pady=5)
        self.sweep_meter=ttk.Progressbar(body,maximum=100,style='RTA.Horizontal.TProgressbar')
        self.sweep_meter.grid(row=8,column=0,columnspan=2,sticky='ew',pady=5)
        self.sweep_peak=tk.StringVar(value='Peak response —')
        ttk.Label(body,textvariable=self.sweep_peak,foreground='#eaba66',font=('DejaVu Sans',15,'bold')).grid(row=9,column=0,columnspan=2,sticky='w',pady=(8,2))
        ttk.Checkbutton(body,text='Show retained spectrum peaks',variable=app.rta_show_peaks,command=app.redraw).grid(row=10,column=0,columnspan=2,sticky='w',pady=8)
        actions=ttk.Frame(body);actions.grid(row=11,column=0,columnspan=2,sticky='ew')
        ttk.Button(actions,text='Clear spectrum peaks',command=self.clear_spectrum_peaks).pack(side='left')
        ttk.Button(actions,text='Export peak curve…',command=self.export_spectrum_peaks).pack(side='left',padx=5)
        ttk.Button(body,text='Bass resonance preset · 20–100 Hz / 60 s',command=self.bass_sweep_preset).grid(row=12,column=0,columnspan=2,sticky='w',pady=(10,0))
        ttk.Label(body,text='Peak response searches only the swept range. Its precision depends on\nthe FFT bin width. Use a slow bass sweep to locate the strongest\nmeasured system/cabin response, then check nearby fixed tones.\nOutput stops automatically; the curve remains until cleared.\nLevels are dBFS, not calibrated SPL or air velocity.',font=('DejaVu Sans',9)).grid(row=13,column=0,columnspan=2,sticky='w',pady=12)
        body=ttk.Frame(notebook,padding=14)
        notebook.add(body,text='Input')
        body.columnconfigure(1,weight=1)
        self._combo(body,0,'Input source',self.options['input_source'],('PCMCIA','Soundcard'))
        self._combo(body,1,'Input sample rate',self.options['sample_rate_hz'],(44100,48000,50000))
        ttk.Label(body,text='ALSA capture device').grid(row=2,column=0,sticky='w',padx=(0,15),pady=3)
        self.input_device_box=ttk.Combobox(body,textvariable=self.options['input_device'],values=['default'],width=30)
        self.input_device_box.grid(row=2,column=1,sticky='ew')
        ttk.Button(body,text='Sound settings',command=self.sound_settings).grid(row=3,column=0,sticky='w',pady=5)
        ttk.Button(body,text='Refresh capture devices',command=self.refresh_inputs).grid(row=3,column=1,sticky='e',pady=5)
        ttk.Label(body,text='PCMCIA: existing front microphone inputs. Soundcard: PC line/mic input.\nSoundcard supports 44100 / 48000 Hz; PCMCIA also supports 50000 Hz.\nSelect channel 1 or 2 in the RTA workspace.',font=('DejaVu Sans',9)).grid(row=4,column=0,columnspan=2,sticky='w',pady=8)
        self.input_meters=[]
        self.input_labels=[]
        for row,label in ((5,'Left / RTA 1'),(6,'Right / RTA 2')):
            text=tk.StringVar(value=label+' · — dBFS')
            ttk.Label(body,textvariable=text).grid(row=row*2,column=0,sticky='w',pady=3)
            meter=ttk.Progressbar(body,maximum=60,length=230,style='RTA.Horizontal.TProgressbar')
            meter.grid(row=row*2,column=1,sticky='ew',pady=3)
            self.input_meters.append(meter);self.input_labels.append(text)
        ttk.Button(body,text='Apply input settings',command=self.apply_options).grid(row=14,column=1,sticky='e',pady=10)
        body=ttk.Frame(notebook,padding=14)
        notebook.add(body,text='Analysis')
        body.columnconfigure(1,weight=1)
        ttk.Label(body,text='RTA ANALYSIS',foreground='#f4ff00',font=('DejaVu Sans',12,'bold')).grid(row=0,column=0,columnspan=2,sticky='w')
        self._combo(body,1,'FFT samples',self.options['fft_size'],FFT_SIZES)
        self._combo(body,2,'FFT window',self.options['window'],WINDOWS)
        self._entry(body,3,'Scale top (dBFS)',self.options['axis_top_db'])
        self._entry(body,4,'Scale span (dB)',self.options['axis_span_db'])
        self._combo(body,5,'Spectrum amplitude',self.options['amplitude_scale'],('dBFS','Linear'))
        self._entry(body,6,'Linear full scale (mV / mFS)',self.options['linear_top_mv'])
        self._combo(body,7,'Frequency axis',self.options['frequency_scale'],('Log','Linear'))
        self._combo(body,8,'Display decay',self.options['decay_mode'],('Off','Uniform','Exponential'))
        self._entry(body,9,'Decay time (seconds)',self.options['decay_seconds'])
        self._combo(body,10,'Scope trigger',self.options['trigger'],('Free','Rising','Falling'))
        self._entry(body,11,'Trigger level (−1 … 1 FS)',self.options['trigger_level_fs'])
        self._combo(body,12,'Workspace layout',self.options['view_mode'],('Spectrum + scope','30-band + spectrum + scope'))
        ttk.Button(body,text='Apply RTA settings',command=self.apply_options).grid(row=13,column=1,sticky='e',pady=5)
        self.input_status=tk.StringVar(value='Start RTA measurement to see input levels')
        ttk.Label(body,textvariable=self.input_status,font=('DejaVu Sans',9)).grid(row=14,column=0,columnspan=2,sticky='w',pady=5)
        presets=ttk.Frame(body);presets.grid(row=15,column=0,columnspan=2,sticky='ew',pady=(6,0))
        ttk.Button(presets,text='Fast spectrum · 1024 / Hamming',command=lambda:self.analysis_preset(False)).pack(side='left',padx=(0,5))
        ttk.Button(presets,text='30-band · 32768 / Hann',command=lambda:self.analysis_preset(True)).pack(side='left')
        body=ttk.Frame(notebook,padding=14)
        notebook.add(body,text='Reference')
        body.columnconfigure(0,weight=1)
        actions=ttk.Frame(body);actions.grid(row=0,column=0,columnspan=2,sticky='ew',pady=(8,0))
        for index,(title,command) in enumerate((('Store reference',self.store_reference),('Clear reference',self.clear_reference),('Export CSV',self.export_response),('Save reference',self.save_reference),('Load reference',self.load_reference))):
            ttk.Button(actions,text=title,command=command).grid(row=index//3,column=index%3,sticky='ew',padx=(0,4),pady=3)
        ttk.Checkbutton(body,text='Show difference from reference (±20 dB)',variable=app.rta_difference,command=lambda:(app.arrange_rta_layout(),app.redraw())).grid(row=1,column=0,columnspan=2,sticky='w',pady=(10,0))
        ttk.Label(body,text='Reference comparison shows level changes, not a synchronized transfer function.\nUse steady broadband excitation for a full-band reference.\nLow-resolution and very quiet bands remain unavailable.',font=('DejaVu Sans',9)).grid(row=2,column=0,columnspan=2,sticky='w',pady=(8,0))
        self.note=tk.StringVar(value='Reference: none' if app.rta_reference.record is None else 'Reference loaded')
        ttk.Label(self,textvariable=self.note,wraplength=590,font=('DejaVu Sans',9),padding=(14,6)).pack(fill='x')
        self.coarse.configure(command='')
        self.coarse.set(min(10,settings.frequency_hz/1000))
        self.coarse.configure(command=self.coarse_changed)
        self.waveform_changed()
        self.update_idletasks()
        width,height=self.winfo_reqwidth(),self.winfo_reqheight()
        x=max(0,min(self.winfo_screenwidth()-width,app.winfo_rootx()+(app.winfo_width()-width)//2))
        y=max(0,min(self.winfo_screenheight()-height-50,app.winfo_rooty()+35))
        self.geometry(f'+{x}+{y}')
        self.poll()

    @staticmethod
    def _entry(parent,row,label,variable):
        ttk.Label(parent,text=label).grid(row=row,column=0,sticky='w',padx=(0,15),pady=3)
        widget=ttk.Entry(parent,textvariable=variable,width=30)
        widget.grid(row=row,column=1,sticky='ew',pady=3)
        return widget

    @staticmethod
    def _combo(parent,row,label,variable,values):
        ttk.Label(parent,text=label).grid(row=row,column=0,sticky='w',padx=(0,15),pady=3)
        widget=ttk.Combobox(parent,textvariable=variable,values=values,state='readonly',width=30)
        widget.grid(row=row,column=1,sticky='ew',pady=3)
        return widget

    def update_frequency_digits(self,*args):
        try:
            value=float(self.frequency.get())
            self.frequency_digits.set(f'{value:06.1f}' if math.isfinite(value) and 0<=value<=20000 else '0000.0')
        except ValueError:self.frequency_digits.set('0000.0')

    def analysis_preset(self,bands):
        self.options['fft_size'].set('32768' if bands else '1024')
        self.options['window'].set('hann' if bands else 'hamming')
        self.options['view_mode'].set('30-band + spectrum + scope' if bands else 'Spectrum + scope')
        self.options['amplitude_scale'].set('dBFS' if bands else 'Linear')
        self.apply_options()

    def waveform_changed(self,event=None):
        noise=self.waveform.get()=='White noise'
        self.frequency_entry.configure(state='disabled' if noise else 'normal')
        self.range_box.configure(state='disabled' if noise else 'readonly')
        self.coarse.configure(state='disabled' if noise else 'normal')
        if self.app.generator.snapshot()[0]=='On':self.schedule_signal()

    def schedule_signal(self):
        if self._signal_after is not None:self.after_cancel(self._signal_after)
        self._signal_after=self.after(100,self.apply_live_signal)

    def apply_live_signal(self):
        self._signal_after=None
        if self.app.generator.snapshot()[0]=='On':self.output_on(start=False)

    def coarse_changed(self,value):
        multiplier={'×1':1,'×10':10,'×100':100,'×1k':1000,'×10k':10000}[self.multiplier.get()]
        self.frequency.set(f'{min(20000,max(1,float(value)*multiplier)):.2f}')
        self.schedule_signal()

    def level_changed(self,value):
        self.level.set(f'{float(value):.1f}')
        self.schedule_signal()

    def sound_settings(self):
        import shutil
        import subprocess
        for command in (('gnome-control-center','sound'),('pavucontrol',)):
            if shutil.which(command[0]):
                try:subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                except OSError as exc:self.input_status.set(str(exc))
                return
        self.input_status.set('Open your desktop sound settings to select the input port and mixer level')

    def refresh_inputs(self):
        try:
            from audio_capture import input_devices
            self.input_device_box.configure(values=input_devices())
        except Exception as exc:self.input_status.set('Cannot list capture devices: '+str(exc))

    def refresh_devices(self):
        try:self.device_box.configure(values=output_devices());self.error.set('')
        except (OSError,RuntimeError,ValueError) as exc:self.error.set(str(exc))
        except Exception as exc:self.error.set('Cannot list ALSA outputs: '+str(exc))

    def output_on(self,start=True):
        try:
            settings=GeneratorSettings(self.waveform.get(),float(self.frequency.get()),float(self.level.get()),
                self.route.get(),self.device.get(),int(self.rate.get())).validated()
            if start:self.app.generator.start(settings)
            else:self.app.generator.configure(settings)
            self.level_slider.configure(command='')
            self.level_slider.set(settings.level_dbfs)
            self.level_slider.configure(command=self.level_changed)
            self.app.sensor_settings['generator']=asdict(settings)
            import sensor_config
            sensor_config.save(self.app.sensor_settings)
            self.error.set('')
        except (ValueError,OSError,RuntimeError) as exc:self.error.set(str(exc))

    def start_sweep(self):
        try:
            if self._sweep_waiting:raise ValueError('Sweep is already preparing')
            if self.app.profile!='rta':raise ValueError('Select the RTA workspace before starting a sweep')
            if self.app.generator.snapshot()[0]!='Off':raise ValueError('Turn generator output OFF before starting a sweep')
            sweep=SweepSettings(float(self.sweep_start.get()),float(self.sweep_end.get()),
                                float(self.sweep_duration.get()),self.sweep_spacing.get()).validated()
            settings=GeneratorSettings('Sine',sweep.start_hz,float(self.level.get()),self.route.get(),
                                       self.device.get(),int(self.rate.get())).validated()
            if self.app.hold_modes['rta'].get()=='Freeze':raise ValueError('Release Freeze before starting a sweep')
            if self._sweep_after is not None:
                self.after_cancel(self._sweep_after);self._sweep_after=None
            if not (self.app.worker and self.app.worker.is_alive()):self.app.start()
            if not (self.app.worker and self.app.worker.is_alive()):raise ValueError('Unable to start RTA measurement')
            import time
            self._sweep_waiting=True
            self._sweep_finished=False
            self.sweep_status.set('Preparing · Waiting for a complete RTA frame…')
            self._sweep_deadline=time.monotonic()+max(8,4*self.app.rta_options['fft_size']/self.app.rta_options['sample_rate_hz'])
            self._pending_sweep=(settings,sweep)
            self._await_sweep_input()
        except (ValueError,OSError,RuntimeError) as exc:self.sweep_status.set(str(exc))

    def _await_sweep_input(self):
        import time
        self._sweep_after=None
        if not self._sweep_waiting:return
        try:
            if self.app.profile!='rta' or self.app.stop_event.is_set() or not (self.app.worker and self.app.worker.is_alive()):
                raise ValueError('Sweep cancelled · RTA measurement stopped')
            if self.app.latest and self.app.analysis:
                settings,sweep=self._pending_sweep
                self.app.rta_peaks.clear()
                self.app.rta_peaks.set_frequency_range(sweep.start_hz,sweep.end_hz)
                self.app.rta_peaks.set_recording(True)
                self.app.rta_show_peaks.set(True)
                self.app.generator.start_sweep(settings,sweep)
                self._sweep_waiting=False
                self.app.sensor_settings['generator_sweep']=asdict(sweep)
                import sensor_config
                try:sensor_config.save(self.app.sensor_settings)
                except OSError:self.note.set('Sweep running; settings could not be saved')
                self.sweep_status.set('Sweeping…')
                return
            if time.monotonic()>self._sweep_deadline:raise ValueError('No complete RTA frame · Check input and start measurement again')
            self._sweep_after=self.after(100,self._await_sweep_input)
        except (ValueError,OSError,RuntimeError) as exc:
            self._sweep_waiting=False
            self.sweep_status.set(str(exc))

    def stop_sweep(self):
        self._sweep_waiting=False
        if self._sweep_after is not None:
            self.after_cancel(self._sweep_after);self._sweep_after=None
        self.app.generator.stop()
        self.app.rta_peaks.set_recording(False)
        self._sweep_finished=True
        self.sweep_status.set('Sweep stopped · Retained peaks preserved')

    def bass_sweep_preset(self):
        if self.app.worker and self.app.worker.is_alive():
            self.note.set('Stop measurement before applying the bass resonance preset')
            return
        if self.app.generator.snapshot()[0]!='Off':
            self.note.set('Turn generator output OFF before applying the bass resonance preset')
            return
        self.sweep_start.set('20');self.sweep_end.set('100');self.sweep_duration.set('60')
        self.sweep_spacing.set('Logarithmic')
        self.options['fft_size'].set('32768');self.options['window'].set('hann')
        self.apply_options()
        self.note.set('Bass preset: 20–100 Hz / 60 s, 32768-sample Hann FFT. Press Start sweep when ready. Output remains OFF.')

    def clear_spectrum_peaks(self):
        self.app.rta_peaks.clear()
        self.app.rta_peaks.set_recording(True)
        self.app.redraw()
        self.note.set('Spectrum peaks cleared; new input frames will be retained')

    def export_spectrum_peaks(self):
        if not self.app.latest:self.note.set('Start RTA measurement first');return
        channel=sorted(self.app.latest['channels'])[self.app.rta_channel.get()-1]
        filename=filedialog.asksaveasfilename(parent=self,defaultextension='.csv',filetypes=[('Spectrum peaks','*.csv')])
        if not filename:return
        try:self.app.rta_peaks.export_csv(filename,channel)
        except (ValueError,OSError) as exc:self.note.set(str(exc))
        else:self.note.set('Retained spectrum peak curve exported in dBFS')

    def apply_options(self):
        try:
            if self._sweep_waiting or self.app.generator.snapshot()[0]!='Off' and self.app.generator.sweep_progress() is not None:
                raise ValueError('Stop the sweep before changing RTA settings')
            if self.app.worker and self.app.worker.is_alive():
                raise ValueError('Stop measurement before applying RTA settings')
            options=validate({key:(int(value.get()) if key in ('fft_size','sample_rate_hz') else value.get() if key in ('window','trigger','input_source','input_device','amplitude_scale','frequency_scale','decay_mode','view_mode') else float(value.get()))
                              for key,value in self.options.items()})
            import sensor_config
            updated=dict(self.app.sensor_settings,rta_analysis=options)
            sensor_config.save(updated)
            self.app.sensor_settings=updated
            self.app.rta_options=options
            self.app.rta_decay.clear()
            self.app.rta_peaks.clear()
            self.app.arrange_rta_layout()
            self.app.rta_difference.set(False)
            self.app.arrange_rta_layout()
            if self.app.profile=='rta':
                self.app.latest=self.app.analysis=None
                self.app.capture_snapshot=None
                self.app.scope_preview_packet=self.app.scope_display=None
                self.app.hold_processors['rta'].reset()
                self.app.hold_payload['rta']=None
                self.app.hold_input_refs['rta']=None
                self.app.frozen_scopes['rta']=None
                self.app.redraw()
            self.note.set('RTA settings saved. Start RTA measurement to apply them.')
        except (ValueError,OSError) as exc:self.note.set(str(exc))

    def current(self):
        app=self.app
        if app.profile!='rta' or not app.latest:raise ValueError('Start RTA measurement first')
        payload=app.hold_payload['rta'] or {}
        channel=sorted(app.latest['channels'])[app.rta_channel.get()-1]
        result=payload.get('display',{}).get(channel)
        if result is None or result.get('band_levels') is None:raise ValueError('Waiting for a complete RTA frame')
        if result.get('clipped_samples',0):raise ValueError('Input is clipping; reduce input level before storing or exporting')
        return result,signature(app.latest['metadata'],app.rta_options,channel)

    def store_reference(self):
        try:
            result,context=self.current()
            self.app.rta_reference.capture(result['band_levels'],context)
            _,_,settings=self.app.generator.snapshot()
            self.app.rta_reference.record['generator_settings']=asdict(settings)
            self.app.rta_reference.record['generator_state']=self.app.generator.snapshot()[0]
            self.note.set(f'Reference stored for RTA {self.app.rta_channel.get()}')
            self.app.redraw()
        except ValueError as exc:self.note.set(str(exc))

    def clear_reference(self):
        self.app.rta_reference.record=None
        self.app.rta_difference.set(False)
        self.app.arrange_rta_layout()
        self.app.redraw()
        self.note.set('Reference cleared')

    def save_reference(self):
        if self.app.rta_reference.record is None:self.note.set('Store a reference first');return
        filename=filedialog.asksaveasfilename(parent=self,defaultextension='.json',filetypes=[('RTA reference','*.json')])
        if not filename:return
        try:Path(filename).write_text(json.dumps(self.app.rta_reference.record,indent=2,allow_nan=False)+'\n')
        except (OSError,ValueError) as exc:self.note.set(str(exc))
        else:self.note.set('Reference saved')

    def load_reference(self):
        filename=filedialog.askopenfilename(parent=self,filetypes=[('RTA reference','*.json')])
        if not filename:return
        try:
            if Path(filename).stat().st_size>131072:raise ValueError('Reference file is too large')
            self.app.rta_reference.load(json.loads(Path(filename).read_text()))
            self.app.rta_difference.set(False)
            self.app.arrange_rta_layout()
            self.note.set('Reference loaded; input and FFT settings must match for comparison')
            self.app.redraw()
        except (OSError,ValueError) as exc:self.note.set(str(exc))

    def export_response(self):
        try:result,context=self.current()
        except ValueError as exc:self.note.set(str(exc));return
        filename=filedialog.asksaveasfilename(parent=self,defaultextension='.csv',filetypes=[('RTA response','*.csv')])
        if not filename:return
        try:self.app.rta_reference.export_csv(filename,result['band_levels'],context)
        except (OSError,ValueError) as exc:self.note.set(str(exc))
        else:self.note.set('30-band response exported')

    def poll(self):
        state,error,_=self.app.generator.snapshot()
        self.output_status.set('Output '+state.upper())
        self.on_button.configure(state='disabled' if state!='Off' else 'normal')
        if error:self.error.set(error)
        from rta_response import peak_response
        response=None
        if self.app.profile=='rta' and self.app.latest:
            channel=sorted(self.app.latest['channels'])[self.app.rta_channel.get()-1]
            response=peak_response(self.app.rta_peaks.snapshot(channel))
        self.sweep_peak.set('Peak response —' if response is None else
                            f'Peak response  {response["frequency_hz"]:.1f} Hz  ·  {response["level_dbfs"]:.1f} dBFS')
        progress=self.app.generator.sweep_progress()
        level_locked=self._sweep_waiting or state!='Off' and progress is not None
        self.level_slider.configure(state='disabled' if level_locked else 'normal')
        self.level_entry.configure(state='disabled' if level_locked else 'normal')
        self.sweep_button.configure(state='disabled' if self._sweep_waiting or state!='Off' else 'normal')
        if progress is not None and not self._sweep_waiting:
            self.sweep_meter['value']=progress['fraction']*100
            if state in ('Starting','On'):
                self.sweep_status.set(f'Sweeping · {progress["frequency_hz"]:.1f} Hz · {progress["elapsed_s"]:.1f} s')
                if self.app.profile!='rta' or self.app.stop_event.is_set():self.stop_sweep()
            elif state=='Off' and not self._sweep_finished:
                self._sweep_finished=True
                if progress['completed'] and not error:
                    # Allow the final acoustic samples to reach an FFT frame.
                    delay=int(1000*(self.app.rta_options['fft_size']/self.app.rta_options['sample_rate_hz']+.25))
                    self._sweep_after=self.after(delay,self.finish_sweep)
                    self.sweep_status.set('Sweep complete · Capturing final response…')
                else:
                    self.app.rta_peaks.set_recording(False)
                    self.sweep_status.set('Sweep stopped · '+(error or 'Retained peaks preserved'))
        payload=self.app.hold_payload['rta'] or {}
        results=list(sorted(payload.get('display',{}).items())) if self.app.profile=='rta' else []
        for index,(meter,label) in enumerate(zip(self.input_meters,self.input_labels)):
            result=results[index][1] if index<len(results) else {}
            peak=max((abs(value) for value in result.get('waveform',())),default=0)
            level=20*math.log10(max(peak/32768,1e-6))
            meter['value']=max(0,min(60,level+60)) if result else 0
            label.set(('Left / RTA 1' if index==0 else 'Right / RTA 2')+(' · CLIP' if result.get('clipped_samples') else f' · {level:.1f} dBFS' if result else ' · — dBFS'))
        try:
            result,_=self.current()
            rms=result.get('ac_rms_counts',0)
            level=20*math.log10(max(rms/32768*math.sqrt(2),1e-6))
            self.input_status.set(f'RTA {self.app.rta_channel.get()} · Input {level:.1f} dBFS · Peak {result["peak_hz"]:.1f} Hz')
        except ValueError as exc:self.input_status.set(str(exc))
        self._after=self.after(250,self.poll)

    def finish_sweep(self):
        self._sweep_after=None
        self.app.rta_peaks.set_recording(False)
        self.sweep_status.set('Sweep complete · Output OFF · Peak curve retained')
        self.app.redraw()

    def dismiss(self):
        self.withdraw()

    def destroy(self):
        if self._sweep_after is not None:
            try:self.after_cancel(self._sweep_after)
            except tk.TclError:pass
        if self._signal_after is not None:
            try:self.after_cancel(self._signal_after)
            except tk.TclError:pass
        if self._after is not None:
            try:self.after_cancel(self._after)
            except tk.TclError:pass
        super().destroy()
