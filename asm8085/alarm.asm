; =============================================================================
;  alarm.asm  -  8085 alarm checker for the bedside monitor
;
;  Assemble:  python -m tools.asm8085 asm8085/alarm.asm -o build/alarm.bin
;
;  The 8086 works out the vital signs. Its output bytes are copied into this
;  processor's memory at 2000h (a shared "mailbox" RAM). Once per second the
;  8085 is started at 0000h and runs until HLT. It checks every vital against
;  two sets of limits and writes the result back at 2010h:
;
;    ALEVEL  0 = all normal, 1 = WARNING (yellow), 2 = CRITICAL (red)
;    ABITS   which vitals are out of range:
;              bit 0 heart rate     bit 1 blood pressure   bit 2 SpO2
;              bit 3 respiration    bit 4 ECG rhythm
;    ACOUNT  how many checks in a row have been CRITICAL (stops at 255)
;
;  Limits (adult)              WARNING            CRITICAL
;    heart rate  (beats/min)   < 50 or > 120      < 40 or > 150
;    systolic BP (mmHg)        < 90 or > 160      < 80 or > 200
;    SpO2        (%)           < 92               < 85
;    respiration (/min)        < 10 or > 25       <  6 or >  35
;    rhythm                    irregular          asystole (flat line)
;
;  Register use:  B = alarm bits so far, C = alarm level so far,
;                 D = bit of the vital being checked
;  "A < N"  test:  CPI N    -> carry set     (JC)
;  "A > N"  test:  CPI N+1  -> carry clear   (JNC)
; =============================================================================

; ---- mailbox written from the 8086 outputs
HR        EQU 2000H
SYS       EQU 2001H
DIA       EQU 2002H
MAP       EQU 2003H
SPO2      EQU 2004H
RR        EQU 2005H
RHYTHM    EQU 2006H

; ---- results
ALEVEL    EQU 2010H
ABITS     EQU 2011H
ACOUNT    EQU 2012H

BIT_HR    EQU 01H
BIT_BP    EQU 02H
BIT_SPO2  EQU 04H
BIT_RR    EQU 08H
BIT_RHY   EQU 10H

RHY_IRREG EQU 3
RHY_ASYS  EQU 4

          ORG 0000H
START:    LXI SP, 3000H      ; stack below 3000h
          MVI B, 00H         ; no alarm bits yet
          MVI C, 00H         ; level 0 = normal

; ---------------------------------------------------------------- heart rate
          MVI D, BIT_HR
          LDA HR
          CPI 40
          JC HR_CRIT         ; HR < 40
          CPI 151
          JNC HR_CRIT        ; HR > 150
          CPI 50
          JC HR_WARN         ; HR < 50
          CPI 121
          JNC HR_WARN        ; HR > 120
          JMP CHK_BP
HR_CRIT:  CALL CRITICAL
          JMP CHK_BP
HR_WARN:  CALL WARNING

; ---------------------------------------------------------- blood pressure
CHK_BP:   MVI D, BIT_BP
          LDA SYS
          CPI 80
          JC BP_CRIT         ; SYS < 80
          CPI 201
          JNC BP_CRIT        ; SYS > 200
          CPI 90
          JC BP_WARN         ; SYS < 90
          CPI 161
          JNC BP_WARN        ; SYS > 160
          JMP CHK_SPO2
BP_CRIT:  CALL CRITICAL
          JMP CHK_SPO2
BP_WARN:  CALL WARNING

; -------------------------------------------------------------------- SpO2
CHK_SPO2: MVI D, BIT_SPO2
          LDA SPO2
          CPI 85
          JC SP_CRIT         ; SpO2 < 85
          CPI 92
          JC SP_WARN         ; SpO2 < 92
          JMP CHK_RR
SP_CRIT:  CALL CRITICAL
          JMP CHK_RR
SP_WARN:  CALL WARNING

; ------------------------------------------------------------- respiration
CHK_RR:   MVI D, BIT_RR
          LDA RR
          CPI 6
          JC RR_CRIT         ; RR < 6
          CPI 36
          JNC RR_CRIT        ; RR > 35
          CPI 10
          JC RR_WARN         ; RR < 10
          CPI 26
          JNC RR_WARN        ; RR > 25
          JMP CHK_RHY
RR_CRIT:  CALL CRITICAL
          JMP CHK_RHY
RR_WARN:  CALL WARNING

; ------------------------------------------------------------------ rhythm
CHK_RHY:  MVI D, BIT_RHY
          LDA RHYTHM
          CPI RHY_ASYS
          JZ RH_CRIT         ; flat line
          CPI RHY_IRREG
          JZ RH_WARN         ; irregular
          JMP RESULT
RH_CRIT:  CALL CRITICAL
          JMP RESULT
RH_WARN:  CALL WARNING

; ------------------------------------------------------------------ result
RESULT:   MOV A, B
          STA ABITS
          MOV A, C
          STA ALEVEL
          LDA ACOUNT         ; count critical checks in a row
          MOV E, A
          MOV A, C
          CPI 2
          JZ COUNT_UP
          MVI E, 00H         ; not critical: start again from 0
          JMP SAVE_CNT
COUNT_UP: MOV A, E
          CPI 0FFH
          JZ SAVE_CNT        ; already 255: stay there
          INR E
SAVE_CNT: MOV A, E
          STA ACOUNT
          HLT                ; done until the next second

; ----------------------------------------------------------------------------
; WARNING  - add bit D to B; raise level C to 1 if it is still 0
; CRITICAL - add bit D to B; level C = 2
; ----------------------------------------------------------------------------
WARNING:  MOV A, B
          ORA D
          MOV B, A
          MOV A, C
          CPI 1
          RNC                ; level already 1 or 2: keep it
          MVI C, 1
          RET

CRITICAL: MOV A, B
          ORA D
          MOV B, A
          MVI C, 2
          RET
          END
