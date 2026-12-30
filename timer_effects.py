# SPDX-License-Identifier: GPL-3.0-or-later
"""Presentation-only round-start pulse, driven by the existing UI refresh."""
import math
import time


class RoundStartPulse:
    """Return a four-second green start pulse, otherwise the timer yellow.

    ``snapshot`` needs the competition model's ``state`` and ``elapsed`` fields.
    The injectable clock is monotonic wall time, so pausing the round does not
    extend the pulse. No callbacks, timers, or snapshot mutations are created.
    """

    YELLOW = '#f4ff00'
    DURATION = 4.0
    FREQUENCY = 2.0

    def __init__(self, clock=None):
        self._clock = clock if clock is not None else time.monotonic
        self._previous_state = None
        self._round_started = None

    def color(self, snapshot):
        now = self._clock()
        state = snapshot.get('state')
        if state == 'running':
            if self._previous_state not in ('running', 'paused'):
                elapsed = snapshot.get('elapsed', 0.0)
                if (isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool)
                        and math.isfinite(elapsed) and elapsed >= 0):
                    self._round_started = now - elapsed
                else:
                    self._round_started = None
        elif state == 'paused':
            if self._previous_state not in ('running', 'paused'):
                # A first-seen paused round has no recoverable wall start time.
                self._round_started = None
        else:
            self._round_started = None
        self._previous_state = state

        if self._round_started is None:
            return self.YELLOW
        age = now - self._round_started
        if not 0 <= age < self.DURATION:
            return self.YELLOW
        brightness = (1 + math.cos(2 * math.pi * self.FREQUENCY * age)) / 2
        # Both endpoints remain bright enough for large timer text on dark UI.
        red = round(45 + 35 * brightness)
        green = round(190 + 65 * brightness)
        blue = round(80 + 35 * brightness)
        return f'#{red:02x}{green:02x}{blue:02x}'
