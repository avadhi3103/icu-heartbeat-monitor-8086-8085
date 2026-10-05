# 8086-Based Industrial Process Control System with an 8085 Safety Watchdog

*A software simulation for the Microprocessor & Interfacing course
(8085/8086, 8255, 8259, 8254, ADC/DAC interfacing).*

A heated chemical mixing tank is controlled by an **8086** whose program
(`asm8086/ctrl.asm`) runs as real machine code in Unicorn. An independent
**8085** (`asm8085/watchdog.asm`, run on a Python 8085 emulator) can remove
plant power through a master relay. **All control, conversion, display
encoding and safety logic is assembly.** Python only simulates hardware: the
CPU hosts, the 8255/8259/8254/ADC0809/DAC chips, the wires, the comparators,
the physical plant and a thin GUI.

```
plant -> ADC0809 -> 8255-A -> 8086 -> 8255-A / DACs / 8255-B -> (relay) -> actuators -> plant
comparators -> 8259 -> INTR      E-stop -> NMI + 8085 TRAP
8086 PB7 heartbeat -> 8085 RST 7.5      8085 SOD -> master power relay
```

## Requirements

* Python 3.11+ (developed on 3.14)
* `pip install unicorn PySide6 matplotlib pytest`
* NASM: `apt install nasm` / `brew install nasm` / Windows: `winget install NASM.NASM`
  (if `nasm` is not on PATH, the build looks in `%LOCALAPPDATA%\bin\NASM` and
  `Program Files\NASM`, or set `NASM=/path/to/nasm`)
* GNU make (`mingw32-make` on Windows) is optional: every target is a single
  Python command.

## Build, test, run

| make target | without make | does |
|-------------|--------------|------|
| `make asm`  | `python -m tools.build` | `nasm -f bin -o build/ctrl.bin asm8086/ctrl.asm` + 8085 assembler -> `build/watchdog.bin` |
| `make test` | `python -m pytest -q`   | 160 tests: chips, both CPUs, assembler, 8 scenarios, GUI smoke test (~1-3 min) |
| `make run`  | `python -m gui.app`     | launches the front panel |

On Windows replace `make` with `mingw32-make`. The test suite assembles the
sources itself, so `pytest` alone always tests the current `.asm` files.

## Repository layout

```
asm8086/ctrl.asm          8086 controller (NASM, cpu 8086)
asm8085/watchdog.asm      8085 watchdog
tools/asm8085.py          two-pass 8085 assembler (labels, ORG, EQU, DB, DW, DS, expressions)
tools/build.py            builds both programs, finds NASM, parses the NASM map file
sim/cpu8086_host.py       Unicorn 16-bit host, IN/OUT hooks, INTA / NMI / INT n sequences
sim/cpu8085.py            8085 emulator (246 opcodes, flags, SIM/RIM, TRAP, RST 7.5 flip-flop, T-states)
sim/bus.py                even-port I/O decoding, BUS ERROR logging
sim/plant.py              tank physics + fault injection
sim/system.py             board wiring and the 1 ms scheduler
sim/periph/               ppi8255, pic8259, pit8254, adc0809, dac, comparators (+ status buffer)
gui/app.py                PySide6 front panel
tests/                    pytest suite
docs/                     architecture, port map, interrupt map, viva questions
```

## Demo script (about 5 minutes, in the GUI)

1. **Start-up.** `make run`. The 8085 sets SOD = 1 and MASTER RELAY lights;
   HEARTBEAT PB7 toggles every 100 ms. The event log shows `BOOT`. The 8259
   panel shows `last INTA type 54h` (the IRQ4 tick) and the 8254 panel shows
   counter 0 counting down from 10000.
2. **Normal run.** Press **START**. Mode becomes RUN. The heater (PB1) and
   pump (PB0) switch on and the inlet DAC follows `clamp(4 x (153 - level))`.
   Click **5x**: in about 40 simulated seconds the temperature cycles between
   68 and 72 C, the level settles near 58 %, and the 7-segment display
   (drawn from the raw 8255-B bits) shows the °C value the 8086 computed with
   MUL/DIV/AAM/XLAT.
3. **Software warning, then hard trip.** Tick **Cooling failure / heater
   runaway**. At 90 C the software layer logs a warning and turns cooling on
   (it has failed). At 100 C the comparator fires **IRQ1 (type 51h)**: the log
   shows `INTA -> type 51h`, `EOI IR1`, then the 8086's own
   `TRIP overtemperature` entry. Mode is TRIPPED; in the port panel PB1
   (heater) = 0, PB2 (cooling) = 1, PB3 (alarm) = 1 and the inlet DAC is 00h.
4. **RESET refused.** Press **RESET** while the temperature is still above
   97 C: `RESET REFUSED` is logged and the latches stay.
5. **E-stop.** Press **E-STOP**. The 8086 takes the **NMI** (mode ESTOP) and
   the 8085 takes **TRAP**: SOD = 0, MASTER RELAY drops, every actuator is
   de-energised, so the runaway heater stops too. Untick the fault, release
   E-STOP, and watch the 8085 GOODCNT count to 101: the relay comes back
   after about 1 s of heartbeats. Press **RESET** (accepted once nothing is
   active), then **START**.
6. **Overpressure.** Tick **Blocked vent**. Pressure climbs; the 5 bar warning
   blocks the heater; at 6 bar **IRQ0** opens the relief valve and the
   pressure falls.
7. **Sensor open circuit.** Tick **Sensor open-circuit** (any channel). The
   ADC reads FFh and **IRQ3** puts the plant in its safe state with the
   FAULT lamp on.
8. **8086 crash.** Press **Power-cycle both CPUs**, **START**, then
   **8086 HANG**. The host writes `EB FE` (`JMP $`) over `MAIN_LOOP`. The timer
   ISR keeps running (TICKS still increases) but the heartbeat stops. WDCNT
   in the 8085 panel counts down and about 500 ms later SOD drops and every
   actuator is off. Only the independent processor could have done this.
9. **Single-step.** Press **Pause** and **Step 100 ms** to step one sampling
   tick at a time while watching the registers of both CPUs.

The same scenarios run automatically in `tests/test_scenarios.py`.

## Timing model and approximations

* 8086: 5 MHz assumed, and **5,000 instructions are counted as 1 ms**
  whatever the instructions are. A real 8086 needs several clocks per
  instruction, so busy-wait loops run faster than on real hardware. All
  control timing comes from the 8254, so the control behaviour is not
  affected.
* NMI and INTR are sampled at 1 ms slice boundaries, as the specification
  asks, so interrupt latency is at most one slice.
* The slice runs as 10 sub-slices of 500 instructions so that ADC EOC can be
  timed: EOC stays low for 100-200 µs.
* 8085: 3 MHz, standard T-state table, 3,000 T-states per slice. Its input
  pins are sampled once per slice. The DCR/JNZ delay loop is fast-forwarded
  with identical cycles (tested against single-stepping). The watchdog's
  main loop is calibrated to exactly 30,000 T = 10 ms.
* 8254 CLK0 is applied in batches of 100 clocks per slice; mode 2 itself is
  modelled clock by clock.
* The plant is a lumped model (one temperature, ideal mixing, ideal gas plus
  water vapour pressure); the trip comparators watch independent trip
  sensors.
* A status buffer (74LS244) at port **B0h** was added to the port map so that
  RESET can check the *live* comparator and E-stop levels.
* Speed depends on the host: typically 1-3x real time, so the **5x** button
  runs as fast as the host allows (the achieved factor is shown).

See `docs/architecture.md` for the block diagram, address decoding
(even ports, 74LS138 on A3-A7) and the interrupt sequences of both CPUs.
