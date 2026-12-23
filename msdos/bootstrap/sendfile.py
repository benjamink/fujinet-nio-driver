#!/usr/bin/env python3
"""
sendfile.py - bootstrap any file onto a DOS PC that has nothing but
COMMAND.COM, over a serial cable.

Step 1  the PC runs   COPY COM1 BOOTSTRP.BAT   and this script sends a plain-text
        batch file (printable ASCII only, no Ctrl-Z inside, ends with Ctrl-Z).
Step 2  the PC runs   BOOTSTRP   which ECHOes a self-patching printable program
        into LOAD.COM and runs it. This script sends it the real binary in
        checksummed 1 KB blocks with ACK/NAK and automatic resends.
Step 3  for FUJINET.SYS, LOAD.COM then adds its DEVICE line to CONFIG.SYS,
        unless one is there.

Needs Python 3 and pyserial (pip install pyserial).

    python3 sendfile.py --port /dev/ttyUSB0 FUJINET.SYS
    python3 sendfile.py --write-bat BOOTSTRP.BAT        # just write the batch file
"""

import argparse
import struct
import time

# --------------------------------------------------------------------------
# Stage 2: the real receiver (stage2.asm, assembled with nasm, org 1000h).
# Bytes 2-3 = sum of the bytes from 4 on, byte 4 = COM port number (0 = COM1),
# byte 5 = INT 14h init byte, byte 6 = the one that puts the port back on exit.
STAGE2_HEX = "eb05000000e3a3fcfbbcfeffbe0410b9930531db30e4ac01c3e2fb3b1e02107406bad213e96a03be8100ac3c2074fb3c0974f74e3c207306ba0414e9530389368f1589369115ac3c5c74f73c3a74f33c2077f3c644ff003c0d7412ac3c2074f73c0974f33c0d74054e89369315a00510e841038a1e041030ffd1e3b840008ec0268b1709d27506bac414e9040389168d154230c0ee83c203b003eeba2d14e88d02e8c602803e861500751bb03fe8c3028b369115ac08c07408e86702e8b402ebf3b00de8ad02b04ee8a802b93700e8620272ce3c0274193c5875f0803e86150075e9b90200e84b0273b7ba5414e9a102b91200e83d0272a9a2881530e489c5e83102729d88c330e401c5e82602729288c730e401c581fb00107786891e8915bf002009db7412e80a027303e973ff88054730e401c54bebeae8f8017303e961ff88c3e8ee017303e957ff88c739eb7403e94effa088153a068715740dfec03a0687157403e93affeb3e803e86150075168b168f15b43c31c9cd21ba8b147233a38b15fe0686158b0e8915e32eb4408b1e8b15ba0020cd21721639c87512fe068715b22eb402cd21b04be8c701e91cffbaa114b058e8bc01e9d701e83c0172f0b04be8af01ba7414e86401833e9315007503e9e1001e07babf13b8023dcd21731083f8027508b43c31c9cd217303e9d300a38b1589c3b43fb900c0ba0020cd2172ec39c874e889c1bf0020e307b01af2ae75014f893e9515c6050dbe00203b369515734eac3c2076f54ebfcb13e8d900722fac3c0d74e73c0a74e33c20760c3c3d74083c5c74043c3a75e78b3e9115e8b70072de803c2077d9e89e00baff14eb523b369515730bac3c0d74b23c0a74aeebef8b3e951581ff0020740a807dff0a7404b80d0aab8b369315acaa3c0d75fab00aaae8490089f98b16951529d1b440cd21721a39c87516e84800e84c007214ba2315e87900e8e900b8004ccd21e81e00e82f00ba5315e865008b369315ac88c2b402cd213c0d75f5ba8415e9b3008b16951581ea002031c98b1e8b15b80042cd21c331c9b440cd21c331db871e8b1509db7404b43ecd21c3568a054708c07410e8100088c4ace80a0038e074ec5ef9c358f8c33c6172063c7a77022c20c3b409cd21c35352268b1e6c008b168d1583c205eca801751bb401cd167408b400cd163c1b743526a16c0029d839c872dcf9eb068b168d15ecf85a5bc3b90200e8c3ff73f8c352508b168d1583c205eca82074fb588b168d15ee5ac3b058e8e5ffbad81452e864ff5ae895ffe80500b8014ccd218b168d1509d2741583c205eca84074fba006108a16041030f6b400cd14c35c434f4e4649472e53595300444556494345004c4f41442e434f4d2069732064616d616765642e20436f7079207468652062617463682066696c6520616761696e2e0d0a2455736167653a204c4f41442066696c656e616d65205b434f4e4649472e535953206c696e655d0d0a2457616974696e6720666f72207468652046756a694e657420284573632061626f727473290d0a245468652046756a694e657420686173206e6f20737563682066696c652e0d0a240d0a5472616e7366657220636f6d706c6574652e0d0a2443616e6e6f74206372656174652066696c652e0d0a240d0a4469736b207772697465206572726f7220286469736b2066756c6c3f292e0d0a244e6f207375636820434f4d20706f72742e0d0a240d0a41626f727465642e205468652066696c65206973206e6f7420636f6d706c6574652e0d0a24434f4e4649472e53595320697320616c726561647920757020746f20646174652e0d0a24434f4e4649472e53595320757064617465642e20526573746172742074686520504320746f207573652069742e0d0a2443616e6e6f742075706461746520434f4e4649472e5359532e204164642074686973206c696e6520746f2069743a0d0a240a240000000000000000000000000000000000"
STAGE2_ORG = 0x1000

BAT_NAME = "BOOTSTRP.BAT"
COM_NAME = "LOAD.COM"
DRIVER = "FUJINET.SYS"

# Characters that are safe inside an unquoted ECHO line in a DOS batch file.
BANNED = set(b' "%<>|,;=/')
ALLOWED = [b for b in range(0x21, 0x7F) if b not in BANNED]
ALLOWED_SET = set(ALLOWED)
MAXLINE = 90            # chars of payload per ECHO line (DOS limit is ~127 total)

BAUD_CODES = {110: 0, 150: 1, 300: 2, 600: 3, 1200: 4, 2400: 5, 4800: 6, 9600: 7}


def ok(bs):
    return all(b in ALLOWED_SET for b in bs)


def stage2_bytes(com, baud, bat_baud):
    s2 = bytearray(bytes.fromhex(STAGE2_HEX))
    s2[4] = com - 1
    s2[5] = (BAUD_CODES[baud] << 5) | 0x03      # N, 1 stop, 8 data bits
    s2[6] = (BAUD_CODES[bat_baud] << 5) | 0x03
    s2[2:4] = struct.pack("<H", sum(s2[4:]) & 0xFFFF)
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


def load_command(com=1, name=DRIVER, bps=115200):
    """The LOAD command the batch file ends with. The driver goes to the root of
    the current drive, where CONFIG.SYS is, and gets a line in it."""
    if name != DRIVER:
        return "LOAD " + name
    return "LOAD \\%s DEVICE=%s FUJI_PORT=%d FUJI_BPS=%d" % (name, name, com, bps)


def build_bat(com=1, baud=9600, name=DRIVER, bps=115200, bat_baud=2400):
    lines = build_loadcom_lines(stage2_bytes(com, baud, bat_baud))
    out = bytearray(b"\r\nECHO OFF\r\nECHO Building " + COM_NAME.encode() + b"...\r\n")
    for i, ln in enumerate(lines):
        out += b"ECHO " + ln + (b">" if i == 0 else b">>") + COM_NAME.encode() + b"\r\n"
    size = sum(len(l) + 2 for l in lines)
    out += load_command(com, name, bps).encode() + b"\r\n"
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


def read_reply(port):
    """One byte from the loader. The '?NAME' CR it puts before an 'N' until the
    first block is in is skipped: this script has one file to send."""
    c = port.read(1)
    if c != b"?":
        return c
    for _ in range(13):
        if port.read(1) in (b"", b"\r"):
            break
    return b""


def send_file(port, data, block=1024, log=print, ack_timeout=10.0):
    """port: pyserial-like object (write, read(1) honouring port.timeout)."""
    log("Waiting for the loader on the PC (Ctrl-C to quit)...")
    port.timeout = 1.0
    while True:
        c = read_reply(port)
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
            c = read_reply(port)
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
    print("On the PC type:  COPY COM1 CON   (text should scroll by; it ends with '1 File(s) copied')")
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
    print("\nSent Ctrl-Z. The PC should now print '1 File(s) copied'.")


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
    print("On the PC type:   ECHO THE QUICK BROWN FOX>COM1")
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
        print("The PC's COM1 is set to: " + ", ".join(hits))
        print("Use it, e.g.:  --bat-baud 9600 --bat-frame 7E1")
    else:
        print("Nothing readable came back. Check that the PC end shows no error, and the cable.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", help="file to send (e.g. FUJINET.SYS)")
    ap.add_argument("--port", help="serial device, e.g. /dev/ttyUSB0 or COM3")
    ap.add_argument("--com", type=int, default=1, choices=[1, 2], help="PC side port (default 1)")
    ap.add_argument("--bat-baud", type=int, default=2400, choices=sorted(BAUD_CODES),
                    help="speed for the batch file, which LOAD.COM leaves the port at; "
                         "DOS sets COM ports to 2400 at boot (default 2400)")
    ap.add_argument("--bat-frame", default="8N1",
                    help="data bits/parity/stop bits for the batch file and --test, e.g. 7E1 (default 8N1)")
    ap.add_argument("--baud", type=int, default=9600, choices=sorted(BAUD_CODES),
                    help="speed the loader switches to for the binary (default 9600)")
    ap.add_argument("--bps", type=int, default=115200,
                    help="FUJI_BPS in the CONFIG.SYS line for %s (default 115200)" % DRIVER)
    ap.add_argument("--block", type=int, default=1024, help="block size, max 4096 (default 1024)")
    ap.add_argument("--preamble", action="store_true",
                    help="stream filler lines of ':' until you press Enter, so COPY never sees an idle line "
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

    name = (a.file.replace("\\", "/").split("/")[-1].upper() if a.file else DRIVER)
    bat, comsize = build_bat(a.com, a.baud, name, a.bps, a.bat_baud)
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
            print("Sending filler lines non-stop to keep COM1 busy.")
            print("1) On the PC type:   COPY COM1 %s   and press Enter." % BAT_NAME)
            print("2) Then press Enter here to send the batch file...")
            filler = b":" * 74 + b"\r\n"            # labels, wherever COPY joins in
            while not ev.is_set():
                port.write(filler)                  # back to back: the line is never idle
                time.sleep(len(filler) * 10.0 / a.bat_baud * 0.9)
        else:
            print("1) On the PC type:   COPY COM1 %s   and press Enter." % BAT_NAME)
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
        print("   Sent. The PC should say '1 File(s) copied'.")
        print("   If it doesn't, press Ctrl-Break there and run this script with --test.")
        print("3) On the PC type:   %s   (it builds %s, %d bytes, and runs it)"
              % (BAT_NAME[:-4], COM_NAME, comsize))
    else:
        print("On the PC type:   LOAD %s" % name)
    port.baudrate = a.baud
    set_frame(port, "8N1")          # LOAD.COM always switches the PC to 8N1
    port.reset_input_buffer()
    send_file(port, data, a.block)
    port.close()


if __name__ == "__main__":
    main()
