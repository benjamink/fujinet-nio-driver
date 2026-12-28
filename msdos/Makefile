WASM    ?= wasm -q
WCC     ?= wcc -q
WLINK   ?= wlink OPTION quiet

BUILD_DIR ?= ../build/dos
TARGET    := $(BUILD_DIR)/fujinet.sys
MAP       := $(BUILD_DIR)/fujinet.map

VERSION := $(shell git rev-parse --short HEAD 2>/dev/null || echo dev)$(shell git status --porcelain 2>/dev/null | grep -q '^[ MADRCU]' && echo '*')

INCLUDES := -Iinclude -Isrc/driver -Isrc/nio -Isrc/serial -Isrc/util
CFLAGS   := -0 -bt=dos -ms $(INCLUDES) -s -osh -zu -DVERSION=\"$(VERSION)\"
ASFLAGS  := -0 -mt -bt=DOS

C_SRCS := \
	src/driver/commands.c \
	src/nio/nio.c \
	src/nio/nio_clock_protocol.c \
	src/nio/nio_disk_protocol.c \
	src/nio/nio_protocol.c \
	src/nio/nio_transaction.c \
	src/driver/dispatch.c \
	src/serial/port_config.c \
	src/serial/id8250.c \
	src/driver/init.c \
	src/util/print.c \
	src/driver/setf5.c \
	src/driver/intf5.c

ASM_SRCS := \
	src/driver/header.asm \
	src/serial/portio.asm \
	src/driver/iwrap.asm

OBJS := \
	$(patsubst %.c,$(BUILD_DIR)/%.obj,$(notdir $(C_SRCS))) \
	$(patsubst %.asm,$(BUILD_DIR)/%.obj,$(notdir $(ASM_SRCS)))

vpath %.c src/driver src/nio src/serial src/util
vpath %.asm src/driver src/serial

.PHONY: all sys tests driver-test clean bootstrap bootstrap-test bootstrap-stage2

all: sys

sys: $(TARGET)

tests:
	$(MAKE) -C tests test

# The built FUJINET.SYS in a Unicorn real-mode emulator against a fake FujiNet (needs unicorn).
driver-test: $(TARGET)
	$(PYTHON) tests/test_driver_emu.py $(TARGET)

$(BUILD_DIR):
	mkdir -p $@

$(BUILD_DIR)/init.obj: src/driver/init.c | $(BUILD_DIR)
	$(WCC) $(CFLAGS) -nt=_INIT -nc=INIT -fo=$@ $<

$(BUILD_DIR)/%.obj: %.c | $(BUILD_DIR)
	$(WCC) $(CFLAGS) -fo=$@ $<

# portio.asm includes the other serial routines
$(BUILD_DIR)/portio.obj: $(wildcard src/serial/*.asm)

$(BUILD_DIR)/%.obj: %.asm | $(BUILD_DIR)
	$(WASM) $(ASFLAGS) -fo=$@ $<

$(BUILD_DIR)/commands.obj: src/driver/request_sector.h
$(BUILD_DIR)/dispatch.obj $(BUILD_DIR)/intf5.obj: src/driver/busy.h

$(TARGET): $(OBJS)
	$(WLINK) SYSTEM dos com ORDER clname SYS_HEADER clname DATA clname CODE clname BSS clname INIT OPTION MAP=$(MAP), NODEFAULTLIBS disable 1014, statics name $@ file {$(OBJS)} library {clibs.lib}

# Serial bootstrap (bootstrap/README.md): BOOTSTRP.BAT for COPY COM1 BOOTSTRP.BAT on a
# PC with only COMMAND.COM. Its COM port, LOAD.COM's rate (msdos_bootstrap.load_baud
# in the firmware) and the driver's FUJI_BPS in CONFIG.SYS are baked in.
PYTHON          ?= python3
BOOTSTRAP_COM   ?= 1
BOOTSTRAP_BAUD  ?= 9600
BOOTSTRAP_BPS   ?= 115200
BOOTSTRAP_BAT   := $(BUILD_DIR)/BOOTSTRP.BAT

bootstrap: $(BOOTSTRAP_BAT)

$(BOOTSTRAP_BAT): bootstrap/sendfile.py | $(BUILD_DIR)
	$(PYTHON) bootstrap/sendfile.py --com $(BOOTSTRAP_COM) --baud $(BOOTSTRAP_BAUD) --bps $(BOOTSTRAP_BPS) --write-bat $@

# LOAD.COM in a Unicorn real-mode emulator against the real sender (needs unicorn).
bootstrap-test:
	cd bootstrap && $(PYTHON) test_emu.py

# Re-assemble the receiver and embed it in sendfile.py (needs nasm); then
# bootstrap-test and bootstrap.
bootstrap-stage2: | $(BUILD_DIR)
	nasm -f bin bootstrap/stage2.asm -o $(BUILD_DIR)/stage2.bin -l $(BUILD_DIR)/stage2.lst
	$(PYTHON) -c "import re,sys; h=open(sys.argv[1],'rb').read().hex(); p=sys.argv[2]; s=open(p).read(); open(p,'w').write(re.sub(r'STAGE2_HEX = \"[^\"]*\"', 'STAGE2_HEX = \"'+h+'\"', s))" $(BUILD_DIR)/stage2.bin bootstrap/sendfile.py

clean:
	rm -rf $(BUILD_DIR)
	$(MAKE) -C tests clean
