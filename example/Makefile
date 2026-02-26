# ──────────────────────────────────────────────────────────────────────────────
# Makefile for rvcov example project
#
# Targets:
#   make build     - Compile the example firmware
#   make trace     - Run QEMU and capture PC trace
#   make coverage  - Analyze trace and generate HTML report
#   make all       - Do all of the above
#   make clean     - Remove build artifacts
# ──────────────────────────────────────────────────────────────────────────────

# ── Toolchain ─────────────────────────────────────────────────────────────────
# Set CROSS_COMPILE to your RISC-V GCC prefix if not in PATH
CROSS_COMPILE ?= riscv64-unknown-elf-
# Alternative common prefixes:
#   riscv32-unknown-elf-
#   riscv64-linux-gnu-
#   riscv-none-elf-
#   riscv-none-embed-

CC      = $(CROSS_COMPILE)gcc
OBJDUMP = $(CROSS_COMPILE)objdump
OBJCOPY = $(CROSS_COMPILE)objcopy
SIZE    = $(CROSS_COMPILE)size
READELF = $(CROSS_COMPILE)readelf

# ── Build flags ───────────────────────────────────────────────────────────────
# -g is CRITICAL for DWARF debug info used by rvcov
ARCH     ?= rv32imac
ABI      ?= ilp32
CFLAGS    = -march=$(ARCH) -mabi=$(ABI) -g -O0 -nostdlib -ffreestanding
LDFLAGS   = -T link.ld -nostdlib -Wl,-Map=build/firmware.map

# ── Paths ─────────────────────────────────────────────────────────────────────
SRC_DIR   = src
BUILD_DIR = build
ELF       = $(BUILD_DIR)/firmware.elf
HEX       = $(BUILD_DIR)/firmware.hex
BIN       = $(BUILD_DIR)/firmware.bin
MAP       = $(BUILD_DIR)/firmware.map
DISASM    = $(BUILD_DIR)/firmware.dis
TRACE     = $(BUILD_DIR)/trace.log
COV_DIR   = $(BUILD_DIR)/coverage_report

SRCS = $(wildcard $(SRC_DIR)/*.c)
OBJS = $(SRCS:$(SRC_DIR)/%.c=$(BUILD_DIR)/%.o)

# ── QEMU settings ────────────────────────────────────────────────────────────
QEMU     ?= qemu-system-riscv32
QEMU_MACHINE ?= virt
QEMU_TIMEOUT ?= 5

# ── Targets ───────────────────────────────────────────────────────────────────

.PHONY: all build trace coverage clean disasm info

all: build trace coverage

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

# Compile C sources
$(BUILD_DIR)/%.o: $(SRC_DIR)/%.c | $(BUILD_DIR)
	$(CC) $(CFLAGS) -c $< -o $@

# Link
$(ELF): $(OBJS) link.ld | $(BUILD_DIR)
	$(CC) $(CFLAGS) $(LDFLAGS) $(OBJS) -o $@
	$(SIZE) $@

# Generate hex (for flashing hardware)
$(HEX): $(ELF)
	$(OBJCOPY) -O ihex $< $@

# Generate raw binary
$(BIN): $(ELF)
	$(OBJCOPY) -O binary $< $@

build: $(ELF) $(HEX) $(BIN)
	@echo ""
	@echo "Build complete:"
	@echo "  ELF: $(ELF)"
	@echo "  HEX: $(HEX)"
	@echo "  BIN: $(BIN)"
	@echo "  MAP: $(MAP)"

# Disassemble (useful for debugging)
disasm: $(ELF)
	$(OBJDUMP) -d -S $< > $(DISASM)
	@echo "Disassembly: $(DISASM)"

# Show ELF info
info: $(ELF)
	@echo "=== ELF sections ==="
	$(READELF) -S $<
	@echo ""
	@echo "=== DWARF info ==="
	$(READELF) --debug-dump=info $< | head -50
	@echo ""
	@echo "=== Line number program ==="
	$(READELF) --debug-dump=line $< | head -80

# ── Trace capture ─────────────────────────────────────────────────────────────

trace: $(ELF)
	@echo "Capturing trace with QEMU..."
	@echo "  QEMU: $(QEMU)"
	@echo "  Machine: $(QEMU_MACHINE)"
	@echo "  Timeout: $(QEMU_TIMEOUT)s"
	@timeout $(QEMU_TIMEOUT) $(QEMU) \
		-machine $(QEMU_MACHINE) \
		-nographic \
		-bios none \
		-kernel $(ELF) \
		-d in_asm \
		-D $(TRACE) \
		2>/dev/null || true
	@if [ -f $(TRACE) ]; then \
		echo "Trace captured: $(TRACE) ($$(wc -l < $(TRACE)) lines)"; \
	else \
		echo "Warning: Trace file not created"; \
	fi

# ── Coverage analysis ─────────────────────────────────────────────────────────

coverage: $(ELF) $(TRACE)
	@echo "Generating coverage report..."
	cd .. && python -m rvcov.cli analyze \
		--elf example/$(ELF) \
		--trace example/$(TRACE) \
		--source-root example/ \
		--html-dir example/$(COV_DIR) \
		--title "Example Firmware Coverage"
	@echo ""
	@echo "Open: $(COV_DIR)/index.html"

# ── Clean ─────────────────────────────────────────────────────────────────────

clean:
	rm -rf $(BUILD_DIR)
