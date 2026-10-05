"""Assemble the 8086 controller (NASM) and the 8085 watchdog (tools/asm8085.py).

Usage:  python -m tools.build            # build everything
        python -m tools.build --find-nasm # print the NASM executable path
"""

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
CTRL_SRC = os.path.join(ROOT, "asm8086", "ctrl.asm")
CTRL_BIN = os.path.join(BUILD, "ctrl.bin")
CTRL_MAP = os.path.join(BUILD, "ctrl.map")
WD_SRC = os.path.join(ROOT, "asm8085", "watchdog.asm")
WD_BIN = os.path.join(BUILD, "watchdog.bin")


def find_nasm():
    """Locate nasm: $NASM, PATH, then the usual Windows install folders."""
    candidates = [os.environ.get("NASM"), shutil.which("nasm")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(os.path.join(local, "bin", "NASM", "nasm.exe"))
    for pf in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if pf:
            candidates.append(os.path.join(pf, "NASM", "nasm.exe"))
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    raise FileNotFoundError("nasm not found: install it or set the NASM environment variable")


def nasm(src, out, extra=(), cwd=ROOT):
    """Run `nasm -f bin -o out src`; returns CompletedProcess (never raises)."""
    cmd = [find_nasm(), "-f", "bin", "-o", out, *extra, src]
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)


def build_ctrl():
    os.makedirs(BUILD, exist_ok=True)
    r = nasm(CTRL_SRC, CTRL_BIN, extra=["-l", os.path.join(BUILD, "ctrl.lst")])
    if r.returncode != 0:
        raise RuntimeError("NASM failed:\n" + r.stdout + r.stderr)
    return CTRL_BIN


def build_watchdog():
    from tools.asm8085 import assemble_file
    os.makedirs(BUILD, exist_ok=True)
    assemble_file(WD_SRC, WD_BIN)
    return WD_BIN


def build_all():
    out = [build_ctrl()]
    if os.path.exists(WD_SRC):
        out.append(build_watchdog())
    return out


def parse_map(path=CTRL_MAP):
    """Parse a NASM `[map symbols]` file into {name: value} (labels and EQUs)."""
    syms = {}
    with open(path) as f:
        for line in f:
            parts = line.split()
            try:
                if len(parts) == 3:                      # label: Real Virtual Name
                    syms[parts[2]] = int(parts[1], 16)
                elif len(parts) == 2:                    # EQU:   Value Name
                    syms[parts[1]] = int(parts[0], 16)
            except ValueError:
                pass
    return syms


if __name__ == "__main__":
    if "--find-nasm" in sys.argv:
        print(find_nasm())
    elif "--wd" in sys.argv:                  # 8085 watchdog only (used by make)
        if os.path.exists(WD_SRC):
            print("built", os.path.relpath(build_watchdog(), ROOT))
    else:
        for p in build_all():
            print("built", os.path.relpath(p, ROOT))
