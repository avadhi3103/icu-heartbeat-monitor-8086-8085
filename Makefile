# 8086/8085 Industrial Process Control - build, test, run
#
#   make asm    assemble the 8086 controller (NASM) and the 8085 watchdog
#   make test   run the pytest suite
#   make run    launch the GUI
#
# On Windows use `mingw32-make` (or any GNU make). If nasm is not on PATH,
# `tools/build.py --find-nasm` looks in the standard install folders, or set
# NASM=/path/to/nasm.

PYTHON ?= python
NASM   ?= $(shell $(PYTHON) -m tools.build --find-nasm)

.PHONY: all asm test run clean

all: asm

asm:
	$(PYTHON) -c "import os; os.makedirs('build', exist_ok=True)"
	"$(NASM)" -f bin -o build/ctrl.bin -l build/ctrl.lst asm8086/ctrl.asm
	$(PYTHON) -m tools.build --wd

test: asm
	$(PYTHON) -m pytest -q

run: asm
	$(PYTHON) -m gui.app

clean:
	$(PYTHON) -c "import shutil; shutil.rmtree('build', ignore_errors=True)"
