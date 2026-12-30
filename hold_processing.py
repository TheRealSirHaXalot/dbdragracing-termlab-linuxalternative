# SPDX-License-Identifier: GPL-3.0-or-later
"""Display hold and averaging without changing SPL calibration.

RTA averaging combines frames in linear power. SPL peak hold preserves the
complete winning measurement frame, including its associated frequency.
Auto Reset measures elapsed time from enable or manual Clear using a monotonic
clock. Reset timing and averaging equivalence have not been validated.
"""
from collections import deque
import copy
import math
import numbers
import time

try:
    import numpy as _np
except ImportError:
    _np=None

MODES = ('Live','Peak hold','Freeze')
AVERAGES = (0,4,8,16)


def _finite(value, label):
    if isinstance(value,bool) or not isinstance(value,numbers.Real) or not math.isfinite(value):
        raise ValueError(label+' must be finite')
    return float(value)


def _same(left,right):
    if left is right:return True
    try:return bool(left==right)
    except (TypeError,ValueError):return False


class HoldProcessor:
    def __init__(self, mode='Live', average_frames=0, clock=None):
        self.mode='Live'
        self.average_frames=0
        self._clock=clock or time.monotonic
        self.auto_reset_seconds=0
        self._epoch=self._clock()
        self._identity=None
        self._last_frame=None
        self._have_frame=False
        self._history={}
        self._held={}
        self._payload=None
        self._spl={}
        self._spl_frames={}
        self.set_mode(mode)
        self.set_averaging(average_frames)

    def set_mode(self,mode):
        if mode not in MODES:raise ValueError('Unknown display hold mode')
        self.mode=mode
        if self._payload is not None:self._payload['mode']=mode

    def set_averaging(self,frames):
        if frames=='Off':frames=0
        if isinstance(frames,bool) or not isinstance(frames,int) or frames not in AVERAGES:
            raise ValueError('Averaging must be Off,4,8 or16 frames')
        if frames!=self.average_frames:
            self.average_frames=frames
            self.clear()

    def set_auto_reset(self,seconds):
        if isinstance(seconds,bool) or not isinstance(seconds,int) or not 0<=seconds<=300:
            raise ValueError('Auto Reset must be disabled(0) or1–300 seconds')
        self.auto_reset_seconds=seconds
        self._epoch=self._clock()

    def tick(self):
        if self.auto_reset_seconds and self._clock()-self._epoch>=self.auto_reset_seconds:
            self.clear()
            return True
        return False

    def clear(self):
        """Clear peaks/average history without reseeding an already-seen frame."""
        self._history={}
        self._held={}
        self._epoch=self._clock()
        if self._payload is not None:
            self._payload=dict(self._payload,held={})
        for lane in self._spl.values():
            lane.update(peak_level=None,peak_hz=None,peak_frame=None)

    def reset(self):
        """Forget acquisition/calibration context while retaining operator settings."""
        self.clear()
        self._identity=None
        self._last_frame=None
        self._have_frame=False
        self._payload=None
        self._spl={}
        self._spl_frames={}

    @staticmethod
    def _signature(profile,metadata,analyses):
        config=tuple(metadata.get(key) for key in ('first_channel','last_channel','range','reference','period_ns'))
        config+=(metadata.get('driver_version_at_start') or metadata.get('driver_version'),)
        layout=[]
        for channel,result in sorted(analyses.items()):
            delta=_finite(result['bin_hz'],'FFT bin spacing')
            if delta<=0 or len(result['magnitudes'])==0:raise ValueError('Invalid spectrum layout')
            if _np is not None:
                values=_np.asarray(result['magnitudes'])
                if values.ndim!=1 or values.dtype.kind not in 'uif' or not _np.isfinite(values).all() or (values<0).any():
                    raise ValueError('Spectrum magnitudes must be finite nonnegative numbers')
            else:
                for magnitude in result['magnitudes']:
                    if _finite(magnitude,'Spectrum magnitude')<0:raise ValueError('Spectrum magnitude cannot be negative')
            bands=result.get('band_levels')
            if bands is not None:
                for value in bands:
                    if value is not None:_finite(value,'Band level')
            layout.append((channel,delta,len(result['magnitudes']),result.get('window'),
                           None if bands is None else len(bands)))
        if not layout:raise ValueError('A spectrum frame requires at least one channel')
        return profile,config,tuple(layout)

    @staticmethod
    def _power_average(values):
        # hypot avoids overflow from squaring a finite large amplitude.
        return math.hypot(*values)/math.sqrt(len(values))

    def update(self,profile,frame_id,metadata,analyses):
        self.tick()
        identity=self._signature(profile,metadata,analyses)
        if identity!=self._identity:
            self.clear()
            self._identity=identity
            self._last_frame=None
            self._have_frame=False
            self._payload=None
            self._spl={}
            self._spl_frames={}
        if self._have_frame and _same(frame_id,self._last_frame):
            return self.snapshot()
        self._last_frame=frame_id
        self._have_frame=True
        if self.mode=='Freeze':return self.snapshot()
        live={}
        for channel,result in analyses.items():
            magnitudes=(_np.asarray(result['magnitudes'],dtype=float).copy() if _np is not None
                        else [float(v) for v in result['magnitudes']])
            bands=None if result.get('band_levels') is None else list(result['band_levels'])
            history=self._history.setdefault(channel,deque(maxlen=self.average_frames or 1))
            history.append((magnitudes,bands))
            if self.average_frames:
                if _np is not None:
                    magnitudes=_np.hypot.reduce(_np.stack([row[0] for row in history]),axis=0)/math.sqrt(len(history))
                else:
                    magnitudes=[self._power_average([row[0][i] for row in history]) for i in range(len(magnitudes))]
                if bands is not None:
                    averaged=[]
                    for index,current in enumerate(bands):
                        # Missing current-band resolution stays missing. Earlier
                        # available values never invent an unavailable band.
                        available=[row[1][index] for row in history if row[1] is not None and row[1][index] is not None]
                        if current is None or not available:averaged.append(None);continue
                        maximum=max(available)
                        averaged.append(maximum+10*math.log10(sum(10**((value-maximum)/10) for value in available)/len(available)))
                    bands=averaged
            if _np is not None:magnitudes=magnitudes.tolist()
            processed=dict(result,magnitudes=magnitudes)
            if bands is not None:processed['band_levels']=bands
            processed['native_power_average_frames']=len(history) if self.average_frames else 0
            processed['averaging_method']='linear-power'
            live[channel]=processed
            previous=self._held.get(channel)
            held=dict(processed,magnitudes=list(magnitudes))
            # Calibrated SPL is only owned through publish_spl, never inferred
            # from an untrusted analysis payload or raw-count peak.
            held.pop('levels_db_spl',None)
            if previous is not None:
                held['magnitudes']=(_np.maximum(previous['magnitudes'],magnitudes).tolist() if _np is not None else
                                    [max(old,new) for old,new in zip(previous['magnitudes'],magnitudes)])
            if bands is not None:
                old_bands=previous.get('band_levels') if previous is not None else None
                held['band_levels']=[(old_bands[i] if old_bands is not None else None) if value is None else max(value,old_bands[i]) if old_bands is not None and old_bands[i] is not None else value
                                     for i,value in enumerate(bands)]
            self._held[channel]=held
        self._payload={'profile':profile,'mode':self.mode,'average_frames':self.average_frames,
                       'live':live,'display':live,'held':self._held}
        return self.snapshot()

    def snapshot(self):
        if self._payload is None:return None
        def channel_copy(channels):
            return {channel:{key:list(value) if isinstance(value,list) else copy.deepcopy(value) if isinstance(value,dict) else value
                             for key,value in result.items()} for channel,result in channels.items()}
        live=channel_copy(self._payload['live'])
        return dict(self._payload,live=live,display=live,held=channel_copy(self._payload['held']))

    def publish_spl(self,lane,value,hz,verified=False,frame_id=None,frame=None):
        if isinstance(lane,bool) or not isinstance(lane,int) or lane not in (0,1):
            raise ValueError('SPL lane must be0 or1')
        if value is not None:
            if verified is not True:raise ValueError('Calibrated SPL requires an explicitly verified input')
            value=_finite(value,'SPL level');hz=_finite(hz,'SPL frequency')
            if hz<0:raise ValueError('SPL frequency cannot be negative')
        elif hz is not None:
            raise ValueError('Missing SPL level must have no frequency')
        return self._publish_level(lane,value,hz,frame_id,frame)

    def publish_estimate(self,lane,result,frame_id,frame=None):
        from pressure_processing import METHOD
        if result.get('method')!=METHOD or result.get('physical_spl_verified') is not False:
            raise ValueError('Expected a measurement with physical verification pending')
        if type(lane) is not int or lane not in (0,1):raise ValueError('Invalid lane')
        value,hz=result['display_db'],result['peak_hz']
        if value is not None:
            value=_finite(value,'Estimated SPL');hz=_finite(hz,'Frequency')
            if hz<0:raise ValueError('Frequency cannot be negative')
        elif hz is not None:raise ValueError('Missing estimate must have no frequency')
        return self._publish_level(lane,value,hz,frame_id,frame)

    def _publish_level(self,lane,value,hz,frame_id,frame):
        self.tick()
        if frame_id is not None and lane in self._spl_frames and _same(frame_id,self._spl_frames[lane]):
            return self.spl_snapshot(lane)
        if frame_id is not None:self._spl_frames[lane]=frame_id
        if self.mode=='Freeze':return self.spl_snapshot(lane)
        state=self._spl.setdefault(lane,{'current_level':None,'current_hz':None,'peak_level':None,
                                         'peak_hz':None,'current_frame':None,'peak_frame':None})
        state.update(current_level=value,current_hz=hz,current_frame=copy.deepcopy(frame) if value is not None else None)
        if value is not None and (state['peak_level'] is None or value>state['peak_level']):
            state.update(peak_level=value,peak_hz=hz,peak_frame=copy.deepcopy(frame))
        return self.spl_snapshot(lane)

    def spl_snapshot(self,lane):
        return copy.deepcopy(self._spl.get(lane,{'current_level':None,'current_hz':None,'peak_level':None,
                                                'peak_hz':None,'current_frame':None,'peak_frame':None}))
