"""M3: 8259/8254 programmed by the 8086, IRQ4 sampling loop, INTA and NMI."""

from sim.system import System


def test_pic_and_pit_programmed_by_8086():
    s = System()
    s.run_ms(2)
    assert s.pic.ready and s.pic.base == 0x50 and s.pic.imr == 0xE0
    c0 = s.pit.counters[0]
    assert c0.mode == 2 and c0.reload == 10000


def test_ivt_filled_by_program():
    s = System()
    s.run_ms(2)
    for vtype, name in ((0x02, "NMI_ISR"), (0x54, "TIMER_ISR")):
        ip = s.cpu.read_word(vtype * 4, seg=0)
        cs = s.cpu.read_word(vtype * 4 + 2, seg=0)
        assert (cs, ip) == (0x1000, s.sym(name))


def test_ten_hz_sampling_and_heartbeat():
    s = System()
    s.plant.faults.sensor_stuck[0] = 119
    hb = []
    s.run_ms(5)
    for _ in range(1000):
        s.step_ms()
        hb.append(s.ppiA.latch[1] >> 7)
    ticks = s.cpu.read_word(s.sym("TICKS"))
    assert ticks == 10                                 # 1 s / 100 ms
    assert s.ram("RAW_TEMP") == 119
    toggles = sum(1 for a, b in zip(hb, hb[1:]) if a != b)
    assert toggles in (9, 10)                          # one toggle per tick
    intas = s.log.find("HOST", "INTA -> type 54h")
    assert len(intas) == 10
    assert len(s.log.find("HOST", "EOI IR4")) == 10
    assert s.pic.isr == 0


def test_nmi_taken_even_with_if_clear():
    s = System()
    s.run_ms(50)
    s.cpu.uc.reg_write(__import__("unicorn").x86_const.UC_X86_REG_EFLAGS, 0x0002)  # CLI
    s.estop = True
    s.step_ms()                                        # NMI injected at boundary
    assert s.log.find("HOST", "NMI -> type 02h")
    s.step_ms()                                        # ISR runs
    assert s.ram("MODE") == 3
    assert s.ppiA.latch[1] & 0x08                      # alarm
    assert s.ppiA.latch[1] & 0x07 == 0                 # pump, heater, cooling off
    s.run_ms(5)
    assert len(s.log.find("HOST", "NMI")) == 1         # edge-triggered: held line = one NMI
