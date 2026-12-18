#!/usr/bin/env python3
"""
sendkermit.py - bootstrap a file (e.g. MS-DOS Kermit) onto a DOS PC that has
nothing but COMMAND.COM, over a serial cable.

Step 1  the PC runs   COPY COM1 MKLOAD.BAT   and this script sends a plain-text
        batch file (printable ASCII only, no Ctrl-Z inside, ends with Ctrl-Z).
Step 2  the PC runs   MKLOAD   which ECHOes a self-patching printable program
        into LOAD.COM.
Step 3  the PC runs   LOAD KERMIT.EXE   and this script sends the real binary
        in checksummed 1 KB blocks with ACK/NAK and automatic resends.

Needs Python 3 and pyserial (pip install pyserial).

    python3 sendkermit.py --port /dev/ttyUSB0 KERMIT.EXE
    python3 sendkermit.py --write-bat MKLOAD.BAT        # just write the batch file
"""

import argparse
import struct
import time

# --------------------------------------------------------------------------
# Stage 2: the real receiver (stage2.asm, assembled with nasm, org 1000h).
# Byte 2 = COM port number (0 = COM1), byte 3 = INT 14h init byte.
STAGE2_HEX = "eb0200e3fcfbbcfeffbe8100ac3c2074fb3c0974f74ebabd113c20720b89f2ac3c2077fbc644ff0089168412b43c31c9cd217306ba0f12e97a01a380128a16021030f6a00310b400cd148a1e021030ffd1e3b840008ec0268b1709d27506ba4812e94601891682124230c0ee83c203b003eebac811b409cd21e80701b04ee80b01b93700e8c50072f03c0275f4b91200e8b90072e4a27d1230e489c5e8ad0072d888c330e401c5e8a20072cd88c730e401c581fb001077c1891e7e12bf002009db740fe8860072b188054730e401c54bebede8770072a288c3e87000729b88c739eb7595a07d123a067c12740afec03a067c127584eb2a8b0e7e12e336b4408b1e8012ba0020cd21721f39c8751b010e86128316881200fe067c12b22eb402cd21b04be86600e958ffb058e85e00ba2512eb77b43e8b1e8012cd21b04be84c00baf811b409cd21b8004ccd215352268b1e6c008b16821283c205eca801751bb401cd167408b400cd163c1b743526a16c0029d839c872dcf9eb068b168212ecf85a5bc3b90200e8c3ff73f8c352508b16821283c205eca82074fb588b168212ee5ac3b058e8e5ffba5c1252b43e8b1e8012cd215ab409cd21b8014ccd214b45524d49542e455845004c6f616465722072656164792c2077616974696e6720666f722073656e64657220284573632061626f727473290d0a240d0a5472616e7366657220636f6d706c6574652e0d0a2443616e6e6f74206372656174652066696c652e0d0a240d0a4469736b207772697465206572726f7220286469736b2066756c6c3f292e0d0a244e6f207375636820434f4d20706f72742e0d0a240d0a41626f727465642e205061727469616c2066696c65206b6570742e0d0a240000000000000000000000000000"
STAGE2_ORG = 0x1000

BAT_NAME = "MKLOAD.BAT"
COM_NAME = "LOAD.COM"

# Characters that are safe inside an unquoted ECHO line in a DOS batch file.
BANNED = set(b' "%<>|,;=/')
ALLOWED = [b for b in range(0x21, 0x7F) if b not in BANNED]
ALLOWED_SET = set(ALLOWED)
MAXLINE = 90            # chars of payload per ECHO line (DOS limit is ~127 total)

BAUD_CODES = {110: 0, 150: 1, 300: 2, 600: 3, 1200: 4, 2400: 5, 4800: 6, 9600: 7}


def ok(bs):
    return all(b in ALLOWED_SET for b in bs)


def stage2_bytes(com, baud):
    s2 = bytearray(bytes.fromhex(STAGE2_HEX))
    s2[2] = com - 1
    s2[3] = (BAUD_CODES[baud] << 5) | 0x03      # N, 1 stop, 8 data bits
    return bytes(s2)


# --------------------------------------------------------------------------
# Printable stub generator.  Only these 8086 opcodes are emitted:
#   58 pop ax, 50-57 push, 59-5F pop, 43 inc bx, 47 inc di,
#   2D sub ax,imm16, 35 xor ax,imm16, 30/28 xor/sub [bx+d8],r8
# (no 60h-6Fh opcodes: those are Jcc aliases on a real 8086).

def set_ax(target):
    """Instructions that turn AX=0 into AX=target, all bytes printable-safe.
    Uses 'xor ax,imm' if possible, else 1-3 'sub ax,imm' (0 - sum = target)."""
    w = lambda v: struct.pack("<H", v & 0xFFFF)
    if ok(w(target)):
        return b"\x35" + w(target)                      # xor ax, target
    neg = (-target) & 0xFFFF
    lo, hi = neg & 0xFF, neg >> 8
    import itertools
    for k in (1, 2, 3):
        for los in itertools.product(ALLOWED, repeat=k):
            if sum(los) & 0xFF != lo:
                continue
            carry = sum(los) >> 8
            for his in itertools.product(ALLOWED, repeat=k):
                if (sum(his) + carry) & 0xFF == hi:
                    return b"".join(b"\x2D" + bytes([l, h]) for l, h in zip(los, his))
    raise ValueError("cannot build %04x" % target)


# key registers for patching: CL=C0 CH=80 DL=40 DH=20
KEYS = {1: 0xC0, 5: 0x80, 2: 0x40, 6: 0x20}   # reg number -> value


def patch_plan(t):
    """Return (stored_byte, [(op, reg), ...]) so applying ops to stored gives t."""
    if t in ALLOWED_SET:
        return t, []
    for reg, k in KEYS.items():
        if (t ^ k) in ALLOWED_SET:
            return t ^ k, [(0x30, reg)]
    for reg, k in KEYS.items():
        if ((t + k) & 0xFF) in ALLOWED_SET:
            return (t + k) & 0xFF, [(0x28, reg)]
    for r1, k1 in KEYS.items():
        for r2, k2 in KEYS.items():
            s = t ^ k2 ^ k1
            if s in ALLOWED_SET:
                return s, [(0x30, r1), (0x30, r2)]
    raise ValueError("cannot patch %02x" % t)


def decoder(data_addr, count):
    d = bytearray()
    d += b"\xBE" + struct.pack("<H", data_addr)       # mov si, data
    d += b"\xBF" + struct.pack("<H", STAGE2_ORG)      # mov di, 1000h
    d += b"\xBD" + struct.pack("<H", count)           # mov bp, count
    d += b"\xB1\x04"                                  # mov cl, 4
    d += b"\xFC"                                      # cld
    d += b"\xAC\x2C\x40\x72\xFB"                      # L1: lodsb; sub al,40h; jb L1
    d += b"\xD2\xE0\x88\xC4"                          # shl al,cl; mov ah,al
    d += b"\xAC\x2C\x40\x72\xFB"                      # L2: lodsb; sub al,40h; jb L2
    d += b"\x08\xE0\xAA\x4D\x75\xEC"                  # or al,ah; stosb; dec bp; jnz L1
    d += b"\xB8" + struct.pack("<H", STAGE2_ORG)      # mov ax, 1000h
    d += b"\xFF\xE0"                                  # jmp ax
    return bytes(d)


def split_lines(instrs, first_prefix=b"", cont_prefix=b"Q"):
    """Pack instructions into lines.  Each CR LF in the file executes as
    'or ax, imm16' and swallows the first byte of the next line, so every
    continuation line starts with a dummy byte."""
    lines, cur = [], bytearray(first_prefix)
    for ins in instrs:
        if len(cur) + len(ins) > MAXLINE:
            lines.append(bytes(cur))
            cur = bytearray(cont_prefix)
        cur += ins
    lines.append(bytes(cur))
    return lines


def build_loadcom_lines(s2):
    """Return the list of ECHO payload lines whose concatenation (each + CRLF)
    is LOAD.COM."""
    enc = bytearray()
    for b in s2:
        enc += bytes([0x40 | (b >> 4), 0x40 | (b & 15)])
    data_lines = []
    for i in range(0, len(enc), MAXLINE - 1):
        data_lines.append(b"0" + bytes(enc[i:i + MAXLINE - 1]))   # '0' is skipped by decoder

    guess = 0x100 + 200
    for _ in range(20):
        dec_addr = guess
        # data starts after the decoder line
        data_addr = dec_addr + len(decoder(0, 0)) + 2
        dec = decoder(data_addr, len(s2))
        stored = bytearray()
        patches = []
        for i, t in enumerate(dec):
            s, ops = patch_plan(t)
            stored.append(s)
            for op in ops:
                patches.append((dec_addr + i, op))
        # --- stub instructions
        ins = [b"X", b"P^"]                              # ax=0 (DOS pushed 0000), si=0
        ins.append(set_ax(KEYS[5] << 8 | KEYS[1]))       # cx = 80C0
        ins.append(b"PY")
        ins.append(b"VX")
        ins.append(set_ax(KEYS[6] << 8 | KEYS[2]))       # dx = 2040
        ins.append(b"PZ")
        first = min(p for p, _ in patches)
        bx = first - 0x21
        ins.append(b"VX")
        ins.append(set_ax(bx))
        ins.append(b"P[")                                # pop bx
        for p, (op, reg) in sorted(patches):
            while (p - bx) not in ALLOWED_SET:
                ins.append(b"C")                         # inc bx
                bx += 1
            ins.append(bytes([op, 0x47 | (reg << 3), p - bx]))
        code_lines = split_lines(ins)
        # address of decoder: after code lines, CRLF, then 'Q' + 8 x 'G'
        pos = 0x100
        for ln in code_lines:
            pos += len(ln) + 2
        actual = pos + 1 + 8
        if actual == dec_addr:
            break
        guess = actual
    else:
        raise RuntimeError("layout did not converge")
    dec_line = b"Q" + b"G" * 8 + bytes(stored)
    assert dec_line[-1:] != b"", dec_line
    lines = code_lines + [dec_line] + data_lines
    for ln in lines:
        assert ok(ln), ln
        assert len(ln) <= MAXLINE
    total = sum(len(l) + 2 for l in lines)
    assert 0x100 + total < STAGE2_ORG, "LOAD.COM too big"
    # check first data byte address
    assert 0x100 + sum(len(l) + 2 for l in code_lines + [dec_line]) == data_addr
    return lines


def build_bat(com=1, baud=9600, name="KERMIT.EXE"):
    lines = build_loadcom_lines(stage2_bytes(com, baud))
    out = bytearray(b"\r\nECHO OFF\r\n")
    for i, ln in enumerate(lines):
        out += b"ECHO " + ln + (b">" if i == 0 else b">>") + COM_NAME.encode() + b"\r\n"
    size = sum(len(l) + 2 for l in lines)
    out += b"ECHO " + COM_NAME.encode() + b" should be " + str(size).encode() + b" bytes. Next type: LOAD " + name.encode() + b"\r\n"
    return bytes(out), size


def loadcom_image(bat):
    """Simulate DOS running the batch file: return LOAD.COM bytes."""
    img = bytearray()
    for ln in bat.split(b"\r\n"):
        if ln.startswith(b"ECHO ") and COM_NAME.encode() in ln and b">" in ln:
            img += ln[5:ln.index(b">")] + b"\r\n"
    return bytes(img)


# --------------------------------------------------------------------------
# Block protocol (host side)

def frame(seq, data):
    hdr = struct.pack("<BH", seq & 0xFF, len(data))
    s = (sum(hdr) + sum(data)) & 0xFFFF
    return b"\x02" + hdr + data + struct.pack("<H", s)


def send_file(port, data, block=1024, log=print, ack_timeout=10.0):
    """port: pyserial-like object (write, read(1) honouring port.timeout)."""
    log("Waiting for the loader on the PC (type LOAD <name> there; Ctrl-C to quit)...")
    port.timeout = 1.0
    while True:
        c = port.read(1)
        if c in (b"N", b"K"):
            break
        if c == b"X":
            raise RuntimeError("PC aborted")
    blocks = [data[i:i + block] for i in range(0, len(data), block)] + [b""]
    seq = 0
    i = 0
    retries = 0
    t0 = time.time()
    while i < len(blocks):
        port.reset_input_buffer()
        port.write(frame(seq, blocks[i]))
        deadline = time.time() + ack_timeout
        reply = None
        while time.time() < deadline:
            c = port.read(1)
            if c in (b"K", b"N", b"X"):
                reply = c
                break
        if reply == b"K":
            i += 1
            seq = (seq + 1) & 0xFF
            done = min(i * block, len(data))
            rate = done / max(time.time() - t0, 0.001)
            log("\r  %d / %d bytes  (%.0f B/s, %d resends)" % (done, len(data), rate, retries), end="")
        elif reply == b"X":
            log("")
            raise RuntimeError("PC aborted the transfer (Esc pressed or disk error)")
        else:
            retries += 1
    log("\nDone: %d bytes in %.0f s." % (len(data), time.time() - t0))


def set_frame(port, spec):
    spec = spec.upper()
    port.bytesize, port.parity, port.stopbits = int(spec[0]), spec[1], int(spec[2])


def drain(port, nbytes, baud):
    """Wait until nbytes have really left the wire, not just the OS buffer."""
    port.flush()
    time.sleep(nbytes * 10.0 / baud + 0.5)


def modem_lines(port):
    try:
        return "DSR=%s CTS=%s DCD=%s RI=%s" % (int(port.dsr), int(port.cts), int(port.cd), int(port.ri))
    except Exception as e:
        return "(adapter can't report handshake lines: %s)" % e


def link_test(a):
    import serial
    port = serial.Serial(a.port, a.bat_baud, timeout=1, rtscts=False, xonxoff=False, dsrdtr=False)
    set_frame(port, a.bat_frame)
    try:
        port.dtr = True
        port.rts = True
    except (OSError, serial.SerialException):
        pass
    print("Port %s at %d %s, host DTR=1 RTS=1" % (a.port, a.bat_baud, a.bat_frame.upper()))
    print("Handshake lines seen from the other end: " + modem_lines(port))
    if a.loopback:
        pat = bytes(range(0x20, 0x7F)) * 4
        port.reset_input_buffer()
        port.write(pat)
        got = port.read(len(pat))
        print("Loopback: sent %d bytes, got %d back, %s" % (len(pat), len(got), "MATCH" if got == pat else "MISMATCH"))
        return
    print("Sending text for 30 s, starting now (so COM1 is never idle).")
    print("On the 6300 type:  COPY COM1 CON   (text should scroll by; it ends with '1 File(s) copied')")
    line = b"THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG 0123456789\r\n"
    end = time.time() + 30
    n = 0
    while time.time() < end:
        n += 1
        out = b"%03d " % n + line
        if a.char_delay:
            for ch in out:
                port.write(bytes([ch]))
                time.sleep(10.0 / a.bat_baud + a.char_delay)
                if time.time() >= end:
                    break
        else:
            port.write(out)                         # keep the line busy, no gaps
            time.sleep(len(out) * 10.0 / a.bat_baud * 0.9)
        print("\r  sent line %d   %s" % (n, modem_lines(port)), end="")
    port.write(b"\x1a")
    drain(port, 1, a.bat_baud)
    port.write(b"\x1a")
    drain(port, 1, a.bat_baud)
    print("\nSent Ctrl-Z. The 6300 should now print '1 File(s) copied'.")


DETECT_BAUDS = [2400, 9600, 1200, 4800, 300, 600, 19200, 150, 110]
DETECT_FRAMES = [(8, "N", 1), (7, "E", 1), (7, "O", 1), (8, "N", 2), (7, "N", 2), (8, "E", 1)]


def detect(a):
    """Listen while the PC repeatedly sends a known line, cycling host settings,
    to find out how the PC's COM port is actually configured."""
    import serial
    port = serial.Serial(a.port, 2400, timeout=0.2, rtscts=False, xonxoff=False, dsrdtr=False)
    try:
        port.dtr = True
        port.rts = True
    except (OSError, serial.SerialException):
        pass
    print("On the 6300 type:   ECHO THE QUICK BROWN FOX>COM1")
    print("then keep pressing F3, Enter (repeats it) every second or so until this finishes.")
    input("Press Enter here once you've typed it the first time... ")
    hits = []
    for baud in DETECT_BAUDS:
        for bits, par, stop in DETECT_FRAMES:
            tag = "%d %d%s%d" % (baud, bits, par, stop)
            try:
                port.baudrate, port.bytesize, port.parity, port.stopbits = baud, bits, par, stop
            except Exception as e:
                print("  %-12s skipped (adapter refused: %s)" % (tag, e))
                continue
            port.reset_input_buffer()
            end, got = time.time() + 3.0, b""
            while time.time() < end:
                got += port.read(256)
            txt = bytes(b & 0x7F for b in got).upper()
            good = b"QUICK" in txt or b"BROWN" in txt
            if good:
                hits.append(tag)
            print("  %-12s %4d bytes  %s %s" % (tag, len(got), "<== MATCH" if good else "",
                                                 repr(got[:40]) if got else "(nothing)  " + modem_lines(port)))
    print()
    if hits:
        print("The 6300's COM1 is set to: " + ", ".join(hits))
        print("Use it, e.g.:  --bat-baud 9600 --bat-frame 7E1")
    else:
        print("Nothing readable came back. Check that the PC end shows no error, and the cable.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", help="file to send (e.g. KERMIT.EXE)")
    ap.add_argument("--port", help="serial device, e.g. /dev/ttyUSB0 or COM3")
    ap.add_argument("--com", type=int, default=1, choices=[1, 2], help="PC side port (default 1)")
    ap.add_argument("--bat-baud", type=int, default=2400,
                    help="speed for the batch file; DOS sets COM ports to 2400 at boot (default 2400)")
    ap.add_argument("--bat-frame", default="8N1",
                    help="data bits/parity/stop bits for the batch file and --test, e.g. 7E1 (default 8N1)")
    ap.add_argument("--baud", type=int, default=9600, choices=sorted(BAUD_CODES),
                    help="speed the loader switches to for the binary (default 9600)")
    ap.add_argument("--block", type=int, default=1024, help="block size, max 4096 (default 1024)")
    ap.add_argument("--preamble", action="store_true",
                    help="stream REM filler lines until you press Enter, so COPY never sees an idle line "
                         "(use if COPY COM1 fails with a read fault / Abort, Retry, Ignore)")
    ap.add_argument("--skip-bat", action="store_true", help="LOAD.COM is already on the PC; just send the file")
    ap.add_argument("--write-bat", metavar="PATH", help="write the batch file to PATH and exit")
    ap.add_argument("--test", action="store_true",
                    help="link test: show handshake lines, then send text for 30 s and a Ctrl-Z. "
                         "Start it first, then run COPY COM1 CON on the PC to watch it arrive")
    ap.add_argument("--detect", action="store_true",
                    help="find the PC's port settings: it ECHOes text to COM1 while this cycles speeds/framing")
    ap.add_argument("--char-delay", type=float, default=0.0,
                    help="pause this many seconds after every character (for --test and the batch file); "
                         "needed when COPY COM1 fails with General Failure / overruns")
    ap.add_argument("--loopback", action="store_true",
                    help="adapter self-test: jumper pins 2 and 3 on the host end (DB9 or DB25) first")
    a = ap.parse_args()

    name = (a.file.replace("\\", "/").split("/")[-1].upper() if a.file else "KERMIT.EXE")
    bat, comsize = build_bat(a.com, a.baud, name)
    if a.write_bat:
        open(a.write_bat, "wb").write(bat + b"\x1a")
        print("Wrote %s (%d bytes). %s will be %d bytes." % (a.write_bat, len(bat) + 1, COM_NAME, comsize))
        return
    if a.detect and a.port:
        return detect(a)
    if (a.test or a.loopback) and a.port:
        return link_test(a)
    if not (a.file and a.port):
        ap.error("need FILE and --port (or --write-bat / --test / --loopback)")
    if not 1 <= a.block <= 4096:
        ap.error("--block must be 1..4096")
    data = open(a.file, "rb").read()

    import serial
    port = serial.Serial(a.port, a.bat_baud, rtscts=False, xonxoff=False, dsrdtr=False)
    set_frame(port, a.bat_frame)
    try:
        port.dtr = True     # the PC BIOS waits for DSR before it will receive
        port.rts = True
    except (OSError, serial.SerialException):
        pass

    if not a.skip_bat:
        if a.preamble:
            import threading
            ev = threading.Event()
            threading.Thread(target=lambda: (input(), ev.set()), daemon=True).start()
            print("Sending REM filler lines non-stop to keep COM1 busy.")
            print("1) On the 6300 type:   COPY COM1 %s   and press Enter." % BAT_NAME)
            print("2) Then press Enter here to send the batch file...")
            filler = b"REM " + b"-" * 70 + b"\r\n"
            while not ev.is_set():
                port.write(filler)                  # back to back: the line is never idle
                time.sleep(len(filler) * 10.0 / a.bat_baud * 0.9)
        else:
            print("1) On the 6300 type:   COPY COM1 %s   and press Enter." % BAT_NAME)
            input("2) Then press Enter here to send it (%d bytes at %d baud)... " % (len(bat) + 1, a.bat_baud))
        if a.char_delay:
            eta = len(bat) * (10.0 / a.bat_baud + a.char_delay)
            print("   Pacing %.3f s per character: about %d min %02d s." % (a.char_delay, eta // 60, eta % 60))
            for i, ch in enumerate(bat):
                port.write(bytes([ch]))
                time.sleep(10.0 / a.bat_baud + a.char_delay)
                if i % 50 == 0:
                    print("\r   %d / %d" % (i, len(bat)), end="", flush=True)
            print("\r   %d / %d" % (len(bat), len(bat)))
            port.write(b"\x1a")
        else:
            port.write(bat + b"\x1a")
        drain(port, len(bat) + 1, a.bat_baud)
        # A USB adapter can still hold the tail (incl. the Ctrl-Z) in its own
        # FIFO after flush(); send Ctrl-Z again (harmless once COPY has ended).
        port.write(b"\x1a")
        drain(port, 1, a.bat_baud)
        print("   Sent. The 6300 should say '1 File(s) copied'.")
        print("   If it doesn't, press Ctrl-Break there and run this script with --test.")
        print("3) On the 6300 type:   %s   (it builds %s, which should be %d bytes)"
              % (BAT_NAME[:-4], COM_NAME, comsize))
        print("4) Then type:          LOAD %s" % name)
    else:
        print("On the 6300 type:   LOAD %s" % name)
    port.baudrate = a.baud
    set_frame(port, "8N1")          # LOAD.COM always switches the PC to 8N1
    port.reset_input_buffer()
    send_file(port, data, a.block)
    port.close()


if __name__ == "__main__":
    main()
