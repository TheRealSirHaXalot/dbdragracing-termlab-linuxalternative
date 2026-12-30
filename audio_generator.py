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
import numpy as np

WAVEFORMS=('Sine','Square','Triangle','Sawtooth up','Sawtooth down','White noise')
ROUTES=('Both','Left','Right')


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

    def snapshot(self):
        with self._lock:return self._state,self._error,self._settings

    def configure(self,settings):
        settings.validated()
        with self._lock:
            if self._thread and self._thread.is_alive() and (settings.device,settings.sample_rate)!=(self._settings.device,self._settings.sample_rate):
                raise ValueError('Stop the generator before changing output device or sample rate')
            self._settings=settings

    def start(self,settings):
        self.configure(settings)
        if self._thread and self._thread.is_alive():return
        if shutil.which('aplay') is None:raise RuntimeError('Install alsa-utils to enable the audio generator')
        self._stop.clear()
        with self._lock:self._state='Starting';self._error=''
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
                    pending=memoryview(oscillator.render(settings,1024))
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
                        with self._lock:self._state='On'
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
