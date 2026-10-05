"""8254 mode 2 timing."""

from sim.periph.pit8254 import PIT8254


def program(pit, n):
    pit.write(3, 0x34)                 # counter 0, LSB/MSB, mode 2, binary
    pit.write(0, n & 0xFF)
    pit.write(0, n >> 8)


def trace(c, clocks):
    out = []
    for _ in range(clocks):
        c.clock(1)
        out.append(int(c.out))
    return out


def test_mode2_low_for_one_clock_every_n_clocks():
    pit = PIT8254()
    program(pit, 5)
    c = pit.counters[0]
    assert c.out                       # control word sets OUT high in mode 2
    # clock 1 loads N; then 5, 4, 3, 2, 1(low), reload(high) ...
    t = trace(c, 16)
    assert t == [1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1, 1, 0, 1]
    lows = [i for i, v in enumerate(t) if v == 0]
    assert [b - a for a, b in zip(lows, lows[1:])] == [5, 5]   # period = N


def test_mode2_10000_count_gives_100ms_at_100khz():
    pit = PIT8254()
    program(pit, 10000)
    c = pit.counters[0]
    edges = []
    c.on_out = lambda lvl: edges.append((lvl, ticks[0]))
    ticks = [0]
    for ms in range(1, 1002):          # load clock + 1 s, 1 ms batches of 100 clocks
        ticks[0] = ms
        c.clock(100)
    rising = [t for lvl, t in edges if lvl]
    assert len(rising) == 10
    assert [b - a for a, b in zip(rising, rising[1:])] == [100] * 9


def test_batched_clock_matches_single_steps():
    a, b = PIT8254(), PIT8254()
    program(a, 37)
    program(b, 37)
    ea, eb = [], []
    a.counters[0].on_out = ea.append
    b.counters[0].on_out = eb.append
    for _ in range(200):
        a.counters[0].clock(1)
    for chunk in (13, 50, 1, 100, 36):
        b.counters[0].clock(chunk)
    assert ea == eb and a.counters[0].ce == b.counters[0].ce


def test_counter_latch_read():
    pit = PIT8254()
    program(pit, 0x1234)
    c = pit.counters[0]
    c.clock(1 + 0x34)                  # load, then count down 0x34
    pit.write(3, 0x00)                 # latch counter 0
    c.clock(5)                         # counting continues; latch holds
    lsb, msb = pit.read(0), pit.read(0)
    assert (msb << 8 | lsb) == 0x1200
