# ICU Heartbeat Monitor: 8086 vitals + 8085 alarm

*Microprocessor course project: an interactive 3D hospital room where the
patient's vital signs are computed by real **8086** machine code and the
alarm is raised by real **8085** machine code.*

<!-- Demo placeholder: record a short GIF of the 3D monitor, save it as
docs/demo.gif, then replace this comment with:
![3D ICU room: a heart-failure scenario drives the 8086 vitals and the 8085 alarm](docs/demo.gif)
-->

A patient lies on an ICU bed with a cut-away view of the heart, lungs, liver,
kidneys and (X-ray) brain. Make any organ fail, or switch the ventilator on
or off, and watch the bedside monitor react: heart rate, blood pressure,
SpO₂, respiration rate, the ECG trace and the alarm.

```
 organ levels + ventilator ──► 8086 (vitals.asm) ──► HR, SYS, DIA, MAP, SpO2, RR, rhythm ──► monitor
                                                       │ copied to a shared "mailbox"
                                                       ▼
                                                 8085 (alarm.asm) ──► alarm level + which vital ──► banner, lamp, sound
```

**Only the two processors are used**: no 8255, 8259, 8254, ADC or other
support chips. Each second the simulator writes the inputs into memory, runs
the CPU until `HLT`, and reads the results from memory.

## Run it

Requirements: Python 3.11+, NASM, a modern browser (Chrome/Edge/Firefox) and
an internet connection (Three.js is loaded from a CDN).

```bash
python -m tools.serve
```

This assembles both programs, starts a local server and opens
`http://localhost:8000`. Equivalent: `make run` (`mingw32-make run` on
Windows). The page can't be opened by double-clicking `index.html`, because
browsers block JavaScript modules on `file://`.

Tests (need `pip install unicorn pytest`; Node.js optional for the JS check):

```bash
python -m pytest -q
```

## Using the app

| Action | How |
|--------|-----|
| Make an organ sicker | click it in 3D (shift+click = better), or use the Normal / Mild / Severe / Failure buttons |
| Ventilator | "Mechanical ventilator" switch |
| Ready-made cases | Scenarios: Heart attack, Cardiac arrest, Pneumonia, Head injury, Kidney failure, Sepsis |
| Camera | drag = rotate, scroll = zoom, right-drag = pan; views Room / Patient / Head / Monitor / Ventilator |
| See the brain | tick "X-ray head" (it also turns on by itself when the brain is failing) |
| Sound | "Sound" button: beep per heartbeat (pitch drops as SpO₂ drops), alarm tones, flat-line tone |
| Look inside the CPUs | right panel: 8086 registers, the memory block 1000:0F00, 8085 mailbox, alarm bytes, registers, T-states |

Things to try:
* **Cardiac arrest** (heart = Failure): flat line, no BP, no SpO₂, red alarm, grey skin.
* **Head injury** (brain = Failure) with the ventilator **off**: breathing stops (RR 0) and SpO₂ falls.
  Switch the ventilator **on**: RR becomes 14 and SpO₂ recovers. The slow pulse and high BP
  (Cushing's reflex) remain.
* **Pneumonia** (lungs = Failure): the ventilator only gets SpO₂ back to about 83 %.
* **Liver failure**: low BP, fast heart, the skin turns yellow (jaundice).

## How the assembly works

### 8086: `asm8086/vitals.asm` (assembled by NASM with `cpu 8086`)

Memory (segment 1000h):

| address | contents |
|---------|----------|
| 0F00-0F04 | inputs: HEART, LUNG, KIDNEY, LIVER, BRAIN levels (0 normal ... 3 failure) |
| 0F05 | input: ventilator 0/1 |
| 0F10-0F16 | outputs: HR, SYS, DIA, MAP, SpO₂, RR, RHYTHM (0 normal, 1 fast, 2 slow, 3 irregular, 4 asystole) |
| 0F20-0F29 | state: current value of each vital (words) |
| 0F30-0F39 | state: target value of each vital (words) |
| 0F42 | state: random-number seed |

Every run:
1. `COMPUTE_TARGETS`: target = normal value + effect of every organ, read from
   a 100-byte table `EFFECT[vital][organ][level]` (nested loops, `CBW`, signed add).
2. `APPLY_VENTILATOR`: breathing rate = 14; half of the lung oxygen loss (`SAR`)
   and all of the brain (apnoea) oxygen loss are removed.
3. `LIMIT_TARGETS`: `CLAMP` with signed compares (`JL`/`JG`); DIA kept 15 below SYS.
4. `CHECK_ARREST`: heart level 3 sets HR, BP and SpO₂ to 0 at once.
5. `SMOOTH`: each value moves ¼ of the way to its target per second (`SAR` by `CL`).
6. `WRITE_OUTPUTS`: adds ±1 noise from a 16-bit LFSR via `XLAT`; MAP = (SYS + 2·DIA) / 3 with `DIV`.
7. `CLASSIFY_RHYTHM`: chooses the ECG shape. Then `HLT`.

### 8085: `asm8085/alarm.asm` (assembled by `tools/asm8085.py`)

The 8086 outputs are copied to 2000h-2006h. The program compares each vital
with warning and critical limits (`CPI` + `JC`/`JNC`), builds an alarm-bit byte
in B and the level in C (`WARNING` / `CRITICAL` subroutines), then stores
ALEVEL (2010h), ABITS (2011h) and ACOUNT (2012h, critical runs in a row) and halts.

| vital | warning | critical |
|-------|---------|----------|
| heart rate | < 50 or > 120 | < 40 or > 150 |
| systolic BP | < 90 or > 160 | < 80 or > 200 |
| SpO₂ | < 92 | < 85 |
| respiration | < 10 or > 25 | < 6 or > 35 |
| rhythm | irregular | asystole |

## How it is built

| path | what |
|------|------|
| `asm8086/vitals.asm` | 8086 program (the patient model) |
| `asm8085/alarm.asm` | 8085 program (the alarm checker) |
| `tools/build.py` | runs NASM and the 8085 assembler, writes `web/js/firmware.js` (the machine code bytes) |
| `tools/asm8085.py` | two-pass 8085 assembler (labels, ORG, EQU, DB, DW, DS) |
| `tools/serve.py` | local web server |
| `web/js/emu8086.js`, `web/js/emu8085.js` | CPU emulators that run the machine code in the browser |
| `web/js/machine.js` | the once-per-second cycle and the shared mailbox |
| `web/js/scene.js` | 3D room, patient, organs, ventilator, IV stands (Three.js) |
| `web/js/monitor.js` | bedside monitor screen: draws the CPU results as waveforms and numbers |
| `sim/cpu8085.py`, `tests/` | reference 8085 emulator and the test suite |

**Tests (140):** both programs' behaviour, every alarm limit, the 8085
emulator and assembler, NASM rejecting non-8086 instructions, and an
equivalence test. That test runs all 2,048 input combinations plus 1,000
random seconds through the browser emulators (under Node.js) and through
Unicorn (a real x86 emulator) plus the Python 8085 emulator. The memory and
alarm bytes must match exactly.

The JavaScript only draws: waveform shapes come from the heart rate and
rhythm the 8086 returned, and colours and banners from the 8085 alarm. Every
number on the monitor comes from the processors.

Simplifications: the physiology is a teaching model (table of effects, not a
medical simulation); the CPUs run once per second rather than continuously;
the 3D body is built from simple shapes.
