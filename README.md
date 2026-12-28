# FujiNet NIO Driver

This repository contains native operating-system drivers for the FujiNet NIO
protocol:

- the MS-DOS `FUJINET.SYS` driver; and
- the Amiga `fujinet-disk.device` driver for standard 880 KiB ADF media.

The Amiga driver consumes the typed DiskDevice client and RS-232 session from
the separate `fujinet-nio-lib` repository. It does not require the larger
FujiNet NIO workspace.

## Repository layout

```text
msdos/
  include/            DOS-facing public headers
  src/                MS-DOS driver and NIO protocol implementation
  tests/              host-side protocol tests
  bootstrap/          serial bootstrap: LOAD.COM and the BOOTSTRP.BAT generator
common/               reserved for future shared driver-side interfaces
amiga/                Amiga Exec device, MountList, tools, and tests
```

Generated artifacts are placed under `build/dos/` and `build/amiga/`.

## Repository dependency layout

The default Amiga build expects the driver and library to be sibling
directories. This is suitable for adding both as submodules at the root of
another repository:

```text
parent-repository/
  fujinet-nio-driver/
  fujinet-nio-lib/
```

Example:

```bash
git submodule add https://github.com/fujinet-nio/fujinet-nio-lib.git fujinet-nio-lib
git submodule add https://github.com/fujinet-nio/fujinet-nio-driver.git fujinet-nio-driver
git submodule update --init --recursive
```

The driver revision containing this contract is compatible with
`fujinet-nio-lib` commit `247340f2` or later. A parent repository should pin
both submodules to reviewed revisions.

For another layout, pass an absolute or relative library path:

```bash
make amiga LIB_ROOT=/path/to/fujinet-nio-lib
```

## MS-DOS build

The DOS driver build uses Open Watcom, so ensure it is on the path, e.g.

```sh
export WATCOM=/opt/watcom
export EDPATH=$WATCOM/eddat
export INCLUDE=$WATCOM/h
export PATH=$PATH:$WATCOM/binl64:$WATCOM/binl

make
```

The generated driver is `build/dos/fujinet.sys`. `make -C msdos driver-test` runs
it in an emulator against a fake FujiNet (`pip install unicorn`; `PYTHON=...`
picks the interpreter).

## Amiga build

Requirements:

- [amiga-gcc](https://github.com/bebbo/amiga-gcc), including
  `m68k-amigaos-gcc` and binutils;
- readable NDK headers, `amiga.lib`, and clib2 in that toolchain;
- GNU Make; and
- host GCC for the portable driver tests.

For a typical `/opt/amiga` installation:

```bash
export PATH=/opt/amiga/bin:$PATH
make amiga
```

This builds the required resident library variant from the sibling
`fujinet-nio-lib` checkout, runs the portable tests, and produces:

```text
build/amiga/fujinet-disk.device
build/amiga/fujinet-mount (diagnostic utility)
```

The root `make` builds both MS-DOS and Amiga and therefore requires both
cross-toolchains. Consumers interested only in Amiga should use `make amiga`.

## Tests

Run all portable driver tests with:

```sh
make tests
```

Run only the Amiga tests with:

```sh
make amiga-tests
```

The Amiga tests build the production adapter against
`fujinet-nio-lib/build/fujinet-nio-linux.a`, so host GCC is required. Native
Amiga compilation is performed by `make amiga`.

## Amiga installation and first mount

Install the generated files and supplied MountList entry on the Amiga:

```text
build/amiga/fujinet-disk.device  -> DEVS:fujinet-disk.device
amiga/config/DN0 .. DN7          -> DEVS:DN0 .. DEVS:DN7
```

The initial startup sequence is:

```text
C:LoadModule DEVS:fujinet-disk.device
C:FMOUNT 12 DN0: RO
C:Mount DN0: FROM DEVS:DN0
```

The standard Amiga tools resolve a persistent catalogue slot into an active
drive and record the shared mapping:

```text
C:FMOUNT 12 DN0: RO
C:FMOUNT 37 DN1: RW
Mount DN0: FROM DEVS:DN0
Mount DN1: FROM DEVS:DN1
C:FUMOUNT DN0:
```

`FUMOUNT` performs the driver-mediated eject and removes the persisted mapping.
Amiga drive N maps to the selected catalogue slot through the shared
`config-nio/mappings` contract.

## Diagnostic mount utility

`build/amiga/fujinet-mount` remains available for driver and transport
diagnostics. It is not part of the normal Amiga installation or user mount
workflow. Use it only for private driver behavior such as status and geometry
inspection, boundary and malformed-request checks, direct URI injection, and
explicit update/eject diagnostics.

Normal catalogue mounting and ejecting must use `FMOUNT` and `FUMOUNT`.

Current Amiga limitations:

- eight native units (`unit 0..7`) mapped to DiskDevice slots 1..8;
- standard 880 KiB raw ADF geometry only;
- writable media requires DiskDevice `Flush (0x0E)` support;
- RS-232/`serial.device` correctness backend;
- driver-mediated mount/eject only (out-of-band slot changes are not seen); and
- a silent peer can still block the first serial receive byte until the
  timer-backed native deadline work is complete.

The workspace Amiberry harness is additional integration coverage, not a
build dependency of either repository.

## Formatting

The repository uses `.editorconfig` for line endings and whitespace, and
`.clang-format` for C/C++ formatting. To format source manually:

```sh
clang-format -i msdos/include/*.h msdos/src/driver/*.[ch] \
  msdos/src/nio/*.[ch] msdos/src/serial/*.[ch] msdos/src/util/*.[ch] \
  msdos/tests/*.cpp
```

There is also an optional pre-commit hook which formats staged C/C++ files and
re-stages them before Git creates the commit:

```sh
git config core.hooksPath scripts/git-hooks
```

The hook requires `clang-format` on `PATH`. It formats project files under
`msdos/include/`, `msdos/src/`, and `msdos/tests/*.cpp`, and intentionally
leaves vendored `msdos/tests/doctest.h` untouched.

## MS-DOS Setup

Copy `build/dos/fujinet.sys` to the DOS boot disk and add a line like this to
`CONFIG.SYS`:

```dos
DEVICE=FUJINET.SYS FUJI_PORT=1 FUJI_BPS=115200
```

Useful driver options:

- `FUJI_PORT=1` or `FUJI_PORT=0x3F8,4`
- `FUJI_BPS=115200`
- `FUJI_BATCH_SECTORS=16`
- `FUJI_IO_RETRIES=2`
- `FUJI_NIO_RETRIES=2`
- `FUJI_NET_TIMEOUT_MS=15000`
- `FUJI_CLOCK=10` (see below)

At boot the driver sets the DOS date and time to the FujiNet's local time. This
needs a timezone set on the FujiNet (`clock.set timezone ...` and `clock.save`
on its console); without one the DOS clock is left alone. If the FujiNet has no
network time yet, the driver waits for it up to `FUJI_CLOCK` seconds.
`FUJI_CLOCK=0` never touches the DOS clock. The time is set once per boot, so a
daylight saving change shows after the next one.

With DOS `VERIFY ON`, or `COPY /V`, the driver reads every sector back from the
FujiNet and compares it, so writes take about twice as long.

### A PC with no way to copy the driver

A PC that has only `COMMAND.COM` (no floppy with the driver, no `DEBUG`, no
BASIC) can get `FUJINET.SYS` over the serial line instead, from the FujiNet
itself (`msdos.bootstrap FUJINET.SYS` on its console) or from a Linux or Mac
host. The bootstrap adds the `CONFIG.SYS` line too. `make msdos-bootstrap`
writes `build/dos/BOOTSTRP.BAT` for it; see
[`msdos/bootstrap/README.md`](msdos/bootstrap/README.md).
