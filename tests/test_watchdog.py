"""The 8085 watchdog program (asm8085/watchdog.asm) on the 8085 emulator."""

import pytest

from sim.cpu8085 import Cpu8085
from tools import build
from tools.asm8085 import read_symbols


class Rig:
    """8085 alone, with a heartbeat generator, 1 ms steps."""

    def __init__(self):
        self.c = Cpu8085()
        with open(build.WD_BIN, "rb") as f:
            self.c.load(f.read())
        self.sym = read_symbols(build.WD_BIN[:-4] + ".sym")
        self.t = 0
        self.hb = False
        self.hb_period = 200
        self.estop = False

    def step(self, ms=1):
        for _ in range(ms):
            if self.hb_period:
                level = (self.t // (self.hb_period // 2)) % 2 == 1
                self.c.set_rst75(level)
            self.c.set_trap(self.estop)
            self.c.sid = int(self.estop)
            self.c.run(3000)
            self.t += 1

    def ram(self, name):
        return self.c.mem[self.sym[name]]


def test_startup_sets_sim_masks_sod_and_stack():
    r = Rig()
    r.step(1)
    c = r.c
    assert c.sod == 1 and c.ie
    assert not c.m75 and c.m65 and c.m55
    assert c.sp == 0x2000 or c.sp == 0x1FFE      # main loop (or inside DELAY10)


def test_armed_loop_is_exactly_10ms():
    r = Rig()
    r.hb_period = 0                                  # no heartbeat
    r.step(5)
    start = r.ram("WDCNT")
    r.step(300)
    assert start - r.ram("WDCNT") == 30              # one decrement per 10 ms
    assert r.c.sod == 1


def test_heartbeat_keeps_relay_on():
    r = Rig()
    r.step(3000)
    assert r.c.sod == 1 and r.ram("STATE") == 0
    assert r.ram("WDCNT") >= 29


def test_no_heartbeat_drops_relay_after_500ms_and_locks():
    r = Rig()
    r.step(1000)
    r.hb_period = 0
    last_edge = max(t for t in range(1000) if t % 200 == 100)   # last rising edge
    t_drop = None
    for _ in range(800):
        r.step(1)
        if r.c.sod == 0 and t_drop is None:
            t_drop = r.t
    assert 500 <= t_drop - last_edge <= 600
    assert r.ram("STATE") == 1


def test_trap_drops_relay_immediately_and_unlocks_after_release_plus_1s():
    r = Rig()
    r.step(500)
    r.estop = True
    r.step(1)
    assert r.c.sod == 0 and r.ram("STATE") == 1
    r.step(2000)
    assert r.c.sod == 0                              # still pressed: stays locked
    r.estop = False
    t0 = r.t
    while r.c.sod == 0 and r.t - t0 < 3000:
        r.step(1)
    assert 1000 <= r.t - t0 <= 1100                  # 100 good 10 ms periods
    assert r.ram("STATE") == 0


def test_locked_stays_locked_without_heartbeat_even_if_estop_released():
    r = Rig()
    r.step(300)
    r.estop = True
    r.step(10)
    r.hb_period = 0
    r.estop = False
    r.step(3000)
    assert r.c.sod == 0
