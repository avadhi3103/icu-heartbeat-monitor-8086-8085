"""8085 emulator: arithmetic flags, DAA, RST 7.5 edge, TRAP, SIM/RIM, EI, timing."""

import pytest

from sim.cpu8085 import AC, CY, Cpu8085, IllegalOpcode, P, S, Z
from tools.asm8085 import assemble


def cpu_with(src, org_stack=True):
    image, syms = assemble(("LXI SP, 2000H\n" if org_stack else "") + src + "\n HLT\n")
    c = Cpu8085()
    c.load(image)
    return c, syms


def run_to_halt(c, limit=100000):
    while not c.halted and limit > 0:
        limit -= c.step()
    return c


def flags(c):
    return {n: bool(c.f & m) for n, m in (("S", S), ("Z", Z), ("AC", AC), ("P", P), ("CY", CY))}


@pytest.mark.parametrize("a, b, res, f", [
    (0x3A, 0xC6, 0x00, dict(S=0, Z=1, AC=1, P=1, CY=1)),
    (0x7F, 0x01, 0x80, dict(S=1, Z=0, AC=1, P=0, CY=0)),
    (0x12, 0x34, 0x46, dict(S=0, Z=0, AC=0, P=0, CY=0)),
    (0xFF, 0xFF, 0xFE, dict(S=1, Z=0, AC=1, P=0, CY=1)),
])
def test_add_flags(a, b, res, f):
    c, _ = cpu_with(f"MVI A, {a}\nMVI B, {b}\nADD B")
    run_to_halt(c)
    assert c.a == res
    assert flags(c) == {k: bool(v) for k, v in f.items()}


def test_sub_borrow_and_compare():
    c, _ = cpu_with("MVI A, 05H\nSUI 07H")
    run_to_halt(c)
    assert c.a == 0xFE and c.flag(CY) and c.flag(S) and not c.flag(Z)
    c, _ = cpu_with("MVI A, 40H\nCPI 40H")
    run_to_halt(c)
    assert c.a == 0x40 and c.flag(Z) and not c.flag(CY)
    c, _ = cpu_with("MVI A, 10H\nCPI 20H")
    run_to_halt(c)
    assert c.flag(CY) and not c.flag(Z)


def test_adc_sbb_use_carry():
    c, _ = cpu_with("STC\nMVI A, 10H\nACI 05H")
    run_to_halt(c)
    assert c.a == 0x16
    c, _ = cpu_with("STC\nMVI A, 10H\nSBI 05H")
    run_to_halt(c)
    assert c.a == 0x0A and not c.flag(CY)


def test_logic_flags_8085():
    c, _ = cpu_with("STC\nMVI A, 0F0H\nANI 3CH")
    run_to_halt(c)
    assert c.a == 0x30 and c.flag(AC) and not c.flag(CY)     # 8085 ANA sets AC
    c, _ = cpu_with("STC\nMVI A, 0F0H\nXRI 0FFH")
    run_to_halt(c)
    assert c.a == 0x0F and not c.flag(AC) and not c.flag(CY) and c.flag(P)


def test_inr_dcr_keep_carry():
    c, _ = cpu_with("STC\nMVI B, 0FFH\nINR B")
    run_to_halt(c)
    assert c.r[0] == 0 and c.flag(Z) and c.flag(CY) and c.flag(AC)
    c, _ = cpu_with("MVI C, 10H\nDCR C")
    run_to_halt(c)
    assert c.r[1] == 0x0F and not c.flag(AC) and not c.flag(CY)


@pytest.mark.parametrize("x, y, bcd, cy", [
    (0x15, 0x27, 0x42, 0), (0x99, 0x01, 0x00, 1), (0x58, 0x46, 0x04, 1), (0x09, 0x09, 0x18, 0),
])
def test_daa_bcd_addition(x, y, bcd, cy):
    c, _ = cpu_with(f"MVI A, {x:02X}H\nADI {y:02X}H\nDAA")
    run_to_halt(c)
    assert c.a == bcd and c.flag(CY) == bool(cy)


def test_rotates_dad_and_stack_ops():
    c, _ = cpu_with("""
        MVI A, 81H
        RLC              ; 03, CY=1
        MOV B, A
        MVI A, 01H
        RAR              ; CY=1 -> A = 80h... CY in=1 -> 80h, CY out = 1
        MOV C, A
        LXI H, 0F000H
        LXI D, 2000H
        DAD D            ; 1000h with carry
        PUSH H
        POP D
        XCHG
    """)
    run_to_halt(c)
    assert c.r[0] == 0x03 and c.r[1] == 0x80 and c.flag(CY)
    assert c.hl == 0x1000 and c.pair(1) == 0x1000


def test_call_ret_and_conditional_timing():
    c, syms = cpu_with("""
        CALL SUB
        JMP DONE
SUB:    MVI A, 42H
        RET
DONE:   NOP
    """)
    run_to_halt(c)
    assert c.a == 0x42 and c.sp == 0x2000
    # LXI 10 + CALL 18 + MVI 7 + RET 10 + JMP 10 + NOP 4 + HLT 5
    assert c.cycles == 64


def test_rst75_edge_triggered_and_masked_until_sim():
    c, _ = cpu_with("""
        EI
LOOP:   JMP LOOP
        ORG 003CH
        MVI A, 75H
        HLT
    """)
    c.set_rst75(1)                   # edge while masked (reset state): latched only
    c.run(200)
    assert c.rst75_ff and c.a != 0x75
    c.m75 = False                    # unmask (as SIM would)
    c.run(100)
    assert c.a == 0x75 and not c.rst75_ff and not c.ie


def test_rst75_needs_new_edge_and_sim_r75_clears_flipflop():
    c, _ = cpu_with("MVI A, 10H\nSIM\nRIM\nMOV B, A")
    c.set_rst75(1)
    run_to_halt(c)
    assert not c.r[0] & 0x40         # R7.5 cleared the pending flip-flop
    c2 = Cpu8085()
    c2.set_rst75(1)
    c2.rst75_ff = False
    c2.set_rst75(1)                  # level held high: no new edge
    assert not c2.rst75_ff


def test_sim_masks_and_sod_and_rim():
    c, _ = cpu_with("""
        MVI A, 0DBH      ; SOD=1 SDE=1 R7.5=1 MSE=1 M7.5=0 M6.5=1 M5.5=1
        SIM
        EI
        NOP
        RIM
    """)
    c.sid = 1
    run_to_halt(c)
    assert c.sod == 1 and not c.m75 and c.m65 and c.m55
    assert c.a == 0x80 | 0x08 | 0x03       # SID, IE, masks 6.5/5.5
    c, _ = cpu_with("MVI A, 0C0H\nSIM\nMVI A, 0FH\nSIM\nMVI A, 40H\nSIM")
    run_to_halt(c)
    assert c.sod == 0                      # last SIM cleared SOD
    assert c.m75 and c.m65 and c.m55       # MSE=1 word set all masks


def test_trap_non_maskable_vector_and_rim_ie():
    c, _ = cpu_with("""
        EI
LOOP:   JMP LOOP
        ORG 0024H
        RIM
        HLT
    """)
    c.run(100)
    c.set_trap(1)
    c.run(100)
    assert c.halted and c.r[7] & 0x08      # RIM shows IE as it was before TRAP
    assert not c.ie
    c2, _ = cpu_with("DI\nLOOP: JMP LOOP\nORG 0024H\nMVI A, 24H\nHLT")
    c2.run(50)
    c2.set_trap(1)
    c2.run(100)
    assert c2.a == 0x24                    # taken even with interrupts disabled


def test_trap_requires_level_high_at_acknowledge():
    c = Cpu8085()
    c.set_trap(1)
    c.set_trap(0)                          # pulse gone before acknowledge
    c.run(20)
    assert c.pc != 0x0025


def test_ei_takes_effect_after_next_instruction():
    c, _ = cpu_with("""
        MVI A, 08H
        SIM              ; MSE=1, unmask everything
        EI
        MVI B, 01H       ; must execute before the interrupt
        MVI B, 02H
LOOP:   JMP LOOP
        ORG 003CH
        HLT
    """)
    c.set_rst75(1)
    run_to_halt(c)
    assert c.r[0] == 0x01                  # interrupted after the instruction following EI


def test_hlt_resumes_on_interrupt():
    c, _ = cpu_with("""
        MVI A, 08H
        SIM
        EI
        HLT
        MVI C, 77H
        HLT
        ORG 003CH
        EI
        RET
    """)
    c.run(500)
    assert c.halted and c.r[1] != 0x77
    c.set_rst75(1)
    c.run(500)
    assert c.r[1] == 0x77


def test_fast_delay_loop_is_cycle_exact():
    src = "MVI B, 3\nO: MVI C, 200\nI: DCR C\nJNZ I\nDCR B\nJNZ O\nMOV A, C\n"
    a, _ = cpu_with(src)
    b, _ = cpu_with(src)
    a.fast_loops = False                   # reference: every instruction stepped
    for _ in range(40):                    # odd-sized slices, like the host
        a.run(997)
        b.run(997)
        assert (a.r, a.f, a.pc, a.cycles, a.budget) == (b.r, b.f, b.pc, b.cycles, b.budget)
    assert a.halted and b.halted and a.r[7] == 0


def test_undocumented_opcode_raises():
    c = Cpu8085()
    c.load(bytes([0x08]))
    with pytest.raises(IllegalOpcode):
        c.step()
