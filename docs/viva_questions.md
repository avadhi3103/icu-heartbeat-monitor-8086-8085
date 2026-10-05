# Viva questions and answers

### 1. How do interrupts on the 8086 differ from those on the 8085?
The 8086 has two pins, NMI and INTR, plus software interrupts (INT n) and
exceptions (type 0 divide error, type 1 single step, type 4 INTO). Every
interrupt goes through a 256-entry vector table at 0000:0000 (4 bytes each,
IP then CS). The 8085 has five hardware inputs with fixed priorities: TRAP,
RST 7.5, RST 6.5, RST 5.5 and INTR. The first four are vectored to fixed
addresses (0024h, 003Ch, 0034h, 002Ch); INTR expects the device to put an
opcode (normally RST n or CALL) on the bus. In this project the 8086 uses a
vector table built by `INIT_IVT`, while the 8085 uses fixed vectors and SIM/RIM.

### 2. What is the difference between NMI and INTR on the 8086?
NMI is non-maskable and edge-triggered: IF cannot block it, and no INTA
cycle happens because the type is fixed at 2. INTR is level-triggered and
maskable. It is accepted only when IF = 1, and the CPU then runs two INTA
cycles to read the type number from the 8259. Here the E-stop drives NMI
because it must work even inside a CLI section; the comparators and the
timer use INTR through the 8259.

### 3. What happens, step by step, when the 8086 accepts INTR?
It finishes the current instruction. In INTA cycle 1 the 8259 sets the ISR
bit of the highest pending request and clears its IRR bit. In INTA cycle 2
the 8259 puts the type (ICW2 base + IR number) on D0-D7. The CPU then pushes
FLAGS, CS and IP, clears IF and TF, and loads IP and CS from type x 4. IRET
reverses this. `Cpu8086Host.intr()` does exactly this sequence.

### 4. How does TRAP differ from RST 7.5?
TRAP is non-maskable: neither DI nor SIM affects it. It is both edge- and
level-sensitive, so it needs a rising edge and the pin must still be high
when the CPU acknowledges it, which makes it immune to glitches. TRAP has
the highest priority and vectors to 0024h. RST 7.5 is maskable by EI/DI
and by SIM bit M7.5. It is edge-triggered through an internal flip-flop that
latches a short pulse until it is serviced or reset with SIM R7.5. It
vectors to 003Ch. The watchdog uses TRAP for the E-stop and RST 7.5 for the
heartbeat.

### 5. Why is RST 7.5 (edge) a good choice for the heartbeat, not RST 6.5 (level)?
A failed 8086 might leave PB7 stuck high. A level-sensitive input would then
keep interrupting and keep reloading the counter, so the watchdog would never
trip. Only *changes* (rising edges) can prove that the main loop is still
running.

### 6. Explain the SIM instruction and the value DBh used at start-up.
SIM takes the accumulator as D7 SOD, D6 SDE, D5 unused, D4 R7.5, D3 MSE, D2
M7.5, D1 M6.5, D0 M5.5. 1Bh = 0001 1011 sets MSE = 1 so the mask bits are
applied: RST 7.5 unmasked, 6.5 and 5.5 masked. It also sets R7.5 to clear
any stale RST 7.5 flip-flop. C0h = 1100 0000 sets SDE = 1 and SOD = 1, which
turns the relay on. The fields are independent, so OR-ing them (DBh) does
both jobs in one SIM. Two separate SIMs would also work, because C0h has
MSE = 0 and leaves the masks alone.

### 7. What does RIM return?
D7 SID (here the E-stop line), D6-D4 pending RST 7.5/6.5/5.5, D3 IE, D2-D0
the masks. After a TRAP, the first RIM shows the IE state from *before* the
TRAP, so the program can restore it.

### 8. Explain ICW1 = 13h, ICW2 = 50h, ICW4 = 01h.
ICW1 = 0001 0011: D4 = 1 marks it as ICW1, LTIM = 0 (edge-triggered),
SNGL = 1 (single 8259, so no ICW3), IC4 = 1 (ICW4 follows). ICW2 = 50h
gives the type base, so IR0..IR7 become types 50h..57h. ICW4 = 0000 0001
selects 8086 mode with normal (not automatic) EOI and no buffered or special
fully nested mode.

### 9. What are OCW1, OCW2 and OCW3?
OCW1 (A0 = 1) writes the interrupt mask register; E0h enables IR0-IR4.
OCW2 (A0 = 0, D4 = D3 = 0) gives EOI and rotation commands; 20h is a
non-specific EOI that clears the highest-priority ISR bit. OCW3 (A0 = 0,
D3 = 1) chooses whether port 20h reads IRR or ISR, and controls poll and
special mask mode.

### 10. What is fully nested mode, and why is IRQ4 not serviced during the IRQ1 ISR?
In fully nested mode IR0 has the highest priority and IR7 the lowest. The
8259 asserts INT only for a request with higher priority than everything in
ISR. While IR1 is in service, IR4 waits in IRR. A higher request such as IR0
would raise INT, but the 8086 accepts it only if IF = 1, and our safety ISRs
never execute STI. So the tick waits until EOI and IRET (scenario test 4).

### 11. Why must every 8259 ISR send EOI, and why don't NMI and type 0?
In normal-EOI mode the ISR bit stays set until EOI, and it blocks every
request of equal or lower priority. Without EOI the timer would stop
forever. NMI and divide error never pass through the 8259, so they have no
ISR bit to clear.

### 12. Explain the 8255 control word 98h.
98h = 1 00 1 1 0 0 0: D7 = 1 is a mode-set word, group A is mode 0, port A
is input (ADC data), port C upper is input (EOC and buttons), group B is
mode 0, port B is output (actuators), and port C lower is output (ADC
address and SOC). 8255-B uses 80h: everything output, mode 0.

### 13. What is BSR mode and why is it used for SOC?
With D7 = 0, a control-port write sets or resets one port C bit (D3-D1
choose the bit, D0 chooses set or reset) and leaves the other bits alone. To
pulse PC3 (ALE+SOC) we write 07h then 06h to 86h. Port C also carries the
channel select and input bits, and BSR avoids a read-modify-write that could
disturb them.

### 14. How is the ADC0809 interfaced and read?
The channel number goes on ADD A-C (PC0-PC2). The rising edge of ALE
latches the address, and the falling edge of SOC starts the conversion. EOC
goes low during the conversion (~100 us) and high when it finishes. OE is
tied high, so the result is always on port A. `READ_ADC` waits for EOC to
drop and then rise, with a timeout of 1000 polls that sets the channel's
fault flag and returns FFh.

### 15. Why is a timeout on EOC necessary?
A broken ADC or a disconnected EOC line would otherwise hang the main loop
forever in the polling loop. Even then the heartbeat would stop and the 8085
would cut power, but the timeout lets the 8086 detect the fault itself and
trip into a safe state first.

### 16. What are the 8254 modes, and why is mode 2 used?
Mode 0 is interrupt on terminal count, mode 1 a hardware one-shot, mode 2 a
rate generator, mode 3 a square wave, mode 4 a software strobe and mode 5 a
hardware strobe. Mode 2 reloads itself automatically and drives OUT low for
exactly one clock every N clocks. That gives a periodic edge with no
software reload, ideal for a 10 Hz sampling tick (N = 10000 at 100 kHz).
The control word is 34h: counter 0, LSB then MSB, mode 2, binary.

### 17. Why do 8-bit peripherals on an 8086 use only even addresses?
They sit on D0-D7, which carries even-addressed bytes (A0 = 0). Odd bytes
travel on D8-D15 with BHE asserted. A0 is therefore always 0 and cannot be a
register select, so CPU A1 and A2 drive the chip's A0 and A1, and the
registers appear at base, +2, +4, +6.

### 18. How would a 74LS138 generate the chip selects?
A6, A5, A4 drive C, B, A. A7 enables one decoder (G1) and, through an
inverter, a second one. A3 must be 0 (/G2A), and /G2B is enabled only for an
I/O cycle on the low byte (M/IO# = 0 and A0 = 0). Y-outputs then select
8255-A (80h), the DACs (90h), 8255-B (A0h) and the status buffer (B0h) on
one decoder, and the 8259 (20h) and 8254 (40h) on the other.

### 19. Draw the stack frame of CHECK_LIMIT.
The caller pushes the value, then the limit, then CALLs (which pushes the
return IP). The callee pushes BP and copies SP to BP. That gives [bp+0] the
saved BP, [bp+2] the return IP, [bp+4] the limit and [bp+6] the value. The
result goes back in CF. `RET 4` returns and removes the two parameters. The
parameters are pushed from registers because `PUSH imm` does not exist on
the 8086 (it was added in the 80186).

### 20. Why does CHECK_LIMIT return its result in CF?
`CMP limit, value` sets CF (borrow) exactly when value > limit (unsigned).
POP and RET do not change flags, so the caller can branch with JC/JNC
straight after the call, with no register used for the result.

### 21. How does XLAT build the 7-segment pattern?
XLAT replaces AL with the byte at DS:[BX + AL]. With BX = `SEG7_TABLE` and
AL = digit (0-9), AL becomes the segment pattern (0 -> 3Fh, 1 -> 06h,
...), which is written straight to the 8255-B port.

### 22. How is the temperature converted for display without floating point?
degC = counts x 150 / 255: `MUL BL` (8 x 8 -> AX), then `DIV BX` by 255.
`DIV` by 10 gives the units in AH; `AAM` on the quotient splits it into
hundreds (AH) and tens (AL). Leading zeros are blanked by a compare. Integer
arithmetic only.

### 23. Explain the P controller and why the clamp uses JL/JG.
err = 153 - level can be negative, so it is a signed value. `IMUL` by Kp = 4
gives a signed product. The clamp must compare signed numbers: a negative
demand must close the valve. JL/JG (signed) handle this; JB/JA (unsigned)
would treat -4 as 65532 and open the valve fully. P-only control leaves a
small steady offset: the level settles near 58 % rather than 60 %.

### 24. Explain 8086 segmentation as used here.
Physical address = segment x 16 + offset. The program runs with
CS = DS = ES = 1000h (physical 10000h) and stack SS:SP = 9000:FFFE. The IVT
is written through ES = 0000h. The ISRs use `CS:` overrides or reload DS
from CS, so they work whatever DS the interrupted code had.

### 25. Why is the heartbeat toggled in the main loop and not in the timer ISR?
The timer ISR is hardware-driven and keeps running even when the main loop
is stuck (for example the injected `JMP $`). A heartbeat from the ISR would
still look healthy. Toggling it once per *processed* tick in the main loop
proves the whole loop is running: sampling, control and outputs. Scenario 7
shows the 8085 cutting power about 500 ms after the last heartbeat.

### Bonus: what is defence in depth here?
Four independent layers: software control and warnings on the 8086,
hardware comparators that interrupt through the 8259 with latched actions,
the non-maskable E-stop, and a second processor (the 8085) that removes
actuator power through the master relay if the 8086 goes silent or the
E-stop is pressed.
