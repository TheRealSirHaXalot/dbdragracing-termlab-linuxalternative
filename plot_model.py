# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit display scales; no automatic peak normalization or SPL calibration."""
import math

# Nominal one-third-octave band centers used by the RTA display.
BAND_CENTERS=(25,31.5,40,50,63,80,100,125,160,200,250,315,400,500,630,
              800,1000,1250,1600,2000,2500,3150,4000,5000,6300,8000,10000,12500,16000,20000)
FULL_SCALE=32768.0

def dbfs(value):
    # Peak-amplitude reference: a full-scale sinusoid reads 0 dBFS in the FFT.
    return max(-120.0,20*math.log10(max(abs(value)/FULL_SCALE,1e-6)))

def band_levels(magnitudes,bin_hz,window_energy=1.0):
    """FFT-integrated band RMS, referenced to full-scale sine RMS.

    Bands with fewer than 3 FFT bin centres are unavailable. These FFT-integrated
    levels are not calibrated transfer-function or acoustic SPL measurements.
    """
    levels=[]
    for center in BAND_CENTERS:
        low,high=center/2**(1/6),center*2**(1/6)
        first=max(1,math.ceil(low/bin_hz));last=min(len(magnitudes)-2,math.floor(high/bin_hz))
        if last-first+1<3 or high>(len(magnitudes)-1)*bin_hz:
            levels.append(None);continue
        peak_equivalent=math.sqrt(sum(magnitudes[k]**2 for k in range(first,last+1))/window_energy)
        levels.append(dbfs(peak_equivalent))
    return levels

def scope_points(waveform,rate,zoom,base_samples=None):
    base=len(waveform) if base_samples is None else base_samples
    wanted=max(2,math.ceil(base/zoom))
    count=min(len(waveform),wanted)
    return [v/FULL_SCALE for v in waveform[-count:]],(wanted-1)/rate*1000

def frequency_label(hz):
    return f'{hz/1000:g}k' if hz>=1000 else f'{hz:g}'


def dominant_frequency(result, low=10.0, high=200.0):
    """Strongest nonzero FFT bin in the pressure display band; no SPL estimate."""
    delta=result.get('bin_hz')
    values=result.get('magnitudes',())
    if not isinstance(delta,(int,float)) or not math.isfinite(delta) or delta<=0:return None
    first=max(1,math.ceil(low/delta));last=min(len(values)-1,math.floor(high/delta))
    candidates=[k for k in range(first,last+1) if math.isfinite(values[k]) and values[k]>0]
    return max(candidates,key=values.__getitem__)*delta if candidates else None
