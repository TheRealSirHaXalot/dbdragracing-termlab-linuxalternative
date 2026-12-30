# SPDX-License-Identifier: GPL-3.0-or-later
"""Pressure-level analysis built from NumPy FFTs and documented window formulae.

Compatibility requirements: unsigned 16-bit bipolar input; per-card correction;
no DC removal; symmetric window; one-sided peak amplitudes; float32 level
selection; RMS over an odd bin neighborhood; 20*log10(amplitude)+sensor K.
The numeric selector and exported dictionary fields are retained for saved-data
compatibility.
"""
from functools import lru_cache
import math
import numpy as np
from pcmcia_calibration import correct_count

# Native Comedi range -> (positive full-scale voltage, calibration record code).
RANGES = {0:(10.,1), 1:(5.,0), 2:(2.5,2), 3:(1.25,3)}
BACKEND = 'numpy.fft.rfft'
BACKEND_VERSION = np.__version__
WINDOW_NAMES = ('rectangular','parzen','bartlett','hann','welch','hamming','blackman')


@lru_cache(maxsize=16)
def window_weights(count, mode):
    if type(mode) is not int or mode not in range(7):
        raise ValueError('Unknown window selector')
    if mode == 0:
        weights = np.ones(count)
    elif mode in (1,2):
        # Historical selectors 1 and 2 both request a symmetric triangle.
        weights = np.bartlett(count)
    elif mode == 3:
        weights = np.hanning(count)
    elif mode == 4:
        positions = np.linspace(-1.,1.,count)
        weights = 1. - positions ** 2
    elif mode == 5:
        weights = np.hamming(count)
    else:
        weights = np.blackman(count)
    weights.setflags(write=False)
    return weights


def engineering_volts(samples, range_index, *, coefficients):
    if type(range_index) is not int or range_index not in RANGES:
        raise ValueError('Expected native bipolar range index 0–3')
    raw = list(samples)
    if any(type(value) is not int or not 0 <= value <= 65535 for value in raw):
        raise ValueError('Expected unsigned 16-bit ADC samples')
    codes = raw if coefficients is None else [correct_count(value,coefficients) for value in raw]
    volts = np.asarray(codes,dtype=np.float64) * (RANGES[range_index][0] / 32768.) - RANGES[range_index][0]
    return volts.astype(np.float32).tolist()


def analyze_spl(samples, rate, *, range_index, coefficients,
                k_factor, first_bin, last_bin, bandwidth, window_mode=5):
    volts = np.asarray(engineering_volts(samples,range_index,coefficients=coefficients),dtype=np.float64)
    count = volts.size
    if count < 4 or count & (count-1) or not math.isfinite(rate) or rate <= 0:
        raise ValueError('Expected a power-of-two block and positive sample rate')
    if not math.isfinite(k_factor):
        raise ValueError('Expected a finite K-factor')
    if type(first_bin) is not int or type(last_bin) is not int or not 1 <= first_bin <= last_bin <= count//2:
        raise ValueError('Expected explicit non-DC peak-search bin bounds')
    if type(bandwidth) is not int or bandwidth not in (1,3,5,7,9):
        raise ValueError('Bandwidth must be 1, 3, 5, 7 or 9 bins')
    transformed = np.fft.rfft(volts * window_weights(count,window_mode))
    amplitudes = np.abs(transformed) / count
    amplitudes[1:-1] *= 2
    amplitudes = amplitudes.astype(np.float32)
    populated = np.zeros(amplitudes.size,dtype=np.float32)
    populated[first_bin:last_bin+1] = amplitudes[first_bin:last_bin+1]
    search = populated[first_bin:last_bin+1].astype(np.float64)
    levels = np.full(search.size,-np.inf)
    np.log10(search,out=levels,where=search>0)
    levels = (20. * levels + float(np.float32(k_factor))).astype(np.float32)
    peak = first_bin + int(np.argmax(levels))
    radius = bandwidth//2
    low,high = peak-radius,peak+radius
    if low < 0 or high >= amplitudes.size:
        raise ValueError('Peak neighborhood lies outside the magnitude array')
    # Sum neighborhood energy in double precision.
    energy = float(np.sum(populated[low:high+1].astype(np.float64) ** 2))
    amplitude = math.sqrt(energy / bandwidth)
    level = float(np.float32(20.*math.log10(amplitude)+float(np.float32(k_factor)))) if energy else 0.
    plotted = [None] * amplitudes.size
    plotted[first_bin:last_bin+1] = levels.astype(float).tolist()
    return {
        'reconstructed_level_db':level,  # Existing capture/export schema key.
        'peak_bin':peak, 'peak_hz':peak*rate/count, 'bin_hz':rate/count,
        'neighborhood':{'first_bin':low,'last_bin':high,'divisor':bandwidth,
                        'sum_squares':energy,'amplitude':amplitude,'level':level},
        'magnitudes_volts_peak':amplitudes.astype(float).tolist(),
        'populated_magnitudes_volts_peak':populated.astype(float).tolist(),
        'plotted_levels_db':plotted, 'peak_selection':'strict-first-float32-db',
        'neighborhood_population':'search-bins-only-zero-outside',
        'k_factor':k_factor, 'window':WINDOW_NAMES[window_mode],
        'window_mode':window_mode, 'factory_correction_applied':coefficients is not None,
        'range_index':range_index, 'ul_range':RANGES[range_index][1],
        'search_first_bin':first_bin, 'search_last_bin':last_bin,
        'physical_spl_verified':False,
    }
