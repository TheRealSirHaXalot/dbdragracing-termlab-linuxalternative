# SPDX-License-Identifier: GPL-3.0-or-later
"""PCMCIA calibration record reader and count-domain correction.

Reads calibration from the inserted card using Python's standard binary-record
facilities and applies an explicit count-correction equation. Card-specific
coefficients are read at runtime rather than bundled with the application.
"""
import hashlib
import math
import struct

_ENTRY = struct.Struct('<BbHH')


def _tuples(data):
    position = 0
    while position < len(data):
        location = position
        tag = data[position]
        position += 1
        if tag == 255:
            return
        if tag == 0:
            continue
        if position >= len(data):
            raise ValueError('Truncated CIS tuple header')
        length = data[position]
        position += 1
        finish = position + length
        if finish > len(data):
            raise ValueError('Truncated CIS tuple data')
        yield location, tag, data[position:finish]
        position = finish


def decode_cis(data):
    selected = None
    for location, tag, payload in _tuples(data):
        if tag != 0x22 or not payload or payload[0] not in (0x55,0x56):
            continue
        if len(payload) != 1 + 4 * _ENTRY.size:
            raise ValueError('Expected four 16-bit calibration entries')
        ranges = {}
        for code, offset, threshold, interval in _ENTRY.iter_unpack(payload[1:]):
            if code not in range(4) or code in ranges or interval == 0:
                raise ValueError('Invalid or duplicate calibration range')
            ranges[code] = dict(start_value=offset,start_step=threshold,step=interval)
        selected = dict(tuple_offset=location,tuple_tag=tag,subtype=payload[0],
                        ranges=ranges,slope_flag=0,resolution_bits=16,
                        cis_sha256=hashlib.sha256(data).hexdigest())
        if payload[0] == 0x56:
            break
    if selected is None:
        raise ValueError('No supported PCMCIA calibration record')
    return selected


def correct_count(sample, coefficients):
    """Apply the card's signed offset and asymmetric staircase correction.

    Relative to midpoint 32768, correction magnitude is ceil(abs(x)/interval).
    Its activation threshold is start_step on the positive side and
    interval-start_step on the nonpositive side. The signed correction is added
    after offset removal, saturating to the ADC domain. Interval 65535 selects
    offset-only modulo conversion, as required by the hardware format.
    """
    if type(sample) is not int or not 0 <= sample <= 65535:
        raise ValueError('Expected an unsigned 16-bit ADC count')
    offset, threshold, interval = (coefficients[key] for key in ('start_value','start_step','step'))
    if (type(offset) is not int or not -128 <= offset <= 127 or
            type(threshold) is not int or not 0 <= threshold <= 65535 or
            type(interval) is not int or not 1 <= interval <= 65535):
        raise ValueError('Invalid 16-bit calibration coefficients')
    adjusted = sample - offset
    if interval == 65535:
        return adjusted % 65536
    centered = sample - 32768
    trigger = threshold if centered > 0 else interval - threshold
    if abs(centered) > trigger:
        steps = math.ceil(abs(centered) / interval)
        adjusted += steps if centered > 0 else -steps
    return min(65535,max(0,adjusted))
