#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# capture_trace.sh - Helper script to capture PC trace from QEMU or Spike
#
# Usage:
#   ./scripts/capture_trace.sh --elf build/firmware.elf [--simulator qemu|spike]
#                               [--output trace.log] [--timeout 30]
# ──────────────────────────────────────────────────────────────────────────────

set -euo pipefail

# Defaults
ELF=""
SIMULATOR="qemu"
OUTPUT="trace.log"
TIMEOUT=30
MACHINE="virt"
CPU="rv32"
ISA="rv32imac"

usage() {
    echo "Usage: $0 --elf <path> [--simulator qemu|spike] [--output trace.log] [--timeout 30]"
    echo ""
    echo "Options:"
    echo "  --elf          Path to ELF firmware file (required)"
    echo "  --simulator    qemu or spike (default: qemu)"
    echo "  --output       Output trace file (default: trace.log)"
    echo "  --timeout      Timeout in seconds (default: 30)"
    echo "  --machine      QEMU machine type (default: virt)"
    echo "  --cpu          QEMU CPU model (default: rv32)"
    echo "  --isa          Spike ISA string (default: rv32imac)"
    exit 1
}

# Parse arguments
while [[ $# -gt 0 ]]; do
    case $1 in
        --elf) ELF="$2"; shift 2 ;;
        --simulator) SIMULATOR="$2"; shift 2 ;;
        --output) OUTPUT="$2"; shift 2 ;;
        --timeout) TIMEOUT="$2"; shift 2 ;;
        --machine) MACHINE="$2"; shift 2 ;;
        --cpu) CPU="$2"; shift 2 ;;
        --isa) ISA="$2"; shift 2 ;;
        -h|--help) usage ;;
        *) echo "Unknown option: $1"; usage ;;
    esac
done

if [[ -z "$ELF" ]]; then
    echo "Error: --elf is required"
    usage
fi

if [[ ! -f "$ELF" ]]; then
    echo "Error: ELF file not found: $ELF"
    exit 1
fi

echo "═══════════════════════════════════════════════"
echo "  rvcov Trace Capture"
echo "═══════════════════════════════════════════════"
echo "  ELF:       $ELF"
echo "  Simulator: $SIMULATOR"
echo "  Output:    $OUTPUT"
echo "  Timeout:   ${TIMEOUT}s"
echo ""

if [[ "$SIMULATOR" == "qemu" ]]; then
    # Detect QEMU binary
    if [[ "$CPU" == *"64"* ]]; then
        QEMU_BIN="qemu-system-riscv64"
    else
        QEMU_BIN="qemu-system-riscv32"
    fi

    if ! command -v "$QEMU_BIN" &> /dev/null; then
        echo "Error: $QEMU_BIN not found in PATH"
        echo "Install QEMU with RISC-V support:"
        echo "  macOS:  brew install qemu"
        echo "  Ubuntu: apt install qemu-system-riscv32"
        exit 1
    fi

    echo "Running: $QEMU_BIN -machine $MACHINE -nographic -bios none -kernel $ELF -d in_asm -D $OUTPUT"
    echo ""

    # Run QEMU with trace, kill after timeout
    timeout "$TIMEOUT" "$QEMU_BIN" \
        -machine "$MACHINE" \
        -cpu "$CPU" \
        -nographic \
        -bios none \
        -kernel "$ELF" \
        -d in_asm \
        -D "$OUTPUT" \
        2>/dev/null || true

elif [[ "$SIMULATOR" == "spike" ]]; then
    if ! command -v spike &> /dev/null; then
        echo "Error: spike not found in PATH"
        echo "Install Spike RISC-V ISA simulator:"
        echo "  https://github.com/riscv-software-src/riscv-isa-sim"
        exit 1
    fi

    echo "Running: spike --isa=$ISA -l --log=$OUTPUT $ELF"
    echo ""

    timeout "$TIMEOUT" spike \
        --isa="$ISA" \
        -l \
        --log="$OUTPUT" \
        "$ELF" \
        2>/dev/null || true

else
    echo "Error: Unknown simulator: $SIMULATOR"
    exit 1
fi

if [[ -f "$OUTPUT" ]]; then
    LINES=$(wc -l < "$OUTPUT")
    SIZE=$(du -h "$OUTPUT" | cut -f1)
    echo ""
    echo "Trace captured successfully:"
    echo "  File:  $OUTPUT"
    echo "  Size:  $SIZE"
    echo "  Lines: $LINES"
    echo ""
    echo "Now analyze with:"
    echo "  rvcov analyze --elf $ELF --trace $OUTPUT --html-dir coverage_report/"
else
    echo "Error: Trace file was not created"
    exit 1
fi
