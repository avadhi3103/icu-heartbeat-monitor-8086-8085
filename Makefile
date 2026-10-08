# ICU Heartbeat Monitor - 8086 vitals + 8085 alarm
#
#   make asm    assemble both programs and regenerate web/js/firmware.js
#   make test   run the pytest suite
#   make run    serve the 3D app on http://localhost:8000 and open the browser
#
# On Windows use `mingw32-make`. If nasm is not on PATH, tools/build.py looks in
# the standard install folders, or set NASM=/path/to/nasm.

PYTHON ?= python

.PHONY: all asm test run clean

all: asm

asm:
	$(PYTHON) -m tools.build

test: asm
	$(PYTHON) -m pytest -q

run:
	$(PYTHON) -m tools.serve

clean:
	$(PYTHON) -c "import shutil; shutil.rmtree('build', ignore_errors=True)"
