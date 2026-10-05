; =============================================================================
;  watchdog.asm  -  8085 safety watchdog (independent processor, 3 MHz)
;
;  Wiring
;    RST 7.5  <- 8086 8255-A PB7 heartbeat (rising edge every 200 ms)
;    TRAP     <- E-stop line (in parallel with the 8086 NMI)
;    SID      <- E-stop line (1 = pressed), read with RIM
;    SOD      -> master power relay: plant actuators are powered only while
;                SOD = 1
;
;  Behaviour
;    ARMED   every 10 ms the counter WDCNT is checked and decremented; the
;            RST 7.5 ISR reloads it to 50 (50 x 10 ms = 500 ms). If it is
;            found at 0 (no heartbeat for 500 ms) SOD is cleared and the
;            watchdog locks.
;    TRAP    E-stop: SOD cleared immediately, lock.
;    LOCKED  SOD stays 0. Unlock only after 101 consecutive 10 ms periods
;            (>= 1 s) with the E-stop released AND heartbeats arriving.
;
;  SIM bit layout (accumulator before SIM):
;    D7 SOD   serial output data         D3 MSE   mask set enable
;    D6 SDE   serial data enable         D2 M7.5  1 = mask RST 7.5
;    D5 x     don't care                 D1 M6.5  1 = mask RST 6.5
;    D4 R7.5  reset the RST 7.5 flip-flop D0 M5.5  1 = mask RST 5.5
;  RIM returns: D7 SID, D6-D4 pending 7.5/6.5/5.5, D3 IE, D2-D0 masks.
; =============================================================================

WDCNT     EQU 1800H        ; watchdog counter, 10 ms units
GOODCNT   EQU 1801H        ; consecutive good 10 ms periods while locked
STATE     EQU 1802H        ; 0 = armed (relay on), 1 = locked (relay off)
STACKTOP  EQU 2000H

RELOAD    EQU 50           ; 50 x 10 ms = 500 ms without a heartbeat
UNLOCK_N  EQU 101          ; SID is sampled at the END of each 10 ms period, so the
                           ; first good period may have started before the release:
                           ; 1 partial + 100 full periods guarantee >= 1 s

; SIM words
SIM_MASKS EQU 1BH          ; 0001 1011: R7.5=1, MSE=1, M7.5=0, M6.5=1, M5.5=1
SIM_SODON EQU 0C0H         ; 1100 0000: SDE=1, SOD=1 (MSE=0: masks untouched)
SIM_INIT  EQU SIM_MASKS | SIM_SODON   ; DBh: both in one SIM, see START
SIM_SODOFF EQU 40H         ; 0100 0000: SDE=1, SOD=0 (MSE=0: masks untouched)

; Delay calibration (3 MHz, see DELAY10)
OUTER     EQU 11
INNER     EQU 193

; ----------------------------------------------------------------------------
; Restart vectors
; ----------------------------------------------------------------------------
          ORG 0000H
          JMP START          ; RESET IN
          ORG 0024H
          JMP TRAP_ISR       ; TRAP (non-maskable)
          ORG 002CH
          JMP SPURIOUS       ; RST 5.5 (masked, not wired)
          ORG 0034H
          JMP SPURIOUS       ; RST 6.5 (masked, not wired)
          ORG 003CH
          JMP RST75_ISR      ; RST 7.5: 8086 heartbeat

; ----------------------------------------------------------------------------
; Start-up
; ----------------------------------------------------------------------------
          ORG 0040H
START:    LXI SP, STACKTOP   ; stack grows down from 1FFFh
          MVI A, RELOAD
          STA WDCNT          ; first 500 ms window for the 8086 to boot
          XRA A
          STA GOODCNT
          STA STATE
          ; One SIM can do both jobs because its fields are independent:
          ;   1Bh (MSE=1, R7.5=1, unmask 7.5 only)  OR  C0h (SDE=1, SOD=1)
          ; = DBh. With two separate SIMs, C0h has MSE = 0, so the second SIM
          ; would leave the masks of the first one untouched.
          MVI A, SIM_INIT
          SIM                ; RST 7.5 unmasked + flip-flop cleared, relay ON
          EI

; ----------------------------------------------------------------------------
; ARMED loop: exactly 30000 T-states = 10.000 ms per pass
;   48 T here + 29952 T in CALL DELAY10 (incl. CALL and RET)
; ----------------------------------------------------------------------------
ARMED:    CALL DELAY10       ; 18 + 29934 (body + RET)
          LXI H, WDCNT       ; 10
          MOV A, M           ;  7
          ORA A              ;  4  Z = 1 if the counter has run out
          JZ EXPIRED         ;  7  (not taken)
          DCR M              ; 10  one instruction: RST 7.5 cannot split it
          JMP ARMED          ; 10

; ----------------------------------------------------------------------------
; Counter expired or TRAP: drop the relay and lock
; ----------------------------------------------------------------------------
EXPIRED:
TRIP:     DI
          MVI A, SIM_SODOFF
          SIM                ; SOD = 0: master relay de-energised
          LXI SP, STACKTOP   ; discard the interrupted context
          MVI A, 1
          STA STATE
          XRA A
          STA GOODCNT
          EI                 ; keep listening for heartbeats

; ----------------------------------------------------------------------------
; LOCKED loop (~10 ms per pass): count good periods, unlock after 1 s
; ----------------------------------------------------------------------------
LOCK:     CALL DELAY10
          RIM                ; A7 = SID = E-stop line
          ANI 80H
          JNZ LK_CLR         ; E-stop still pressed: start over
          LXI H, WDCNT
          MOV A, M
          ORA A
          JZ LK_CLR          ; no heartbeat in the last 500 ms: start over
          DCR M              ; age the last heartbeat
          LXI H, GOODCNT
          INR M
          MOV A, M
          CPI UNLOCK_N       ; CY = 1 while GOODCNT < UNLOCK_N
          JC LOCK
          XRA A              ; >= 1 s of heartbeats, E-stop released: unlock
          STA STATE
          STA GOODCNT
          MVI A, SIM_SODON
          SIM                ; SOD = 1: master relay energised again
          JMP ARMED
LK_CLR:   XRA A
          STA GOODCNT
          JMP LOCK

; ----------------------------------------------------------------------------
; TRAP_ISR - E-stop. Clear SOD first, then lock (never returns).
; ----------------------------------------------------------------------------
TRAP_ISR: MVI A, SIM_SODOFF
          SIM
          JMP TRIP

; ----------------------------------------------------------------------------
; RST75_ISR - heartbeat edge: reload the counter (50 x 10 ms)
; ----------------------------------------------------------------------------
RST75_ISR:
          PUSH PSW
          MVI A, RELOAD
          STA WDCNT
          POP PSW
          EI                 ; takes effect after RET
          RET

SPURIOUS: EI
          RET

; ----------------------------------------------------------------------------
; DELAY10 - calibrated delay. Total incl. CALL and RET:
;   CALL 18 + MVI B 7 + OUTER*(14*INNER + 18) - 3 + RET 10
;   = 32 + 11 * (14*193 + 18) = 32 + 11 * 2720 = 29952 T-states
;   (inner loop: DCR C 4 + JNZ 10 taken / 7 not taken)
; ----------------------------------------------------------------------------
DELAY10:  MVI B, OUTER       ;  7
DL1:      MVI C, INNER       ;  7
DL2:      DCR C              ;  4
          JNZ DL2            ; 10 / 7
          DCR B              ;  4
          JNZ DL1            ; 10 / 7
          RET                ; 10
          END
