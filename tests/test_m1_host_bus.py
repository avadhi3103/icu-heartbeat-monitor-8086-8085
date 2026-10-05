"""M1: Unicorn host, even-port bus decoding, minimal program writes PB."""

from sim.bus import Bus
from sim.cpu8086_host import Cpu8086Host
from sim.eventlog import EventLog
from tools import build


class Latch:
    """4-register recording device."""
    def __init__(self):
        self.regs = [0] * 4
        self.writes = []

    def read(self, reg):
        return self.regs[reg]

    def write(self, reg, value):
        self.regs[reg] = value
        self.writes.append((reg, value))


def test_bus_even_decoding_maps_a1_a2_to_chip_registers():
    bus = Bus()
    dev = Latch()
    bus.attach(0x80, dev, 4)
    for i, port in enumerate((0x80, 0x82, 0x84, 0x86)):
        bus.io_write(port, 0x10 + i)
        assert dev.regs[i] == 0x10 + i
        assert bus.io_read(port) == 0x10 + i


def test_bus_rejects_odd_and_unmapped_ports():
    log = EventLog()
    bus = Bus(log)
    dev = Latch()
    bus.attach(0x80, dev, 4)
    assert bus.io_read(0x81) == 0xFF           # odd -> upper data byte, no chip
    bus.io_write(0x83, 0x55)
    assert bus.io_read(0x70) == 0xFF           # no chip select
    assert dev.writes == []
    assert bus.errors == 3
    assert len(log.find("HOST", "BUS ERROR")) == 3


def test_minimal_program_writes_port_b():
    with open(build.CTRL_BIN, "rb") as f:
        image = f.read()
    bus = Bus()
    dev = Latch()
    bus.attach(0x80, dev, 4)
    cpu = Cpu8086Host(bus, image)
    cpu.run(1000)
    assert dev.writes[0] == (3, 0x98)          # 8255 control word to 86h first
    assert (1, 0x00) in dev.writes             # then PB (82h) cleared
    regs = cpu.regs()
    assert regs["SS"] == 0x9000 and 0xFFF0 <= regs["SP"] <= 0xFFFE
    assert regs["CS"] == 0x1000
