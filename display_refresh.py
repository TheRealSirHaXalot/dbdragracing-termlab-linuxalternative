# SPDX-License-Identifier: GPL-3.0-or-later
"""Limit presentation cadence independently of acquisition and scoring."""
import time

UPDATE_RATES=(1,2,5,10,15)
DEFAULT_UPDATE_HZ=10

class DisplayRefresh:
    def __init__(self,hz=DEFAULT_UPDATE_HZ,clock=None):
        self.clock=clock or time.monotonic
        self.set_rate(hz)

    def set_rate(self,hz):
        if type(hz) is not int or hz not in UPDATE_RATES:
            raise ValueError('Choose1,2,5,10 or15 updates per second')
        self.hz=hz
        self.last=None

    def due(self,force=False):
        now=self.clock()
        if force or self.last is None or now-self.last>=1/self.hz-1e-9:
            self.last=now
            return True
        return False
