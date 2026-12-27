#!/usr/bin/env python3
"""Runs the built FUJINET.SYS in a Unicorn real-mode emulator, with a fake BIOS,
8250 UART and FujiNet, and sends it the requests DOS and INT F5 callers do.

Usage: test_driver_emu.py fujinet.sys   (needs unicorn)"""
import collections
import struct
import sys

from unicorn import (
    UC_ARCH_X86, UC_HOOK_CODE, UC_HOOK_INSN, UC_HOOK_INTR, UC_MODE_16, Uc, UcError)
from unicorn.x86_const import (
    UC_X86_INS_IN, UC_X86_INS_OUT, UC_X86_REG_AX, UC_X86_REG_BX, UC_X86_REG_CS, UC_X86_REG_CX,
    UC_X86_REG_DI, UC_X86_REG_DS, UC_X86_REG_DX, UC_X86_REG_EFLAGS, UC_X86_REG_ES, UC_X86_REG_IP,
    UC_X86_REG_SI, UC_X86_REG_SP, UC_X86_REG_SS, UC_X86_REG_BP)

UART = 0x3F8
DRIVER, CALLER, DATA, STACK = 0x1000, 0x3000, 0x4000, 0x7000  # segments
STOP = 0x0F00           # where the calls return to
REQ, REQ2, CALL, CALL2 = 0x000, 0x040, 0x100, 0x400  # offsets in CALLER
TSR = 0x800
CALL_SIZE = 535
SECTOR = 512
DONE, ERROR, NOT_READY, WRITE_FAULT = 0x0100, 0x8000, 0x02, 0x0A
BUSY = 3
INPUT, OUTPUT, OUTPUT_VERIFY = 4, 8, 9
DISK, CLOCK = 0xFC, 0x45
GENERAL_REGS = (UC_X86_REG_AX, UC_X86_REG_BX, UC_X86_REG_CX, UC_X86_REG_DX, UC_X86_REG_SI,
                UC_X86_REG_DI, UC_X86_REG_BP)


def checksum(data):
    total = 0
    for byte in data:
        total += byte
        total = (total >> 8) + (total & 0xFF)
    return total & 0xFF


def far(segment, offset):
    return struct.pack("<HH", offset, segment)


class FujiNet:
    """The far end of the serial line: one disk of `sectors` sectors in every slot."""

    def __init__(self, sectors=2880):
        self.disk = bytearray(sectors * SECTOR)
        self.to_pc = collections.deque()
        self.frame = bytearray()
        self.log = []               # (device, command) of every request
        self.corrupt = set()        # sectors stored wrong
        self.max_reply = None       # a PC too slow for longer replies loses their end

    def receive(self, byte):
        if byte != 0xC0:
            self.frame.append(byte)
            return
        if self.frame:
            raw = bytes(self.frame).replace(b"\xDB\xDC", b"\xC0").replace(b"\xDB\xDD", b"\xDB")
            self.frame.clear()
            self.request(raw)

    def request(self, raw):
        device, command, length, check, fields = struct.unpack("<BBHBB", raw[:6])
        assert length == len(raw), "request frame damaged: length %d, got %d" % (length, len(raw))
        assert checksum(raw[:4] + b"\0" + raw[5:]) == check, "request frame damaged: checksum"
        self.log.append((device, command))
        payload = self.disk_request(command, raw[6:]) if device == DISK else b"\x01" + raw[6:]
        reply = struct.pack("<BBHBB", device, command, 7 + len(payload), 0, 1) + b"\0" + payload
        reply = reply[:4] + bytes([checksum(reply)]) + reply[5:]
        wire = reply.replace(b"\xDB", b"\xDB\xDD").replace(b"\xC0", b"\xDB\xDC")
        if self.max_reply and len(reply) > self.max_reply:
            wire = wire[:self.max_reply]
        self.to_pc.extend(b"\xC0" + wire + b"\xC0")

    def disk_request(self, command, body):
        slot = body[1]
        if command == 0x05:         # Info: inserted
            return struct.pack("<BBHBBHIB", 1, 1, 0, slot, 1, SECTOR, len(self.disk) // SECTOR, 0)
        if command in (0x08, 0x09):
            lba, count, length = struct.unpack("<IHH", body[2:10])
            head = struct.pack("<BBHBIH", 1, 0, 0, slot, lba, count)
            at = lba * SECTOR
            if command == 0x08:
                return head + struct.pack("<H", length) + bytes(self.disk[at:at + length])
            assert len(body) == 10 + length
            self.disk[at:at + length] = body[10:]
            for sector in self.corrupt & set(range(lba, lba + count)):
                self.disk[sector * SECTOR + 7] ^= 0x10
            return head + struct.pack("<H", length)
        return bytes([1, 0, 0, 0, slot])


class PC:
    def __init__(self, image, options=b"FUJI_PORT=1"):
        self.fn = FujiNet()
        self.console = bytearray()
        self.ticks = 0
        self.polls = 0
        self.tsr = None             # code to run once, as a timer interrupt, while a reply is due
        mu = self.mu = Uc(UC_ARCH_X86, UC_MODE_16)
        mu.mem_map(0, 0x100000)
        mu.mem_write(DRIVER << 4, image)
        mu.hook_add(UC_HOOK_INTR, self.interrupt)
        mu.hook_add(UC_HOOK_INSN, self.port_in, None, 1, 0, UC_X86_INS_IN)
        mu.hook_add(UC_HOOK_INSN, self.port_out, None, 1, 0, UC_X86_INS_OUT)
        self.strategy, self.entry = struct.unpack("<HH", image[6:10])

        self.write(CALLER, 0xC00, b"\\FUJINET.SYS " + options + b"\r\n")
        init = struct.pack("<BBBH8xB", 25, 0, 0, 0, 0) + far(0, 0) + far(CALLER, 0xC00) + b"\x03\0\0"
        assert self.device(init) == DONE, self.console.decode()

    def write(self, segment, offset, data):
        self.mu.mem_write((segment << 4) + offset, bytes(data))

    def read(self, segment, offset, length):
        return bytes(self.mu.mem_read((segment << 4) + offset, length))

    # Hooks

    def interrupt(self, mu, number, _):
        ax = mu.reg_read(UC_X86_REG_AX)
        if number == 0x10:
            self.console.append(ax & 0xFF)
        elif number == 0x21 and ax >> 8 == 0x30:
            mu.reg_write(UC_X86_REG_AX, 0x1606)     # DOS 6.22
        elif number == 0x21 and ax >> 8 == 0x25:
            self.write(0, (ax & 0xFF) * 4,
                       far(mu.reg_read(UC_X86_REG_DS), mu.reg_read(UC_X86_REG_DX)))
        else:
            raise AssertionError("unexpected INT %02Xh AX=%04Xh" % (number, ax))

    def port_in(self, mu, port, size, _):
        if port == UART + 5:
            self.polls += 1
            if self.polls % 2000 == 0:
                self.ticks += 1
                self.write(0, 0x46C, struct.pack("<H", self.ticks & 0xFFFF))
            return 0x60 | bool(self.fn.to_pc and not self.tsr)
        if port == UART:
            return self.fn.to_pc.popleft() if self.fn.to_pc else 0
        return 0

    def port_out(self, mu, port, size, value, _):
        if port == UART + 3:
            self.divisor = value & 0x80         # the data port sets the baud rate meanwhile
        elif port == UART and not self.divisor:
            self.fn.receive(value & 0xFF)

    def step(self, mu, address, size, _):
        # Interrupts are on and the driver is polling for a reply that is ready.
        if self.fn.to_pc and mu.reg_read(UC_X86_REG_EFLAGS) & 0x200:
            mu.emu_stop()

    # Calls

    def run(self):
        mu = self.mu
        while True:
            at = (mu.reg_read(UC_X86_REG_CS) << 4) + mu.reg_read(UC_X86_REG_IP)
            hook = mu.hook_add(UC_HOOK_CODE, self.step) if self.tsr else None
            mu.emu_start(at, STOP << 4)
            if hook is not None:
                mu.hook_del(hook)
            if (mu.reg_read(UC_X86_REG_CS), mu.reg_read(UC_X86_REG_IP)) == (STOP, 0):
                return
            assert self.tsr, "stopped at %04X:%04X" % (
                mu.reg_read(UC_X86_REG_CS), mu.reg_read(UC_X86_REG_IP))
            self.write(CALLER, TSR, self.tsr)
            self.tsr = None
            flags = mu.reg_read(UC_X86_REG_EFLAGS) & 0xFFFF
            self.push(flags, mu.reg_read(UC_X86_REG_CS), mu.reg_read(UC_X86_REG_IP))
            mu.reg_write(UC_X86_REG_EFLAGS, flags & ~0x200)
            mu.reg_write(UC_X86_REG_CS, CALLER)
            mu.reg_write(UC_X86_REG_IP, TSR)

    def push(self, *words):
        sp = self.mu.reg_read(UC_X86_REG_SP)
        for word in words:
            sp -= 2
            self.write(self.mu.reg_read(UC_X86_REG_SS), sp, struct.pack("<H", word))
        self.mu.reg_write(UC_X86_REG_SP, sp)

    def call(self, segment, offset, frame, ds=0x5555, **regs):
        mu = self.mu
        mu.reg_write(UC_X86_REG_SS, STACK)
        mu.reg_write(UC_X86_REG_SP, 0xFFF0)
        mu.reg_write(UC_X86_REG_DS, ds)
        for index, reg in enumerate(GENERAL_REGS):
            mu.reg_write(reg, 0x1111 * (index + 1))
        for name, value in regs.items():
            mu.reg_write(globals()["UC_X86_REG_" + name], value)
        self.push(*frame)
        mu.reg_write(UC_X86_REG_EFLAGS, 0x202)
        mu.reg_write(UC_X86_REG_CS, segment)
        mu.reg_write(UC_X86_REG_IP, offset)
        self.run()
        assert mu.reg_read(UC_X86_REG_SP) == 0xFFF0 and mu.reg_read(UC_X86_REG_SS) == STACK
        assert mu.reg_read(UC_X86_REG_DS) == ds

    def device(self, request):
        """One request the way DOS makes it, with DS at the device header, which the strategy
        routine relies on. The driver must keep every register."""
        self.write(CALLER, REQ, request)
        self.call(DRIVER, self.strategy, (STOP, 0), ds=DRIVER, ES=CALLER, BX=REQ)
        self.call(DRIVER, self.entry, (STOP, 0), ds=DRIVER)
        for index, reg in enumerate(GENERAL_REGS):
            assert self.mu.reg_read(reg) == 0x1111 * (index + 1), "register %d changed" % index
        return self.status(REQ)

    def status(self, request):
        return struct.unpack("<H", self.read(CALLER, request + 3, 2))[0]

    def count(self, request=REQ):
        return struct.unpack("<H", self.read(CALLER, request + 18, 2))[0]

    def transfer(self, command, sector, count):
        return self.device(io_request(command, sector, count))

    def f5(self):
        """INT F5h with a clock call; returns the control block."""
        self.write(CALLER, CALL, control_call())
        offset, segment = struct.unpack("<HH", self.read(0, 0xF5 * 4, 4))
        self.call(segment, offset, (0x202, STOP, 0), ES=CALLER, BX=CALL, AX=0xF502, DI=CALL_SIZE)
        assert self.mu.reg_read(UC_X86_REG_AX) == ord("C")
        return self.read(CALLER, CALL, CALL_SIZE)

    def tsr_f5(self):
        """Timer-interrupt code that makes its own INT F5h call at CALL2."""
        self.write(CALLER, CALL2, control_call())
        vector = self.read(0, 0xF5 * 4, 4)
        return (b"\x50\x53\x57\x06"                                 # push ax, bx, di, es
                + b"\xB8" + struct.pack("<H", CALLER) + b"\x8E\xC0"  # mov es, CALLER
                + b"\xB8\x02\xF5\xBB" + struct.pack("<H", CALL2)     # mov ax, F502h; mov bx, CALL2
                + b"\xBF" + struct.pack("<H", CALL_SIZE)             # mov di, CALL_SIZE
                + b"\x9C\x9A" + vector                               # pushf; call far INT F5h
                + b"\x07\x5F\x5B\x58\xCF")                           # pop es, di, bx, ax; iret

    def tsr_device(self, request):
        """Timer-interrupt code that has DOS send the driver the request at REQ2."""
        self.write(CALLER, REQ2, request)
        return (b"\x50\x53\x06\x1E"                                 # push ax, bx, es, ds
                + b"\xB8" + struct.pack("<H", DRIVER) + b"\x8E\xD8"  # mov ds, DRIVER
                + b"\xB8" + struct.pack("<H", CALLER) + b"\x8E\xC0"  # mov es, CALLER
                + b"\xBB" + struct.pack("<H", REQ2)                  # mov bx, REQ2
                + b"\x9A" + far(DRIVER, self.strategy)
                + b"\x9A" + far(DRIVER, self.entry)
                + b"\x1F\x07\x5B\x58\xCF")                           # pop ds, es, bx, ax; iret


def io_request(command, sector, count):
    return (struct.pack("<BBBH8xB", 30, 0, command, 0, 0xF0) + far(DATA, 0)
            + struct.pack("<HH", count, sector) + bytes(4) + struct.pack("<I", 0xDEADBEEF))


def control_call():
    block = struct.pack("<B4sBBBBBHH", 5, b"\0" * 4, 0, 0, CLOCK, 0x03, 0xEE, 2, 512) + b"\x01\x5A"
    return block + bytes(CALL_SIZE - len(block))


def answer(block):
    """(signature, NIO status, response) of a control block."""
    length = struct.unpack("<H", block[12:14])[0]
    return block[1:5], block[9], block[14:14 + length]


def pattern(sectors, seed):
    return b"".join(bytes((i * seed + n) & 0xFF for i in range(SECTOR)) for n in range(sectors))


ANSWERED = (b"FUJI", 0, b"\x01\x01\x5A")
REFUSED = (b"FUJI", BUSY, b"")


def commands(pc):
    return [command for device, command in pc.fn.log if device == DISK and command in (8, 9)]


def test_verified_write_reads_back_every_sector(pc):
    data = pattern(40, 7)
    pc.write(DATA, 0, data)
    assert pc.transfer(OUTPUT_VERIFY, 100, 40) == DONE and pc.count() == 40
    assert pc.fn.disk[100 * SECTOR:140 * SECTOR] == data
    assert commands(pc) == [9, 8] * 3


def test_plain_write_does_not_read_back(pc):
    pc.write(DATA, 0, pattern(40, 7))
    pc.fn.corrupt = {120}
    assert pc.transfer(OUTPUT, 100, 40) == DONE and pc.count() == 40
    assert commands(pc) == [9] * 3


def test_verify_reports_a_sector_stored_wrong(pc):
    pc.write(DATA, 0, pattern(40, 7))
    pc.fn.corrupt = {120}
    assert pc.transfer(OUTPUT_VERIFY, 100, 40) == ERROR | DONE | WRITE_FAULT
    assert pc.count() == 16


def test_failed_verify_drops_the_cached_sector(pc):
    assert pc.transfer(INPUT, 120, 1) == DONE       # now in the driver's cache
    pc.write(DATA, 0, pattern(1, 7))
    pc.fn.corrupt = {120}
    assert pc.transfer(OUTPUT_VERIFY, 120, 1) == ERROR | DONE | WRITE_FAULT and pc.count() == 0
    assert pc.transfer(INPUT, 120, 1) == DONE
    assert pc.read(DATA, 0, SECTOR) == pc.fn.disk[120 * SECTOR:121 * SECTOR]


def test_verify_on_a_pc_that_cannot_receive_a_full_batch(pc):
    data = pattern(40, 7)
    pc.write(DATA, 0, data)
    pc.fn.max_reply = 5 * SECTOR
    assert pc.transfer(OUTPUT_VERIFY, 100, 40) == DONE and pc.count() == 40
    assert pc.fn.disk[100 * SECTOR:140 * SECTOR] == data
    assert b"downshift n=4" in pc.console


def test_read_downshifts(pc):
    pc.fn.disk[100 * SECTOR:140 * SECTOR] = data = pattern(40, 9)
    pc.fn.max_reply = 5 * SECTOR
    assert pc.transfer(INPUT, 100, 40) == DONE and pc.count() == 40
    assert pc.read(DATA, 0, len(data)) == data


def test_f5_during_a_disk_transfer_is_refused(pc):
    for command in (INPUT, OUTPUT, OUTPUT_VERIFY):
        data = pattern(20, 3 + command)
        pc.fn.disk[200 * SECTOR:220 * SECTOR] = pattern(20, 11)
        pc.write(DATA, 0, data)
        pc.fn.log.clear()
        pc.tsr = pc.tsr_f5()
        assert pc.transfer(command, 200, 20) == DONE and pc.count() == 20
        assert pc.tsr is None, "the TSR never ran"
        assert answer(pc.read(CALLER, CALL2, CALL_SIZE)) == REFUSED
        assert (CLOCK, 3) not in pc.fn.log
        assert pc.read(DATA, 0, len(data)) == pc.fn.disk[200 * SECTOR:220 * SECTOR]
        assert answer(pc.f5()) == ANSWERED          # free again


def test_disk_request_during_f5_is_refused(pc):
    pc.fn.log.clear()
    pc.tsr = pc.tsr_device(io_request(INPUT, 300, 1))
    assert answer(pc.f5()) == ANSWERED
    assert pc.tsr is None, "the TSR never ran"
    assert pc.status(REQ2) == ERROR | DONE | NOT_READY
    assert pc.fn.log == [(CLOCK, 3)]
    assert pc.transfer(INPUT, 300, 1) == DONE       # free again


def test_f5_during_f5_is_refused(pc):
    pc.tsr = pc.tsr_f5()
    assert answer(pc.f5()) == ANSWERED
    assert answer(pc.read(CALLER, CALL2, CALL_SIZE)) == REFUSED


def test_request_during_a_disk_transfer_leaves_it_intact(pc):
    pc.fn.disk[200 * SECTOR:220 * SECTOR] = data = pattern(20, 11)
    pc.tsr = pc.tsr_device(io_request(INPUT, 300, 1))
    assert pc.transfer(INPUT, 200, 20) == DONE and pc.count() == 20
    assert pc.status(REQ2) == ERROR | DONE | NOT_READY
    assert pc.read(DATA, 0, len(data)) == data


def main():
    with open(sys.argv[1], "rb") as f:
        image = f.read()
    failed = 0
    for name, test in list(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            test(PC(image))
            print("ok    " + name)
        except (AssertionError, UcError) as error:
            failed += 1
            print("FAIL  %s: line %d %s" % (name, error.__traceback__.tb_next.tb_lineno, error))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
