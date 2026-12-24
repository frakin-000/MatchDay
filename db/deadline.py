"""One monotonic time budget shared by the stages of a request."""

import time


class Deadline:
    def __init__(self, seconds, *, clock=time.monotonic):
        self.clock = clock
        self.expires = clock() + max(0, seconds)

    def remaining(self, limit=None):
        seconds = self.expires - self.clock()
        if seconds <= 0:
            raise TimeoutError('Request deadline exhausted')
        return seconds if limit is None else min(seconds, limit)

    def capped(self, seconds):
        return Deadline(self.remaining(seconds), clock=self.clock)
