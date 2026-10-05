"""8259 ICW sequence, priority resolution, nesting and EOI."""

from sim.periph.pic8259 import PIC8259


def init(pic, mask=0xE0):
    pic.write(0, 0x13)      # ICW1
    pic.write(1, 0x50)      # ICW2
    pic.write(1, 0x01)      # ICW4 (no ICW3: SNGL = 1)
    pic.write(1, mask)      # OCW1


def test_icw_sequence():
    pic = PIC8259()
    pic.write(0, 0x13)
    assert pic.expect == 2 and not pic.ready
    pic.write(1, 0x50)
    assert pic.expect == 4                   # single mode skips ICW3
    pic.write(1, 0x01)
    assert pic.ready and pic.base == 0x50 and not pic.ltim and not pic.aeoi
    pic.write(1, 0xE0)                       # first A0=1 write after init = OCW1
    assert pic.imr == 0xE0
    assert pic.read(1) == 0xE0


def test_edge_triggered_irr_and_vector():
    pic = PIC8259()
    init(pic)
    pic.set_irq(1, 1)
    assert pic.irr == 0x02 and pic.int_line
    pic.set_irq(1, 1)                        # level held: no new edge
    assert pic.inta() == 0x51
    assert pic.irr == 0 and pic.isr == 0x02
    assert not pic.int_line                  # held level does not re-request


def test_masked_request_does_not_interrupt():
    pic = PIC8259()
    init(pic)
    pic.set_irq(6, 1)                        # IR6 masked by E0h
    assert pic.irr == 0x40 and not pic.int_line


def test_priority_resolution_ir0_highest():
    pic = PIC8259()
    init(pic)
    pic.set_irq(4, 1)
    pic.set_irq(2, 1)
    pic.set_irq(3, 1)
    assert pic.inta() == 0x52
    pic.write(0, 0x20)
    assert pic.inta() == 0x53
    pic.write(0, 0x20)
    assert pic.inta() == 0x54


def test_fully_nested_lower_waits_higher_preempts():
    pic = PIC8259()
    init(pic)
    pic.set_irq(3, 1)
    assert pic.inta() == 0x53                # IR3 in service
    pic.set_irq(4, 1)
    assert not pic.int_line                  # IR4 lower: stays pending in IRR
    assert pic.irr == 0x10
    pic.set_irq(1, 1)
    assert pic.int_line                      # IR1 higher: INT asserted (CPU decides via IF)
    assert pic.inta() == 0x51
    assert pic.isr == 0x0A
    pic.write(0, 0x20)                       # non-specific EOI clears IR1 (highest)
    assert pic.isr == 0x08
    assert not pic.int_line                  # IR4 still blocked by IR3
    pic.write(0, 0x20)
    assert pic.isr == 0 and pic.int_line
    assert pic.inta() == 0x54


def test_specific_eoi_and_ocw3_reads():
    pic = PIC8259()
    init(pic)
    pic.set_irq(0, 1)
    pic.inta()
    pic.write(0, 0x0B)                       # OCW3: read ISR
    assert pic.read(0) == 0x01
    pic.write(0, 0x60)                       # specific EOI, level 0
    assert pic.read(0) == 0x00
    pic.write(0, 0x0A)                       # OCW3: read IRR
    pic.set_irq(2, 1)
    assert pic.read(0) == 0x04
