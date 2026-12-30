# SPDX-License-Identifier: GPL-3.0-or-later
"""Cancellable stereo soundcard input with validated WAV format metadata."""
import os
import selectors
import shutil
import struct
import subprocess
import tempfile
import time
import numpy as np


def input_devices():
    if shutil.which('arecord') is None:return ['default']
    result=subprocess.run(['arecord','-L'],capture_output=True,text=True,timeout=5,check=True)
    names=[line.strip() for line in result.stdout.splitlines() if line and not line[0].isspace()]
    return list(dict.fromkeys(['default',*names]))


def capture_soundcard(first=0,gain=0,rate=96000,scans=32768,reference='audio',cancel=None,on_chunk=None,last=1,device='default'):
    if first!=0 or last!=1 or gain!=0 or reference!='audio' or rate not in (88200,96000):
        raise ValueError('Soundcard input requires stereo 16-bit audio at 44100 or 48000 Hz')
    if type(scans) is not int or not 1<=scans<=1048576:raise ValueError('Invalid soundcard capture size')
    if not isinstance(device,str) or not device or device.startswith('-') or '\x00' in device or len(device)>256:
        raise ValueError('Invalid ALSA capture device')
    if shutil.which('arecord') is None:raise RuntimeError('Install alsa-utils to enable soundcard input')
    sample_rate=rate//2
    command=['arecord','-q','-D',device,'-t','wav','-f','S16_LE','-c','2','-r',str(sample_rate),'-s',str(scans),'--fatal-errors']
    deadline=time.monotonic()+scans/sample_rate*3+5
    started=time.monotonic()
    with tempfile.TemporaryFile() as errors:
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=errors)
        selector=selectors.DefaultSelector()
        selector.register(process.stdout,selectors.EVENT_READ)
        pending=bytearray()
        def exact(count):
            while len(pending)<count:
                if cancel is not None and cancel.is_set():raise InterruptedError('Capture stopped')
                if time.monotonic()>deadline:raise TimeoutError('Soundcard capture timed out')
                if not selector.select(.05):continue
                chunk=os.read(process.stdout.fileno(),65536)
                if not chunk:
                    errors.seek(0)
                    raise RuntimeError(errors.read(4096).decode(errors='replace').strip() or 'Soundcard capture ended before completion')
                pending.extend(chunk)
            result=bytes(pending[:count]);del pending[:count];return result
        try:
            riff=exact(12)
            if riff[:4]!=b'RIFF' or riff[8:]!=b'WAVE':raise ValueError('Soundcard did not return a WAV stream')
            actual_rate=None
            # Permit standard RIFF metadata chunks without assuming a 44-byte header.
            for _ in range(32):
                tag,size=struct.unpack('<4sI',exact(8))
                if tag==b'data':
                    if actual_rate is None:raise ValueError('Missing WAV audio format')
                    if size<scans*4:raise ValueError('WAV stream is shorter than requested')
                    break
                if size>65536:raise ValueError('Oversized WAV metadata')
                payload=exact(size+(size%2))[:size]
                if tag==b'fmt ':
                    if len(payload)<16:raise ValueError('Truncated WAV audio format')
                    encoding,channels,actual_rate,byte_rate,alignment,bits=struct.unpack('<HHIIHH',payload[:16])
                    if encoding!=1 or channels!=2 or bits!=16 or alignment!=4 or byte_rate!=actual_rate*4 or actual_rate!=sample_rate:
                        raise ValueError('Soundcard returned a different sample rate or unsupported audio format; choose a resampling ALSA device')
            else:raise ValueError('Missing WAV data chunk')
            meta={'source':'soundcard','device':device,'protocol':'dbdrag-racing-audio-v1',
                  'samples':scans*2,'scans':scans,'first_channel':0,'last_channel':1,'range':0,
                  'reference':'audio','period_ns':1e9/(sample_rate*2),'per_channel_rate_hz':float(sample_rate),
                  'driver_version_at_start':None,'driver_version':None}
            channels={0:[],1:[]}
            for first_scan in range(0,scans,2048):
                count=min(2048,scans-first_scan)
                signed=np.frombuffer(exact(count*4),dtype='<i2').reshape(-1,2)
                unsigned=signed.astype(np.int32)+32768
                chunk={channel:unsigned[:,channel].tolist() for channel in (0,1)}
                for channel in (0,1):channels[channel].extend(chunk[channel])
                if on_chunk:on_chunk({'metadata':dict(meta),'channels':chunk,'first_scan':first_scan})
            while process.poll() is None:
                if cancel is not None and cancel.is_set():raise InterruptedError('Capture stopped')
                if time.monotonic()>deadline:raise TimeoutError('Soundcard did not finish capture')
                time.sleep(.005)
            if process.returncode or pending or process.stdout.read(1):
                errors.seek(0)
                raise RuntimeError(errors.read(4096).decode(errors='replace').strip() or 'Soundcard capture did not finish cleanly')
            meta['host_elapsed_s']=time.monotonic()-started
            return {'metadata':meta,'channels':channels}
        finally:
            selector.close()
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=.5)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            process.stdout.close()
