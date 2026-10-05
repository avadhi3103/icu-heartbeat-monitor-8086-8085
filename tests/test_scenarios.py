"""End-to-end scenarios running the real 8086 (and, from M5, 8085) binaries."""

import pytest

from sim.plant import Plant
from sim.system import System

PB_PUMP, PB_HEATER, PB_COOL, PB_ALARM = 0x01, 0x02, 0x04, 0x08
PB_RELIEF, PB_READY, PB_FAULT = 0x10, 0x20, 0x40


def running(temperature=70.0, level=60.0):
    """System already in RUN with the plant near its operating point."""
    s = System(plant=Plant(temperature=temperature, level=level))
    s.run_ms(1200)                 # boot; 8085 (if present) sees heartbeats for 1 s
    s.press("START")
    s.run_ms(500)
    assert s.mode == "RUN"
    return s


# --------------------------------------------------------------- scenario 1
def test_1_normal_run_settles_and_display_is_correct():
    s = System()                                   # cold tank: 25 C, 45 %
    s.run_ms(300)
    s.press("START")
    temps, levels = [], []
    for sec in range(120):
        s.run_ms(1000)
        if sec >= 100:                             # last 20 s of the 120 s window
            temps.append(s.plant.T)
            levels.append(s.plant.L)
            raw = s.ram("RAW_TEMP")
            assert s.display_digits() == f"{raw * 150 // 255:>3d}"
            assert abs(int(s.display_digits()) - s.plant.T) <= 1.5
    assert s.mode == "RUN"
    assert all(abs(t - 70) <= 3 for t in temps), (min(temps), max(temps))
    assert all(abs(l - 60) <= 5 for l in levels), (min(levels), max(levels))
    assert s.bus.errors == 0


# --------------------------------------------------------------- scenario 2
def test_2_cooling_failure_trips_irq1_within_one_slice():
    s = running(temperature=96.0)
    s.plant.faults.cooling_failure = True
    s.plant.faults.heater_runaway = True
    elapsed = s.run_until(lambda: s.comparators.overtemp.out, 20000)
    assert elapsed is not None
    trip_ms = s.time_ms
    s.step_ms()                                    # one 1 ms slice later
    pb = s.port_b
    assert s.cpu.last_vector == 0x51 or s.log.find("HOST", "type 51h")
    assert not pb & PB_HEATER and pb & PB_COOL and pb & PB_ALARM
    assert s.dac_inlet.value == 0
    assert s.time_ms - trip_ms == 1
    s.run_ms(300)
    assert s.mode == "TRIPPED"
    assert s.log.find("8086", "TRIP overtemperature")


# --------------------------------------------------------------- scenario 3
def test_3_estop_during_overtemp_nmi_first_and_8085_trap_drops_relay():
    s = running()
    assert s.relay
    s.plant.T = 101.0                              # overtemp comparator trips ...
    s.set_estop(True)                              # ... in the same slice as E-stop
    s.step_ms()
    assert s.comparators.overtemp.out and s.pic.irr & 0x02
    assert not s.relay                             # 8085 TRAP -> SOD = 0 this slice
    s.run_ms(5)
    host = [t for _, src, t in s.log if src == "HOST"]
    i_nmi = host.index("NMI -> type 02h (IVT 0008h)")
    i_irq1 = next(i for i, t in enumerate(host) if t.startswith("INTA -> type 51h"))
    assert i_nmi < i_irq1                          # NMI serviced before IRQ1
    assert s.log.find("8085", "TRAP acknowledged")
    assert s.mode == "ESTOP"                       # IRQ1 ISR does not override ESTOP
    a = s.actuators()
    assert not (a.pump or a.heater or a.cooling or a.relief) and a.inlet == a.outlet == 0
    assert s.port_b & PB_ALARM

    # recovery: E-stop released, heartbeats continue -> 8085 re-energises after 1 s
    s.plant.T = 60.0
    s.set_estop(False)
    t0 = s.time_ms
    assert s.run_until(lambda: s.relay, 1500) is not None
    assert 1000 <= s.time_ms - t0 <= 1100
    s.press("RESET")
    s.run_ms(300)
    assert s.mode == "IDLE"


# --------------------------------------------------------------- scenario 4
def test_4_timer_irq_during_safety_isr_stays_pending_until_iret():
    s = running()
    s.plant.T = 101.0                              # comparator trips next slice
    assert s.run_until(lambda: s.cpu.last_vector == 0x51, 50) is not None
    regs = s.cpu.regs()
    assert regs["IP"] == s.sym("OVT_ISR") and not regs["FLAGS"] & 0x0200
    s.cpu.run(5)                                   # a few instructions into the ISR
    s.pic.pulse_irq(4)                             # 8254 tick arrives now
    assert s.pic.irr & 0x10                        # latched in IRR ...
    assert not s.pic.int_line                      # ... IR1 in service blocks it
    s.service_interrupts()
    assert s.cpu.last_vector == 0x51               # not accepted
    while s.cpu.reg("CS") == 0x1000 and s.sym("OVT_ISR") <= s.cpu.reg("IP") < s.sym("HHL_ISR") \
            or s.sym("LOGGER_ISR") <= s.cpu.reg("IP"):
        s.cpu.run(1)                               # finish ISR up to and incl. IRET
        assert s.pic.irr & 0x10 or s.cpu.last_vector == 0x51
    assert s.cpu.interrupts_enabled                # IRET restored IF
    s.service_interrupts()
    assert s.cpu.last_vector == 0x54               # only now
    log = [t for _, src, t in s.log if src == "HOST"]
    assert log.index("EOI IR1 (ISR=00000000)") < len(log) - 1
    assert log[-1].startswith("INTA -> type 54h")


# --------------------------------------------------------------- scenario 5
def test_5_reset_refused_while_fault_persists_then_accepted():
    s = running()
    s.plant.T = 101.5                              # overtemp that persists
    s.run_ms(50)
    assert s.mode == "TRIPPED"
    s.press("RESET")
    s.run_ms(300)
    assert s.mode == "TRIPPED"
    assert s.log.find("8086", "RESET REFUSED")
    s.plant.T = 60.0                               # fault cleared
    s.run_ms(50)
    assert not s.comparators.overtemp.out
    s.press("RESET")
    s.run_ms(300)
    assert s.mode == "IDLE"
    assert s.log.find("8086", "RESET accepted")
    assert s.ram("FORCE_ON") == 0 and s.ram("FAULT") == 0


# --------------------------------------------------------------- scenario 6
def test_6_sensor_open_circuit_trips_irq3_safe_state():
    s = running()
    s.plant.faults.sensor_open.add(2)              # level transmitter wire broken
    s.run_ms(5)
    assert s.log.find("HOST", "type 53h")
    pb = s.port_b
    assert pb & PB_FAULT and not pb & PB_HEATER and pb & PB_ALARM
    s.run_ms(200)
    pb = s.port_b
    assert s.mode == "TRIPPED"
    assert not pb & (PB_PUMP | PB_HEATER) and s.dac_inlet.value == 0
    assert s.ram("RAW_LEVEL") == 0xFF
    assert s.log.find("8086", "TRIP sensor open circuit")


# ----------------------------------------------------------- other trips
def test_blocked_vent_overpressure_opens_relief_irq0():
    s = running()
    s.plant.faults.vent_blocked = True
    assert s.run_until(lambda: s.comparators.overpressure.out, 60000) is not None
    s.run_ms(2)
    pb = s.port_b
    assert pb & PB_RELIEF and not pb & PB_HEATER and pb & PB_ALARM
    assert s.log.find("8086", "WARNING pressure")      # software layer fired first
    s.run_ms(2000)
    assert s.plant.P < 5.7                             # relief valve vents it


def test_outlet_stuck_overflow_trips_irq2():
    s = running(level=90.0)
    s.plant.faults.outlet_stuck = True
    s.plant.L = 95.5
    s.run_ms(3)
    assert s.log.find("HOST", "type 52h")
    assert s.dac_inlet.value == 0 and s.dac_outlet.value == 0xFF
    assert s.port_b & PB_ALARM


def test_logger_ring_buffer_entries():
    s = running()
    codes = [s.ram("LOG_BUF", 128)[i * 4] for i in range(s.ram("LOG_HEAD"))]
    assert codes[:2] == [0x01, 0x02]                   # BOOT, START
    entry = s.ram("LOG_BUF", 8)[4:8]
    assert entry[1] == 1                               # mode RUN when START logged
    assert s.ram_word("LOG_COUNT") == len(codes)


# --------------------------------------------------------------- scenario 7
def test_7_8086_hang_8085_cuts_power_within_500_to_600ms():
    s = running()
    # inject right after a heartbeat edge reached the 8085
    assert s.run_until(lambda: s.last_heartbeat_ms == s.time_ms, 500) is not None
    hb = s.last_heartbeat_ms
    s.inject_hang()
    t_hang = s.time_ms
    assert s.run_until(lambda: not s.relay, 1000) is not None
    assert s.last_heartbeat_ms == hb               # no heartbeat since the hang
    assert 500 <= s.relay_drop_ms - t_hang <= 600
    assert 500 <= s.relay_drop_ms - hb <= 600
    a = s.actuators()
    assert not (a.pump or a.heater or a.cooling or a.relief)
    assert a.inlet == 0 and a.outlet == 0 and not a.powered
    assert s.wd_ram("STATE") == 1
    assert s.ram_word("TICKS") > 0                 # IRQ4 still runs: only main loop hung
    s.run_ms(3000)
    assert not s.relay                             # stays locked: no heartbeat


# --------------------------------------------------------------- scenario 8
def test_8_nasm_rejects_non_8086_instruction(tmp_path):
    from tools import build
    src = tmp_path / "bad.asm"
    src.write_text("bits 16\ncpu 8086\norg 0\n    push 5\n")
    r = build.nasm(str(src), str(tmp_path / "bad.bin"))
    assert r.returncode != 0
    assert "8086" in (r.stdout + r.stderr) or "not supported" in (r.stdout + r.stderr)
    ok = tmp_path / "ok.asm"
    ok.write_text("bits 16\ncpu 8086\norg 0\n    mov ax, 5\n    push ax\n")
    assert build.nasm(str(ok), str(tmp_path / "ok.bin")).returncode == 0
