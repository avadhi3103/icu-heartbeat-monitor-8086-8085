"""DAC0808-style write-only latch (74LS374 + DAC0808).

The CPU writes a byte; the analog output is value/255 of full scale.
Reads float (FFh) because the latch has no read-back path.
"""


class DACLatch:
    def __init__(self, name="DAC"):
        self.name = name
        self.value = 0

    def read(self, reg):
        return 0xFF

    def write(self, reg, value):
        self.value = value & 0xFF

    @property
    def fraction(self):
        return self.value / 255.0
