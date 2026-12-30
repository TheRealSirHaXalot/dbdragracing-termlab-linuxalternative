# SPDX-License-Identifier: GPL-3.0-or-later
"""Persist confirmed sensor facts separately from unverified measurement choices."""
import copy
import json
import math
import os
from pathlib import Path
import tempfile


def config_path():
    return Path(os.environ.get('XDG_CONFIG_HOME', Path.home()/'.config'))/'dbdrag-racing'/'sensors.json'


def validate(settings):
    if settings.get('version') != 1 or len(settings.get('sensors', [])) != 2:
        raise ValueError('Expected two sensors in version 1 configuration')
    for sensor in settings['sensors']:
        if not isinstance(sensor.get('name'), str) or not sensor['name'].strip():
            raise ValueError('Each sensor needs a name')
        factor = sensor.get('k_factor')
        if factor is not None and (isinstance(factor, bool) or not isinstance(factor, (int,float)) or not math.isfinite(factor)):
            raise ValueError('Sensor K-factor must be finite')
        channel = sensor.get('adc_channel')
        if channel is not None and (type(channel) is not int or not 0 <= channel <= 15):
            raise ValueError('ADC assignment must be null or channel 0–15')
    assigned = [s['adc_channel'] for s in settings['sensors'] if s.get('adc_channel') is not None]
    if len(assigned) != len(set(assigned)):
        raise ValueError('Sensors cannot share an ADC assignment')
    if 'display_update_hz' in settings:
        from display_refresh import UPDATE_RATES
        if type(settings['display_update_hz']) is not int or settings['display_update_hz'] not in UPDATE_RATES:
            raise ValueError('Invalid display update rate')
    return settings


def load(path=None):
    path = Path(path) if path is not None else config_path()
    if path.exists():
        return validate(json.loads(path.read_text()))
    return {'version':1, 'sensors':[{'name':f'Pressure sensor {i}', 'k_factor':None,
                                    'k_factor_source':None, 'adc_channel':None} for i in (1,2)],
            'reference':None, 'measurement_verified':False}


def save(settings, path=None):
    validate(settings)
    path = Path(path) if path is not None else config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.sensors-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(settings, stream, indent=2, allow_nan=False)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def capture_context(settings):
    return {'sensor_configuration':copy.deepcopy(validate(settings)),
            'measurement_mode':'uncalibrated ADC diagnostics; no SPL result'}


def spl_status(settings, index=None):
    """Distinguish missing sensor factors from unfinished SPL verification."""
    sensors = settings['sensors'] if index is None else [settings['sensors'][index]]
    if any(sensor.get('k_factor') is None for sensor in sensors):
        return 'Enter sensor K-factor'
    if index is not None:
        return f"K {sensors[0]['k_factor']:g} · SPL verification pending"
    return 'K-factors saved · SPL verification pending'
