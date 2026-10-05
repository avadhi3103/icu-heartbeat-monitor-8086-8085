"""Merged, time-stamped event log shared by the host, the 8085 and the GUI."""

from collections import deque


class EventLog:
    def __init__(self, maxlen=5000):
        self.entries = deque(maxlen=maxlen)
        self.clock = lambda: 0.0          # replaced by System: returns sim time in ms
        self.total = 0                    # monotonically increasing entry count

    def add(self, source, text):
        self.entries.append((self.clock(), source, text))
        self.total += 1

    def find(self, source=None, contains=None):
        """Return entries matching a source and/or substring (used by tests)."""
        out = []
        for t, src, text in self.entries:
            if source is not None and src != source:
                continue
            if contains is not None and contains not in text:
                continue
            out.append((t, src, text))
        return out

    def __iter__(self):
        return iter(self.entries)
