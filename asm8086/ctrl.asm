; =============================================================================
;  ctrl.asm  -  8086 main controller (milestone M2: 8255s, ADC, display path)
; =============================================================================
        bits 16
        cpu 8086                    ; NASM rejects any post-8086 instruction
        org 0
        [map symbols build/ctrl.map]

; ----------------------------------------------------------------------------
; Port map (8-bit chips on the low data byte -> even addresses only)
; ----------------------------------------------------------------------------
PPIA_PA     equ 80h                 ; 8255-A port A  (in)  ADC0809 data
PPIA_PB     equ 82h                 ; 8255-A port B  (out) actuators + lamps
PPIA_PC     equ 84h                 ; 8255-A port C  PC0-3 out, PC4-7 in
PPIA_CTRL   equ 86h
PPIB_PA     equ 0A0h                ; 8255-B port A  hundreds digit
PPIB_PB     equ 0A2h                ; 8255-B port B  tens digit
PPIB_PC     equ 0A4h                ; 8255-B port C  units digit
PPIB_CTRL   equ 0A6h
DAC_INLET   equ 90h                 ; inlet valve DAC latch
DAC_OUTLET  equ 92h                 ; outlet valve DAC latch

PIC_CMD     equ 20h                 ; 8259 A0 = 0
PIC_DATA    equ 22h                 ; 8259 A0 = 1
PIT_C0      equ 40h                 ; 8254 counter 0
PIT_C1      equ 42h
PIT_C2      equ 44h
PIT_CTRL    equ 46h

ICW1        equ 13h                 ; 0001 0011: edge-triggered, single, ICW4 needed
ICW2        equ 50h                 ; vector base: IR0..IR7 -> types 50h..57h
ICW4        equ 01h                 ; 8086/88 mode, normal (non-auto) EOI
OCW1_MASK   equ 0E0h                ; 1110 0000: IR0-IR4 unmasked
OCW2_EOI    equ 20h                 ; non-specific EOI
PIT_CW0     equ 34h                 ; 00 11 010 0: counter 0, LSB then MSB, mode 2, binary
PIT_COUNT   equ 10000               ; 2710h: 100 kHz / 10000 = 10 Hz (100 ms)

PPIA_CW     equ 98h                ; 1 00 1 1 0 0 0: mode 0, PA in, PCU in, PB out, PCL out
PPIB_CW     equ 80h                 ; 1 00 0 0 0 0 0: mode 0, all ports output
BSR_SOC_SET equ 07h                 ; BSR: 0 xxx 011 1 -> set PC3   (ALE+SOC high)
BSR_SOC_RST equ 06h                 ; BSR: 0 xxx 011 0 -> reset PC3 (ALE+SOC low)

; Port B bits
PB_PUMP     equ 01h
PB_HEATER   equ 02h
PB_COOL     equ 04h
PB_ALARM    equ 08h
PB_RELIEF   equ 10h
PB_READY    equ 20h
PB_FAULT    equ 40h
PB_HBEAT    equ 80h

; Port C input bits
PC_EOC      equ 10h

; ADC channels
CH_TEMP     equ 0
CH_PRES     equ 1
CH_LEVEL    equ 2
CH_FLOW     equ 3
N_CHANNELS  equ 4
EOC_TIMEOUT equ 1000                ; polls (~4 instructions each) before giving up
POLL_DELAY  equ 1000                ; main-loop poll interval (LOOP iterations)

; Operating modes
MODE_IDLE   equ 0
MODE_RUN    equ 1
MODE_TRIPPED equ 2
MODE_ESTOP  equ 3

; ----------------------------------------------------------------------------
; RAM state block at DS:0200h (the GUI reads it; control flows through ports)
; ----------------------------------------------------------------------------
STATE_BASE  equ 0200h
MODE        equ STATE_BASE+00h      ; db  0 IDLE, 1 RUN, 2 TRIPPED, 3 ESTOP
RAW         equ STATE_BASE+01h      ; db x4 raw ADC counts: temp, pres, level, flow
RAW_TEMP    equ RAW+CH_TEMP
RAW_PRES    equ RAW+CH_PRES
RAW_LEVEL   equ RAW+CH_LEVEL
RAW_FLOW    equ RAW+CH_FLOW
OUT_IMG     equ STATE_BASE+05h      ; db  last value written to 8255-A PB
DAC_IN      equ STATE_BASE+06h      ; db  last inlet DAC value
DAC_OUT     equ STATE_BASE+07h      ; db  last outlet DAC value
FAULT       equ STATE_BASE+08h      ; db  code of the latched fault (0 = none)
WARN        equ STATE_BASE+09h      ; db  software warning bits
TICKS       equ STATE_BASE+0Ah      ; dw  100 ms ticks counted by the IRQ4 ISR
SAMPLE_DUE  equ STATE_BASE+0Ch      ; db  set by the IRQ4 ISR, cleared by main loop
TEMP_C      equ STATE_BASE+0Dh      ; db  temperature in degC (display value)
DISP        equ STATE_BASE+0Eh      ; db x3 segment patterns: hundreds, tens, units
CTL_IMG     equ STATE_BASE+11h      ; db  PB bits requested by the control laws
CMD_IN      equ STATE_BASE+12h      ; db  inlet command from the P controller
FORCE_ON    equ STATE_BASE+13h      ; db  PB bits latched ON by safety ISRs
FORCE_OFF   equ STATE_BASE+14h      ; db  PB bits latched OFF by safety ISRs
DAC_FORCE   equ STATE_BASE+15h      ; db  bit0 inlet forced, bit1 outlet forced
INLET_FVAL  equ STATE_BASE+16h      ; db  forced inlet value
OUTLET_FVAL equ STATE_BASE+17h      ; db  forced outlet value
SENSOR_FLT  equ STATE_BASE+18h      ; db  bit n = EOC timeout on channel n
HB          equ STATE_BASE+19h      ; db  heartbeat level (00h / 80h)
NMI_SEQ     equ STATE_BASE+1Ah      ; db  incremented by every NMI
BTN_PREV    equ STATE_BASE+1Bh      ; db  previous button levels (edge detect)
LOG_HEAD    equ STATE_BASE+1Ch      ; db  next ring-buffer slot (0..31)
LOG_COUNT   equ STATE_BASE+1Eh      ; dw  total events ever logged
LIVE_LEN    equ 20h                 ; live block = 0200h..021Fh
LOG_BUF     equ STATE_BASE+20h      ; 32 x {code, mode, tick lo, tick hi}
LOG_ENTRIES equ 32
SNAPSHOT    equ STATE_BASE+0A0h     ; REP MOVSB copy of the 32-byte live block
STATE_LEN   equ 0C0h                ; 0200h..02BFh cleared at start-up

; ============================================================================
; Reset entry. The first 512 bytes hold the entry jump and constant tables;
; the state block lives at 0200h-02FFh; code continues at 0300h.
; ============================================================================
RESET_ENTRY:
        jmp START

; 7-segment patterns, common cathode, bit0 = a ... bit6 = g
;               0    1    2    3    4    5    6    7    8    9
SEG7_TABLE: db 3Fh, 06h, 5Bh, 4Fh, 66h, 6Dh, 7Dh, 07h, 7Fh, 6Fh

; Interrupt vectors installed by INIT_IVT: {type, handler offset}
IVT_TABLE:
        db 02h
        dw NMI_ISR                  ; NMI: E-stop
        db 54h
        dw TIMER_ISR                ; IRQ4: 8254 OUT0 tick
IVT_COUNT equ ($-IVT_TABLE)/3

        times STATE_BASE-($-$$) db 0
STATE_AREA:
        times 0300h-($-$$) db 0     ; reserved for the RAM state block

; ============================================================================
; Main program
; ============================================================================
START:
        cli                         ; no interrupts until the IVT and PIC are ready
        mov ax, cs                  ; register addressing
        mov ds, ax
        mov es, ax
        mov ax, 9000h               ; immediate addressing
        mov ss, ax
        mov sp, 0FFFEh
        call CLEAR_RAM
        call INIT_IVT
        call INIT_8255A
        call INIT_8255B
        call INIT_8259
        call INIT_8254
        sti                         ; from here on IRQ4 ticks arrive every 100 ms

MAIN_LOOP:
        xor al, al
        xchg al, [SAMPLE_DUE]       ; atomic test-and-clear: an IRQ4 cannot slip
        or al, al                   ; in between reading and clearing the flag
        jz .wait
        call READ_ALL_SENSORS
        call UPDATE_DISPLAY
        call TOGGLE_HEARTBEAT       ; heartbeat only from the main loop
        call SNAPSHOT_STATE
.wait:
        mov cx, POLL_DELAY          ; poll interval / button debounce
.dly:   loop .dly
        jmp MAIN_LOOP

; ----------------------------------------------------------------------------
; INIT_IVT - fill the interrupt vector table at 0000:0000 from IVT_TABLE
;   in : -      out: IVT[type] = CS:handler for every table entry
;   clobbers: AX, BX, CX, SI
; ----------------------------------------------------------------------------
INIT_IVT:
        push es
        xor ax, ax
        mov es, ax                  ; ES -> segment 0000h (the IVT)
        mov si, IVT_TABLE
        mov cx, IVT_COUNT
.next:
        mov bl, [si]                ; register indirect: vector type
        xor bh, bh
        shl bx, 1                   ; 8086 shifts by 1 or by CL only,
        shl bx, 1                   ; so two shifts give BX = type * 4
        mov ax, [si+1]              ; indexed: handler offset
        mov [es:bx], ax             ; IVT word 0 = IP
        mov [es:bx+2], cs           ; based: IVT word 1 = CS
        add si, 3
        loop .next
        pop es
        ret

; ----------------------------------------------------------------------------
; INIT_8259 - ICW1, ICW2, (no ICW3: single), ICW4, then OCW1 mask
;   in : -      out: PIC ready, IR0-IR4 enabled      clobbers: AL
; ----------------------------------------------------------------------------
INIT_8259:
        mov al, ICW1
        out PIC_CMD, al             ; ICW1 -> A0 = 0
        mov al, ICW2
        out PIC_DATA, al            ; ICW2 -> A0 = 1 (type base 50h)
        mov al, ICW4
        out PIC_DATA, al            ; ICW4 -> A0 = 1 (8086 mode, normal EOI)
        mov al, OCW1_MASK
        out PIC_DATA, al            ; OCW1 -> IMR
        ret

; ----------------------------------------------------------------------------
; INIT_8254 - counter 0, mode 2, count 10000: OUT0 pulses every 100 ms
;   in : -      out: timer running           clobbers: AX
; ----------------------------------------------------------------------------
INIT_8254:
        mov al, PIT_CW0
        out PIT_CTRL, al
        mov ax, PIT_COUNT
        out PIT_C0, al              ; LSB first
        mov al, ah
        out PIT_C0, al              ; then MSB
        ret

; ----------------------------------------------------------------------------
; TOGGLE_HEARTBEAT - flip PB7 once per processed tick (main loop only, so a
; hung main loop stops the heartbeat even though IRQ4 keeps firing)
;   in : HB, OUT_IMG     out: PB written      clobbers: AL
; ----------------------------------------------------------------------------
TOGGLE_HEARTBEAT:
        xor byte [HB], PB_HBEAT
        cli
        mov al, [OUT_IMG]
        and al, ~PB_HBEAT & 0FFh
        or al, [HB]
        mov [OUT_IMG], al
        out PPIA_PB, al
        sti
        ret

; ----------------------------------------------------------------------------
; SNAPSHOT_STATE - copy the 32-byte live block to SNAPSHOT with REP MOVSB
;   (interrupts off so the copy is consistent: REP MOVSB is interruptible)
;   in : -      out: SNAPSHOT = live block      clobbers: CX, SI, DI
; ----------------------------------------------------------------------------
SNAPSHOT_STATE:
        mov si, STATE_BASE          ; DS:SI source
        mov di, SNAPSHOT            ; ES:DI destination
        mov cx, LIVE_LEN
        cld
        cli
        rep movsb
        sti
        ret

; ============================================================================
; Interrupt service routines
; ============================================================================

; ----------------------------------------------------------------------------
; TIMER_ISR - type 54h (IRQ4, 8254 OUT0), lowest priority. A few instructions.
;   CS: overrides make it independent of the interrupted code's DS.
;   in : -      out: SAMPLE_DUE = 1, TICKS++, EOI      clobbers: none
; ----------------------------------------------------------------------------
TIMER_ISR:
        push ax
        mov byte [cs:SAMPLE_DUE], 1
        inc word [cs:TICKS]
        mov al, OCW2_EOI
        out PIC_CMD, al
        pop ax
        iret

; ----------------------------------------------------------------------------
; NMI_ISR - type 2, E-stop. Not routed through the 8259: no EOI.
;   in : -      out: MODE = ESTOP, outputs off, alarm on    clobbers: none
; ----------------------------------------------------------------------------
NMI_ISR:
        push ax
        push ds
        mov ax, cs
        mov ds, ax
        mov byte [MODE], MODE_ESTOP
        inc byte [NMI_SEQ]
        in al, PPIA_PB              ; read back the PB output latch
        and al, PB_HBEAT            ; keep only the heartbeat level
        or al, PB_ALARM
        out PPIA_PB, al             ; pump, heater, cooling, relief off
        mov [OUT_IMG], al
        xor al, al
        out DAC_INLET, al
        out DAC_OUTLET, al
        mov [DAC_IN], al
        mov [DAC_OUT], al
        pop ds
        pop ax
        iret

; ----------------------------------------------------------------------------
; CLEAR_RAM - zero the state block with REP STOSB
;   in : DS = ES = data segment
;   out: STATE_BASE .. STATE_BASE+STATE_LEN-1 = 0
;   clobbers: AX, CX, DI
; ----------------------------------------------------------------------------
CLEAR_RAM:
        mov di, STATE_BASE
        mov cx, STATE_LEN
        xor al, al
        cld                         ; DI increments
        rep stosb                   ; ES:[DI++] <- AL, CX times
        ret

; ----------------------------------------------------------------------------
; INIT_8255A - mode 0: PA in (ADC data), PB out, PC upper in, PC lower out
;   in : -      out: PB = 0 (all actuators off), PC lower = 0
;   clobbers: AL
; ----------------------------------------------------------------------------
INIT_8255A:
        mov al, PPIA_CW
        out PPIA_CTRL, al
        xor al, al
        out PPIA_PB, al
        out PPIA_PC, al             ; ADC channel 0, ALE/SOC low
        ret

; ----------------------------------------------------------------------------
; INIT_8255B - mode 0, all outputs (3 x 7-segment digits), display blank
;   in : -      out: PA = PB = PC = 0
;   clobbers: AL
; ----------------------------------------------------------------------------
INIT_8255B:
        mov al, PPIB_CW
        out PPIB_CTRL, al
        xor al, al
        out PPIB_PA, al
        out PPIB_PB, al
        out PPIB_PC, al
        ret

; ----------------------------------------------------------------------------
; READ_ADC - one ADC0809 conversion
;   in : AL = channel (0..7)
;   out: AL = counts (0..255); on EOC timeout AL = FFh and the channel's bit
;        is set in SENSOR_FLT (cleared again by a later good conversion)
;   clobbers: AH (all other registers preserved)
;
;   PC0-PC2 = ADD A,B,C. PC3 = ALE+SOC, pulsed with BSR control words so the
;   other port C bits are never disturbed.
; ----------------------------------------------------------------------------
READ_ADC:
        push bx
        push cx
        and al, 07h
        mov bl, al                  ; BL = channel
        out PPIA_PC, al             ; channel select on PC0-2, PC3 = 0
        mov al, BSR_SOC_SET
        out PPIA_CTRL, al           ; PC3 = 1: ALE latches channel, SOC resets SAR
        mov al, BSR_SOC_RST
        out PPIA_CTRL, al           ; PC3 = 0: falling SOC edge starts conversion
        mov cx, EOC_TIMEOUT
.wait_low:                          ; EOC must first drop (conversion running)
        in al, PPIA_PC
        test al, PC_EOC
        jz .wait_high
        loop .wait_low
        jmp .timeout
.wait_high:                         ; then rise again (result latched)
        in al, PPIA_PC
        test al, PC_EOC
        jnz .done
        loop .wait_high
.timeout:
        mov cl, bl
        mov al, 1
        shl al, cl                  ; AL = 1 << channel (shift count in CL: 8086 form)
        or [SENSOR_FLT], al         ; direct addressing
        mov al, 0FFh
        jmp .out
.done:
        mov cl, bl
        mov al, 1
        shl al, cl
        not al
        and [SENSOR_FLT], al        ; good conversion clears this channel's flag
        in al, PPIA_PA              ; OE tied high: data valid while EOC = 1
.out:
        pop cx
        pop bx
        ret

; ----------------------------------------------------------------------------
; READ_ALL_SENSORS - convert channels 0..3 into RAW[0..3]
;   in : -      out: RAW[] updated
;   clobbers: AX, SI
; ----------------------------------------------------------------------------
READ_ALL_SENSORS:
        xor si, si
.next:
        mov ax, si                  ; AL = channel
        call READ_ADC
        mov [RAW+si], al            ; indexed addressing: RAW + SI
        inc si
        cmp si, N_CHANNELS
        jb .next
        ret

; ----------------------------------------------------------------------------
; UPDATE_DISPLAY - show the temperature in degC on 3 x 7-segment digits
;   degC = counts * 150 / 255 (MUL then DIV, integer)
;   digits: DIV by 10 -> units; AAM on the quotient -> hundreds, tens
;   patterns: XLAT through SEG7_TABLE; leading zeros are blanked
;   in : RAW_TEMP     out: TEMP_C, DISP[0..2], 8255-B ports
;   clobbers: AX, BX, CX, DX
; ----------------------------------------------------------------------------
UPDATE_DISPLAY:
        mov al, [RAW_TEMP]
        mov bl, 150
        mul bl                      ; AX = counts * 150 (<= 38250)
        xor dx, dx
        mov bx, 255
        div bx                      ; AX = degC (0..150), DX = remainder
        mov [TEMP_C], al
        mov bl, 10
        div bl                      ; AL = degC / 10, AH = units
        mov ch, ah                  ; CH = units
        aam                         ; AH = AL / 10 = hundreds, AL = AL mod 10 = tens
        mov dx, ax                  ; DH = hundreds, DL = tens
        mov bx, SEG7_TABLE          ; BX -> table for XLAT
        mov al, dh
        xlatb                       ; AL = [BX + AL]
        cmp dh, 0
        jne .h_ok
        xor al, al                  ; blank a leading-zero hundreds digit
.h_ok:
        mov [DISP], al
        out PPIB_PA, al
        mov al, dl
        xlatb
        or dh, dh
        jnz .t_ok                   ; tens is significant after a hundreds digit
        or dl, dl
        jnz .t_ok
        xor al, al                  ; blank tens when hundreds and tens are both 0
.t_ok:
        mov [DISP+1], al
        out PPIB_PB, al
        mov al, ch
        xlatb
        mov [DISP+2], al
        out PPIB_PC, al
        ret
