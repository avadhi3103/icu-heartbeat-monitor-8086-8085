# Architecture

## 1. Block diagram

```
                 +---------------------------- PHYSICAL PLANT (sim/plant.py) -----------------------------+
                 |  heated mixing tank: T, P, level, flow       actuators: pump heater cooling relief      |
                 |  transmitters 0-5 V            trip sensors  inlet valve outlet valve                  |
                 +------+----------------------------+-----------------------^--------------------------+
                        | 0-5 V x4                   | T, P, L (independent) |  powered only while
                        v                            v                       |  MASTER RELAY = 1
                 +-------------+             +----------------+       +------+-------+
                 |  ADC0809    |             | trip comparators|      | master relay |<--------------+
                 | IN0..IN3    |             | >6 bar >100 C   |      +------^-------+               |
                 | ALE/SOC EOC |             | >95 %  open-ckt |             | actuator power        |
                 +--+---+---+--+             +--+--+--+--+-----+             |                       |
             D0-D7 |   ^   | EOC          IR0 IR1 IR2 IR3 |  levels   +------+--------+               |
                   v   |   v                 v  v  v  v   v          | PB0-PB4 lamps |  DAC 90h/92h  |
   +---------------+---+---+--------+   +----+--+--+--+---+-+  +-----+---------------+---+           |
   | 8255-A  80h-86h  (mode 0, 98h) |   |  8259A   20h/22h   |  | status 74LS244  B0h    |           |
   | PA in : ADC data               |   |  ICW 13h 50h 01h   |  | OVP OVT HHL OPEN RLY ES|           |
   | PB out: pump heater cool alarm |   |  OCW1 E0h          |  +-----------+------------+           |
   |         relief READY FAULT HB  |   |  IR4 <-- 8254 OUT0 |              |                        |
   | PC0-2 ADD A-C, PC3 ALE+SOC(BSR)|   +---------+----------+   +----------+---------+              |
   | PC4 EOC, PC5-7 START STOP RESET|        INT  |  ^ INTA      | 8254  40h-46h      |              |
   +---------------+----------------+             v  |           | C0 mode 2, N=10000 |              |
                   |                         +-------+-------+   | CLK0 100 kHz       |              |
   +---------------+----------------+  D0-D7 |               |   +--------------------+              |
   | 8255-B A0h-A6h (80h) 3 x 7-seg |<-------+   8086  5 MHz +--- NMI <--------+                     |
   +--------------------------------+        |  (Unicorn)    |                 |                     |
   +--------------------------------+        |  ctrl.asm     |              E-STOP ------+           |
   | DAC0808 latches 90h, 92h       |<-------+               |                 |         |           |
   +--------------------------------+        +-------+-------+                 |         |           |
                                                     | PB7 heartbeat           |         |           |
                                                     v                         v         v           |
                                             +-------+-------------------------+---------+--+        |
                                             | 8085  3 MHz  watchdog.asm   RST 7.5  TRAP SID |        |
                                             |                                     SOD -----+--------+
                                             +----------------------------------------------+
```

Python models only hardware. Every control, conversion, display-encoding and
safety decision is made by machine code: `asm8086/ctrl.asm` (8086, assembled
by NASM with `cpu 8086`) and `asm8085/watchdog.asm` (8085, assembled by
`tools/asm8085.py`).

## 2. Address decoding

### Why only even ports

The 8086 has a 16-bit data bus. A byte at an **even** address travels on
D0-D7 (BHE = 1, A0 = 0); a byte at an **odd** address travels on D8-D15
(BHE = 0, A0 = 1). All the peripherals here are 8-bit chips wired to the
**lower** half of the bus, so they can only be reached at even addresses.

Because A0 is always 0 for these chips, it cannot be used as a register
select. Instead **CPU A1 drives chip A0 and CPU A2 drives chip A1**. A chip
with four registers therefore appears at `base, base+2, base+4, base+6`
(e.g. 8255-A at 80h, 82h, 84h, 86h). `sim/bus.py` implements exactly this and
reports any access to an odd or undecoded port as a **BUS ERROR** (read
returns FFh, the pulled-up floating bus).

### Chip selects with 74LS138 decoders (A3-A7)

Port numbers used: `20h 40h 80h 90h A0h B0h` -> in binary the chip is
selected by A7..A4 with A3 = 0:

| port block | A7 | A6 | A5 | A4 | A3 | device              | chip register lines   |
|------------|----|----|----|----|----|---------------------|-----------------------|
| 20h-27h    | 0  | 0  | 1  | 0  | 0  | 8259 PIC            | A1 -> A0              |
| 40h-47h    | 0  | 1  | 0  | 0  | 0  | 8254 PIT            | A2 A1 -> A1 A0        |
| 80h-87h    | 1  | 0  | 0  | 0  | 0  | 8255-A              | A2 A1 -> A1 A0        |
| 90h-97h    | 1  | 0  | 0  | 1  | 0  | DAC latches         | A1: 0 inlet, 1 outlet |
| A0h-A7h    | 1  | 0  | 1  | 0  | 0  | 8255-B              | A2 A1 -> A1 A0        |
| B0h-B7h    | 1  | 0  | 1  | 1  | 0  | status 74LS244      | read only             |

```
              74LS138 U1 (A7 = 1 block)               74LS138 U2 (A7 = 0 block)
  A4 ------> A                                 A4 ------> A
  A5 ------> B     Y0 -> 8255-A  CS (80h)      A5 ------> B     Y2 -> 8259 CS (20h)
  A6 ------> C     Y1 -> DAC latch enable (90h)A6 ------> C     Y4 -> 8254 CS (40h)
  A7 ------> G1    Y2 -> 8255-B  CS (A0h)      A7 --|>o-> G1
  A3 ------> /G2A  Y3 -> 74LS244 /OE (B0h)     A3 ------> /G2A
  A0 + M/IO --> /G2B  (OR gate: enabled only     A0 + M/IO --> /G2B
               for I/O cycles with A0 = 0)
```

* `G1` and the inverter on A7 split the I/O space into the two halves.
* `/G2A = A3` requires A3 = 0, `/G2B = A0 OR M/IO#` requires an I/O cycle
  (8086 minimum mode: M/IO# = 0 for IN/OUT) on the lower byte (A0 = 0).
* The DAC block uses A1 (via a 74LS139 or two gates) to latch the inlet
  (90h) or outlet (92h) byte into its 74LS374.
* A8-A15 are not decoded (partial decoding): with the 8-bit form of IN/OUT
  they are always 0, so no aliasing is visible to this program.

The status buffer at B0h is an addition to the specified port map: RESET
must be refused while a comparator is still active or the E-stop is still
pressed, and edge-triggered IRR bits cannot tell the 8086 the *current*
level, so the live levels are buffered onto the bus.

## 3. Time base and scheduling

| item              | value                                                        |
|-------------------|--------------------------------------------------------------|
| 8086              | 5 MHz assumed; **5,000 instructions = 1 ms** (approximation) |
| 1 ms slice        | 10 sub-slices of 500 instructions (ADC EOC resolution 100 us)|
| 8254 CLK0         | 100 kHz -> 100 clocks per slice                              |
| 8085              | 3 MHz -> 3,000 T-states per slice, standard T-state table    |
| plant             | explicit Euler, dt = 1 ms                                    |

Order inside `System.step_ms()`:

1. transmitter voltages -> ADC inputs
2. 8086: 10 x (500 instructions, then ADC +100 us)
3. plant +1 ms with the actuators the relay powers
4. comparators -> 8259 IR0-IR3
5. 8254 +100 clocks -> OUT0 -> 8259 IR4
6. 8085 +3000 T-states with RST 7.5 = PB7, TRAP = SID = E-stop; SOD -> relay
7. NMI (E-stop rising edge), then INTR if the 8259 asserts INT and IF = 1

## 4. Interrupt sequences

### 8086 (sim/cpu8086_host.py)

**INTR** (8259 -> INT, sampled at the slice boundary, only if IF = 1):

1. INTA bus cycle 1: the 8259 freezes priority resolution, sets the ISR bit
   of the highest unmasked request and clears its IRR bit.
2. INTA bus cycle 2: the 8259 places the type number (ICW2 = 50h + IR level)
   on D0-D7.
3. The CPU pushes FLAGS, CS, IP; clears IF and TF; loads IP from
   `0000:type*4` and CS from `0000:type*4+2`.
4. The ISR runs with IF = 0, sends a non-specific EOI (OCW2 = 20h) to clear
   its ISR bit, and IRET pops IP, CS, FLAGS (restoring IF = 1).

**NMI** (E-stop rising edge): steps 3-4 with type 2 (IVT 0008h) regardless
of IF and without any INTA cycle or EOI.

**INT 60h / divide error**: Unicorn reports them through `UC_HOOK_INTR`;
the hook performs step 3 with the requested type (for a divide error the
pushed IP is the instruction after the DIV, as on the 8086).

Priority in practice: NMI first, then the 8259's fully nested order
IR0 > IR1 > IR2 > IR3 > IR4. Safety ISRs never execute STI, so nothing
maskable nests inside them; a tick (IR4) that arrives meanwhile waits in IRR
until EOI + IRET (scenario test 4).

### 8085 (sim/cpu8085.py)

At every instruction boundary:

1. **TRAP** if its edge flip-flop is set and the pin is still high:
   push PC, PC = 0024h, IE saved for RIM, IE = 0. Not maskable.
2. Otherwise, only if IE = 1 and the previous instruction was not EI:
   * RST 7.5 (flip-flop set by a rising edge, mask M7.5 = 0): clear the
     flip-flop, push PC, PC = 003Ch, IE = 0
   * RST 6.5 (level, M6.5 = 0) -> 0034h, RST 5.5 (level, M5.5 = 0) -> 002Ch
   * INTR -> RST n supplied by the device
3. Each acknowledge costs 12 T-states.

The watchdog uses RST 7.5 for the heartbeat (edge: a stuck-high PB7 cannot
keep it alive) and TRAP for the E-stop (non-maskable, edge **and** level:
a glitch is ignored).

## 5. Defence in depth

| layer | where | what |
|-------|-------|------|
| 1 control | 8086 main loop | heater hysteresis, P-control of level, pump interlock |
| 2 software warning | 8086 SOFTWARE_CHECKS | T > 90 C cooling on; P > 5 bar heater inhibited; level < 20 % / > 85 %; alarm; logged |
| 3 hard trip | comparators -> 8259 -> ISRs | independent trip sensors with hysteresis; latched actions until a valid RESET |
| 4 E-stop | NMI | cannot be masked by any 8086 code |
| 5 independent processor | 8085 watchdog | removes actuator power via the master relay on E-stop (TRAP) or a silent 8086 (no heartbeat for 500 ms) |

Race protection inside the 8086 program:

* `UPDATE_OUTPUTS` builds the outputs with IF = 0, so no safety ISR can change
  its inputs half-way. NMI cannot be masked, so it samples `NMI_SEQ` before
  and after the port writes and redoes them if an E-stop arrived.
* `SET_MODE` is a compare-and-set of `MODE` with the same protection.
* `SAMPLE_DUE` is consumed with `XCHG` (atomic test-and-clear).
* `SNAPSHOT_STATE` runs `REP MOVSB` with IF = 0 (REP string instructions are
  interruptible between iterations).
* The 8085 decrements its counter with `DCR M` (one instruction), so RST 7.5
  cannot split the read-modify-write.

## 6. Approximations

* 5,000 8086 instructions are treated as 1 ms whatever the instructions
  are (a real 8086 needs 2-200 clocks per instruction).
* NMI and INTR are sampled at 1 ms slice boundaries, not after every
  instruction, so interrupt latency is up to 1 ms.
* ADC EOC stays low 100-200 us because the ADC advances in 100 us sub-slices.
* The 8085 sees its inputs (PB7, E-stop) once per 1 ms; inside a slice it is
  T-state exact. The DCR/JNZ delay-loop fast path is cycle-exact.
* The 8254 is clocked in batches of 100 clocks; OUT0 edges are delivered to
  the 8259 at the end of the batch.
* The 8259 latches IRR on the rising edge; it does not require the IR line to
  stay high until the first INTA.
* The plant is a lumped model (one temperature, ideal mixing, simple gas law
  plus water vapour pressure). A de-energised relief valve is closed.
* The GUI runs the simulation in its own thread; on a slow host the 5x speed
  may not be reached (the actual factor is shown).
* An NMI arriving while the main loop is inside INT 60h could overwrite one
  ring-buffer entry; the E-stop itself is still recorded and acted on.
