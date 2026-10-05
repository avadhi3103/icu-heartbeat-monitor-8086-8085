# Interrupt map

## 8086

| source | type | IVT | priority | ISR | action (latched until a valid RESET) |
|--------|------|-----|----------|-----|---------------------------------------|
| divide error | 0 | 0000h | internal | `DIVERR_ISR` | log, TRIPPED, heater off, FAULT lamp, alarm |
| E-stop | 2 (NMI) | 0008h | non-maskable | `NMI_ISR` | pump, heater, cooling, relief off; both DACs 0; alarm; MODE = ESTOP |
| overpressure > 6.0 bar | 50h (IR0) | 0140h | 1 (highest) | `OVP_ISR` | heater off, relief open, inlet 0, alarm |
| overtemperature > 100 C | 51h (IR1) | 0144h | 2 | `OVT_ISR` | heater off, cooling on, inlet 0, alarm |
| high-high level > 95 % | 52h (IR2) | 0148h | 3 | `HHL_ISR` | inlet 0, outlet FFh, alarm |
| sensor open circuit | 53h (IR3) | 014Ch | 4 | `SOPEN_ISR` | heater off, FAULT lamp, TRIPPED (safe state) |
| 8254 OUT0 tick (100 ms) | 54h (IR4) | 0150h | 5 (lowest) | `TIMER_ISR` | SAMPLE_DUE = 1, TICKS++, EOI, IRET |
| logger | 60h (INT) | 0180h | software | `LOGGER_ISR` | append {code, mode, tick} to the 32-entry ring buffer |

Rules implemented in `asm8086/ctrl.asm`:

* every hardware ISR saves/restores what it uses (`SAVE_REGS` /
  `RESTORE_REGS` macros), sends EOI except NMI and type 0, ends with IRET;
* safety ISRs never execute STI; the timer ISR is seven instructions;
* safety ISRs write the ports immediately (inside the same 1 ms slice) and
  latch their actions in `FORCE_ON`, `FORCE_OFF`, `DAC_FORCE`, so the main
  loop's `UPDATE_OUTPUTS` keeps applying them;
* if `MODE` is already ESTOP a trip ISR only records the trip (`FAULT`
  holds the first-out code) and leaves the E-stop outputs alone;
* every log entry goes through `INT 60h`.

RESET (8255-A PC7) is accepted only when status port B0h shows no active
comparator and the E-stop released (and no ADC timeout); otherwise
`RESET REFUSED` is logged.

### Event codes (AL for INT 60h)

| code | event |
|------|-------|
| 01h | BOOT |
| 02h | START |
| 03h | STOP |
| 04h | RESET accepted |
| 05h | RESET refused |
| 10h | trip overpressure |
| 11h | trip overtemperature |
| 12h | trip high-high level |
| 13h | trip sensor open circuit |
| 14h | trip ADC EOC timeout (software) |
| 20h | E-stop |
| 21h | divide error |
| 30h-33h | warning: temperature, pressure, level low, level high |

## 8085

| source | vector | type | used for |
|--------|--------|------|----------|
| TRAP | 0024h | non-maskable, edge + level | E-stop: SOD = 0, lock |
| RST 7.5 | 003Ch | rising-edge flip-flop, maskable | heartbeat: WDCNT = 50 |
| RST 6.5 | 0034h | level, maskable | masked (not wired) |
| RST 5.5 | 002Ch | level, maskable | masked (not wired) |
| INTR | RST n | level | not used |

Start-up SIM word DBh = 1Bh (MSE = 1, R7.5 = 1, M7.5 = 0, M6.5 = M5.5 = 1)
OR C0h (SDE = 1, SOD = 1).
