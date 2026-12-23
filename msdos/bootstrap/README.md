# MS-DOS serial bootstrap

Gets `FUJINET.SYS` (or any other file) onto a DOS PC that has only
`COMMAND.COM`: no DEBUG, no BASIC, no MODE, no floppy with the driver on it.

The FujiNet serves it itself over the RS-232 line it normally speaks FujiBus
on (`msdos.bootstrap FUJINET.SYS` on its console; see fujinet-nio's
`docs/msdos_bootstrap.md`). The firmware reads `BOOTSTRP.BAT` and the files from
`flash:/boot/msdos/bootstrap`. From `msdos/`:

| Target | Does | Needs |
|---|---|---|
| `make bootstrap` | writes `build/dos/BOOTSTRP.BAT` (COM1, LOAD at 9600, `FUJI_BPS=115200`) | Python 3 |
| `make bootstrap-test` | runs `LOAD.COM` against the sender in the emulator | Python `unicorn` |
| `make bootstrap-stage2` | re-assembles `stage2.asm` into `sendfile.py` | `nasm` |

`PYTHON=...` picks the interpreter (one with `unicorn` for the test). The
workspace's `scripts/build.sh msdos-bootstrap-files` copies `BOOTSTRP.BAT` and
`FUJINET.SYS` into fujinet-nio's `distfiles/esp32-data/boot/msdos/bootstrap/`.

The rest of this page covers a Linux or Mac machine doing the FujiNet's part
with `sendfile.py`. It was first used on an AT&T 6300.

## From a Linux or Mac host

This gets any file onto a DOS PC that has only COMMAND.COM. All you need is a null-modem cable to a Linux or Mac machine with
Python 3.

### How it works

1. `COPY COM1 BOOTSTRP.BAT` receives a plain-text batch file. Every byte is
   printable ASCII: no Ctrl-Z, no `% < > |`, no spaces in the payload. A
   single Ctrl-Z at the end stops COPY.
2. `BOOTSTRP` runs `ECHO ...>>LOAD.COM` lines. Together they build
   LOAD.COM, a self-patching program made only of printable
   characters. It uses only 8086 instructions (none of the 186-only 60h–6Fh
   opcodes). At start-up it XOR-patches a 40-byte decoder into place. The
   decoder unpacks the real receiver to offset 1000h and jumps there. The
   receiver first checks its own checksum, since nothing checked the batch
   file on its way.
3. The batch file then runs `LOAD`, which switches COM1 to 9600 8N1, asks for
   the file by name and receives it in 1 KB blocks. Each block has a sequence
   number and a 16-bit checksum, and the PC answers ACK or NAK. Dropped or
   garbled blocks and lost ACKs are resent automatically. Press Esc on the PC
   to abort. The file is created when the first block arrives.
4. For `FUJINET.SYS` the command is
   `LOAD \FUJINET.SYS DEVICE=FUJINET.SYS FUJI_PORT=1 FUJI_BPS=115200`. Once the
   file is in, `LOAD` adds the line after the name to `\CONFIG.SYS`, creating
   it if needed, unless a `DEVICE` line there already loads `FUJINET.SYS`. Run
   it on the drive the PC boots from.

### Cable

Use a null-modem cable, or a null-modem adapter on your USB-serial cable. The
PC BIOS only receives while **DSR** is asserted, so the host's DTR must be
wired to the PC's DSR (a "full handshake" null modem does this). If COPY
never receives anything, either the cable is missing that wire, or COM1
isn't connected at all. A jumper from DTR to DSR on the PC side
(DB-25 pins 20 and 6) fixes the wiring case.

### Steps

On the host (needs `pip install pyserial`):

```
python3 sendfile.py --port /dev/ttyUSB0 FUJINET.SYS
```

Then follow its prompts:

| On the PC | On the host |
|---|---|
| `COPY COM1 BOOTSTRP.BAT` (Enter) | press Enter (sends the batch file at 2400 baud, about 15 s) |
| wait for `1 File(s) copied` | |
| `BOOTSTRP` (builds LOAD.COM and runs it) | the transfer starts on its own; dots on the PC = blocks |
| `CONFIG.SYS updated.`: reboot | |

The transfer runs at about 900 bytes/s at 9600 baud: about 1 minute for
50 KB, about 6 minutes for 300 KB. After that, LOAD.COM can bring over any other file the
same way:

```
python3 sendfile.py --port /dev/ttyUSB0 --skip-bat SOMEFILE.EXE
LOAD SOMEFILE.EXE          (on the PC)
```

### If something goes wrong

* **AT&T 6300:** COM1 is 2400 8N1, but DOS's COM1 driver
  can't keep up with back-to-back characters: "General failure" (overrun).
  Pace the batch file with `--char-delay`. Find the smallest value that works
  with `--test --char-delay N` + `COPY COM1 CON`, then use it for the real send.
  Idle gaps are fine on this machine, so `--preamble` isn't needed.

* **COPY never says "1 File(s) copied"**: press Ctrl-Break on the PC (reboot
  if it won't stop), then narrow it down:
  1. `python3 sendfile.py --port /dev/ttyUSB0 --loopback` with pins 2 and 3
     jumpered on the adapter's own connector proves the adapter works.
  2. Start `python3 sendfile.py --port /dev/ttyUSB0 --test` first (it
     streams text for 30 s), then type `COPY COM1 CON` on the PC. Readable text means the link is fine. Garbage means
     the baud rate is wrong (try `--bat-baud 1200` / `9600`). Nothing at
     all usually means DSR isn't reaching the PC, i.e. the cable (see
     *Cable* above). The DSR/CTS/DCD figures the test prints are what the
     host sees from the PC side.

* **COPY says "General failure" or "Read fault … Abort, Retry, Ignore"** (some DOS versions treat an
  idle port as an error): press A, then re-run the sender with `--preamble`.
  The sender then streams lines of `:` first, so start it **before** typing
  COPY. A batch file skips them as labels.
* **COPY never ends the second time**: COM1 is no longer at the speed DOS set
  at boot. `LOAD` puts it back when it exits, but `FUJINET.SYS` (115200) and
  other serial programs do not. Reboot, without `FUJINET.SYS` if it is loaded,
  or use `MODE COM1:2400,N,8,1` if the PC has `MODE`.
* **"LOAD.COM is damaged"**: characters were lost on the way. Send the batch
  file again, with `--char-delay` (firmware: a larger `char_delay_ms`).
* **Junk or "Bad command" on the first line when BOOTSTRP runs** is normal. COPY
  can pick up NUL bytes while it waits, and the batch file starts with a
  throw-away line to absorb them.
* **"General failure" as soon as data arrives**: the PC's port isn't at the
  speed/framing you're sending. Run `python3 sendfile.py --port /dev/ttyUSB0 --detect`,
  type `ECHO THE QUICK BROWN FOX>COM1` on the PC and keep pressing F3, Enter.
  The script cycles through speeds and framings and reports which one decodes.
  Then pass it on, e.g. `--bat-baud 9600 --bat-frame 7E1`. LOAD.COM sets 8N1
  itself afterwards.
* **Garbage instead of text** means the speed is wrong. DOS sets COM1 to
  2400 8N1 at boot. If yours differs, try `--bat-baud 1200` or `--bat-baud 9600`.
* **The transfer keeps resending** at 9600: use `--baud 4800` or `--baud 2400`.
  That value is baked into LOAD.COM, so re-send the batch file first.
* **Using COM2**: add `--com 2` and type `COPY COM2 BOOTSTRP.BAT` instead.
* `python3 sendfile.py --write-bat BOOTSTRP.BAT` writes the batch file so you
  can read it; `make bootstrap` writes the one for the default settings (COM1,
  9600) to `build/dos/BOOTSTRP.BAT`.

### Archives

There is no unzip on the PC yet, so unpack archives on the host and send the
files one at a time. A good first file is a serial file-transfer program
such as MS-DOS Kermit (<https://kermitproject.org/msk.html>), which can then
bring over everything else.

## Files

* `sendfile.py`: host sender. It has the receiver built in and generates the
  batch file.
* `stage2.asm`: source of the receiver (`nasm -f bin`); `make bootstrap-stage2`
  re-assembles it and embeds it in the sender.
* `test_emu.py`: runs LOAD.COM in a Unicorn real-mode emulator with fake
  DOS, BIOS and 8250 UART against the real sender code. It covers dropped
  bytes, a corrupted byte, a lost ACK, a truncated frame, line noise and odd
  file sizes (`pip install unicorn`; `make bootstrap-test`).

## Not tested on real hardware

The emulator doesn't model the 8086's 6-byte prefetch queue. To stay clear
of it, the code puts at least 11 bytes between the last self-patch and the
first patched byte. The emulator also can't show how AT&T's MS-DOS handles
`ECHO` and `COPY COM1`. The design follows the MS-DOS 3.3/4.0 source
(ECHO prints the command tail verbatim; the AUX driver initialises COM1 to
2400 8N1).
