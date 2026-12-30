# SPDX-License-Identifier: GPL-3.0-or-later
"""Live pressure calculation using NumPy, with explicit physical validation status.

Factory coefficients come from the currently inserted card, never a bundled
card snapshot. Physical calibration is deliberately not inferred from K alone.
"""
import copy
import math
from pathlib import Path
from spl_analysis import analyze_spl, BACKEND, BACKEND_VERSION
from pcmcia_calibration import decode_cis

METHOD='numpy-hamming-5bin-differential-v4'
SAMPLES_PER_CHANNEL=512
NOMINAL_RATE_HZ=512.0
RANGE_INDEX=1
UL_RANGE=0

class PressureProcessor:
    def __init__(self,settings,calibration):
        from sensor_config import validate
        validate(settings)
        self.settings=copy.deepcopy(settings)
        self.calibration=copy.deepcopy(calibration)
        self.coefficients=calibration['ranges'][UL_RANGE]  # UL0 = native range1, +/-5V.
        # Check coefficients even when the first capture is absent.
        from pcmcia_calibration import correct_count
        correct_count(32768,self.coefficients)
        self.mapping=[s.get('adc_channel') if s.get('adc_channel') is not None else i
                      for i,s in enumerate(settings['sensors'])]
        if len(self.mapping)!=2 or len(set(self.mapping))!=2:raise ValueError('Expected two distinct pressure inputs')
        self.context={'method':METHOD,'fft_backend':BACKEND,'fft_backend_version':BACKEND_VERSION,'physical_spl_verified':False,
                      'status':'estimate_reference_pending','adc_channels':self.mapping,
                      'reference':'diff','range_index':RANGE_INDEX,'ul_range':UL_RANGE,
                      'fft_samples_per_channel':SAMPLES_PER_CHANNEL,'nominal_per_channel_rate_hz':NOMINAL_RATE_HZ,
                      'capture_first_channel':0,'capture_last_channel':5,
                      'window':'hamming','window_mode':5,
                      'peak_selection':'strict-first-float32-db',
                      'neighborhood_population':'search-bins-only-zero-outside',
                      'bandwidth_bins':5,'first_bin':10,'last_bin':200,
                      'low_threshold_db':None,'k_factors':[s.get('k_factor') for s in settings['sensors']],
                      'cis_sha256':calibration['cis_sha256'],
                      'mapping_status':'rear1 differential chamber response verified; rear2 assignment pending physical verification'}

    @classmethod
    def from_card(cls,settings,cis_path='/sys/class/pcmcia_socket/pcmcia_socket0/cis'):
        return cls(settings,decode_cis(Path(cis_path).read_bytes()))

    def process(self,block,analyses):
        meta=block['metadata']
        if (meta['range']!=RANGE_INDEX or meta['reference']!='diff' or
                meta.get('first_channel')!=0 or meta.get('last_channel')!=5 or
                set(block['channels'])!=set(range(6)) or
                any(channel not in block['channels'] for channel in self.mapping)):
            raise ValueError('Pressure conversion requires six configured +/-5V differential inputs 0–5')
        if any(len(values)!=SAMPLES_PER_CHANNEL for values in block['channels'].values()):
            raise ValueError('Pressure conversion requires 512 samples per input')
        rate=meta['per_channel_rate_hz']
        measurements=[]
        for lane,channel in enumerate(self.mapping):
            values=block['channels'][channel]
            factor=self.settings['sensors'][lane].get('k_factor')
            status='ok'
            result={'method':METHOD,'physical_spl_verified':False,'level_db':None,
                    'display_db':None,'peak_hz':None,'status':'missing_k_factor'}
            if factor is not None:
                reconstructed=analyze_spl(values,rate,range_index=RANGE_INDEX,coefficients=self.coefficients,
                    k_factor=factor,first_bin=10,last_bin=200,bandwidth=5,window_mode=5)
                level=reconstructed['reconstructed_level_db']
                if any(value in (0,65535) for value in values):status='clipped'
                elif reconstructed['neighborhood']['amplitude']==0:status='no_signal'
                valid=status!='clipped'
                result.update(level_db=level,display_db=level if valid else None,
                              peak_hz=reconstructed['peak_hz'] if valid else None,status=status)
                # Separate key prevents estimates masquerading as calibrated data.
                analyses[channel]['levels_db_estimate']=[value if value is not None and math.isfinite(value) else None
                                                        for value in reconstructed['plotted_levels_db']]
                analyses[channel]['spl_bin_hz']=reconstructed['bin_hz']
            analyses[channel]['spl_measurement']=result
            measurements.append(result)
        block['pressure_measurement']={'context':copy.deepcopy(self.context),'lanes':measurements}
        block.setdefault('display_processing',{}).update(pressure_method=METHOD,pressure_window='hamming',
            pressure_bandwidth_bins=5,pressure_peak_selection='strict-first-float32-db',
            pressure_neighborhood_population='search-bins-only-zero-outside',physical_spl_verified=False)
        return block['pressure_measurement']
