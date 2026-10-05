"""8086 I/O bus with even-address decoding for 8-bit peripherals.

The 8086 has a 16-bit data bus. 8-bit peripherals are wired to the LOWER data
byte (D0-D7), which the CPU only drives for EVEN addresses (A0 = 0). Therefore
CPU A0 is not connected to the chips; instead CPU A1 drives chip A0 and CPU A2
drives chip A1. A chip with 4 registers occupies ports base, base+2, base+4,
base+6.

Any access to an odd port or to an address with no chip select is logged as a
BUS ERROR and reads return FFh (a floating, pulled-up bus).
"""


class Bus:
    def __init__(self, log=None):
        self.map = {}          # cpu port -> (device, chip register index)
        self.names = {}        # cpu port -> printable name
        self.log = log
        self.errors = 0

    def attach(self, base, device, n_regs, name=""):
        if base & 1:
            raise ValueError("8-bit peripherals must start on an even port")
        for i in range(n_regs):
            port = base + 2 * i          # CPU A1 -> chip A0, CPU A2 -> chip A1
            if port in self.map:
                raise ValueError(f"port {port:02X}h already decoded")
            self.map[port] = (device, i)
            self.names[port] = f"{name}[{i}]"

    def _error(self, kind, port, value=None):
        self.errors += 1
        if self.log is not None:
            detail = "" if value is None else f" data={value:02X}h"
            why = "odd address" if port & 1 else "no chip select"
            self.log.add("HOST", f"BUS ERROR: {kind} port {port:04X}h ({why}){detail}")

    def io_read(self, port):
        port &= 0xFFFF
        entry = None if port & 1 else self.map.get(port)
        if entry is None:
            self._error("IN", port)
            return 0xFF
        dev, reg = entry
        return dev.read(reg) & 0xFF

    def io_write(self, port, value):
        port &= 0xFFFF
        entry = None if port & 1 else self.map.get(port)
        if entry is None:
            self._error("OUT", port, value & 0xFF)
            return
        dev, reg = entry
        dev.write(reg, value & 0xFF)
