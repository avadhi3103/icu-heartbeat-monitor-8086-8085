"""8255 mode-set and BSR decoding."""

from sim.periph.ppi8255 import PPI8255


def test_mode_set_98h_directions_and_cleared_outputs():
    ppi = PPI8255()
    ppi.latch = [0x11, 0x22, 0x33]
    ppi.write(3, 0x98)
    assert ppi.a_input and not ppi.b_input
    assert ppi.cu_input and not ppi.cl_input
    assert ppi.latch == [0, 0, 0]                 # mode set clears the latches


def test_mode_set_80h_all_outputs():
    ppi = PPI8255()
    ppi.write(3, 0x80)
    for reg, v in ((0, 0x3F), (1, 0x06), (2, 0x5B)):
        ppi.write(reg, v)
        assert ppi.read(reg) == v                 # output latches read back


def test_input_ports_read_pins_and_port_c_is_split():
    ppi = PPI8255()
    ppi.write(3, 0x98)
    ppi.pins_a = lambda: 0x5A
    ppi.pins_c = lambda: 0xB7
    ppi.write(2, 0x0C)
    assert ppi.read(0) == 0x5A
    assert ppi.read(2) == 0xBC                    # upper half pins, lower half latch


def test_bsr_sets_and_resets_single_bits():
    ppi = PPI8255()
    ppi.write(3, 0x98)
    seen = []
    ppi.on_c = seen.append
    ppi.write(2, 0x05)                            # PC0 and PC2 set
    ppi.write(3, 0x07)                            # BSR: bit 3 set
    assert ppi.latch[2] == 0x0D
    ppi.write(3, 0x06)                            # BSR: bit 3 reset
    assert ppi.latch[2] == 0x05                   # other bits untouched
    ppi.write(3, 0x0F)                            # bit 7 set
    assert ppi.latch[2] == 0x85
    assert ppi.control == 0x98                    # BSR never changes the mode
    assert [v & 0x0F for v in seen] == [0x05, 0x0D, 0x05, 0x05]


def test_output_value_floats_input_bits_high():
    ppi = PPI8255()
    ppi.write(3, 0x98)
    ppi.write(2, 0x03)
    assert ppi.output_value(2) == 0xF3
