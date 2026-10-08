; =============================================================================
;  vitals.asm  -  8086 patient model: organ status  ->  vital signs
;
;  Assemble:  nasm -f bin -o build/vitals.bin asm8086/vitals.asm
;
;  How it is used
;    The program is loaded at 1000:0000 (CS = DS = ES = SS = 1000h).
;    Once every second the simulator
;      1. writes the organ-failure levels and the ventilator switch into the
;         INPUT bytes below,
;      2. starts the CPU at 1000:0000 and lets it run until HLT,
;      3. reads the OUTPUT bytes and shows them on the bedside monitor.
;    Values the program must remember between runs (current vitals, random
;    seed) are kept in the STATE area.
;
;  Failure level of every organ: 0 = normal, 1 = mild, 2 = severe,
;  3 = organ failure (for the heart: cardiac arrest).
;
;  The idea, step by step
;    target = normal value + effect of every organ (looked up in a table)
;    ventilator on  -> breathing rate fixed at 14, part of the low SpO2 fixed
;    limit every target to a safe range
;    heart level 3  -> cardiac arrest: no pulse, no blood pressure
;    current value moves 1/4 of the way to the target each second
;    output = current value + a little random noise (like a real patient)
;    MAP = (SYS + 2 x DIA) / 3, rhythm type for the ECG drawing
; =============================================================================
        bits 16
        cpu 8086                    ; NASM refuses anything newer than the 8086
        org 0
        [map symbols build/vitals.map]

; ----------------------------------------------------------------------------
; Memory map (offsets in segment 1000h)
; ----------------------------------------------------------------------------
; INPUTS - written by the simulator before every run
IN_HEART    equ 0F00h               ; 0..3
IN_LUNG     equ 0F01h               ; 0..3
IN_KIDNEY   equ 0F02h               ; 0..3
IN_LIVER    equ 0F03h               ; 0..3
IN_BRAIN    equ 0F04h               ; 0..3
IN_VENT     equ 0F05h               ; 0 = ventilator off, 1 = on
N_ORGANS    equ 5

; OUTPUTS - read by the simulator after HLT (one byte each)
OUT_HR      equ 0F10h               ; heart rate, beats/min
OUT_SYS     equ 0F11h               ; systolic blood pressure, mmHg
OUT_DIA     equ 0F12h               ; diastolic blood pressure, mmHg
OUT_MAP     equ 0F13h               ; mean arterial pressure, mmHg
OUT_SPO2    equ 0F14h               ; oxygen saturation, %
OUT_RR      equ 0F15h               ; respiration rate, breaths/min
OUT_RHYTHM  equ 0F16h               ; 0 normal, 1 fast, 2 slow, 3 irregular, 4 asystole
SAMPLES     equ 0F18h               ; word: number of runs so far

; STATE - kept between runs (words, signed)
; vital index:  0 = HR, 1 = SYS, 2 = DIA, 3 = SpO2, 4 = RR   (word offset = 2 x index)
CUR         equ 0F20h               ; 5 words: value now (moves slowly)
TGT         equ 0F30h               ; 5 words: value the body is heading for
INIT_DONE   equ 0F40h               ; byte: 0 on the very first run
SEED        equ 0F42h               ; word: random number generator state
N_VITALS    equ 5

; Constants
RHY_NORMAL  equ 0
RHY_TACHY   equ 1                   ; HR > 100
RHY_BRADY   equ 2                   ; HR < 60
RHY_IRREG   equ 3                   ; irregular rhythm (sick heart / high potassium)
RHY_ASYSTOLE equ 4                  ; flat line: cardiac arrest
VENT_RATE   equ 14                  ; breaths/min delivered by the ventilator
ARREST      equ 3                   ; heart level that means cardiac arrest

; ============================================================================
; Program
; ============================================================================
START:
        mov ax, cs                  ; all segments = 1000h
        mov ds, ax
        mov es, ax
        mov ss, ax
        mov sp, 0FFFEh              ; stack at the top of the segment

        call INIT_ONCE
        call COMPUTE_TARGETS
        call APPLY_VENTILATOR
        call LIMIT_TARGETS
        call CHECK_ARREST
        call SMOOTH
        call WRITE_OUTPUTS
        call CLASSIFY_RHYTHM
        inc word [SAMPLES]
DONE:
        hlt                         ; the simulator restarts us next second

; ----------------------------------------------------------------------------
; INIT_ONCE - on the first run start from a healthy patient
;   in : INIT_DONE      out: CUR[] = NORMAL[], SEED set     uses: AX, CX, SI
; ----------------------------------------------------------------------------
INIT_ONCE:
        cmp byte [INIT_DONE], 0
        jne .ret
        mov si, 0
        mov cx, N_VITALS
.copy:
        mov ax, [NORMAL+si]         ; indexed addressing
        mov [CUR+si], ax
        add si, 2
        loop .copy
        mov word [SEED], 0ACE1h     ; any non-zero start value
        mov byte [INIT_DONE], 1
.ret:
        ret

; ----------------------------------------------------------------------------
; COMPUTE_TARGETS - target[v] = normal[v] + sum of EFFECT[v][organ][level]
;   The table is laid out as 5 vitals x 5 organs x 4 levels = 100 signed bytes:
;       address = EFFECT + v*20 + organ*4 + level
;   in : IN_* levels     out: TGT[]       uses: AX, BX, CX, DX, SI, DI
; ----------------------------------------------------------------------------
COMPUTE_TARGETS:
        mov di, 0                   ; DI = 2 x vital index (word offset)
        mov dx, EFFECT              ; DX -> first row of the current vital
.vital:
        mov cx, [NORMAL+di]         ; CX = running total, starts at normal
        mov si, 0                   ; SI = organ number
.organ:
        mov bl, [IN_HEART+si]       ; BL = level of this organ (0..3)
        and bl, 3                   ; keep it in range
        mov bh, 0
        mov ax, si
        shl ax, 1
        shl ax, 1                   ; AX = organ * 4
        add bx, ax                  ; BX = organ*4 + level
        add bx, dx                  ; BX -> EFFECT entry
        mov al, [bx]                ; register indirect: signed effect
        cbw                         ; sign-extend AL into AX
        add cx, ax
        inc si
        cmp si, N_ORGANS
        jb .organ
        mov [TGT+di], cx
        add dx, 20                  ; next vital's row
        add di, 2
        cmp di, 2*N_VITALS
        jb .vital
        ret

; ----------------------------------------------------------------------------
; APPLY_VENTILATOR - when the ventilator is on it does the breathing:
;   * breathing rate = VENT_RATE
;   * half of the low-oxygen effect of sick lungs is removed
;   * all of the low-oxygen effect of stopped breathing (brain) is removed
;   in : IN_VENT, IN_LUNG, IN_BRAIN     out: TGT[SpO2], TGT[RR]   uses: AX, BX
; ----------------------------------------------------------------------------
APPLY_VENTILATOR:
        cmp byte [IN_VENT], 0
        je .off
        mov bl, [IN_LUNG]
        and bl, 3
        mov bh, 0
        mov al, [EFFECT+60+4+bx]    ; SpO2 row (vital 3 -> +60), lung (+4)
        cbw
        sar ax, 1                   ; half of it (signed shift keeps the sign)
        sub [TGT+6], ax             ; effect is negative: subtracting raises SpO2
        mov bl, [IN_BRAIN]
        and bl, 3
        mov al, [EFFECT+60+16+bx]   ; SpO2 row, brain (+16)
        cbw
        sub [TGT+6], ax
        mov word [TGT+8], VENT_RATE
.off:
        ret

; ----------------------------------------------------------------------------
; LIMIT_TARGETS - keep every target inside the range a body can show
;   in : TGT[]     out: TGT[] limited, DIA at least 15 below SYS
;   uses: AX, BX, CX, DX, SI
; ----------------------------------------------------------------------------
LIMIT_TARGETS:
        mov si, 0
.next:
        mov ax, [TGT+si]
        mov bx, [LIMIT_LO+si]
        mov dx, [LIMIT_HI+si]
        call CLAMP
        mov [TGT+si], ax
        add si, 2
        cmp si, 2*N_VITALS
        jb .next
        mov ax, [TGT+2]             ; SYS
        sub ax, 15
        cmp [TGT+4], ax             ; DIA <= SYS - 15 ?
        jle .ok
        mov [TGT+4], ax
.ok:
        ret

; ----------------------------------------------------------------------------
; CLAMP - limit a signed number
;   in : AX = value, BX = minimum, DX = maximum     out: AX     uses: -
; ----------------------------------------------------------------------------
CLAMP:
        cmp ax, bx
        jge .not_low                ; signed compare
        mov ax, bx
        ret
.not_low:
        cmp ax, dx
        jle .ok
        mov ax, dx
.ok:
        ret

; ----------------------------------------------------------------------------
; CHECK_ARREST - heart level 3 = cardiac arrest: the heart stops at once
;   in : IN_HEART, IN_VENT     out: TGT[] and CUR[] of HR, SYS, DIA, SpO2 = 0
;   uses: AX
; ----------------------------------------------------------------------------
CHECK_ARREST:
        cmp byte [IN_HEART], ARREST
        jne .ret
        mov ax, 0
        mov [TGT+0], ax             ; no heart beat
        mov [TGT+2], ax             ; no blood pressure
        mov [TGT+4], ax
        mov [TGT+6], ax             ; no pulse for the SpO2 probe to read
        mov [CUR+0], ax             ; circulation stops immediately,
        mov [CUR+2], ax             ; so no slow change here
        mov [CUR+4], ax
        mov [CUR+6], ax
        cmp byte [IN_VENT], 0
        je .no_breath
        mov ax, VENT_RATE           ; the ventilator still gives breaths
.no_breath:
        mov [TGT+8], ax
.ret:
        ret

; ----------------------------------------------------------------------------
; SMOOTH - each vital moves a quarter of the way towards its target
;   step = (target - current) / 4, at least 1 so it always arrives
;   in : TGT[], CUR[]     out: CUR[]      uses: AX, CX, DX, SI
; ----------------------------------------------------------------------------
SMOOTH:
        mov si, 0
.next:
        mov ax, [TGT+si]
        sub ax, [CUR+si]            ; AX = difference (signed)
        mov dx, ax
        mov cl, 2
        sar dx, cl                  ; DX = difference / 4 (8086: count in CL)
        jnz .apply
        or ax, ax                   ; small difference: is it zero?
        jz .done
        mov dx, 1                   ; MOV leaves the flags of OR alone
        jg .apply                   ; positive -> +1
        mov dx, -1                  ; negative -> -1
.apply:
        add [CUR+si], dx
.done:
        add si, 2
        cmp si, 2*N_VITALS
        jb .next
        ret

; ----------------------------------------------------------------------------
; RANDOM - 16-bit linear feedback shift register (Galois form)
;   in : SEED     out: AX = new random number, SEED updated    uses: -
; ----------------------------------------------------------------------------
RANDOM:
        mov ax, [SEED]
        shr ax, 1                   ; bit 0 falls into CF
        jnc .no_xor
        xor ax, 0B400h              ; feedback taps 16, 14, 13, 11
.no_xor:
        mov [SEED], ax
        ret

; ----------------------------------------------------------------------------
; NOISE - small random change for a reading
;   in : BX -> 4-byte table of signed changes     out: AX = change (signed)
;   uses: -
; ----------------------------------------------------------------------------
NOISE:
        call RANDOM
        and al, 3                   ; 0..3
        xlatb                       ; AL = [BX + AL]
        cbw
        ret

; ----------------------------------------------------------------------------
; WRITE_OUTPUTS - current values + noise -> output bytes; MAP = (SYS+2DIA)/3
;   A reading that is 0 (cardiac arrest, no breathing) gets no noise.
;   in : CUR[]     out: OUT_HR .. OUT_RR       uses: AX, BX, CX
; ----------------------------------------------------------------------------
WRITE_OUTPUTS:
        ; heart rate
        mov cx, [CUR+0]
        or cx, cx
        jz .hr
        mov bx, NOISE_PM1           ; -1, 0, 0, +1
        call NOISE
        add cx, ax
.hr:    mov [OUT_HR], cl

        ; systolic pressure
        mov cx, [CUR+2]
        or cx, cx
        jz .sys
        mov bx, NOISE_PM1
        call NOISE
        add cx, ax
.sys:   mov [OUT_SYS], cl

        ; diastolic pressure (no noise)
        mov ax, [CUR+4]
        mov [OUT_DIA], al

        ; SpO2: may drop by 1, never above 100
        mov cx, [CUR+6]
        or cx, cx
        jz .spo2
        mov bx, NOISE_SPO2          ; -1, 0, 0, 0
        call NOISE
        add cx, ax
        cmp cx, 100
        jle .spo2
        mov cx, 100
.spo2:  mov [OUT_SPO2], cl

        ; respiration rate
        mov ax, [CUR+8]
        mov [OUT_RR], al

        ; mean arterial pressure = (SYS + 2 x DIA) / 3
        mov al, [OUT_SYS]
        mov ah, 0
        mov bl, [OUT_DIA]
        mov bh, 0
        shl bx, 1                   ; 2 x DIA
        add ax, bx
        mov bl, 3
        div bl                      ; AL = AX / 3 (at most 173, fits a byte)
        mov [OUT_MAP], al
        ret

; ----------------------------------------------------------------------------
; CLASSIFY_RHYTHM - which ECG shape the monitor should draw
;   in : IN_HEART, IN_KIDNEY, OUT_HR     out: OUT_RHYTHM      uses: AL
; ----------------------------------------------------------------------------
CLASSIFY_RHYTHM:
        mov al, RHY_ASYSTOLE
        cmp byte [IN_HEART], ARREST
        je .store
        mov al, RHY_IRREG
        cmp byte [IN_HEART], 2      ; severely sick heart
        jae .store
        cmp byte [IN_KIDNEY], 3     ; kidney failure: high potassium
        je .store
        mov al, RHY_TACHY
        cmp byte [OUT_HR], 100
        ja .store                   ; unsigned: HR > 100
        mov al, RHY_BRADY
        cmp byte [OUT_HR], 60
        jb .store                   ; HR < 60
        mov al, RHY_NORMAL
.store:
        mov [OUT_RHYTHM], al
        ret

; ============================================================================
; Tables
; ============================================================================
;                HR   SYS  DIA  SpO2 RR      (healthy adult at rest)
NORMAL:   dw     75,  120,  80,  98,  15
LIMIT_LO: dw     20,   50,  25,  40,   0
LIMIT_HI: dw    220,  240, 140, 100,  50

; EFFECT[vital][organ][level] - signed change from normal.
; Each line is one organ: level 0, 1 (mild), 2 (severe), 3 (failure).
EFFECT:
; --- heart rate
        db   0,  20,  45,   0       ; heart  (level 3 = arrest, handled apart)
        db   0,  10,  25,  35       ; lungs  (low oxygen -> faster heart)
        db   0,   0, -10, -30       ; kidney (high potassium -> slow heart)
        db   0,  10,  20,  30       ; liver
        db   0,  -5, -20, -35       ; brain  (pressure on brain -> slow heart)
; --- systolic blood pressure
        db   0, -15, -40,   0       ; heart  (weak pump -> low pressure)
        db   0,   0,  10, -10       ; lungs
        db   0,  15,  30,  40       ; kidney (fluid kept -> high pressure)
        db   0, -10, -20, -35       ; liver  (vessels widen -> low pressure)
        db   0,  10,  30,  50       ; brain  (Cushing reflex -> high pressure)
; --- diastolic blood pressure
        db   0,  -8, -25,   0       ; heart
        db   0,   0,   5,  -5       ; lungs
        db   0,  10,  15,  20       ; kidney
        db   0,  -5, -12, -20       ; liver
        db   0,   5,  10,  15       ; brain
; --- oxygen saturation
        db   0,  -2,  -6,   0       ; heart
        db   0,  -6, -16, -30       ; lungs  (half removed by the ventilator)
        db   0,   0,  -1,  -3       ; kidney
        db   0,   0,  -2,  -4       ; liver
        db   0,   0,  -3, -35       ; brain  (stops breathing; ventilator fixes)
; --- respiration rate
        db   0,   3,   8,   0       ; heart
        db   0,   8,  16,  22       ; lungs  (short of breath)
        db   0,   0,   3,   6       ; kidney
        db   0,   2,   4,   6       ; liver
        db   0,  -2,  -5, -15       ; brain  (level 3: breathing stops)

NOISE_PM1:  db -1, 0, 0, 1          ; for XLAT
NOISE_SPO2: db -1, 0, 0, 0

        times IN_HEART-($-$$) db 0  ; code and tables must end before 0F00h
