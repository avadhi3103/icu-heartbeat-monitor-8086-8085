"""National ADC0809: 8-channel, 8-bit successive-approximation ADC.

Pins modelled:
    ADD A, B, C  channel select, latched by the rising edge of ALE
    SOC (START)  rising edge resets the SAR, falling edge starts conversion
    EOC          goes LOW when conversion starts, HIGH when it completes
    OE           tied high, so D0-D7 always show the output latch
In this design ALE and SOC are tied together and driven by 8255-A PC3.

Conversion time is CONVERSION_US (100 us at 640 kHz). The simulator advances
the ADC in 100 us sub-slices, so EOC rises at the first sub-slice boundary
where MORE than 100 us have elapsed: the low time seen by the 8086 is
100-200 us (500-1000 instructions).
"""

CONVERSION_US = 100


class ADC0809:
    def __init__(self, vref=5.0):
        self.vref = vref
        self.inputs = [0.0] * 8        # analog input voltages IN0..IN7
        self.address = 0
        self.ale_soc = 0
        self.eoc = 1
        self.data = 0
        self.busy = False
        self.elapsed_us = 0.0
        self.sample = 0
        self.conversions = 0

    def counts_for(self, channel):
        v = min(max(self.inputs[channel], 0.0), self.vref)
        return int(round(v / self.vref * 255))

    def set_pins(self, address, ale_soc):
        """Drive ADD A-C and the ALE/SOC line (from 8255-A port C)."""
        ale_soc = 1 if ale_soc else 0
        if ale_soc and not self.ale_soc:          # rising edge: ALE latches address
            self.address = address & 7            # and SOC resets the SAR
            self.busy = False
        elif self.ale_soc and not ale_soc:        # falling edge: start conversion
            self.sample = self.counts_for(self.address)   # sample-and-hold
            self.busy = True
            self.eoc = 0
            self.elapsed_us = 0.0
        self.ale_soc = ale_soc

    def advance(self, us):
        if not self.busy:
            return
        self.elapsed_us += us
        if self.elapsed_us > CONVERSION_US:
            self.data = self.sample                # result to the tri-state latch
            self.busy = False
            self.eoc = 1
            self.conversions += 1
