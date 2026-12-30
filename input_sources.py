# SPDX-License-Identifier: GPL-3.0-or-later
"""Label captures from verified wiring, independently of mutable UI controls."""

# Rate is the aggregate conversion rate; pressure scans six inputs at512Hz each.
# Pressure gain1 selects ±5V and calibration record range0.
PROFILES = {
    'pressure': {'first':0, 'last':5, 'gain':1, 'rate':3072, 'reference':'diff',
                 'window_size':512, 'hop_size':32},
    'rta': {'first':4, 'last':5, 'gain':2, 'rate':100000, 'reference':'diff'},
}


def describe_capture(metadata, settings):
    channels = range(metadata['first_channel'],metadata['last_channel']+1)
    if metadata.get('source')=='soundcard':
        return {'kind':'rta','labels':{0:'Soundcard left',1:'Soundcard right'},
                'measurement_mode':'Soundcard RTA input in dBFS; no calibrated SPL result',
                'mapping_verified':True}
    mapping = settings.get('front_rta_ports',{}).get('observed_adc_mapping',{})
    verified = {entry['channel']:int(port) for port,entry in mapping.items()
                if entry.get('status') == 'verified_by_microphone_swap'
                and entry.get('reference') == 'diff'}
    if metadata['reference'] == 'diff' and all(c in verified for c in channels):
        return {'kind':'rta', 'labels':{c:f'Front RTA {verified[c]} · ADC {c}' for c in channels},
                'measurement_mode':'RTA input diagnostics in ADC counts; no calibrated SPL result',
                'mapping_verified':True}
    return {'kind':'adc', 'labels':{c:f'ADC {c} · assignment unverified' for c in channels},
            'measurement_mode':'Uncalibrated ADC diagnostics; no SPL result',
            'mapping_verified':False}
