# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase-continuous test signals and cancellable ALSA line-output playback."""
from dataclasses import dataclass
import math
import os
import selectors
import shutil
import subprocess
import tempfile
import threading
import time
import numpy as np

WAVEFORMS=('Sine','Square','Triangle','Sawtooth up','Sawtooth down','White noise')
ROUTES=('Both','Left','Right')


@dataclass(frozen=True)
class SweepSettings:
    start_hz: float = 20.0
    end_hz: float = 20000.0
    duration_s: float = 60.0
    spacing: str = 'Logarithmic'

    def validated(self):
        for value,label,low,high in ((self.start_hz,'Start frequency',1,20000),
                                    (self.end_hz,'End frequency',1,20000),
                                    (self.duration_s,'Sweep duration',1,600)):
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value) or not low<=value<=high:
                raise ValueError(f'{label} must be between {low} and {high}')
        if self.start_hz==self.end_hz:raise ValueError('Sweep start and end frequencies must differ')
        if self.spacing not in ('Logarithmic','Linear'):raise ValueError('Choose logarithmic or linear spacing')
        return self

    def frequency(self,t):
        fraction=np.clip(np.asarray(t)/self.duration_s,0,1)
        if self.spacing=='Linear':return self.start_hz+(self.end_hz-self.start_hz)*fraction
        return self.start_hz*np.exp(math.log(self.end_hz/self.start_hz)*fraction)

    def cycles(self,t):
        if self.spacing=='Linear':return self.start_hz*t+(self.end_hz-self.start_hz)*t*t/(2*self.duration_s)
        slope=math.log(self.end_hz/self.start_hz)/self.duration_s
        return self.start_hz*np.expm1(slope*t)/slope


@dataclass(frozen=True)
class GeneratorSettings:
    waveform: str = 'Sine'
    frequency_hz: float = 1000.0
    level_dbfs: float = -40.0
    route: str = 'Both'
    device: str = 'default'
    sample_rate: int = 48000

    def validated(self):
        if self.waveform not in WAVEFORMS or self.route not in ROUTES:
            raise ValueError('Choose a supported waveform and output channel')
        if type(self.sample_rate) is not int or self.sample_rate not in (44100,48000):
            raise ValueError('Output rate must be 44100 or 48000 Hz')
        for value,label in ((self.frequency_hz,'Frequency'),(self.level_dbfs,'Level')):
            if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
                raise ValueError(label+' must be finite')
        if not 1<=self.frequency_hz<=20000 or self.frequency_hz>=self.sample_rate/2:
            raise ValueError('Frequency must be between 1 and 20000 Hz and below Nyquist')
        if not -80<=self.level_dbfs<=0:raise ValueError('Output level must be between -80 and 0 dBFS')
        if not isinstance(self.device,str) or not self.device.strip() or self.device.startswith('-') or '\x00' in self.device or len(self.device)>256:
            raise ValueError('Invalid ALSA output device')
        return self


def output_devices():
    """Return ALSA device identifiers; never open or emit audio while discovering."""
    if shutil.which('aplay') is None:return ['default']
    result=subprocess.run(['aplay','-L'],capture_output=True,text=True,timeout=5,check=True)
    names=[line.strip() for line in result.stdout.splitlines() if line and not line[0].isspace()]
    return list(dict.fromkeys(['default',*names]))


def _blep(phase,step):
    result=np.zeros_like(phase)
    left=phase<step
    x=phase[left]/step
    result[left]=2*x-x*x-1
    right=phase>1-step
    x=(phase[right]-1)/step
    result[right]=x*x+2*x+1
    return result


class SignalOscillator:
    def __init__(self,seed=None):
        self.phase=0.0
        self.gain=0.0
        self.random=np.random.default_rng(seed)
        self.sweep_samples=0

    def render_sweep(self,settings,sweep,frames):
        settings.validated();sweep.validated()
        if type(frames) is not int or not 1<=frames<=65536:raise ValueError('Invalid audio block size')
        t=(self.sweep_samples+np.arange(frames))/settings.sample_rate
        phase=sweep.cycles(t)%1
        values=np.sin(2*np.pi*phase)
        self.sweep_samples+=frames
        # Smooth both ends of the finite signal without changing its frequency.
        envelope=np.minimum(1,np.maximum(0,np.minimum(t,sweep.duration_s-t)/.005))
        return self._pcm(settings,values*envelope)

    def render(self,settings,frames):
        settings.validated()
        if type(frames) is not int or not 1<=frames<=65536:raise ValueError('Invalid audio block size')
        step=settings.frequency_hz/settings.sample_rate
        phase=(self.phase+np.arange(frames)*step)%1
        self.phase=(self.phase+frames*step)%1
        if settings.waveform=='Sine':values=np.sin(2*np.pi*phase)
        elif settings.waveform=='Square':
            values=np.where(phase<.5,1.,-1.)+_blep(phase,step)-_blep((phase+.5)%1,step)
        elif settings.waveform=='Triangle':
            values=np.zeros(frames)
            for harmonic in range(1,min(64,int(.5/step)+1),2):
                values+=((-1)**((harmonic-1)//2)/harmonic**2)*np.sin(2*np.pi*harmonic*phase)
            values*=8/np.pi**2
        elif settings.waveform in ('Sawtooth up','Sawtooth down'):
            values=2*phase-1-_blep(phase,step)
            if settings.waveform=='Sawtooth down':values=-values
        else:values=self.random.uniform(-1,1,frames)
        return self._pcm(settings,values)

    def _pcm(self,settings,values):
        frames=len(values)
        target=10**(settings.level_dbfs/20)
        ramp=min(frames,max(1,int(settings.sample_rate*.005)))
        gain=np.full(frames,target)
        gain[:ramp]=np.linspace(self.gain,target,ramp)
        self.gain=target
        mono=np.rint(np.clip(values*gain,-1,1)*32767).astype('<i2')
        stereo=np.zeros((frames,2),dtype='<i2')
        if settings.route in ('Both','Left'):stereo[:,0]=mono
        if settings.route in ('Both','Right'):stereo[:,1]=mono
        return stereo.tobytes()


class GeneratorOutput:
    """One output worker with bounded write waits; errors are polled by the UI."""
    def __init__(self):
        self._lock=threading.Lock()
        self._stop=threading.Event()
        self._thread=None
        self._settings=GeneratorSettings()
        self._state='Off'
        self._error=''
        self._sweep=None
        self._progress=None

    def snapshot(self):
        with self._lock:return self._state,self._error,self._settings

    def configure(self,settings):
        settings.validated()
        with self._lock:
            if self._thread and self._thread.is_alive() and self._sweep is not None:
                raise ValueError('Stop the sweep before changing the output signal')
            if self._thread and self._thread.is_alive() and (settings.device,settings.sample_rate)!=(self._settings.device,self._settings.sample_rate):
                raise ValueError('Stop the generator before changing output device or sample rate')
            self._settings=settings

    def start(self,settings):
        self.configure(settings)
        if self._thread and self._thread.is_alive():return
        self._launch(None)

    def start_sweep(self,settings,sweep):
        sweep.validated()
        if settings.waveform!='Sine':raise ValueError('Frequency sweeps require a sine waveform')
        if self._thread and self._thread.is_alive():raise ValueError('Stop the generator before starting a sweep')
        self.configure(settings)
        self._launch(sweep)

    def sweep_progress(self):
        with self._lock:return None if self._progress is None else dict(self._progress)

    def _launch(self,sweep):
        if shutil.which('aplay') is None:raise RuntimeError('Install alsa-utils to enable the audio generator')
        self._stop.clear()
        with self._lock:
            self._state='Starting';self._error='';self._sweep=sweep
            self._progress=None if sweep is None else {'elapsed_s':0.,'frequency_hz':sweep.start_hz,'fraction':0.,'completed':False}
        self._thread=threading.Thread(target=self._run,daemon=True,name='audio-generator')
        self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            if self._thread and self._thread.is_alive():self._state='Stopping'

    def close(self):
        self.stop()
        if self._thread:self._thread.join(timeout=2)

    def _run(self):
        process=None
        selector=selectors.DefaultSelector()
        try:
            _,_,settings=self.snapshot()
            sweep=self._sweep
            with tempfile.TemporaryFile() as errors:
                process=subprocess.Popen(['aplay','-q','-D',settings.device,'-t','raw','-f','S16_LE',
                    '-c','2','-r',str(settings.sample_rate),'--buffer-time=100000'],
                    stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=errors,bufsize=0)
                os.set_blocking(process.stdin.fileno(),False)
                selector.register(process.stdin,selectors.EVENT_WRITE)
                oscillator=SignalOscillator()
                while not self._stop.is_set():
                    if process.poll() is not None:
                        errors.seek(0)
                        raise RuntimeError(errors.read(4096).decode(errors='replace').strip() or 'Audio output closed unexpectedly')
                    _,_,settings=self.snapshot()
                    frames=1024 if sweep is None else min(1024,round(sweep.duration_s*settings.sample_rate)-oscillator.sweep_samples)
                    if frames<=0:break
                    pending=memoryview(oscillator.render(settings,frames) if sweep is None else oscillator.render_sweep(settings,sweep,frames))
                    while pending and not self._stop.is_set():
                        if not selector.select(.05):
                            if process.poll() is not None:raise RuntimeError('Audio output stopped; check device connection')
                            continue
                        try:written=os.write(process.stdin.fileno(),pending)
                        except BlockingIOError:continue
                        except BrokenPipeError:
                            errors.seek(0)
                            raise RuntimeError(errors.read(4096).decode(errors='replace').strip() or 'Audio output is not accepting samples')
                        pending=pending[written:]
                    if not self._stop.is_set():
                        with self._lock:
                            self._state='On'
                            if sweep is not None:
                                elapsed=min(sweep.duration_s,oscillator.sweep_samples/settings.sample_rate)
                                self._progress={'elapsed_s':elapsed,'frequency_hz':float(sweep.frequency(elapsed)),
                                                'fraction':elapsed/sweep.duration_s,'completed':False}
                if sweep is not None and not self._stop.is_set():
                    process.stdin.close()
                    deadline=time.monotonic()+2
                    while process.poll() is None and not self._stop.wait(.02):
                        if time.monotonic()>deadline:raise RuntimeError('Audio output did not finish draining')
                    if not self._stop.is_set():
                        if process.returncode!=0:raise RuntimeError('Audio output failed while finishing the sweep')
                        with self._lock:self._progress=dict(self._progress,completed=True)
        except Exception as exc:
            if not self._stop.is_set():
                with self._lock:self._error=str(exc)
        finally:
            selector.close()
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                    try:process.wait(timeout=.5)
                    except subprocess.TimeoutExpired:process.kill();process.wait()
                if process.stdin:process.stdin.close()
            with self._lock:self._state='Off'
