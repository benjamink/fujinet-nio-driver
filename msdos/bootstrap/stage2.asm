; Stage 2 of the AT&T 6300 serial bootstrap.
; Decoded by the printable stub in L.COM to CS:1000h and jumped to.
; Receives a file over COMx with a tiny ACK/NAK block protocol and writes it.
;
; Frame (host -> PC):  02h, seq, lenlo, lenhi, data[len], sumlo, sumhi
;   sum = 16-bit sum of seq, lenlo, lenhi and every data byte
;   len = 0 marks end of file.
; Replies (PC -> host): 'K' block ok, 'N' resend please, 'X' aborted.
;
; nasm -f bin stage2.asm -o stage2.bin

        cpu     8086
        org     1000h

MAXBLK  equ     4096
BUF     equ     2000h

start:  jmp     short main
cfg_port:  db   0               ; 0 = COM1, 1 = COM2   (patched by sender)
cfg_init:  db   0E3h            ; INT 14h init byte: E3h = 9600 8N1

main:   cld
        sti
        mov     sp, 0FFFEh
        ; ---- filename from command tail (required)
        mov     si, 81h
.skip:  lodsb
        cmp     al, ' '
        je      .skip
        cmp     al, 9
        je      .skip
        dec     si
        cmp     al, ' '
        jae     .named
        mov     dx, msg_usage           ; empty tail: no file to save into
        jmp     die
.named: mov     dx, si
.find:  lodsb
        cmp     al, ' '
        ja      .find
        mov     byte [si-1], 0
.create:
        mov     [fname], dx
        mov     ah, 3Ch
        xor     cx, cx
        int     21h
        jnc     .opened
        mov     dx, msg_cerr
        jmp     die
.opened:
        mov     [handle], ax
        ; ---- serial port setup
        mov     dl, [cfg_port]
        xor     dh, dh
        mov     al, [cfg_init]
        mov     ah, 0
        int     14h
        mov     bl, [cfg_port]
        xor     bh, bh
        shl     bx, 1
        mov     ax, 40h
        mov     es, ax                  ; ES = BIOS data area from here on
        mov     dx, [es:bx]
        or      dx, dx
        jnz     .gotport
        mov     dx, msg_noport
        jmp     die_close
.gotport:
        mov     [base], dx
        inc     dx
        xor     al, al
        out     dx, al                  ; IER = 0 (polled)
        add     dx, 3
        mov     al, 3
        out     dx, al                  ; MCR = DTR|RTS
        mov     dx, msg_hello
        mov     ah, 9
        int     21h

; ---- main receive loop ---------------------------------------------------
nak:    call    drain
        mov     al, 'N'
        call    putc
next:   mov     cx, 55                  ; ~3 s idle -> prod host with 'N'
        call    getc
        jc      nak
        cmp     al, 2
        jne     next
        mov     cx, 18                  ; ~1 s inter-byte timeout
        call    getc
        jc      nak
        mov     [rseq], al
        xor     ah, ah
        mov     bp, ax                  ; bp = running sum
        call    getc
        jc      nak
        mov     bl, al
        xor     ah, ah
        add     bp, ax
        call    getc
        jc      nak
        mov     bh, al
        xor     ah, ah
        add     bp, ax
        cmp     bx, MAXBLK
        ja      nak
        mov     [rlen], bx
        mov     di, BUF
.data:  or      bx, bx
        jz      .sum
        call    getc
        jc      nak
        mov     [di], al
        inc     di
        xor     ah, ah
        add     bp, ax
        dec     bx
        jmp     .data
.sum:   call    getc
        jc      nak
        mov     bl, al
        call    getc
        jc      nak
        mov     bh, al
        cmp     bx, bp
        jne     nak
        mov     al, [rseq]
        cmp     al, [expect]
        je      .new
        inc     al
        cmp     al, [expect]
        jne     nak
        jmp     ack                     ; duplicate of last block: just re-ACK
.new:   mov     cx, [rlen]
        jcxz    at_eof
        mov     ah, 40h
        mov     bx, [handle]
        mov     dx, BUF
        int     21h
        jc      werr
        cmp     ax, cx
        jne     werr
        add     [total], cx
        adc     word [total+2], 0
        inc     byte [expect]
        mov     dl, '.'
        mov     ah, 2
        int     21h
ack:    mov     al, 'K'
        call    putc
        jmp     next
werr:  mov     al, 'X'
        call    putc
        mov     dx, msg_werr
        jmp     die_close
at_eof:   mov     ah, 3Eh
        mov     bx, [handle]
        int     21h
        mov     al, 'K'
        call    putc
        mov     dx, msg_done
        mov     ah, 9
        int     21h
        mov     ax, 4C00h
        int     21h

; ---- getc: CX = timeout in ticks. Returns AL, CF=1 on timeout. Esc aborts.
getc:   push    bx
        push    dx
        mov     bx, [es:6Ch]
.w:     mov     dx, [base]
        add     dx, 5
        in      al, dx
        test    al, 1
        jnz     .got
        mov     ah, 1
        int     16h
        jz      .nokey
        mov     ah, 0
        int     16h
        cmp     al, 27
        je      abort
.nokey: mov     ax, [es:6Ch]
        sub     ax, bx
        cmp     ax, cx
        jb      .w
        stc
        jmp     short .out
.got:   mov     dx, [base]
        in      al, dx
        clc
.out:   pop     dx
        pop     bx
        ret

; ---- drain: swallow input until the line is quiet for ~2 ticks
drain:  mov     cx, 2
        call    getc
        jnc     drain
        ret

; ---- putc: send AL
putc:   push    dx
        push    ax
        mov     dx, [base]
        add     dx, 5
.w:     in      al, dx
        test    al, 20h
        jz      .w
        pop     ax
        mov     dx, [base]
        out     dx, al
        pop     dx
        ret

abort:  mov     al, 'X'
        call    putc
        mov     dx, msg_abort
die_close:
        push    dx
        mov     ah, 3Eh
        mov     bx, [handle]
        int     21h
        pop     dx
die:    mov     ah, 9
        int     21h
        mov     ax, 4C01h
        int     21h

msg_usage: db   'Usage: LOAD filename', 13, 10, '$'
msg_hello: db   'Loader ready, waiting for sender (Esc aborts)', 13, 10, '$'
msg_done:  db   13, 10, 'Transfer complete.', 13, 10, '$'
msg_cerr:  db   'Cannot create file.', 13, 10, '$'
msg_werr:  db   13, 10, 'Disk write error (disk full?).', 13, 10, '$'
msg_noport: db  'No such COM port.', 13, 10, '$'
msg_abort: db   13, 10, 'Aborted. Partial file kept.', 13, 10, '$'
expect:    db   0
rseq:      db   0
rlen:      dw   0
handle:    dw   0
base:      dw   0
fname:     dw   0
total:     dd   0
