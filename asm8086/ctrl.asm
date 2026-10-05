; =============================================================================
;  ctrl.asm  -  8086 main controller for the heated chemical mixing tank
;
;  Assemble:  nasm -f bin -o build/ctrl.bin asm8086/ctrl.asm
;  Loaded at 1000:0000 (CS = DS = ES = 1000h), stack 9000:FFFE.
;
;  Every control, conversion, display-encoding and safety decision of the
;  plant is made here. The Python side only simulates the hardware.
;
;  Addressing modes used (look for the tags in the comments):
;    immediate          mov ax, 9000h
;    register           mov ds, ax
;    direct             or [SENSOR_FLT], al
;    register indirect  mov bl, [si]
;    based              mov ax, [bp+4]  /  mov [es:bx+2], cs
;    indexed            mov [RAW+si], al
;    based-indexed      mov [bx+si], al  (event logger)
; =============================================================================
        bits 16
        cpu 8086                    ; NASM rejects any post-8086 instruction
        org 0
        [map symbols build/ctrl.map]

; ----------------------------------------------------------------------------
; Port map (8-bit chips on the low data byte -> even addresses only)
; ----------------------------------------------------------------------------
PIC_CMD     equ 20h                 ; 8259 A0 = 0
PIC_DATA    equ 22h                 ; 8259 A0 = 1
PIT_C0      equ 40h                 ; 8254 counter 0
PIT_C1      equ 42h
PIT_C2      equ 44h
PIT_CTRL    equ 46h
PPIA_PA     equ 80h                 ; 8255-A port A  (in)  ADC0809 data
PPIA_PB     equ 82h                 ; 8255-A port B  (out) actuators + lamps
PPIA_PC     equ 84h                 ; 8255-A port C  PC0-3 out, PC4-7 in
PPIA_CTRL   equ 86h
DAC_INLET   equ 90h                 ; inlet valve DAC latch  (00h closed .. FFh open)
DAC_OUTLET  equ 92h                 ; outlet valve DAC latch
PPIB_PA     equ 0A0h                ; 8255-B port A  hundreds digit
PPIB_PB     equ 0A2h                ; 8255-B port B  tens digit
PPIB_PC     equ 0A4h                ; 8255-B port C  units digit
PPIB_CTRL   equ 0A6h
STATUS_PORT equ 0B0h                ; 74LS244: comparator / relay / E-stop levels

; ----------------------------------------------------------------------------
; Programming words
; ----------------------------------------------------------------------------
ICW1        equ 13h                 ; 0001 0011: edge-triggered, single, ICW4 needed
ICW2        equ 50h                 ; vector base: IR0..IR7 -> types 50h..57h
ICW4        equ 01h                 ; 8086/88 mode, normal (non-auto) EOI
OCW1_MASK   equ 0E0h                ; 1110 0000: IR0-IR4 unmasked
OCW2_EOI    equ 20h                 ; non-specific EOI
PIT_CW0     equ 34h                 ; 00 11 010 0: counter 0, LSB then MSB, mode 2, binary
PIT_COUNT   equ 10000               ; 2710h: 100 kHz / 10000 = 10 Hz (100 ms)
PPIA_CW     equ 98h                 ; 1 00 1 1 0 0 0: mode 0, PA in, PCU in, PB out, PCL out
PPIB_CW     equ 80h                 ; 1 00 0 0 0 0 0: mode 0, all ports output
BSR_SOC_SET equ 07h                 ; BSR: 0 xxx 011 1 -> set PC3   (ALE+SOC high)
BSR_SOC_RST equ 06h                 ; BSR: 0 xxx 011 0 -> reset PC3 (ALE+SOC low)

; Port B bits (actuators and lamps)
PB_PUMP     equ 01h
PB_HEATER   equ 02h
PB_COOL     equ 04h
PB_ALARM    equ 08h
PB_RELIEF   equ 10h
PB_READY    equ 20h
PB_FAULT    equ 40h
PB_HBEAT    equ 80h                 ; heartbeat to 8085 RST 7.5

; Port C bits
PC_EOC      equ 10h                 ; PC4 in : ADC end of conversion
BTN_START   equ 20h                 ; PC5 in : START (momentary, active high)
BTN_STOP    equ 40h                 ; PC6 in : STOP
BTN_RESET   equ 80h                 ; PC7 in : RESET
BTN_MASK    equ 0E0h

; Status buffer bits
ST_OVP      equ 01h                 ; overpressure comparator
ST_OVT      equ 02h                 ; overtemperature comparator
ST_HHL      equ 04h                 ; high-high level comparator
ST_SOPEN    equ 08h                 ; sensor open-circuit detector
ST_RELAY    equ 40h                 ; master relay energised (8085 SOD)
ST_ESTOP    equ 80h                 ; E-stop pressed
ST_BLOCKING equ ST_OVP|ST_OVT|ST_HHL|ST_SOPEN|ST_ESTOP

; ----------------------------------------------------------------------------
; Sensor scaling, counts = round(value / full_scale * 255). Integer only.
; ----------------------------------------------------------------------------
CH_TEMP     equ 0                   ; 0-150 degC
CH_PRES     equ 1                   ; 0-10 bar
CH_LEVEL    equ 2                   ; 0-100 %
CH_FLOW     equ 3                   ; 0-50 L/min
N_CHANNELS  equ 4

TEMP_SP     equ 119                 ; 70 degC set point
HEAT_ON_BELOW  equ 116              ; heater on  below 116 counts (68.2 degC)
HEAT_OFF_ABOVE equ 122              ; heater off above 122 counts (71.8 degC)
TEMP_WARN   equ 153                 ;  90 degC software warning
TEMP_TRIP   equ 170                 ; 100 degC hardware comparator (documentation)
PRES_WARN   equ 128                 ; 5.0 bar software warning
PRES_TRIP   equ 153                 ; 6.0 bar hardware comparator (documentation)
LEVEL_SP    equ 153                 ; 60 % set point
LEVEL_LOW   equ 51                  ; 20 % low warning / pump cut-out
LEVEL_HIGH  equ 217                 ; 85 % high warning
LEVEL_TRIP  equ 242                 ; 95 % hardware comparator (documentation)
KP          equ 4                   ; inlet proportional gain
OUTLET_RUN  equ 60h                 ; outlet opening while running

EOC_TIMEOUT equ 1000                ; ADC polls (~4 instructions each) before giving up
POLL_DELAY  equ 1000                ; main-loop poll interval (LOOP iterations)

; Operating modes
MODE_IDLE   equ 0
MODE_RUN    equ 1
MODE_TRIPPED equ 2
MODE_ESTOP  equ 3

; Software warning bits (WARN)
W_TEMP      equ 01h
W_PRES      equ 02h
W_LLOW      equ 04h
W_LHIGH     equ 08h

; DAC_FORCE bits
DF_INLET    equ 01h
DF_OUTLET   equ 02h

; Event codes for the INT 60h logger (AL = code)
EV_BOOT         equ 01h
EV_START        equ 02h
EV_STOP         equ 03h
EV_RESET_OK     equ 04h
EV_RESET_REFUSED equ 05h
EV_TRIP_OVP     equ 10h
EV_TRIP_OVT     equ 11h
EV_TRIP_HHL     equ 12h
EV_SENSOR_OPEN  equ 13h
EV_ADC_TIMEOUT  equ 14h
EV_ESTOP        equ 20h
EV_DIVERR       equ 21h
EV_WARN_TEMP    equ 30h             ; +0 temp, +1 pressure, +2 level low, +3 level high

; ----------------------------------------------------------------------------
; RAM state block at DS:0200h. Layout:
;   0200 MODE        0201-0204 RAW[4]      0205 OUT_IMG   0206 DAC_IN
;   0207 DAC_OUT     0208 FAULT            0209 WARN      020A TICKS (word)
;   020C SAMPLE_DUE  020D TEMP_C           020E-0210 DISP[3]
;   0211 CTL_IMG     0212 CMD_IN           0213 FORCE_ON  0214 FORCE_OFF
;   0215 DAC_FORCE   0216 INLET_FVAL       0217 OUTLET_FVAL
;   0218 SENSOR_FLT  0219 HB               021A NMI_SEQ   021B BTN_PREV
;   021C LOG_HEAD    021E LOG_COUNT (word)
;   0220-029F LOG_BUF: 32 entries x {code, mode, tick lo, tick hi}
;   02A0-02BF SNAPSHOT: copy of the 32-byte live block 0200-021F
; The GUI may READ this block; all control flows through the I/O ports.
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
FAULT       equ STATE_BASE+08h      ; db  first-out fault code (0 = none)
WARN        equ STATE_BASE+09h      ; db  software warning bits
TICKS       equ STATE_BASE+0Ah      ; dw  100 ms ticks counted by the IRQ4 ISR
SAMPLE_DUE  equ STATE_BASE+0Ch      ; db  set by the IRQ4 ISR, cleared by main loop
TEMP_C      equ STATE_BASE+0Dh      ; db  temperature in degC (display value)
DISP        equ STATE_BASE+0Eh      ; db x3 segment patterns: hundreds, tens, units
CTL_IMG     equ STATE_BASE+11h      ; db  PB bits requested by the control laws
CMD_IN      equ STATE_BASE+12h      ; db  inlet command from the P controller
FORCE_ON    equ STATE_BASE+13h      ; db  PB bits latched ON by safety ISRs
FORCE_OFF   equ STATE_BASE+14h      ; db  PB bits latched OFF by safety ISRs
DAC_FORCE   equ STATE_BASE+15h      ; db  DF_INLET / DF_OUTLET latched by safety ISRs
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

; ----------------------------------------------------------------------------
; Macros
; ----------------------------------------------------------------------------
; SAVE_REGS r1, r2, ...   pushes left to right
; RESTORE_REGS r1, r2, ... pops right to left (pass the SAME list)
%macro SAVE_REGS 1-*
  %rep %0
        push %1
  %rotate 1
  %endrep
%endmacro

%macro RESTORE_REGS 1-*
  %rep %0
  %rotate -1
        pop %1
  %endrep
%endmacro

; CHECK_GT value_byte, limit  ->  CF = 1 if value > limit (unsigned)
; Expands to the stack-parameter call of CHECK_LIMIT. Clobbers AX, BX.
%macro CHECK_GT 2
        mov al, %1
        xor ah, ah                  ; AX = value
        mov bx, %2                  ; BX = limit
        push ax                     ; push value_reg   (no PUSH imm on an 8086)
        push bx                     ; push limit_reg
        call CHECK_LIMIT            ; callee removes both with RET 4
%endmacro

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
        db 00h
        dw DIVERR_ISR               ; type 0   divide error          IVT 0000h
        db 02h
        dw NMI_ISR                  ; type 2   NMI: E-stop           IVT 0008h
        db 50h
        dw OVP_ISR                  ; IRQ0     overpressure          IVT 0140h
        db 51h
        dw OVT_ISR                  ; IRQ1     overtemperature       IVT 0144h
        db 52h
        dw HHL_ISR                  ; IRQ2     high-high level       IVT 0148h
        db 53h
        dw SOPEN_ISR                ; IRQ3     sensor open circuit   IVT 014Ch
        db 54h
        dw TIMER_ISR                ; IRQ4     8254 OUT0 tick        IVT 0150h
        db 60h
        dw LOGGER_ISR               ; INT 60h  event logger          IVT 0180h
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
        mov al, EV_BOOT
        int 60h

MAIN_LOOP:
        call POLL_BUTTONS
        xor al, al
        xchg al, [SAMPLE_DUE]       ; atomic test-and-clear: an IRQ4 cannot slip
        or al, al                   ; in between reading and clearing the flag
        jz .wait
        call READ_ALL_SENSORS
        call SOFTWARE_CHECKS
        cmp byte [MODE], MODE_RUN
        jne .no_control
        call CONTROL_HEATER         ; control laws only run in RUN
        call CONTROL_LEVEL
        call CONTROL_PUMP
        jmp .outputs
.no_control:
        mov byte [CTL_IMG], 0
        mov byte [CMD_IN], 0
.outputs:
        call UPDATE_OUTPUTS
        call UPDATE_DISPLAY
        call TOGGLE_HEARTBEAT       ; heartbeat only from the main loop
        call SNAPSHOT_STATE
.wait:
        mov cx, POLL_DELAY          ; poll interval / button debounce
.dly:   loop .dly
        jmp MAIN_LOOP

; ============================================================================
; Initialisation
; ============================================================================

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

; ============================================================================
; Input
; ============================================================================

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
; POLL_BUTTONS - edge-detect START / STOP / RESET on PC5-PC7 (active high)
;   in : -      out: mode transitions, events logged
;   clobbers: AX, BX, CX
; ----------------------------------------------------------------------------
POLL_BUTTONS:
        in al, PPIA_PC
        and al, BTN_MASK
        mov ah, [BTN_PREV]
        mov [BTN_PREV], al
        not ah
        and al, ah                  ; AL = buttons that went 0 -> 1
        test al, BTN_STOP           ; STOP has priority over START
        jnz .stop
        test al, BTN_START
        jnz .start
        test al, BTN_RESET
        jnz .reset
        ret
.stop:
        mov ah, 1 << MODE_RUN       ; allowed from RUN only
        mov al, MODE_IDLE
        call SET_MODE
        jc .ret
        mov al, EV_STOP
        int 60h
        ret
.start:
        mov byte [CTL_IMG], 0       ; control laws start from all-off
        mov ah, 1 << MODE_IDLE      ; allowed from IDLE only
        mov al, MODE_RUN
        call SET_MODE
        jc .ret
        mov al, EV_START
        int 60h
        ret
.reset:
        call DO_RESET
.ret:
        ret

; ----------------------------------------------------------------------------
; SET_MODE - interrupt- and NMI-safe compare-and-set of MODE
;   in : AL = new mode, AH = bit mask of modes the change is allowed from
;   out: CF = 0 changed, CF = 1 refused        clobbers: none
;   CLI keeps the safety ISRs out; NMI cannot be masked, so NMI_SEQ is
;   sampled first and checked after the write: if an E-stop arrived in
;   between, ESTOP is restored.
; ----------------------------------------------------------------------------
SET_MODE:
        push bx
        push cx
        cli
        mov bh, [NMI_SEQ]
        mov cl, [MODE]
        mov bl, 1
        shl bl, cl                  ; BL = bit of the current mode
        test bl, ah
        jz .refused
        mov [MODE], al
        cmp bh, [NMI_SEQ]
        je .done
        mov byte [MODE], MODE_ESTOP ; an NMI slipped in: E-stop wins
.refused:
        sti
        stc
        jmp .out
.done:
        sti
        clc
.out:
        pop cx
        pop bx
        ret

; ----------------------------------------------------------------------------
; DO_RESET - leave TRIPPED / ESTOP only if every trip input is clear
;   in : -      out: MODE = IDLE and latches cleared, or "refused" logged
;   clobbers: AX
; ----------------------------------------------------------------------------
DO_RESET:
        cmp byte [MODE], MODE_RUN
        je .ret                     ; RESET is ignored while running
        in al, STATUS_PORT          ; live comparator and E-stop levels
        test al, ST_BLOCKING
        jnz .refuse
        test byte [SENSOR_FLT], 0FFh
        jnz .refuse                 ; ADC still timing out
        cli                         ; latches and mode change together
        mov ah, [NMI_SEQ]
        mov byte [FORCE_ON], 0
        mov byte [FORCE_OFF], 0
        mov byte [DAC_FORCE], 0
        mov byte [FAULT], 0
        mov byte [MODE], MODE_IDLE
        cmp ah, [NMI_SEQ]
        je .ok
        mov byte [MODE], MODE_ESTOP ; E-stop pressed during the reset
        sti
        jmp .refuse
.ok:
        sti
        mov al, EV_RESET_OK
        int 60h
        ret
.refuse:
        mov al, EV_RESET_REFUSED
        int 60h
.ret:
        ret

; ============================================================================
; Checks and control laws
; ============================================================================

; ----------------------------------------------------------------------------
; CHECK_LIMIT - unsigned compare with stack parameters
;   caller:  push value_reg ; push limit_reg ; call CHECK_LIMIT
;   out: CF = 1 if value > limit, else CF = 0
;   clobbers: none (flags only). Callee pops the parameters (RET 4).
;
;   Stack frame after PUSH BP / MOV BP, SP:
;
;         higher addresses
;        +----------------+
;        |     value      |  [bp+6]   pushed first by the caller
;        +----------------+
;        |     limit      |  [bp+4]   pushed second by the caller
;        +----------------+
;        |   return IP    |  [bp+2]   pushed by the near CALL
;        +----------------+
;        |    saved BP    |  [bp+0]   <- BP = SP after MOV BP, SP
;        +----------------+
;        |    saved AX    |  [bp-2]   <- SP
;        +----------------+
;         lower addresses
; ----------------------------------------------------------------------------
CHECK_LIMIT:
        push bp
        mov bp, sp
        push ax
        mov ax, [bp+4]              ; based addressing: limit
        cmp ax, [bp+6]              ; limit - value: borrow (CF=1) iff value > limit
        pop ax                      ; POP, POP and RET leave the flags intact
        pop bp
        ret 4                       ; return and discard the two parameters

; ----------------------------------------------------------------------------
; SOFTWARE_CHECKS - the software WARNING layer (hard trips are comparators)
;   in : RAW[]      out: WARN bits, warning events, ADC-timeout trip
;   clobbers: AX, BX, CX, DX
; ----------------------------------------------------------------------------
SOFTWARE_CHECKS:
        test byte [SENSOR_FLT], 0FFh
        jz .warnings
        mov ah, (1 << MODE_IDLE) | (1 << MODE_RUN)
        mov al, MODE_TRIPPED
        call SET_MODE               ; EOC timeout -> software trip
        jc .warnings
        cli
        or byte [FORCE_ON], PB_FAULT | PB_ALARM
        or byte [FORCE_OFF], PB_HEATER
        cmp byte [FAULT], 0
        jne .ff1
        mov byte [FAULT], EV_ADC_TIMEOUT
.ff1:   sti
        mov al, EV_ADC_TIMEOUT
        int 60h
.warnings:
        xor dl, dl                  ; DL collects this tick's warning bits
        CHECK_GT [RAW_TEMP], TEMP_WARN
        jnc .w1
        or dl, W_TEMP
.w1:    CHECK_GT [RAW_PRES], PRES_WARN
        jnc .w2
        or dl, W_PRES
.w2:    mov al, LEVEL_LOW           ; level < 51  <=>  51 > level
        xor ah, ah
        mov bl, [RAW_LEVEL]
        xor bh, bh
        push ax                     ; value = LEVEL_LOW
        push bx                     ; limit = level
        call CHECK_LIMIT
        jnc .w3
        or dl, W_LLOW
.w3:    CHECK_GT [RAW_LEVEL], LEVEL_HIGH
        jnc .w4
        or dl, W_LHIGH
.w4:
        mov al, dl
        mov ah, [WARN]
        mov [WARN], al
        not ah
        and al, ah                  ; AL = warnings raised this tick
        mov cl, 0
.edge:
        shr al, 1                   ; CF = next warning bit
        jnc .no_event
        push ax
        mov al, EV_WARN_TEMP
        add al, cl                  ; event code = 30h + bit number
        int 60h
        pop ax
.no_event:
        inc cl
        cmp cl, 4
        jb .edge
        ret

; ----------------------------------------------------------------------------
; CONTROL_HEATER - on/off with hysteresis around 70 degC, plus the software
; warning actions (cooling above 90 degC, heater inhibited above 5 bar)
;   in : RAW_TEMP, WARN     out: CTL_IMG heater/cooling bits
;   clobbers: AL
; ----------------------------------------------------------------------------
CONTROL_HEATER:
        mov al, [RAW_TEMP]
        cmp al, HEAT_ON_BELOW
        jb .on                      ; unsigned: counts < 116
        cmp al, HEAT_OFF_ABOVE
        ja .off                     ; counts > 122
        jmp .warn                   ; inside the band: keep the last state
.on:    or byte [CTL_IMG], PB_HEATER
        jmp .warn
.off:   and byte [CTL_IMG], ~PB_HEATER & 0FFh
.warn:
        test byte [WARN], W_TEMP
        jz .no_cool
        or byte [CTL_IMG], PB_COOL
        and byte [CTL_IMG], ~PB_HEATER & 0FFh
        jmp .pres
.no_cool:
        and byte [CTL_IMG], ~PB_COOL & 0FFh
.pres:
        test byte [WARN], W_PRES
        jz .ret
        and byte [CTL_IMG], ~PB_HEATER & 0FFh
.ret:
        ret

; ----------------------------------------------------------------------------
; CONTROL_LEVEL - integer P control of the inlet valve
;   err = LEVEL_SP - level (signed);  out = clamp(err * KP, 0, 255)
;   in : RAW_LEVEL      out: CMD_IN
;   clobbers: AX, BX, DX
; ----------------------------------------------------------------------------
CONTROL_LEVEL:
        mov bl, [RAW_LEVEL]
        xor bh, bh                  ; BX = level (0..255)
        mov ax, LEVEL_SP
        sub ax, bx                  ; AX = err, signed (-102 .. +153)
        mov bx, KP
        imul bx                     ; DX:AX = err * KP (signed; fits in AX)
        cmp ax, 0
        jl .clamp_low               ; signed: negative demand -> valve shut
        cmp ax, 255
        jg .clamp_high              ; signed: above full scale -> fully open
        jmp .store
.clamp_low:
        xor ax, ax
        jmp .store
.clamp_high:
        mov ax, 255
.store:
        mov [CMD_IN], al
        ret

; ----------------------------------------------------------------------------
; CONTROL_PUMP - pump on while level > 20 % (51 counts)
;   in : RAW_LEVEL      out: CTL_IMG pump bit       clobbers: AX, BX
; ----------------------------------------------------------------------------
CONTROL_PUMP:
        CHECK_GT [RAW_LEVEL], LEVEL_LOW
        jnc .off
        or byte [CTL_IMG], PB_PUMP
        ret
.off:
        and byte [CTL_IMG], ~PB_PUMP & 0FFh
        ret

; ============================================================================
; Output
; ============================================================================

; ----------------------------------------------------------------------------
; UPDATE_OUTPUTS - build PB and both DAC values from MODE, the control image
; and the latched safety masks, then write them to the hardware.
;   in : MODE, CTL_IMG, CMD_IN, WARN, FORCE_*, DAC_FORCE, HB
;   out: 8255-A PB, DAC latches, OUT_IMG / DAC_IN / DAC_OUT
;   clobbers: none
;   Runs with IF = 0 so no safety ISR can change the inputs half-way.
;   An NMI can still interrupt; if one did (NMI_SEQ changed) the outputs are
;   rebuilt so a stale pattern can never overwrite the E-stop outputs.
; ----------------------------------------------------------------------------
UPDATE_OUTPUTS:
        SAVE_REGS ax, bx, cx
.again:
        cli
        mov ch, [NMI_SEQ]
        mov al, [MODE]
        cmp al, MODE_ESTOP
        je .estop
        cmp al, MODE_RUN
        jne .not_run
        mov bl, [CTL_IMG]           ; RUN: control laws drive the plant
        or bl, PB_READY
        mov bh, [CMD_IN]
        mov cl, OUTLET_RUN
        jmp .alarm
.not_run:
        xor bl, bl                  ; IDLE / TRIPPED: every actuator off
        xor bh, bh
        xor cl, cl
        cmp al, MODE_IDLE
        jne .tripped
        or bl, PB_READY
        jmp .alarm
.tripped:
        or bl, PB_ALARM
.alarm:
        cmp byte [WARN], 0
        je .masks
        or bl, PB_ALARM             ; any software warning sounds the alarm
.masks:
        or bl, [FORCE_ON]           ; latched safety actions override control
        mov al, [FORCE_OFF]
        not al
        and bl, al
        test byte [DAC_FORCE], DF_INLET
        jz .inlet_ok
        mov bh, [INLET_FVAL]
.inlet_ok:
        test byte [DAC_FORCE], DF_OUTLET
        jz .write
        mov cl, [OUTLET_FVAL]
        jmp .write
.estop:
        mov bl, PB_ALARM            ; E-stop: everything off except the alarm
        xor bh, bh
        xor cl, cl
.write:
        and bl, ~PB_HBEAT & 0FFh
        or bl, [HB]                 ; heartbeat level is owned by the main loop
        mov al, bl
        out PPIA_PB, al
        mov [OUT_IMG], al
        mov al, bh
        out DAC_INLET, al
        mov [DAC_IN], al
        mov al, cl
        out DAC_OUTLET, al
        mov [DAC_OUT], al
        cmp ch, [NMI_SEQ]
        sti                         ; STI changes IF only: ZF survives
        jne .again
        RESTORE_REGS ax, bx, cx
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

; ----------------------------------------------------------------------------
; TOGGLE_HEARTBEAT - flip PB7 once per processed tick. Done in the MAIN LOOP,
; never in an ISR, so a hung main loop stops the heartbeat even though IRQ4
; keeps firing, and the 8085 watchdog cuts the power.
;   in : HB      out: HB toggled, PB rewritten     clobbers: none
; ----------------------------------------------------------------------------
TOGGLE_HEARTBEAT:
        xor byte [HB], PB_HBEAT
        call UPDATE_OUTPUTS         ; re-emit PB through the NMI-safe path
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
;   Hardware ISRs save what they use, send EOI to the 8259 (not NMI/type 0),
;   end with IRET and never execute STI. Every action is latched (FORCE_*,
;   DAC_FORCE, MODE) until a valid RESET. If MODE is already ESTOP the
;   E-stop outputs are left alone and the trip is only recorded.
; ============================================================================

; ----------------------------------------------------------------------------
; OVP_ISR - type 50h (IRQ0), pressure > 6.0 bar comparator
;   heater off, relief valve open, inlet closed, alarm on
; ----------------------------------------------------------------------------
OVP_ISR:
        SAVE_REGS ax, ds
        mov ax, cs
        mov ds, ax
        cmp byte [MODE], MODE_ESTOP
        je .log
        mov byte [MODE], MODE_TRIPPED
        or byte [FORCE_ON], PB_RELIEF | PB_ALARM
        or byte [FORCE_OFF], PB_HEATER
        or byte [DAC_FORCE], DF_INLET
        mov byte [INLET_FVAL], 0
        in al, PPIA_PB              ; act now, not at the next tick
        and al, ~PB_HEATER & 0FFh
        or al, PB_RELIEF | PB_ALARM
        out PPIA_PB, al
        mov [OUT_IMG], al
        xor al, al
        out DAC_INLET, al
        mov [DAC_IN], al
.log:
        cmp byte [FAULT], 0         ; first-out fault annunciation
        jne .ev
        mov byte [FAULT], EV_TRIP_OVP
.ev:    mov al, EV_TRIP_OVP
        int 60h
        mov al, OCW2_EOI
        out PIC_CMD, al
        RESTORE_REGS ax, ds
        iret

; ----------------------------------------------------------------------------
; OVT_ISR - type 51h (IRQ1), temperature > 100 degC comparator
;   heater off, cooling on, inlet closed, alarm on
; ----------------------------------------------------------------------------
OVT_ISR:
        SAVE_REGS ax, ds
        mov ax, cs
        mov ds, ax
        cmp byte [MODE], MODE_ESTOP
        je .log
        mov byte [MODE], MODE_TRIPPED
        or byte [FORCE_ON], PB_COOL | PB_ALARM
        or byte [FORCE_OFF], PB_HEATER
        or byte [DAC_FORCE], DF_INLET
        mov byte [INLET_FVAL], 0
        in al, PPIA_PB
        and al, ~PB_HEATER & 0FFh
        or al, PB_COOL | PB_ALARM
        out PPIA_PB, al
        mov [OUT_IMG], al
        xor al, al
        out DAC_INLET, al
        mov [DAC_IN], al
.log:
        cmp byte [FAULT], 0
        jne .ev
        mov byte [FAULT], EV_TRIP_OVT
.ev:    mov al, EV_TRIP_OVT
        int 60h
        mov al, OCW2_EOI
        out PIC_CMD, al
        RESTORE_REGS ax, ds
        iret

; ----------------------------------------------------------------------------
; HHL_ISR - type 52h (IRQ2), level > 95 % comparator
;   inlet closed, outlet fully open (FFh), alarm on
; ----------------------------------------------------------------------------
HHL_ISR:
        SAVE_REGS ax, ds
        mov ax, cs
        mov ds, ax
        cmp byte [MODE], MODE_ESTOP
        je .log
        mov byte [MODE], MODE_TRIPPED
        or byte [FORCE_ON], PB_ALARM
        or byte [DAC_FORCE], DF_INLET | DF_OUTLET
        mov byte [INLET_FVAL], 0
        mov byte [OUTLET_FVAL], 0FFh
        in al, PPIA_PB
        or al, PB_ALARM
        out PPIA_PB, al
        mov [OUT_IMG], al
        xor al, al
        out DAC_INLET, al
        mov [DAC_IN], al
        mov al, 0FFh
        out DAC_OUTLET, al
        mov [DAC_OUT], al
.log:
        cmp byte [FAULT], 0
        jne .ev
        mov byte [FAULT], EV_TRIP_HHL
.ev:    mov al, EV_TRIP_HHL
        int 60h
        mov al, OCW2_EOI
        out PIC_CMD, al
        RESTORE_REGS ax, ds
        iret

; ----------------------------------------------------------------------------
; SOPEN_ISR - type 53h (IRQ3), sensor open-circuit detector
;   heater off, FAULT lamp on, hold the safe (TRIPPED) state
; ----------------------------------------------------------------------------
SOPEN_ISR:
        SAVE_REGS ax, ds
        mov ax, cs
        mov ds, ax
        cmp byte [MODE], MODE_ESTOP
        je .log
        mov byte [MODE], MODE_TRIPPED
        or byte [FORCE_ON], PB_FAULT | PB_ALARM
        or byte [FORCE_OFF], PB_HEATER
        in al, PPIA_PB
        and al, ~PB_HEATER & 0FFh
        or al, PB_FAULT | PB_ALARM
        out PPIA_PB, al
        mov [OUT_IMG], al
.log:
        cmp byte [FAULT], 0
        jne .ev
        mov byte [FAULT], EV_SENSOR_OPEN
.ev:    mov al, EV_SENSOR_OPEN
        int 60h
        mov al, OCW2_EOI
        out PIC_CMD, al
        RESTORE_REGS ax, ds
        iret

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
; NMI_ISR - type 2, E-stop. Non-maskable; not routed through the 8259: no EOI.
;   pump, heater, cooling, relief off; both DACs 0; alarm on; MODE = ESTOP
; ----------------------------------------------------------------------------
NMI_ISR:
        SAVE_REGS ax, ds
        mov ax, cs
        mov ds, ax
        mov byte [MODE], MODE_ESTOP
        inc byte [NMI_SEQ]          ; lets interrupted main-loop code notice
        in al, PPIA_PB              ; read back the PB output latch
        and al, PB_HBEAT            ; keep only the heartbeat level
        or al, PB_ALARM
        out PPIA_PB, al
        mov [OUT_IMG], al
        xor al, al
        out DAC_INLET, al
        out DAC_OUTLET, al
        mov [DAC_IN], al
        mov [DAC_OUT], al
        cmp byte [FAULT], 0
        jne .ev
        mov byte [FAULT], EV_ESTOP
.ev:    mov al, EV_ESTOP
        int 60h
        RESTORE_REGS ax, ds
        iret

; ----------------------------------------------------------------------------
; DIVERR_ISR - type 0, divide error (internal; no EOI). Log and go safe.
;   The 8086 pushes the address of the instruction after the DIV.
; ----------------------------------------------------------------------------
DIVERR_ISR:
        SAVE_REGS ax, ds
        mov ax, cs
        mov ds, ax
        cmp byte [MODE], MODE_ESTOP
        je .log
        mov byte [MODE], MODE_TRIPPED
        or byte [FORCE_ON], PB_FAULT | PB_ALARM
        or byte [FORCE_OFF], PB_HEATER
        in al, PPIA_PB
        and al, ~PB_HEATER & 0FFh
        or al, PB_FAULT | PB_ALARM
        out PPIA_PB, al
        mov [OUT_IMG], al
.log:
        cmp byte [FAULT], 0
        jne .ev
        mov byte [FAULT], EV_DIVERR
.ev:    mov al, EV_DIVERR
        int 60h
        RESTORE_REGS ax, ds
        iret

; ----------------------------------------------------------------------------
; LOGGER_ISR - INT 60h software interrupt: append an event to the ring buffer
;   in : AL = event code
;   out: LOG_BUF[LOG_HEAD] = {code, MODE, TICKS}, LOG_HEAD++, LOG_COUNT++
;   clobbers: none
;   INT clears IF, so a hardware ISR cannot interleave with a main-loop log
;   call. (An NMI could; its entry may then overwrite one main-loop entry.)
; ----------------------------------------------------------------------------
LOGGER_ISR:
        SAVE_REGS ax, bx, si, ds
        mov bx, cs
        mov ds, bx
        mov bl, [LOG_HEAD]
        xor bh, bh
        mov si, bx
        shl si, 1
        shl si, 1                   ; SI = slot * 4
        mov bx, LOG_BUF
        mov [bx+si], al             ; based-indexed: event code
        mov al, [MODE]
        mov [bx+si+1], al           ; based-indexed + displacement: mode
        mov ax, [TICKS]
        mov [bx+si+2], ax           ; time stamp in 100 ms ticks
        mov al, [LOG_HEAD]
        inc al
        and al, LOG_ENTRIES-1       ; wrap at 32 entries
        mov [LOG_HEAD], al
        inc word [LOG_COUNT]
        RESTORE_REGS ax, bx, si, ds
        iret
