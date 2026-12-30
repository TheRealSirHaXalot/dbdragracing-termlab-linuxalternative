# SPDX-License-Identifier: GPL-3.0-or-later
"""Input spectra using NumPy's documented real DFT and standard window functions.

Spectral magnitudes are one-sided peak amplitudes in input-count units.
"""
from functools import lru_cache
import math
import numpy as np


@lru_cache(maxsize=16)
def _weights(count, window):
    if window == 'rectangular':
        values = np.ones(count)
    elif window == 'hann':
        # Periodic Hann for spectral analysis; np.hanning itself is symmetric.
        values = np.hanning(count + 1)[:-1]
    elif window == 'hamming':
        values = np.hamming(count)
    elif window == 'blackman':
        values = np.blackman(count)
    elif window == 'bartlett':
        values = np.bartlett(count)
    elif window == 'welch':
        positions = np.linspace(-1.,1.,count)
        values = 1.-positions**2
    elif window == 'gaussian':
        positions = np.linspace(-1.,1.,count)
        values = np.exp(-.5*(positions/.4)**2)
    else:
        raise ValueError('Unsupported spectrum window')
    values.setflags(write=False)
    coherent_gain = float(values.mean())
    noise_bandwidth = float(np.mean(values ** 2) / coherent_gain ** 2)
    return values, coherent_gain, noise_bandwidth


class Spectrum:
    def analyze(self, values, rate, window='rectangular'):
        raw = np.asarray(values, dtype=np.float64)
        if raw.ndim != 1 or raw.size < 4 or raw.size & (raw.size - 1):
            raise ValueError('Spectrum requires a one-dimensional power-of-two block')
        if not math.isfinite(rate) or rate <= 0 or not np.isfinite(raw).all():
            raise ValueError('Spectrum requires finite samples and a positive sample rate')
        count = raw.size
        weights, gain, enbw_bins = _weights(count, window)
        offset = float(raw.mean())
        centered = raw - offset
        transformed = np.fft.rfft(centered * weights)
        amplitudes = np.abs(transformed) / (count * gain)
        amplitudes[1:-1] *= 2
        peak = int(np.argmax(amplitudes[1:])) + 1
        spacing = rate / count
        return {
            'window':window, 'window_energy_factor':enbw_bins,
            'enbw_hz':spacing * enbw_bins, 'mean_counts':offset,
            'ac_rms_counts':float(np.sqrt(np.mean(centered ** 2))),
            'waveform':centered.tolist(), 'magnitudes':amplitudes.tolist(),
            'bin_hz':spacing, 'peak_hz':peak * spacing,
            'peak_counts':float(amplitudes[peak]),
            'clipped_samples':int(np.count_nonzero((raw == 0) | (raw == 65535))),
        }
