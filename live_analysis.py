# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded rolling FFT previews, independent of hardware capture completion.

These results are provisional live displays, never validated capture exports.
Call reset before every finite hardware command; windows never cross its gap.
"""
import queue
import threading
import time


def _replace(mailbox, value):
    """Keep at most one waiting item; never wait for FFT computation."""
    try:
        mailbox.put_nowait(value)
        return True
    except queue.Full:
        try:
            mailbox.get_nowait()
        except queue.Empty:
            pass
        try:
            mailbox.put_nowait(value)
            return True
        except queue.Full:
            return False


def _worker(inbox, outbox, stopping, profile, pressure_processor, window, spectrum_peaks):
    from spectrum_analysis import Spectrum
    from plot_model import band_levels
    analyzer = Spectrum()
    while not stopping.is_set():
        try:
            generation, block, submitted = inbox.get(timeout=.1)
        except queue.Empty:
            continue
        started = time.monotonic()
        peak_epoch=None if spectrum_peaks is None else spectrum_peaks.epoch()
        try:
            analyses = {channel: analyzer.analyze(values, block['metadata']['per_channel_rate_hz'], window=window)
                        for channel, values in block['channels'].items()}
            if pressure_processor is not None:pressure_processor.process(block,analyses)
            if profile == 'rta':
                for result in analyses.values():
                    result['band_levels'] = band_levels(result['magnitudes'], result['bin_hz'], result['window_energy_factor'])
                if spectrum_peaks is not None:spectrum_peaks.update(block['metadata'],analyses,peak_epoch)
            block['live_analysis_timing'] = {'submitted_at': submitted, 'started_at': started,
                                             'finished_at': time.monotonic()}
            _replace(outbox, (generation, block, analyses, None))
        except Exception as exc:
            _replace(outbox, (generation, None, None, repr(exc)))


class RollingAnalyzer:
    """Latest-window analysis outside the acquisition and Tk event threads.

    submit accepts consecutive capture_progressive callback packets. poll returns
    (block, analyses), or None. Every returned block has live_provisional=True.
    reset discards older generations, even if their FFT is still running.
    """
    def __init__(self, profile='rta', pressure_processor=None, rta_options=None, spectrum_peaks=None):
        if profile not in ('pressure', 'rta'):
            raise ValueError('Unknown live analysis profile')
        self.profile = profile
        from rta_response import validate
        options=validate(rta_options or {})
        self.rta_options=options
        self.window_size = options['fft_size'] if profile == 'rta' else 512
        self.hop_size = max(256,self.window_size//8) if profile == 'rta' else 32
        self.window = options['window'] if profile == 'rta' else 'rectangular'
        self._inbox = queue.Queue(maxsize=1)
        self._outbox = queue.Queue(maxsize=1)
        self._stopping = threading.Event()
        self._lock = threading.RLock()
        self._generation = 0
        self._channels = {}
        self._expected_scan = 0
        self._last_submission = None
        self._identity = None
        self._closed = False
        self._worker = threading.Thread(target=_worker, args=(self._inbox, self._outbox, self._stopping, profile, pressure_processor, self.window, spectrum_peaks), daemon=True)
        self._worker.start()

    def reset(self):
        with self._lock:
            self._generation += 1
            self._channels = {}
            self._expected_scan = 0
            self._last_submission = None
            self._identity = None
            for mailbox in (self._inbox, self._outbox):
                while True:
                    try: mailbox.get_nowait()
                    except queue.Empty: break

    def submit(self, packet):
        with self._lock:
            if self._closed:
                return False
            meta, channels = packet['metadata'], packet['channels']
            identity = tuple(meta.get(key) for key in ('first_channel', 'last_channel', 'range', 'reference', 'period_ns',
                                                        'scans', 'capture_session_id'))
            count = len(next(iter(channels.values()))) if channels else 0
            if (not count or any(len(values) != count for values in channels.values()) or
                    type(packet['first_scan']) is not int or
                    packet['first_scan'] != self._expected_scan or
                    meta['samples'] != meta['scans'] * len(channels) or
                    self._expected_scan + count > meta['scans'] or
                    (self._identity is not None and identity != self._identity) or
                    set(channels) != set(range(meta['first_channel'], meta['last_channel']+1))):
                self.reset()
                raise ValueError('Live analysis chunks must be contiguous and use one input configuration')
            self._identity = identity
            self._expected_scan += count
            for channel, values in channels.items():
                self._channels[channel] = (self._channels.get(channel, []) + values)[-self.window_size:]
            if any(len(values) < self.window_size for values in self._channels.values()):
                return False
            if self._last_submission is not None and self._expected_scan-self._last_submission < self.hop_size:
                return False
            metadata = dict(meta)
            metadata['capture_scans'] = meta['scans']
            metadata['scans'] = self.window_size
            metadata['samples'] = self.window_size * len(channels)
            metadata['per_channel_rate_hz'] = 1e9 / metadata['period_ns'] / len(channels)
            block = {'metadata': metadata,
                     'channels': {channel: list(values) for channel, values in self._channels.items()},
                     'first_scan': self._expected_scan-self.window_size,
                     'live_provisional': True,
                     'display_processing': {'window': self.window,
                                            'fft_samples_per_channel': self.window_size,
                                            'scope_samples_max': min(1024,self.window_size), 'scope_frames_provisional': True,
                                            'spectrum_provisional': True, 'response_measurement': False}}
            accepted = _replace(self._inbox, (self._generation, block, time.monotonic()))
            if accepted:
                self._last_submission = self._expected_scan
            return accepted

    def poll(self):
        latest = None
        while True:
            try: result = self._outbox.get_nowait()
            except queue.Empty: break
            with self._lock:
                if result[0] != self._generation or self._closed:
                    continue
            _, block, analyses, error = result
            if error:
                raise RuntimeError('Live spectrum analysis failed: '+error)
            latest = (block, analyses)
        if not self._closed and not self._worker.is_alive():
            raise RuntimeError('Live spectrum worker stopped unexpectedly')
        return latest

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._generation += 1
            self._stopping.set()
        self._worker.join(timeout=1)
        # A worker already computing an FFT can finish after reset/close. Its
        # generation is obsolete and poll never publishes it.
