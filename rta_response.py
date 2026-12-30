# SPDX-License-Identifier: GPL-3.0-or-later
"""RTA configuration and stored-reference comparisons in relative decibels."""
import copy
import csv
import math
import threading
from datetime import datetime, timezone
from plot_model import BAND_CENTERS

FFT_SIZES=(1024,2048,4096,8192,16384,32768,65536)
WINDOWS=('rectangular','hann','hamming','blackman','bartlett','welch','gaussian')
DEFAULTS={'fft_size':32768,'window':'hann','axis_top_db':0,'axis_span_db':100,
          'trigger':'Free','trigger_level_fs':0.0,'input_source':'PCMCIA',
          'input_device':'default','sample_rate_hz':50000,
          'amplitude_scale':'dBFS','linear_top_mv':200.0,'frequency_scale':'Log',
          'decay_mode':'Off','decay_seconds':.5,'view_mode':'Spectrum + scope'}


def validate(options):
    if not isinstance(options,dict):raise ValueError('Expected RTA settings')
    result={key:options.get(key,default) for key,default in DEFAULTS.items()}
    if type(result['fft_size']) is not int or result['fft_size'] not in FFT_SIZES:
        raise ValueError('Choose a supported FFT size')
    if result['input_source'] not in ('PCMCIA','Soundcard'):raise ValueError('Invalid RTA input source')
    allowed_rates=(44100,48000,50000) if result['input_source']=='PCMCIA' else (44100,48000)
    if type(result['sample_rate_hz']) is not int or result['sample_rate_hz'] not in allowed_rates:
        raise ValueError('Choose 44100 or 48000 Hz for soundcard input; PCMCIA also supports 50000 Hz')
    device=result['input_device']
    if not isinstance(device,str) or not device or device.startswith('-') or '\x00' in device or len(device)>256:
        raise ValueError('Invalid ALSA input device')
    if result['view_mode'] not in ('Spectrum + scope','30-band + spectrum + scope'):raise ValueError('Invalid RTA view')
    if result['decay_mode'] not in ('Off','Uniform','Exponential'):raise ValueError('Invalid RTA decay mode')
    if result['amplitude_scale'] not in ('dBFS','Linear'):raise ValueError('Invalid amplitude scale')
    if result['frequency_scale'] not in ('Log','Linear'):raise ValueError('Invalid frequency scale')
    if result['window'] not in WINDOWS:raise ValueError('Choose a supported FFT window')
    for name,low,high in (('axis_top_db',-100,40),('axis_span_db',20,140),('trigger_level_fs',-1,1),('linear_top_mv',.01,10000),('decay_seconds',.05,10)):
        value=result[name]
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:
            raise ValueError('Invalid '+name.replace('_',' '))
    if result['trigger'] not in ('Free','Rising','Falling'):raise ValueError('Invalid scope trigger')
    return result


def align_scope(values,mode='Free',level_fs=0.0,length=1024):
    """Return a complete trace starting at the latest matching AC crossing.

    When no crossing leaves enough samples, retain a free-running trace.
    Trigger alignment affects presentation only, never the FFT samples.
    """
    if not values:return []
    if mode=='Free' or len(values)<=length:return list(values[-length:])
    mean=sum(values)/len(values)
    level=mean+level_fs*32768
    for index in range(len(values)-length,0,-1):
        before,after=values[index-1],values[index]
        if ((mode=='Rising' and before<level<=after) or
                (mode=='Falling' and before>level>=after)):
            return list(values[index:index+length])
    return list(values[-length:])


def signature(metadata,options,channel):
    # Reference comparisons require an unchanged input and numerical scale.
    return {'channel':channel,'source':metadata.get('source','pcmcia'),'device':metadata.get('device'),'first_channel':metadata['first_channel'],
            'last_channel':metadata['last_channel'],'range':metadata['range'],
            'reference':metadata['reference'],'period_ns':metadata['period_ns'],
            'fft_size':options['fft_size'],'window':options['window'],
            'driver_version':metadata.get('driver_version') or metadata.get('driver_version_at_start')}


def _levels(values):
    if not isinstance(values,(list,tuple)) or len(values)!=len(BAND_CENTERS):
        raise ValueError('Expected 30 RTA bands')
    result=[]
    for value in values:
        if value is not None and (isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value)):
            raise ValueError('Band levels must be finite or unavailable')
        result.append(value)
    return result


class ResponseReference:
    """Compare a measured spectrum with a stored measurement, not a transfer function."""
    def __init__(self):
        self.record=None

    def capture(self,levels,context):
        values=_levels(levels)
        if not any(value is not None and value>-100 for value in values):
            raise ValueError('Reference input is too low; provide a steady test signal first')
        self.record={'version':1,'kind':'rta-band-reference','created_utc':datetime.now(timezone.utc).isoformat(),
                     'centers_hz':list(BAND_CENTERS),'levels_dbfs':values,'context':copy.deepcopy(context)}
        return copy.deepcopy(self.record)

    def load(self,record):
        if (not isinstance(record,dict) or record.get('version')!=1 or record.get('kind')!='rta-band-reference'
                or record.get('centers_hz')!=list(BAND_CENTERS) or not isinstance(record.get('context'),dict)):
            raise ValueError('Not a compatible RTA band reference')
        _levels(record.get('levels_dbfs'))
        self.record=copy.deepcopy(record)

    def compare(self,levels,context):
        if self.record is None:raise ValueError('Store or load a reference first')
        if self.record['context']!=context:
            raise ValueError('Reference uses different input or FFT settings; store a new reference')
        return [None if value is None or baseline is None or value<=-100 or baseline<=-100 else value-baseline
                for value,baseline in zip(_levels(levels),self.record['levels_dbfs'])]

    def export_csv(self,path,levels,context):
        values=_levels(levels)
        differences=self.compare(values,context) if self.record is not None else [None]*len(values)
        baseline=self.record['levels_dbfs'] if self.record is not None else [None]*len(values)
        with open(path,'w',encoding='utf-8',newline='') as stream:
            writer=csv.writer(stream)
            writer.writerow(('frequency_hz','input_dbfs','reference_dbfs','difference_db'))
            for row in zip(BAND_CENTERS,values,baseline,differences):writer.writerow(row)


class DisplayDecay:
    """Presentation-only release: fixed 60 dB fall time or exponential power decay."""
    def __init__(self):
        self._state={}

    def clear(self):
        self._state.clear()

    def apply(self,channel,result,frame_id,now,mode,seconds):
        import numpy as np
        if mode=='Off':return result
        magnitudes=np.asarray(result['magnitudes'],dtype=float)
        bands=result.get('band_levels')
        previous=self._state.get(channel)
        if previous is not None and previous[0]==frame_id:return previous[2]
        if previous is not None and len(previous[2]['magnitudes'])==len(magnitudes):
            elapsed=max(0,now-previous[1])
            old=previous[2]
            if mode=='Uniform':
                factor=10**(-3*elapsed/seconds)
                magnitudes=np.maximum(magnitudes,np.asarray(old['magnitudes'])*factor)
            else:
                factor=math.exp(-elapsed/seconds)
                magnitudes=np.maximum(magnitudes,np.hypot(np.asarray(old['magnitudes'])*math.sqrt(factor),magnitudes*math.sqrt(1-factor)))
            if bands is not None and old.get('band_levels') is not None:
                values=[]
                for current,prior in zip(bands,old['band_levels']):
                    if current is None or prior is None:values.append(current);continue
                    if mode=='Uniform':values.append(max(current,prior-60*elapsed/seconds))
                    else:
                        maximum=max(current,prior)
                        energy=factor*10**((prior-maximum)/10)+(1-factor)*10**((current-maximum)/10)
                        values.append(max(current,maximum+10*math.log10(max(energy,1e-30))))
                bands=values
        processed=dict(result,magnitudes=magnitudes.tolist())
        if bands is not None:processed['band_levels']=list(bands)
        self._state[channel]=(frame_id,now,processed)
        return processed


def peak_response(result):
    """Strongest retained FFT bin inside the excitation's frequency range."""
    if not result:return None
    values=result['magnitudes'];delta=result['bin_hz']
    low,high=result.get('frequency_range_hz',(20,20000))
    first=max(1,math.ceil(low/delta));last=min(len(values)-1,math.floor(high/delta))
    if first>last:return None
    index=max(range(first,last+1),key=values.__getitem__)
    if values[index]<=0:return None
    return {'frequency_hz':index*delta,'level_dbfs':20*math.log10(values[index]/32768),'bin_hz':delta}


class SpectrumPeaks:
    """Per-bin maxima from analyzed frames, independent of redraw and averaging."""
    def __init__(self):
        self._lock=threading.Lock()
        self._epoch=0
        self._context=None
        self._channels={}
        self._recording=True
        self._frequency_range=(20,20000)

    def clear(self):
        with self._lock:
            self._epoch+=1
            self._context=None
            self._channels={}

    def set_frequency_range(self,start_hz,end_hz):
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 1<=v<=20000 for v in (start_hz,end_hz)):
            raise ValueError('Invalid peak-search frequency range')
        with self._lock:
            self._epoch+=1
            self._frequency_range=tuple(sorted((start_hz,end_hz)))
            for result in self._channels.values():result['frequency_range_hz']=self._frequency_range

    def epoch(self):
        with self._lock:return self._epoch

    def set_recording(self,enabled):
        with self._lock:
            self._epoch+=1
            self._recording=bool(enabled)

    def update(self,metadata,analyses,epoch):
        import numpy as np
        context=tuple(metadata.get(key) for key in ('source','device','first_channel','last_channel','range','reference','period_ns'))
        context+=tuple((channel,result['bin_hz'],result.get('window'),len(result['magnitudes'])) for channel,result in sorted(analyses.items()))
        with self._lock:
            if epoch!=self._epoch or not self._recording:return
            if context!=self._context:
                self._channels={}
                self._context=context
            for channel,result in analyses.items():
                values=np.asarray(result['magnitudes'],dtype=float)
                if values.ndim!=1 or not np.isfinite(values).all() or (values<0).any():
                    raise ValueError('Invalid spectrum peak frame')
                previous=self._channels.get(channel)
                if previous is not None:values=np.maximum(values,previous['magnitudes'])
                self._channels[channel]={'magnitudes':values.tolist(),'bin_hz':result['bin_hz'],
                                         'window':result.get('window'),'frequency_range_hz':self._frequency_range}

    def snapshot(self,channel):
        with self._lock:return copy.deepcopy(self._channels.get(channel))

    def export_csv(self,path,channel):
        result=self.snapshot(channel)
        if result is None:raise ValueError('No retained spectrum peaks yet')
        with open(path,'w',encoding='utf-8',newline='') as stream:
            writer=csv.writer(stream)
            writer.writerow(('frequency_hz','peak_dbfs'))
            for index,value in enumerate(result['magnitudes']):
                hz=index*result['bin_hz']
                if 20<=hz<=20000:
                    writer.writerow((hz,20*math.log10(max(value/32768,1e-12))))
