; Stage 2 of the MS-DOS serial bootstrap.
; Decoded by the printable stub in LOAD.COM to CS:1000h and jumped to.
; Receives a file over COMx with a tiny ACK/NAK block protocol and writes it,
; then, when asked, makes sure CONFIG.SYS loads it.
;
;   LOAD [path]name [CONFIG.SYS line]
;
; Frame (host -> PC):  02h, seq, lenlo, lenhi, data[len], sumlo, sumhi
;   sum = 16-bit sum of seq, lenlo, lenhi and every data byte
;   len = 0 marks end of file.  A lone 'X' means the host has no such file.
; Replies (PC -> host): 'K' block ok, 'N' resend please, 'X' aborted.
;   Until the first block is in, each 'N' follows '?NAME' CR: the file wanted.
;
; nasm -f bin stage2.asm -o stage2.bin

        cpu     8086
        org     1000h

MAXBLK  equ     4096
BUF     equ     2000h
CFGMAX  equ     0C000h                  ; CONFIG.SYS must be smaller than this

start:  jmp     short main
cfg_sum:   dw   0                       ; sum of the bytes from cfg_port on (patched by sender)
cfg_port:  db   0                       ; 0 = COM1, 1 = COM2   (patched by sender)
cfg_init:  db   0E3h                    ; INT 14h init byte: E3h = 9600 8N1
cfg_boot:  db   0A3h                    ; the port's setting on exit, for COPY COM1: A3h = 2400 8N1

main:   cld
        sti
        mov     sp, 0FFFEh
        ; ---- the batch file came over an unchecked line: is this program whole?
        mov     si, cfg_port
        mov     cx, stage_end - cfg_port
        xor     bx, bx
        xor     ah, ah
.sum:   lodsb
        add     bx, ax
        loop    .sum
        cmp     bx, [cfg_sum]
        je      .whole
        mov     dx, msg_damaged
        jmp     die
.whole:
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
.named: mov     [fname], si
.base:  mov     [bname], si             ; the name without its path
.find:  lodsb
        cmp     al, '\'
        je      .base
        cmp     al, ':'
        je      .base
        cmp     al, ' '
        ja      .find
        mov     byte [si-1], 0
        ; ---- the rest of the tail, if any, is the CONFIG.SYS line
.rest:  cmp     al, 13
        je      .port
        lodsb
        cmp     al, ' '
        je      .rest
        cmp     al, 9
        je      .rest
        cmp     al, 13
        je      .port
        dec     si
        mov     [cfgline], si
.port:
        ; ---- serial port setup
        mov     al, [cfg_init]
        call    setport
        mov     bl, [cfg_port]
        xor     bh, bh
        shl     bx, 1
        mov     ax, 40h
        mov     es, ax                  ; ES = BIOS data area while receiving
        mov     dx, [es:bx]
        or      dx, dx
        jnz     .gotport
        mov     dx, msg_noport
        jmp     die
.gotport:
        mov     [base], dx
        inc     dx
        xor     al, al
        out     dx, al                  ; IER = 0 (polled)
        add     dx, 3
        mov     al, 3
        out     dx, al                  ; MCR = DTR|RTS
        mov     dx, msg_hello
        call    print

; ---- main receive loop ---------------------------------------------------
nak:    call    drain
        cmp     byte [started], 0
        jne     .n
        mov     al, '?'
        call    putc
        mov     si, [bname]
.name:  lodsb
        or      al, al
        jz      .cr
        call    upper
        call    putc
        jmp     .name
.cr:    mov     al, 13
        call    putc
.n:     mov     al, 'N'
        call    putc
next:   mov     cx, 55                  ; ~3 s idle -> prod host with 'N'
        call    getc
        jc      nak
        cmp     al, 2
        je      .stx
        cmp     al, 'X'
        jne     next
        cmp     byte [started], 0
        jne     next
        mov     cx, 2
        call    getc
        jnc     nak                     ; not alone: part of a garbled block
        mov     dx, msg_absent
        jmp     die
.stx:   mov     cx, 18                  ; ~1 s inter-byte timeout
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
.new:   cmp     byte [started], 0
        jne     .open
        ; created only now, so a FujiNet that never answers costs no old copy
        mov     dx, [fname]
        mov     ah, 3Ch
        xor     cx, cx
        int     21h
        mov     dx, msg_cerr
        jc      fail
        mov     [handle], ax
        inc     byte [started]
.open:  mov     cx, [rlen]
        jcxz    at_eof
        mov     ah, 40h
        mov     bx, [handle]
        mov     dx, BUF
        int     21h
        jc      werr
        cmp     ax, cx
        jne     werr
        inc     byte [expect]
        mov     dl, '.'
        mov     ah, 2
        int     21h
ack:    mov     al, 'K'
        call    putc
        jmp     next
werr:   mov     dx, msg_werr
fail:   mov     al, 'X'
        call    putc
        jmp     die
at_eof: call    close
        jc      werr
        mov     al, 'K'
        call    putc
        mov     dx, msg_done
        call    print
        cmp     word [cfgline], 0
        je      exit0

; ---- CONFIG.SYS: append [cfgline] unless a DEVICE line loads [bname] -------
        push    ds
        pop     es
        mov     dx, cfgname
        mov     ax, 3D02h
        int     21h
        jnc     .have
        cmp     ax, 2                   ; file not found: make one
        jne     .cant
        mov     ah, 3Ch
        xor     cx, cx
        int     21h
        jnc     .have
.cant:  jmp     cfgerr
.have:  mov     [handle], ax
        mov     bx, ax
        mov     ah, 3Fh
        mov     cx, CFGMAX
        mov     dx, BUF
        int     21h
        jc      .cant
        cmp     ax, cx
        je      .cant                   ; too big to hold
        mov     cx, ax
        mov     di, BUF
        jcxz    .end
        mov     al, 1Ah                 ; DOS stops reading at a Ctrl-Z
        repne   scasb
        jne     .end
        dec     di
.end:   mov     [cend], di
        mov     byte [di], 13           ; ends the last line for the scan
        mov     si, BUF
.line:  cmp     si, [cend]
        jae     .add
        lodsb
        cmp     al, ' '
        jbe     .line                   ; blanks, and line ends
        dec     si
        mov     di, s_device
        call    match
        jc      .eol
.srch:  lodsb
        cmp     al, 13
        je      .line
        cmp     al, 10
        je      .line
        cmp     al, ' '                 ; the name starts after a delimiter
        jbe     .try
        cmp     al, '='
        je      .try
        cmp     al, '\'
        je      .try
        cmp     al, ':'
        jne     .srch
.try:   mov     di, [bname]
        call    match
        jc      .srch
        cmp     byte [si], ' '
        ja      .srch
        call    close
        mov     dx, msg_same
        jmp     short say0
.eol:   cmp     si, [cend]
        jae     .add
        lodsb
        cmp     al, 13
        je      .line
        cmp     al, 10
        je      .line
        jmp     .eol
.add:   mov     di, [cend]
        cmp     di, BUF
        je      .copy
        cmp     byte [di-1], 10
        je      .copy
        mov     ax, 0A0Dh
        stosw
.copy:  mov     si, [cfgline]
.c:     lodsb
        stosb
        cmp     al, 13
        jne     .c
        mov     al, 10
        stosb
        call    seekend
        mov     cx, di
        mov     dx, [cend]
        sub     cx, dx
        mov     ah, 40h
        int     21h
        jc      undo
        cmp     ax, cx
        jne     undo
        call    trunc                   ; drops a Ctrl-Z and what followed it
        call    close
        jc      cfgerr
        mov     dx, msg_added
say0:   call    print
exit0:  call    restore
        mov     ax, 4C00h
        int     21h
undo:   call    seekend                 ; no half a line
        call    trunc
cfgerr: mov     dx, msg_cfgerr
        call    print
        mov     si, [cfgline]
.show:  lodsb
        mov     dl, al
        mov     ah, 2
        int     21h
        cmp     al, 13
        jne     .show
        mov     dx, msg_nl
        jmp     die

; ---- seekend: file pointer to the end of CONFIG.SYS's text. BX = handle
seekend: mov    dx, [cend]
        sub     dx, BUF
        xor     cx, cx
        mov     bx, [handle]
        mov     ax, 4200h
        int     21h
        ret

; ---- trunc: cut the file (BX) at its pointer
trunc:  xor     cx, cx
        mov     ah, 40h
        int     21h
        ret

; ---- close [handle], if open. CF=1 on error
close:  xor     bx, bx
        xchg    bx, [handle]
        or      bx, bx                  ; CF=0
        jz      .none
        mov     ah, 3Eh
        int     21h
.none:  ret

; ---- match: does the text at SI start with the ASCIIZ string at DI (any case)?
;      CF=0: yes, SI past it. CF=1: no, SI unchanged.
match:  push    si
.m:     mov     al, [di]
        inc     di
        or      al, al
        jz      .yes
        call    upper
        mov     ah, al
        lodsb
        call    upper
        cmp     al, ah
        je      .m
        pop     si
        stc
        ret
.yes:   pop     ax
        clc
        ret

upper:  cmp     al, 'a'
        jb      .r
        cmp     al, 'z'
        ja      .r
        sub     al, 20h
.r:     ret

print:  mov     ah, 9
        int     21h
        ret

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
; ---- die: close the file if open, print DX, exit 1
die:    push    dx
        call    close
        pop     dx
        call    print
        call    restore
        mov     ax, 4C01h
        int     21h

; ---- restore: the port as DOS set it at boot, or the next COPY COM1 hears
;      only garbage and never ends. Does nothing if it was not changed.
restore: mov    dx, [base]
        or      dx, dx
        jz      setport.r
        add     dx, 5
.w:     in      al, dx
        test    al, 40h                 ; the last reply has left the UART
        jz      .w
        mov     al, [cfg_boot]
; ---- setport: INT 14h init of the port with AL
setport: mov    dl, [cfg_port]
        xor     dh, dh
        mov     ah, 0
        int     14h
.r:     ret

cfgname:   db   '\CONFIG.SYS', 0
s_device:  db   'DEVICE', 0
msg_damaged: db 'LOAD.COM is damaged. Copy the batch file again.', 13, 10, '$'
msg_usage: db   'Usage: LOAD filename [CONFIG.SYS line]', 13, 10, '$'
msg_hello: db   'Waiting for the FujiNet (Esc aborts)', 13, 10, '$'
msg_absent: db  'The FujiNet has no such file.', 13, 10, '$'
msg_done:  db   13, 10, 'Transfer complete.', 13, 10, '$'
msg_cerr:  db   'Cannot create file.', 13, 10, '$'
msg_werr:  db   13, 10, 'Disk write error (disk full?).', 13, 10, '$'
msg_noport: db  'No such COM port.', 13, 10, '$'
msg_abort: db   13, 10, 'Aborted. The file is not complete.', 13, 10, '$'
msg_same:  db   'CONFIG.SYS is already up to date.', 13, 10, '$'
msg_added: db   'CONFIG.SYS updated. Restart the PC to use it.', 13, 10, '$'
msg_cfgerr: db  'Cannot update CONFIG.SYS. Add this line to it:', 13, 10, '$'
msg_nl:    db   10, '$'
started:   db   0                       ; 1 once a block is in and the file is open
expect:    db   0
rseq:      db   0
rlen:      dw   0
handle:    dw   0                       ; 0 = no file open
base:      dw   0
fname:     dw   0
bname:     dw   0
cfgline:   dw   0                       ; 0 = leave CONFIG.SYS alone
cend:      dw   0
stage_end:
