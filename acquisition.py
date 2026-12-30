# SPDX-License-Identifier: GPL-3.0-or-later
"""Live hardware capture transport and spectrum processing."""
import json
import math
from pathlib import Path
import subprocess
import time

from spectrum_analysis import Spectrum

ROOT = Path(__file__).resolve().parent


def driver_version():
    try:
        return Path('/sys/module/cb_das16_cs/version').read_text().strip()
    except OSError:
        return None


def capture_progressive(first=0,gain=0,rate=8192,scans=4096,reference='ground',cancel=None,on_chunk=None,last=None):
    """Provisional live scopes plus a strictly completed contiguous FFT block.

    last defaults to first+1; an explicit last supports a consecutive1–16channel scan.
    Partial chunks may be drawn, but never exported/analyzed as a complete
    capture until the footer, EOF, exit status and driver version are checked.
    """
    import array
    import os
    import selectors
    import struct
    import sys
    import tempfile
    last = first + 1 if last is None else last
    if (type(first) is not int or type(last) is not int or not 0 <= first <= last <= 15 or
            type(scans) is not int or not 1 <= scans <= 1048576 or
            not math.isfinite(rate) or rate <= 0):
        raise ValueError('Invalid progressive capture request')
    channel_count = last - first + 1
    command=[str(ROOT/'tools/paced-capture'),str(first),str(gain),str(rate),str(scans),reference,str(last)]
    version=driver_version()
    deadline=time.monotonic()+scans*channel_count/rate*3+5
    with tempfile.TemporaryFile() as errors:
        process=subprocess.Popen(command,stdout=subprocess.PIPE,stderr=errors)
        selector=selectors.DefaultSelector()
        selector.register(process.stdout,selectors.EVENT_READ)
        pending=bytearray()
        def more():
            if cancel is not None and cancel.is_set():raise InterruptedError('Capture stopped')
            if time.monotonic()>deadline:raise TimeoutError('Capture process timed out')
            if not selector.select(.05):return
            chunk=os.read(process.stdout.fileno(),65536)
            if not chunk:
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors='replace').strip() or 'Capture ended without validated completion')
            pending.extend(chunk)
        def exact(n):
            while len(pending)<n:more()
            out=bytes(pending[:n]);del pending[:n];return out
        try:
            while b'\n' not in pending:
                more()
                if len(pending)>16384 and b'\n' not in pending:raise ValueError('Oversized acquisition header')
            line,_,rest=pending.partition(b'\n');pending=bytearray(rest)
            meta=json.loads(line)
            if (meta.get('protocol')!='dbdrag-racing-paced-v1' or meta['first_channel']!=first or meta['last_channel']!=last or
                meta['range']!=gain or meta['reference']!=reference or meta['scans']!=scans or meta['samples']!=scans*channel_count or
                not 1<=scans<=1048576 or not 10000<=meta['period_ns']<=10000000):
                raise ValueError('Invalid progressive capture metadata')
            meta['per_channel_rate_hz']=1e9/meta['period_ns']/channel_count
            meta['driver_version_at_start']=version
            channels={channel:[] for channel in range(first,last+1)}
            # Match paced-capture:512Hz SPL must not wait for256scans(.5s).
            hop=32 if rate/channel_count<=1024 else 2048 if rate>20000 else 256
            for start in range(0,scans,hop):
                n=min(hop,scans-start)
                values=array.array('H');values.frombytes(exact(n*channel_count*2))
                if sys.byteorder!='little':values.byteswap()
                chunk={channel:values[channel-first::channel_count].tolist() for channel in channels}
                for channel in channels:channels[channel].extend(chunk[channel])
                if on_chunk is not None:on_chunk({'metadata':dict(meta),'channels':chunk,'first_scan':start})
            footer=exact(16)
            if footer[:8]!=b'TLABDONE':raise ValueError('Missing completion footer')
            elapsed=struct.unpack('<d',footer[8:])[0]
            if not math.isfinite(elapsed) or elapsed<0:raise ValueError('Invalid acquisition duration')
            # Check clean process completion and ensure there are no extra samples.
            while process.poll() is None:
                if cancel is not None and cancel.is_set():raise InterruptedError('Capture stopped')
                if time.monotonic()>deadline:raise TimeoutError('Reader did not exit')
                time.sleep(.005)
            extra=process.stdout.read()
            if pending or extra or process.returncode:
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors='replace').strip() or 'Capture completion failed')
            if driver_version()!=version:raise RuntimeError('Input driver changed during capture')
            meta.update(driver_version=version,host_elapsed_s=elapsed)
            return {'metadata':meta,'channels':channels}
        finally:
            selector.close()
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=1)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            process.stdout.close()
