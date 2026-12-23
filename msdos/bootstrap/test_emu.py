#!/usr/bin/env python3
"""End-to-end test: run LOAD.COM (as produced by BOOTSTRP.BAT) in a unicorn 8086
real-mode emulator with fake DOS/BIOS/8250 UART, and drive it with the real
sender code over a fake serial link with fault injection."""
import collections, os, random, struct, sys, threading, time
from unicorn import *
from unicorn.x86_const import *
import sendfile as sk

SEG = 0x2000
LIN = SEG << 4
BASE = 0x3F8
SAFE_STUB_OPS = set(range(0x50, 0x60)) | {0x43, 0x47, 0x2D, 0x35, 0x30, 0x28, 0x0D}


# The port runs at 9600 for the transfer and is back at DOS's 2400 afterwards, for the next COPY COM1.
RATES = [(0, 0xE3), (0, 0xA3)]


class Link:
    def __init__(self):
        self.to_pc = collections.deque()
        self.to_host = collections.deque()
        self.cv = threading.Condition()


class FakeSerial:
    """Host side of the link, pyserial-ish, with fault injection per frame."""
    def __init__(self, link, faults):
        self.l, self.timeout, self.faults, self.nframe = link, 1.0, faults, 0
        self.drop_next_ack = False

    def write(self, data):
        data = bytearray(data)
        f = self.faults.get(self.nframe)
        if f == "drop_mid":
            del data[len(data) // 2: len(data) // 2 + 10]
        elif f == "flip":
            data[len(data) // 3] ^= 0x55
        elif f == "truncate":
            data = data[:-3]
        elif f == "lose_ack":
            self.drop_next_ack = True
        elif f == "garbage_before":
            data = bytearray(os.urandom(300)) + data
        if f:
            print("\n  [fault %s on frame write #%d]" % (f, self.nframe))
        self.nframe += 1
        with self.l.cv:
            self.l.to_pc.extend(data)

    def read(self, n=1):
        end = time.time() + self.timeout
        with self.l.cv:
            while not self.l.to_host:
                left = end - time.time()
                if left <= 0:
                    return b""
                self.l.cv.wait(left)
            c = bytes([self.l.to_host.popleft()])
        if c == b"K" and self.drop_next_ack:
            self.drop_next_ack = False
            print("\n  [dropped K]")
            return self.read(n)
        return c

    def reset_input_buffer(self):
        with self.l.cv:
            self.l.to_host.clear()


class PC:
    def __init__(self, com_image, link, args=b" FUJINET.SYS", files=None, full=(), readonly=()):
        self.link, self.files, self.out, self.exit = link, dict(files or {}), bytearray(), None
        self.full, self.readonly = full, readonly    # names whose writes run out of disk / opens are refused
        self.handles = {}                            # handle -> [name, position]
        self.t0 = time.monotonic()
        self.uart_init = []                          # (port, setting) of each INT 14h init
        self.stub_ops = []
        mu = self.mu = Uc(UC_ARCH_X86, UC_MODE_16)
        mu.mem_map(0, 0x100000)
        mu.mem_write(0x400, struct.pack("<HHHH", BASE, 0, 0, 0))
        # fill program segment with garbage to prove no zero assumptions
        mu.mem_write(LIN, os.urandom(0x10000))
        mu.mem_write(LIN, b"\xCD\x20" + b"\x00" * 0x7E)
        mu.mem_write(LIN + 0x80, bytes([len(args)]) + args + b"\r")
        mu.mem_write(LIN + 0x100, com_image)
        mu.mem_write(LIN + 0xFFFE, b"\x00\x00")
        for r in (UC_X86_REG_CS, UC_X86_REG_DS, UC_X86_REG_ES, UC_X86_REG_SS):
            mu.reg_write(r, SEG)
        mu.reg_write(UC_X86_REG_SP, 0xFFFE)
        mu.reg_write(UC_X86_REG_AX, 0)
        for r in (UC_X86_REG_BX, UC_X86_REG_CX, UC_X86_REG_DX, UC_X86_REG_SI,
                  UC_X86_REG_DI, UC_X86_REG_BP):
            mu.reg_write(r, random.randrange(65536))
        mu.hook_add(UC_HOOK_INTR, self.intr)
        mu.hook_add(UC_HOOK_INSN, self.inp, None, 1, 0, UC_X86_INS_IN)
        mu.hook_add(UC_HOOK_INSN, self.outp, None, 1, 0, UC_X86_INS_OUT)
        mu.hook_add(UC_HOOK_CODE, self.code, None, LIN + 0x100, LIN + 0xFFF)

    def code(self, mu, addr, size, _):
        self.stub_ops.append(mu.mem_read(addr, 1)[0])

    def tick(self):
        t = int((time.monotonic() - self.t0) * 18.2) & 0xFFFF
        self.mu.mem_write(0x46C, struct.pack("<H", t))

    def setflag(self, bit, v):
        f = self.mu.reg_read(UC_X86_REG_EFLAGS)
        self.mu.reg_write(UC_X86_REG_EFLAGS, (f | (1 << bit)) if v else (f & ~(1 << bit)))

    def inp(self, mu, port, size, _):
        if port == BASE + 5:
            self.tick()
            with self.link.cv:
                return 0x60 | (1 if self.link.to_pc else 0)
        if port == BASE:
            with self.link.cv:
                return self.link.to_pc.popleft() if self.link.to_pc else 0
        return 0

    def outp(self, mu, port, size, value, _):
        if port == BASE:
            with self.link.cv:
                self.link.to_host.append(value & 0xFF)
                self.link.cv.notify_all()

    def asciiz(self, off):
        b = self.mu.mem_read(LIN + off, 128)
        return bytes(b[:b.index(0)]).decode()

    def done(self, ax=None, err=None):
        """DOS's answer: AX and carry."""
        value = err if err is not None else ax
        if value is not None:
            self.mu.reg_write(UC_X86_REG_AX, value)
        self.setflag(0, err is not None)

    def open(self, name):
        handle = min(set(range(5, 20)) - set(self.handles))
        self.handles[handle] = [name, 0]
        self.done(handle)

    def intr(self, mu, intno, _):
        ah = mu.reg_read(UC_X86_REG_AH)
        if intno == 0x16:
            self.tick()
            if ah == 1:
                self.setflag(6, True)        # ZF=1: no key
            return
        if intno == 0x14:
            self.uart_init.append((mu.reg_read(UC_X86_REG_DX), mu.reg_read(UC_X86_REG_AL)))
            return
        if intno == 0x20:
            self.exit = 0; mu.emu_stop(); return
        if intno != 0x21:
            raise RuntimeError("unexpected INT %02x" % intno)
        dx = mu.reg_read(UC_X86_REG_DX)
        bx, cx = mu.reg_read(UC_X86_REG_BX), mu.reg_read(UC_X86_REG_CX)
        if ah == 0x3C:
            name = self.asciiz(dx)
            self.files[name] = bytearray()
            self.open(name)
        elif ah == 0x3D:
            name = self.asciiz(dx)
            if name not in self.files:
                self.done(err=2)
            elif name in self.readonly:
                self.done(err=5)
            else:
                self.open(name)
        elif ah == 0x3E:
            del self.handles[bx]
            self.done()
        elif ah == 0x3F:
            name, pos = self.handles[bx]
            got = bytes(self.files[name][pos:pos + cx])
            mu.mem_write(LIN + dx, got)
            self.handles[bx][1] += len(got)
            self.done(len(got))
        elif ah == 0x40:
            name, pos = self.handles[bx]
            f = self.files[name] = bytearray(self.files[name])
            if cx == 0:
                del f[pos:]
            elif name in self.full:
                cx //= 2
            f[pos:pos + cx] = mu.mem_read(LIN + dx, cx)
            self.handles[bx][1] += cx
            self.done(cx)
        elif ah == 0x42:
            assert mu.reg_read(UC_X86_REG_AL) == 0
            self.handles[bx][1] = cx << 16 | dx
            self.done()
        elif ah == 0x09:
            b = mu.mem_read(LIN + dx, 200); s = bytes(b[:b.index(b"$")])
            self.out += s; sys.stdout.write("\n  PC> " + s.decode().strip()); sys.stdout.flush()
        elif ah == 0x02:
            self.out.append(mu.reg_read(UC_X86_REG_DL))
        elif ah == 0x4C:
            self.exit = mu.reg_read(UC_X86_REG_AL); mu.emu_stop()
        else:
            raise RuntimeError("unexpected INT 21 AH=%02x" % ah)

    def run(self):
        try:
            self.mu.emu_start(LIN + 0x100, 0, timeout=0, count=0)
        except UcError as e:
            ip = self.mu.reg_read(UC_X86_REG_IP)
            self.err = "%s at IP=%04x" % (e, ip)
            print("\nEMU ERROR", self.err)


def run_case(name, faults, size=20000, block=1024, junk=37):
    print("=== %s ===" % name)
    bat, comsize = sk.build_bat(1, 9600, "FUJINET.SYS")
    stream = bat + b"\x1a"
    # sanity: every byte of the serial stream is printable ASCII / CR / LF until ^Z
    assert all(0x20 <= b < 0x7F or b in (13, 10) for b in bat)
    assert b"\x1a" not in bat
    for ln in bat.split(b"\r\n"):
        assert len(ln) <= 120, len(ln)
    # COPY COM1: timeout NULs before data, stops at ^Z
    copied = b"\x00" * junk + stream[:stream.index(b"\x1a")]
    img = sk.loadcom_image(copied)
    assert len(img) == comsize, (len(img), comsize)
    link = Link()
    pc = PC(img, link)
    th = threading.Thread(target=pc.run, daemon=True); th.start()
    data = os.urandom(size)
    port = FakeSerial(link, faults)
    t = time.time()
    sk.send_file(port, data, block, ack_timeout=6.0)
    th.join(10)
    got = bytes(pc.files.get("FUJINET.SYS", b""))
    bad_ops = [hex(o) for o in set(pc.stub_ops) if 0x60 <= o <= 0x6F]
    print("\n  result: exit=%s file_ok=%s (%d bytes) uart_init=%s 186+ opcodes:%s  %.1fs"
          % (pc.exit, got == data, len(got), pc.uart_init, bad_ops or "none", time.time() - t))
    assert got == data and pc.exit == 0 and not bad_ops and pc.uart_init == RATES
    return pc


def run_refused(name, says, args=b" FUJINET.SYS", damage=False, reply=None):
    """LOAD gives up with 1, says why, and leaves the copy already on the disk alone."""
    print("=== %s ===" % name)
    img = bytearray(sk.loadcom_image(sk.build_bat()[0]))
    if damage:
        img[-200] ^= 1
    link, old = Link(), {"FUJINET.SYS": b"old"}
    pc = PC(bytes(img), link, args=args, files=old)
    th = threading.Thread(target=pc.run, daemon=True); th.start()
    if reply:
        asked = b""
        while not asked.endswith(b"\rN"):
            with link.cv:
                while not link.to_host:
                    assert link.cv.wait(10)
                asked += bytes([link.to_host.popleft()])
        assert asked == b"?FUJINET.SYS\rN", asked
        with link.cv:
            link.to_pc.extend(reply)
    th.join(10)
    print("\n  result: exit=%s" % pc.exit)
    assert pc.exit == 1 and pc.files == old and not pc.handles and says in pc.out
    assert pc.uart_init == (RATES if reply else []), pc.uart_init


LINE = b"DEVICE=FUJINET.SYS FUJI_PORT=1 FUJI_BPS=115200\r\n"
UPDATED, SAME, CANNOT = b"CONFIG.SYS updated.", b"CONFIG.SYS is already up to date.", b"Cannot update CONFIG.SYS."


def run_config(name, before, after, says, **kw):
    """The LOAD command the batch file ends with, against a CONFIG.SYS."""
    print("=== CONFIG.SYS: %s ===" % name)
    bat, _ = sk.build_bat()
    command = bat.split(b"\r\n")[-2]
    assert command.startswith(b"LOAD ")
    link = Link()
    pc = PC(sk.loadcom_image(bat), link, args=command[4:],
            files={} if before is None else {"\\CONFIG.SYS": before}, **kw)
    th = threading.Thread(target=pc.run, daemon=True); th.start()
    sk.send_file(FakeSerial(link, {}), b"driver", ack_timeout=6.0)
    th.join(10)
    got = bytes(pc.files["\\CONFIG.SYS"])
    print("\n  result: exit=%s %r" % (pc.exit, got[-120:]))
    assert pc.files["\\FUJINET.SYS"] == b"driver" and not pc.handles
    assert got == after and says in pc.out, (got, after)
    assert pc.exit == (1 if says == CANNOT else 0) and pc.uart_init == RATES
    assert says != CANNOT or LINE in pc.out


def run_configs():
    run_config("none", None, LINE, UPDATED)
    run_config("empty", b"", LINE, UPDATED)
    run_config("other lines", b"FILES=20\r\n", b"FILES=20\r\n" + LINE, UPDATED)
    run_config("last line not ended", b"FILES=20", b"FILES=20\r\n" + LINE, UPDATED)
    run_config("ends in Ctrl-Z", b"FILES=20\r\n\x1ajunk" * 20, b"FILES=20\r\n" + LINE, UPDATED)
    run_config("larger than one block", b"REM filler\r\n" * 2000, b"REM filler\r\n" * 2000 + LINE, UPDATED)
    for near in (b"REM DEVICE=FUJINET.SYS\r\n", b"DEVICE=MYFUJINET.SYS\r\n", b"DEVICE=FUJINET.SYS2\r\n",
                 b"DEVICE=ANSI.SYS\r\nSHELL=FUJINET.SYS\r\n"):
        run_config("not the driver: %r" % near, near, near + LINE, UPDATED)
    for there in (LINE, b"FILES=20\r\n\r\n  device = c:\\dos\\fujinet.sys fuji_port=2\r\nBUFFERS=9\r\n",
                  b"DEVICEHIGH=\\FUJINET.SYS", b"DEVICE=ANSI.SYS\nDEVICE=FUJINET.SYS\n"):
        run_config("already there: %r" % there, there, there, SAME)
    run_config("read-only", b"FILES=20\r\n", b"FILES=20\r\n", CANNOT, readonly=("\\CONFIG.SYS",))
    run_config("disk full", b"FILES=20\r\n", b"FILES=20\r\n", CANNOT, full=("\\CONFIG.SYS",))
    run_config("too big", b"X" * 0xC000, b"X" * 0xC000, CANNOT)


if __name__ == "__main__":
    run_refused("no filename", b"Usage: LOAD filename", args=b"")
    run_refused("damaged LOAD.COM", b"LOAD.COM is damaged", damage=True)
    run_refused("not on the FujiNet", b"no such file", reply=b"X")
    run_configs()
    run_case("clean", {}, size=20000)
    run_case("faults", {2: "drop_mid", 4: "flip", 6: "lose_ack", 8: "truncate", 10: "garbage_before"},
             size=15000)
    run_case("odd size, 4K blocks", {}, size=4096 * 3 + 7, block=4096)
    print("ALL OK")
