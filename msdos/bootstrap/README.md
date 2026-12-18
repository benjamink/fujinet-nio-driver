# MS-DOS serial bootstrap

Gets `FUJINET.SYS` (or any other file) onto a DOS PC that has only
`COMMAND.COM`: no DEBUG, no BASIC, no MODE, no floppy with the driver on it.

The FujiNet serves it itself over the RS-232 line it normally speaks FujiBus
on (`msdos.bootstrap FUJINET.SYS` on its console; see fujinet-nio's
`docs/msdos_bootstrap.md`). The firmware reads `MKLOAD.BAT` and the files from
`flash:/boot/msdos/bootstrap`. From `msdos/`:

| Target | Does | Needs |
|---|---|---|
| `make bootstrap` | writes `build/dos/MKLOAD.BAT` (COM1, LOAD at 9600) | Python 3 |
| `make bootstrap-test` | runs `LOAD.COM` against the sender in the emulator | Python `unicorn` |
| `make bootstrap-stage2` | re-assembles `stage2.asm` into `sendkermit.py` | `nasm` |

`PYTHON=...` picks the interpreter (one with `unicorn` for the test). The
workspace's `scripts/build.sh msdos-bootstrap-files` copies `MKLOAD.BAT` and
`FUJINET.SYS` into fujinet-nio's `distfiles/esp32-data/boot/msdos/bootstrap/`.

The rest of this page is the bootstrap as it started: a Linux or Mac machine
playing the FujiNet's part with `sendkermit.py`, first used to get Kermit onto
an AT&T 6300.

## From a Linux or Mac host

This gets any binary (MS-DOS Kermit, for example) onto a DOS PC that has only
COMMAND.COM. All you need is a null-modem cable to a Linux or Mac machine with
Python 3.

### How it works

1. `COPY COM1 MKLOAD.BAT` receives a plain-text batch file. Every byte is
   printable ASCII: no Ctrl-Z, no `% < > |`, no spaces in the payload. A
   single Ctrl-Z at the end stops COPY.
2. `MKLOAD` runs about 20 `ECHO ...>>LOAD.COM` lines. Together they build
   LOAD.COM (1554 bytes), a self-patching program made only of printable
   characters. It uses only 8086 instructions (none of the 186-only 60h–6Fh
   opcodes). At start-up it XOR-patches a 40-byte decoder into place. The
   decoder unpacks the real 650-byte receiver to offset 1000h and jumps there.
3. `LOAD KERMIT.EXE` switches COM1 to 9600 8N1 and receives the file in 1 KB
   blocks. Each block has a sequence number and a 16-bit checksum, and the PC
   answers ACK or NAK. Dropped or garbled blocks and lost ACKs are resent
   automatically. Press Esc on the 6300 to abort.

### Cable

Use a null-modem cable, or a null-modem adapter on your USB-serial cable. The
PC BIOS only receives while **DSR** is asserted, so the host's DTR must be
wired to the 6300's DSR (a "full handshake" null modem does this). If COPY
never receives anything, either the cable is missing that wire, or COM1
isn't connected at all. A jumper from DTR to DSR on the 6300 side
(DB-25 pins 20 and 6) fixes the wiring case.

### Steps

On the host (needs `pip install pyserial`):

```
python3 sendkermit.py --port /dev/ttyUSB0 KERMIT.EXE
```

Then follow its prompts:

| On the 6300 | On the host |
|---|---|
| `COPY COM1 MKLOAD.BAT` (Enter) | press Enter (sends the batch file at 2400 baud, about 8 s) |
| wait for `1 File(s) copied` | |
| `MKLOAD` (builds LOAD.COM; `DIR LOAD.COM` should show 1554 bytes) | |
| `LOAD KERMIT.EXE` | the transfer starts on its own; dots on the 6300 = blocks |

The transfer runs at about 900 bytes/s, so a ~300 KB KERMIT.EXE takes
roughly 6 minutes. After that, LOAD.COM can bring over any other file the
same way:

```
python3 sendkermit.py --port /dev/ttyUSB0 --skip-bat SOMEFILE.ZIP
LOAD SOMEFILE.ZIP          (on the 6300)
```

### If something goes wrong

* **AT&T 6300 finding (Ben's machine):** COM1 is 2400 8N1, but DOS's COM1 driver
  can't keep up with back-to-back characters: "General failure" (overrun).
  Pace the batch file with `--char-delay`. Find the smallest value that works
  with `--test --char-delay N` + `COPY COM1 CON`, then use it for the real send.
  Idle gaps are fine on this machine, so `--preamble` isn't needed.

* **COPY never says "1 File(s) copied"**: press Ctrl-Break on the 6300 (reboot
  if it won't stop), then narrow it down:
  1. `python3 sendkermit.py --port /dev/ttyUSB0 --loopback` with pins 2 and 3
     jumpered on the adapter's own connector proves the adapter works.
  2. Start `python3 sendkermit.py --port /dev/ttyUSB0 --test` first (it
     streams text for 30 s), then type `COPY COM1 CON` on the 6300. Readable text means the link is fine. Garbage means
     the baud rate is wrong (try `--bat-baud 1200` / `9600`). Nothing at
     all usually means DSR isn't reaching the 6300, i.e. the cable (see
     *Cable* above). The DSR/CTS/DCD figures the test prints are what the
     host sees from the 6300 side.

* **COPY says "General failure" or "Read fault … Abort, Retry, Ignore"** (some DOS versions treat an
  idle port as an error): press A, then re-run the sender with `--preamble`.
  The sender then streams blank lines first, so start it **before** typing
  COPY. Blank lines in a batch file are harmless.
* **Junk or "Bad command" on the first line when MKLOAD runs** is normal. COPY
  can pick up NUL bytes while it waits, and the batch file starts with a
  throw-away line to absorb them.
* **"General failure" as soon as data arrives**: the PC's port isn't at the
  speed/framing you're sending. Run `python3 sendkermit.py --port /dev/ttyUSB0 --detect`,
  type `ECHO THE QUICK BROWN FOX>COM1` on the 6300 and keep pressing F3, Enter.
  The script cycles through speeds and framings and reports which one decodes.
  Then pass it on, e.g. `--bat-baud 9600 --bat-frame 7E1`. LOAD.COM sets 8N1
  itself afterwards.
* **Garbage instead of text** means the speed is wrong. DOS sets COM1 to
  2400 8N1 at boot. If yours differs, try `--bat-baud 1200` or `--bat-baud 9600`.
* **The transfer keeps resending** at 9600: use `--baud 4800` or `--baud 2400`.
  That value is baked into LOAD.COM, so re-send the batch file first.
* **Using COM2**: add `--com 2` and type `COPY COM2 MKLOAD.BAT` instead.
* `python3 sendkermit.py --write-bat MKLOAD.BAT` writes the batch file so you
  can read it; `make bootstrap` writes the one for the default settings (COM1,
  9600) to `build/dos/MKLOAD.BAT`.

### Getting MS-DOS Kermit

* Official page: <https://kermitproject.org/msk.html> (also
  <https://www.columbia.edu/kermit/mskermit.html>). 3.15 is `msk315.zip`,
  installed over 3.14. The 3.16 beta is `msk316.zip`
  (<https://www.kermitproject.org/msk316.html>). FreeDOS also packages 3.16a
  as `mskermit`.
* MS-DOS Kermit runs on DOS 2.0 and later. Unzip on the host and send just
  `KERMIT.EXE`. You can't unzip on the 6300 yet.
* Once it's on the 6300: `KERMIT`, then `SET PORT 1`, `SET SPEED 9600`,
  `RECEIVE`. On Linux, send with C-Kermit
  (`kermit -l /dev/ttyUSB0 -b 9600 -s file`) or `gkermit`.

## Files

* `sendkermit.py`: host sender. It has the receiver built in and generates the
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
