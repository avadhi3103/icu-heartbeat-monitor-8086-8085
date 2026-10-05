"""Two-pass 8085 assembler: hand-assembled opcodes and round trips."""

import pytest

from sim.cpu8085 import Cpu8085, UNDOCUMENTED
from tools.asm8085 import AsmError, assemble

HAND = [
    ("NOP", "00"), ("HLT", "76"), ("MOV A, B", "78"), ("MOV M, A", "77"),
    ("MOV B, M", "46"), ("MVI A, 1BH", "3E 1B"), ("MVI M, 0FFH", "36 FF"),
    ("LXI SP, 2000H", "31 00 20"), ("LXI H, 1800H", "21 00 18"),
    ("LDA 1234H", "3A 34 12"), ("STA 1800H", "32 00 18"), ("LHLD 2050H", "2A 50 20"),
    ("SHLD 2050H", "22 50 20"), ("LDAX D", "1A"), ("STAX B", "02"), ("XCHG", "EB"),
    ("ADD C", "81"), ("ADC M", "8E"), ("SUB A", "97"), ("SBB B", "98"),
    ("ANA E", "A3"), ("XRA A", "AF"), ("ORA A", "B7"), ("CMP M", "BE"),
    ("ADI 05H", "C6 05"), ("ACI 1", "CE 01"), ("SUI 10", "D6 0A"), ("SBI 2", "DE 02"),
    ("ANI 80H", "E6 80"), ("XRI 0FFH", "EE FF"), ("ORI 1", "F6 01"), ("CPI 100", "FE 64"),
    ("INR A", "3C"), ("DCR M", "35"), ("INX H", "23"), ("DCX SP", "3B"), ("DAD D", "19"),
    ("DAA", "27"), ("RLC", "07"), ("RRC", "0F"), ("RAL", "17"), ("RAR", "1F"),
    ("CMA", "2F"), ("STC", "37"), ("CMC", "3F"),
    ("JMP 0040H", "C3 40 00"), ("JNZ 1234H", "C2 34 12"), ("JC 0", "DA 00 00"),
    ("CALL 0100H", "CD 00 01"), ("CZ 0100H", "CC 00 01"), ("RET", "C9"), ("RNC", "D0"),
    ("RST 7", "FF"), ("RST 0", "C7"), ("PCHL", "E9"), ("SPHL", "F9"), ("XTHL", "E3"),
    ("PUSH PSW", "F5"), ("POP B", "C1"), ("PUSH D", "D5"), ("POP H", "E1"),
    ("IN 01H", "DB 01"), ("OUT 0FEH", "D3 FE"), ("EI", "FB"), ("DI", "F3"),
    ("RIM", "20"), ("SIM", "30"),
]


@pytest.mark.parametrize("src, hexbytes", HAND)
def test_hand_assembled(src, hexbytes):
    image, _ = assemble(src)
    assert image == bytes.fromhex(hexbytes)


def test_labels_org_equ_db_dw_and_expressions():
    image, syms = assemble("""
VAL     EQU 1BH | 0C0H          ; = DBh
FWD     EQU LATER + 1           ; forward reference resolved in pass 1
        ORG 0000H
        JMP START
        ORG 0010H
START:  MVI A, VAL
        LXI H, TABLE
        MVI B, HIGH 1234H
        MVI C, LOW 1234H
        JMP $
TABLE:  DB 1, 2, 'AB', 11110000B
        DW START, 0BEEFH
LATER:  DS 2
END_:   DB (2+3)*4 MOD 7, -1
    """)
    assert syms["VAL"] == 0xDB and syms["START"] == 0x10
    assert image[0:3] == bytes((0xC3, 0x10, 0x00))
    assert image[0x10:0x12] == bytes((0x3E, 0xDB))
    t = syms["TABLE"]
    assert image[0x12:0x15] == bytes((0x21, t & 0xFF, t >> 8))
    assert image[0x15:0x19] == bytes((0x06, 0x12, 0x0E, 0x34))
    assert image[0x19:0x1C] == bytes((0xC3, 0x19, 0x00))           # JMP $
    assert image[t:t + 5] == bytes((1, 2, 0x41, 0x42, 0xF0))
    assert image[t + 5:t + 9] == bytes((0x10, 0x00, 0xEF, 0xBE))
    assert syms["FWD"] == syms["LATER"] + 1
    assert image[syms["END_"]:syms["END_"] + 2] == bytes((20 % 7, 0xFF))


@pytest.mark.parametrize("bad", [
    "MOV M, M", "MVI A, 300", "FOO A", "JMP NOWHERE", "LDAX H", "RST 8",
    "L1: NOP\nL1: NOP", "MOV A",
])
def test_errors_are_reported(bad):
    with pytest.raises(AsmError):
        assemble(bad)


# Independent mnemonic generator for every documented opcode (round trip)
R = ["B", "C", "D", "E", "H", "L", "M", "A"]
RP = ["B", "D", "H", "SP"]
CC = ["NZ", "Z", "NC", "C", "PO", "PE", "P", "M"]
ALU = ["ADD", "ADC", "SUB", "SBB", "ANA", "XRA", "ORA", "CMP"]
ALUI = ["ADI", "ACI", "SUI", "SBI", "ANI", "XRI", "ORI", "CPI"]
FIXED = {0x00: "NOP", 0x02: "STAX B", 0x12: "STAX D", 0x0A: "LDAX B", 0x1A: "LDAX D",
         0x07: "RLC", 0x0F: "RRC", 0x17: "RAL", 0x1F: "RAR", 0x20: "RIM", 0x30: "SIM",
         0x22: "SHLD 1234H", 0x2A: "LHLD 1234H", 0x32: "STA 1234H", 0x3A: "LDA 1234H",
         0x27: "DAA", 0x2F: "CMA", 0x37: "STC", 0x3F: "CMC", 0x76: "HLT", 0xC3: "JMP 1234H",
         0xC9: "RET", 0xCD: "CALL 1234H", 0xD3: "OUT 12H", 0xDB: "IN 12H", 0xE3: "XTHL",
         0xE9: "PCHL", 0xEB: "XCHG", 0xF3: "DI", 0xF9: "SPHL", 0xFB: "EI"}


def mnemonic(op):
    if op in FIXED:
        return FIXED[op]
    hi, mid, lo = op >> 6, (op >> 3) & 7, op & 7
    if hi == 1:
        return f"MOV {R[mid]}, {R[lo]}"
    if hi == 2:
        return f"{ALU[mid]} {R[lo]}"
    if hi == 0:
        return {4: f"INR {R[mid]}", 5: f"DCR {R[mid]}", 6: f"MVI {R[mid]}, 12H",
                1: f"DAD {RP[mid >> 1]}" if mid & 1 else f"LXI {RP[mid >> 1]}, 1234H",
                3: f"DCX {RP[mid >> 1]}" if mid & 1 else f"INX {RP[mid >> 1]}"}[lo]
    return {0: f"R{CC[mid]}", 2: f"J{CC[mid]} 1234H", 4: f"C{CC[mid]} 1234H",
            6: f"{ALUI[mid]} 12H", 7: f"RST {mid}",
            1: f"POP {['B', 'D', 'H', 'PSW'][mid >> 1]}",
            5: f"PUSH {['B', 'D', 'H', 'PSW'][mid >> 1]}"}[lo]


def test_round_trip_all_246_documented_opcodes():
    documented = [op for op in range(256) if op not in UNDOCUMENTED]
    assert len(documented) == 246
    src = "\n".join(mnemonic(op) for op in documented)
    image, _ = assemble(src)
    i = 0
    for op in documented:
        assert image[i] == op, (hex(op), mnemonic(op))
        i += 1 + (2 if op in (0x22, 0x2A, 0x32, 0x3A, 0xC3, 0xCD) or (op & 0xC7) in (0xC2, 0xC4)
                  or (op & 0xCF) == 0x01 else 1 if (op & 0xC7) in (0x06, 0xC6) or op in (0xD3, 0xDB)
                  else 0)
    assert i == len(image)


def test_round_trip_assemble_then_execute():
    image, syms = assemble("""
        LXI SP, 2000H
        LXI H, DATA
        MVI B, 5
        XRA A
SUM:    ADD M
        INX H
        DCR B
        JNZ SUM
        STA RESULT
        HLT
DATA:   DB 10, 20, 30, 40, 50
RESULT: DS 1
    """)
    c = Cpu8085()
    c.load(image)
    while not c.halted:
        c.step()
    assert c.mem[syms["RESULT"]] == 150
