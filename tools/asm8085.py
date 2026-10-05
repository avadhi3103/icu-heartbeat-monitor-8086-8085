"""Two-pass Intel 8085 assembler.

Syntax (Intel style, case-insensitive):
    LABEL:  MNEMONIC operand[, operand]   ; comment
    NAME    EQU expression
            ORG expression
            DB  expr | 'string', ...
            DW  expr, ...
            DS  expression            ; reserve bytes
            END
Numbers: 1Bh / 0x1B / 27 / 27d / 11011b / 33o / 'A' ; $ = current address.
Operators: + - * / MOD  AND OR XOR NOT SHL SHR  & | ^ ~ << >>  HIGH LOW ( )

Pass 1 assigns an address to every label; pass 2 evaluates operands and
emits bytes. Output is a flat binary image from address 0 to the highest
byte written (gaps filled with 00h), plus a listing and a symbol file.

Usage: python -m tools.asm8085 source.asm -o out.bin [-l out.lst]
"""

import argparse
import os
import re

REG8 = {"B": 0, "C": 1, "D": 2, "E": 3, "H": 4, "L": 5, "M": 6, "A": 7}
RP_SP = {"B": 0, "D": 1, "H": 2, "SP": 3}
RP_PSW = {"B": 0, "D": 1, "H": 2, "PSW": 3}

NOARG = {
    "NOP": 0x00, "HLT": 0x76, "RLC": 0x07, "RRC": 0x0F, "RAL": 0x17, "RAR": 0x1F,
    "DAA": 0x27, "CMA": 0x2F, "STC": 0x37, "CMC": 0x3F, "RET": 0xC9, "XCHG": 0xEB,
    "XTHL": 0xE3, "SPHL": 0xF9, "PCHL": 0xE9, "EI": 0xFB, "DI": 0xF3, "RIM": 0x20,
    "SIM": 0x30, "RNZ": 0xC0, "RZ": 0xC8, "RNC": 0xD0, "RC": 0xD8, "RPO": 0xE0,
    "RPE": 0xE8, "RP": 0xF0, "RM": 0xF8,
}
ALU_REG = {"ADD": 0x80, "ADC": 0x88, "SUB": 0x90, "SBB": 0x98,
           "ANA": 0xA0, "XRA": 0xA8, "ORA": 0xB0, "CMP": 0xB8}
INR_DCR = {"INR": 0x04, "DCR": 0x05}
IMM8 = {"ADI": 0xC6, "ACI": 0xCE, "SUI": 0xD6, "SBI": 0xDE, "ANI": 0xE6,
        "XRI": 0xEE, "ORI": 0xF6, "CPI": 0xFE, "IN": 0xDB, "OUT": 0xD3}
IMM16 = {"JMP": 0xC3, "JNZ": 0xC2, "JZ": 0xCA, "JNC": 0xD2, "JC": 0xDA, "JPO": 0xE2,
         "JPE": 0xEA, "JP": 0xF2, "JM": 0xFA, "CALL": 0xCD, "CNZ": 0xC4, "CZ": 0xCC,
         "CNC": 0xD4, "CC": 0xDC, "CPO": 0xE4, "CPE": 0xEC, "CP": 0xF4, "CM": 0xFC,
         "LDA": 0x3A, "STA": 0x32, "LHLD": 0x2A, "SHLD": 0x22}
RP_OPS = {"INX": 0x03, "DCX": 0x0B, "DAD": 0x09}

SIZES = {}
SIZES.update({m: 1 for m in NOARG})
SIZES.update({m: 1 for m in ALU_REG})
SIZES.update({m: 1 for m in INR_DCR})
SIZES.update({m: 2 for m in IMM8})
SIZES.update({m: 3 for m in IMM16})
SIZES.update({m: 1 for m in RP_OPS})
SIZES.update({"MOV": 1, "MVI": 2, "LXI": 3, "STAX": 1, "LDAX": 1,
              "PUSH": 1, "POP": 1, "RST": 1})


class AsmError(Exception):
    def __init__(self, msg, line_no=None, text=""):
        super().__init__(f"line {line_no}: {msg}: {text.strip()}" if line_no else msg)


# ------------------------------------------------------------------ expressions
TOKEN = re.compile(r"""\s*(?:
    (?P<char>'(?:[^']|'')')            |
    (?P<num>0[xX][0-9A-Fa-f]+|[0-9][0-9A-Fa-f]*[HhBbOoQqDd]?) |
    (?P<id>[A-Za-z_?@.][\w?@.]*)       |
    (?P<op><<|>>|[-+*/()&|^~$])
)""", re.VERBOSE)
WORD_OPS = {"MOD", "AND", "OR", "XOR", "NOT", "SHL", "SHR", "HIGH", "LOW"}


def parse_number(text):
    t = text.upper()
    if t.startswith("0X"):
        return int(t[2:], 16)
    suffix = t[-1]
    if suffix == "H":
        return int(t[:-1], 16)
    if suffix == "B" and set(t[:-1]) <= {"0", "1"}:
        return int(t[:-1], 2)
    if suffix in "OQ":
        return int(t[:-1], 8)
    if suffix == "D":
        return int(t[:-1], 10)
    return int(t, 10)


class Expr:
    """Recursive-descent evaluator; raises KeyError for undefined symbols."""

    def __init__(self, text, symbols, here):
        self.toks = self._tokenize(text)
        self.i = 0
        self.symbols = symbols
        self.here = here

    @staticmethod
    def _tokenize(text):
        toks, pos = [], 0
        text = text.strip()
        while pos < len(text):
            m = TOKEN.match(text, pos)
            if not m or m.end() == pos:
                raise ValueError(f"bad expression near '{text[pos:]}'")
            pos = m.end()
            kind = m.lastgroup
            val = m.group(kind)
            if kind == "id" and val.upper() in WORD_OPS:
                toks.append(("op", val.upper()))
            else:
                toks.append((kind, val))
        return toks

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def evaluate(self):
        v = self.or_()
        if self.i != len(self.toks):
            raise ValueError("trailing tokens in expression")
        return v

    def _binary(self, sub, ops):
        v = sub()
        while self.peek()[0] == "op" and self.peek()[1] in ops:
            op = self.take()[1]
            v = ops[op](v, sub())
        return v

    def or_(self):
        return self._binary(self.xor_, {"|": lambda a, b: a | b, "OR": lambda a, b: a | b})

    def xor_(self):
        return self._binary(self.and_, {"^": lambda a, b: a ^ b, "XOR": lambda a, b: a ^ b})

    def and_(self):
        return self._binary(self.shift, {"&": lambda a, b: a & b, "AND": lambda a, b: a & b})

    def shift(self):
        return self._binary(self.add, {"<<": lambda a, b: a << b, "SHL": lambda a, b: a << b,
                                       ">>": lambda a, b: a >> b, "SHR": lambda a, b: a >> b})

    def add(self):
        return self._binary(self.mul, {"+": lambda a, b: a + b, "-": lambda a, b: a - b})

    def mul(self):
        return self._binary(self.unary, {"*": lambda a, b: a * b, "/": lambda a, b: a // b,
                                         "MOD": lambda a, b: a % b})

    def unary(self):
        kind, val = self.peek()
        if kind == "op" and val in ("-", "+", "~", "NOT", "HIGH", "LOW"):
            self.take()
            v = self.unary()
            return {"-": -v, "+": v, "~": ~v, "NOT": ~v,
                    "HIGH": (v >> 8) & 0xFF, "LOW": v & 0xFF}[val]
        return self.atom()

    def atom(self):
        kind, val = self.take()
        if kind == "num":
            return parse_number(val)
        if kind == "char":
            return ord(val[1:-1].replace("''", "'")[0])
        if kind == "id":
            return self.symbols[val.upper()]
        if kind == "op" and val == "$":
            return self.here
        if kind == "op" and val == "(":
            v = self.or_()
            if self.take() != ("op", ")"):
                raise ValueError("missing )")
            return v
        raise ValueError(f"unexpected token {val!r}")


# ---------------------------------------------------------------------- parser
LABEL_RE = re.compile(r"^\s*([A-Za-z_?@.][\w?@.]*)\s*:")


def strip_comment(line):
    out, quote = [], False
    for ch in line:
        if ch == "'":
            quote = not quote
        if ch == ";" and not quote:
            break
        out.append(ch)
    return "".join(out)


def split_operands(text):
    ops, cur, quote = [], [], False
    for ch in text:
        if ch == "'":
            quote = not quote
        if ch == "," and not quote:
            ops.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        ops.append("".join(cur).strip())
    return ops


def parse_line(line):
    """-> (label, mnemonic, operands list)."""
    text = strip_comment(line).rstrip()
    label = None
    m = LABEL_RE.match(text)
    if m:
        label = m.group(1).upper()
        text = text[m.end():]
    parts = text.strip().split(None, 1)
    if not parts:
        return label, None, []
    first = parts[0].upper()
    rest = parts[1] if len(parts) > 1 else ""
    # "NAME EQU expr" (label without colon)
    sub = rest.split(None, 1)
    if sub and sub[0].upper() in ("EQU", "SET") and label is None:
        return first, sub[0].upper(), [sub[1] if len(sub) > 1 else ""]
    return label, first, split_operands(rest)


# ------------------------------------------------------------------- assembler
class Assembler:
    def __init__(self, source):
        self.lines = source.splitlines()
        self.symbols = {}
        self.listing = []

    def _eval(self, text, here, line_no, line):
        try:
            return Expr(text, self.symbols, here).evaluate()
        except KeyError as e:
            raise AsmError(f"undefined symbol {e}", line_no, line)
        except (ValueError, ZeroDivisionError) as e:
            raise AsmError(str(e), line_no, line)

    def _db_size(self, ops):
        n = 0
        for op in ops:
            if len(op) >= 2 and op[0] == "'" and op[-1] == "'" and len(op) > 3:
                n += len(op[1:-1].replace("''", "'"))
            else:
                n += 1
        return n

    def _size(self, mnem, ops, here, line_no, line):
        if mnem in SIZES:
            return SIZES[mnem]
        if mnem == "DB":
            return self._db_size(ops)
        if mnem == "DW":
            return 2 * len(ops)
        if mnem == "DS":
            return self._eval(ops[0], here, line_no, line)
        raise AsmError(f"unknown mnemonic {mnem}", line_no, line)

    def pass1(self):
        pc = 0
        pending_equ = []
        for no, line in enumerate(self.lines, 1):
            label, mnem, ops = parse_line(line)
            if mnem in ("EQU", "SET"):
                try:
                    self.symbols[label] = Expr(ops[0], self.symbols, pc).evaluate()
                except KeyError:
                    pending_equ.append((label, ops[0], pc, no, line))
                continue
            if label:
                if label in self.symbols:
                    raise AsmError(f"duplicate label {label}", no, line)
                self.symbols[label] = pc
            if mnem is None:
                continue
            if mnem == "END":
                break
            if mnem == "ORG":
                pc = self._eval(ops[0], pc, no, line)
                continue
            pc += self._size(mnem, ops, pc, no, line)
        for _ in range(len(pending_equ) + 1):          # resolve forward EQUs
            still = []
            for item in pending_equ:
                label, text, here, no, line = item
                try:
                    self.symbols[label] = Expr(text, self.symbols, here).evaluate()
                except KeyError:
                    still.append(item)
            pending_equ = still
        if pending_equ:
            label, text, here, no, line = pending_equ[0]
            self._eval(text, here, no, line)            # raises a clear error

    def pass2(self):
        mem = {}
        pc = 0
        for no, line in enumerate(self.lines, 1):
            label, mnem, ops = parse_line(line)
            start = pc
            data = b""
            if mnem is None or mnem in ("EQU", "SET"):
                self.listing.append((None, b"", line))
                continue
            if mnem == "END":
                self.listing.append((None, b"", line))
                break
            if mnem == "ORG":
                pc = self._eval(ops[0], pc, no, line)
                self.listing.append((pc, b"", line))
                continue
            if mnem == "DS":
                pc += self._eval(ops[0], pc, no, line)
                self.listing.append((start, b"", line))
                continue
            data = self.encode(mnem, ops, pc, no, line)
            for i, b in enumerate(data):
                addr = (pc + i) & 0xFFFF
                if addr in mem:
                    raise AsmError(f"overlapping code at {addr:04X}h", no, line)
                mem[addr] = b
            pc += len(data)
            self.listing.append((start, data, line))
        return mem

    def _byte(self, text, here, no, line):
        v = self._eval(text, here, no, line)
        if not -128 <= v <= 255:
            raise AsmError(f"value {v} does not fit in a byte", no, line)
        return v & 0xFF

    def _word(self, text, here, no, line):
        v = self._eval(text, here, no, line)
        if not -32768 <= v <= 0xFFFF:
            raise AsmError(f"value {v} does not fit in a word", no, line)
        return v & 0xFFFF

    def _reg(self, text, table, no, line):
        key = text.strip().upper()
        if key not in table:
            raise AsmError(f"bad register '{text}'", no, line)
        return table[key]

    def _nops(self, ops, n, no, line):
        if len(ops) != n:
            raise AsmError(f"expected {n} operand(s)", no, line)

    def encode(self, mnem, ops, pc, no, line):
        if mnem == "DB":
            out = bytearray()
            for op in ops:
                if len(op) > 3 and op[0] == "'" and op[-1] == "'":
                    out += op[1:-1].replace("''", "'").encode("latin-1")
                else:
                    out.append(self._byte(op, pc, no, line))
            return bytes(out)
        if mnem == "DW":
            out = bytearray()
            for op in ops:
                w = self._word(op, pc, no, line)
                out += bytes((w & 0xFF, w >> 8))
            return bytes(out)
        if mnem in NOARG:
            self._nops(ops, 0, no, line)
            return bytes((NOARG[mnem],))
        if mnem in ALU_REG:
            self._nops(ops, 1, no, line)
            return bytes((ALU_REG[mnem] | self._reg(ops[0], REG8, no, line),))
        if mnem in INR_DCR:
            self._nops(ops, 1, no, line)
            return bytes((INR_DCR[mnem] | self._reg(ops[0], REG8, no, line) << 3,))
        if mnem in IMM8:
            self._nops(ops, 1, no, line)
            return bytes((IMM8[mnem], self._byte(ops[0], pc, no, line)))
        if mnem in IMM16:
            self._nops(ops, 1, no, line)
            w = self._word(ops[0], pc, no, line)
            return bytes((IMM16[mnem], w & 0xFF, w >> 8))
        if mnem in RP_OPS:
            self._nops(ops, 1, no, line)
            return bytes((RP_OPS[mnem] | self._reg(ops[0], RP_SP, no, line) << 4,))
        if mnem == "MOV":
            self._nops(ops, 2, no, line)
            d = self._reg(ops[0], REG8, no, line)
            s = self._reg(ops[1], REG8, no, line)
            if d == 6 and s == 6:
                raise AsmError("MOV M,M is HLT and not allowed", no, line)
            return bytes((0x40 | d << 3 | s,))
        if mnem == "MVI":
            self._nops(ops, 2, no, line)
            d = self._reg(ops[0], REG8, no, line)
            return bytes((0x06 | d << 3, self._byte(ops[1], pc, no, line)))
        if mnem == "LXI":
            self._nops(ops, 2, no, line)
            rp = self._reg(ops[0], RP_SP, no, line)
            w = self._word(ops[1], pc, no, line)
            return bytes((0x01 | rp << 4, w & 0xFF, w >> 8))
        if mnem in ("STAX", "LDAX"):
            self._nops(ops, 1, no, line)
            rp = self._reg(ops[0], {"B": 0, "D": 1}, no, line)
            return bytes(((0x02 if mnem == "STAX" else 0x0A) | rp << 4,))
        if mnem in ("PUSH", "POP"):
            self._nops(ops, 1, no, line)
            rp = self._reg(ops[0], RP_PSW, no, line)
            return bytes(((0xC5 if mnem == "PUSH" else 0xC1) | rp << 4,))
        if mnem == "RST":
            self._nops(ops, 1, no, line)
            n = self._eval(ops[0], pc, no, line)
            if not 0 <= n <= 7:
                raise AsmError("RST number must be 0..7", no, line)
            return bytes((0xC7 | n << 3,))
        raise AsmError(f"unknown mnemonic {mnem}", no, line)

    def assemble(self):
        self.pass1()
        mem = self.pass2()
        size = (max(mem) + 1) if mem else 0
        image = bytearray(size)
        for addr, b in mem.items():
            image[addr] = b
        return bytes(image)

    def listing_text(self):
        out = []
        for addr, data, line in self.listing:
            a = f"{addr:04X}" if addr is not None else "    "
            hexs = " ".join(f"{b:02X}" for b in data[:4])
            out.append(f"{a}  {hexs:<12}  {line}")
        out.append("")
        out.append("Symbols:")
        for name, value in sorted(self.symbols.items()):
            out.append(f"  {name:<16} {value & 0xFFFF:04X}h")
        return "\n".join(out) + "\n"


def assemble(source):
    """Assemble source text -> (image bytes, symbols dict)."""
    asm = Assembler(source)
    image = asm.assemble()
    return image, asm.symbols


def assemble_file(src, out_bin, out_lst=None):
    with open(src) as f:
        asm = Assembler(f.read())
    image = asm.assemble()
    with open(out_bin, "wb") as f:
        f.write(image)
    if out_lst is None:
        out_lst = os.path.splitext(out_bin)[0] + ".lst"
    with open(out_lst, "w") as f:
        f.write(asm.listing_text())
    with open(os.path.splitext(out_bin)[0] + ".sym", "w") as f:
        for name, value in sorted(asm.symbols.items()):
            f.write(f"{name} {value & 0xFFFF:04X}\n")
    return image, asm.symbols


def read_symbols(sym_path):
    syms = {}
    with open(sym_path) as f:
        for line in f:
            name, value = line.split()
            syms[name] = int(value, 16)
    return syms


def main():
    ap = argparse.ArgumentParser(description="Two-pass 8085 assembler")
    ap.add_argument("source")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("-l", "--listing")
    args = ap.parse_args()
    image, _ = assemble_file(args.source, args.output, args.listing)
    print(f"{args.output}: {len(image)} bytes")


if __name__ == "__main__":
    main()
