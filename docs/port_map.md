# Port map

All peripherals are 8-bit and sit on D0-D7, so every port is **even**
(CPU A1 -> chip A0, CPU A2 -> chip A1). Odd or undecoded ports are bus errors.

## 8259A PIC

| port | chip A0 | write                    | read      |
|------|---------|--------------------------|-----------|
| 20h  | 0       | ICW1, OCW2, OCW3         | IRR / ISR |
| 22h  | 1       | ICW2, ICW3, ICW4, OCW1   | IMR       |

Programming: ICW1 = 13h (edge, single, ICW4), ICW2 = 50h (types 50h-57h),
ICW4 = 01h (8086 mode, normal EOI), OCW1 = E0h (IR0-IR4 enabled),
EOI = OCW2 20h to port 20h.

## 8254 PIT

| port | register  |
|------|-----------|
| 40h  | counter 0 |
| 42h  | counter 1 (unused) |
| 44h  | counter 2 (unused) |
| 46h  | control   |

Counter 0: control word 34h (counter 0, LSB then MSB, mode 2, binary),
count 10000 (2710h), CLK0 = 100 kHz -> OUT0 low for 10 us every 100 ms -> IR4.

## 8255-A, process I/O (control word 98h)

| port | dir | bits |
|------|-----|------|
| 80h PA | in  | ADC0809 D0-D7 |
| 82h PB | out | PB0 pump, PB1 heater, PB2 cooling, PB3 alarm, PB4 relief valve, PB5 READY lamp, PB6 FAULT lamp, PB7 HEARTBEAT (-> 8085 RST 7.5) |
| 84h PC | lower out / upper in | PC0-PC2 ADC ADD A-C, PC3 ADC ALE+SOC (BSR 07h set / 06h reset), PC4 EOC, PC5 START, PC6 STOP, PC7 RESET |
| 86h    | control | 98h = 1 00 1 1 0 0 0: mode set, group A mode 0, PA in, PC upper in, group B mode 0, PB out, PC lower out |

## 8255-B, display (control word 80h, all outputs)

| port | digit | encoding |
|------|-------|----------|
| A0h PA | hundreds | 7-segment, common cathode, bit0 = a ... bit6 = g |
| A2h PB | tens     | " |
| A4h PC | units    | " |
| A6h    | control  | 80h |

Patterns (XLAT table `SEG7_TABLE`): 0 3Fh, 1 06h, 2 5Bh, 3 4Fh, 4 66h,
5 6Dh, 6 7Dh, 7 07h, 8 7Fh, 9 6Fh. Leading zeros are blanked (00h).

## DAC0808 latches (write only)

| port | output |
|------|--------|
| 90h  | inlet valve, 00h closed ... FFh fully open |
| 92h  | outlet valve |

## Status buffer 74LS244 (read only, addition)

| port | bit | meaning |
|------|-----|---------|
| B0h  | 0 | overpressure comparator active |
|      | 1 | overtemperature comparator active |
|      | 2 | high-high level comparator active |
|      | 3 | sensor open-circuit detector active |
|      | 6 | master relay energised (8085 SOD) |
|      | 7 | E-stop pressed |

## ADC channels and scaling

counts = round(value / full scale x 255)

| ch | signal | range | set point | warning (software) | trip (comparator) |
|----|--------|-------|-----------|--------------------|-------------------|
| 0 | temperature | 0-150 C | 70 C = 119 (heater on < 116, off > 122) | 90 C = 153 | 100 C = 170 |
| 1 | pressure | 0-10 bar | - | 5.0 bar = 128 | 6.0 bar = 153 |
| 2 | level | 0-100 % | 60 % = 153 | < 20 % = 51, > 85 % = 217 | 95 % = 242 |
| 3 | flow | 0-50 L/min | - | - | - |

## 8085 watchdog wiring

| 8085 pin | connected to |
|----------|--------------|
| RST 7.5  | 8255-A PB7 (heartbeat, rising edge every 200 ms) |
| TRAP     | E-stop line (also 8086 NMI) |
| SID      | E-stop line (read with RIM, bit 7) |
| SOD      | master power relay coil (1 = actuators powered) |

8085 memory: program 0000h-00FFh, variables WDCNT 1800h, GOODCNT 1801h,
STATE 1802h, stack top 2000h.
