; =============================================================================
;  ctrl.asm  -  8086 main controller (milestone M1 skeleton)
; =============================================================================
        bits 16
        cpu 8086                    ; NASM rejects any post-8086 instruction
        org 0
        [map symbols build/ctrl.map]

PPIA_PB     equ 82h
PPIA_CTRL   equ 86h
PPIA_CW     equ 98h                 ; mode 0, PA in, PB out, PCU in, PCL out

START:
        cli
        mov ax, cs
        mov ds, ax
        mov es, ax
        mov ax, 9000h
        mov ss, ax
        mov sp, 0FFFEh
        mov al, PPIA_CW
        out PPIA_CTRL, al           ; program 8255-A
        mov al, 0A5h
        out PPIA_PB, al             ; test pattern on port B
MAIN_LOOP:
        jmp MAIN_LOOP
