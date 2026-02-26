# rvcov — RISC-V Embedded C Code Coverage via PC Trace

**A lightweight, non-intrusive code coverage tool for embedded RISC-V targets.**

Unlike traditional instrumentation-based coverage (gcov, CTC++), `rvcov` works by:
1. Parsing your ELF file's DWARF debug info to map addresses → source lines
2. Capturing the Program Counter (PC) trace during execution  
3. Computing statement, decision, and function coverage
4. Generating beautiful HTML reports

**Zero overhead on the target** — no runtime library, no code instrumentation, no extra RAM needed.

---

## Architecture

```
┌─────────────┐     ┌──────────────┐     ┌──────────────┐
│  C Source    │────▸│  GCC (-g)    │────▸│  ELF + DWARF │
│  (.c, .h)   │     │  Compiler    │     │  Debug Info   │
└─────────────┘     └──────────────┘     └──────┬───────┘
                                                │
                    ┌──────────────┐             │  rvcov parses
                    │  Execute on: │             │  addr→line map
                    │  • QEMU      │             ▼
                    │  • Spike     │     ┌──────────────┐
                    │  • Hardware  │────▸│  PC Trace    │
                    │  • VP/Model  │     │  (addresses) │
                    └──────────────┘     └──────┬───────┘
                                                │
                                                ▼
                                        ┌──────────────┐
                                        │  rvcov       │
                                        │  Coverage    │────▸ HTML Report
                                        │  Analyzer    │────▸ Text Summary
                                        └──────────────┘
```

## Features

| Feature | Status |
|---------|--------|
| **Statement coverage** (C0) | ✅ Which lines were executed |
| **Decision/branch coverage** (C1) | ✅ Both taken/not-taken paths for if/else |
| **Function coverage** | ✅ Which functions were called |
| **HTML report** | ✅ Source-annotated, dark theme, per-file & summary |
| **QEMU trace** | ✅ `-d in_asm` log parsing |
| **Spike trace** | ✅ Commit log parsing |
| **JTAG trace** (J-Link CSV) | ✅ Segger J-Link export |
| **Trace32** (Lauterbach) | ✅ Trace export parsing |
| **Plain hex trace** | ✅ One address per line |
| **Binary trace** | ✅ Packed 32/64-bit addresses |
| **Custom regex** | ✅ User-defined trace format |
| **RV32 + RV64** | ✅ Both supported |
| **Compressed (C ext)** | ✅ 16-bit instruction detection |
| **Map file parsing** | ✅ Supplementary symbol info |

## Quick Start

### Install

```bash
cd embedded_c_code_coverage
pip install -e .
```

### Option 1: Standalone Demo (no toolchain needed)

```bash
python example/demo_standalone.py
# → Opens coverage_html/index.html with a demo report
```

### Option 2: Full Flow with QEMU

```bash
# Prerequisites: RISC-V GCC toolchain + QEMU
# macOS:
brew tap riscv-software-src/riscv
brew install riscv-tools qemu

# Build, trace, coverage:
cd example
make all

# Or step by step:
make build           # Compile with -g
make trace           # Run on QEMU, capture PC trace
make coverage        # Generate HTML report
open build/coverage_report/index.html
```

### Option 3: Analyze Your Own Firmware

```bash
# 1. Compile your firmware with debug info
riscv64-unknown-elf-gcc -g -O0 -march=rv32imac -mabi=ilp32 \
    -T linker.ld -o firmware.elf src/*.c

# 2. Capture trace (pick one method):

# (a) QEMU
qemu-system-riscv32 -machine virt -nographic -bios none \
    -kernel firmware.elf -d in_asm -D trace.log

# (b) Spike
spike --isa=rv32imac -l --log=trace.log firmware.elf

# (c) Hardware via JTAG — export trace from your debugger tool
#     (J-Link, Trace32, OpenOCD, etc.)

# 3. Generate coverage
rvcov analyze \
    --elf firmware.elf \
    --trace trace.log \
    --source-root ./src \
    --html-dir coverage_report/ \
    --title "My Firmware Coverage"
```

## CLI Reference

```
rvcov analyze   --elf ELF --trace TRACE [options]
rvcov trace-cmd --elf ELF [--simulator qemu|spike]
rvcov run       --elf ELF [--simulator qemu|spike] [options]
```

### `rvcov analyze`

| Flag | Description |
|------|-------------|
| `--elf` | Path to ELF with DWARF debug info (compiled with `-g`) |
| `--trace` | Path to PC trace file |
| `--format` | Trace format: `auto`, `plain_hex`, `qemu_in_asm`, `qemu_exec`, `qemu_cpu`, `spike_log`, `binary_32`, `binary_64`, `jlink_csv`, `trace32`, `custom_regex` |
| `--custom-regex` | Regex with named group `(?P<addr>...)` for custom trace formats |
| `--source-root` | Directory to find source files for the HTML report |
| `--source-filter` | Comma-separated list of filenames to include (e.g., `main.c,uart.c`) |
| `--html-dir` | Output directory for HTML report |
| `--title` | Report title |
| `--addr-width` | Address width: 32 or 64 |

### `rvcov trace-cmd`

Prints the simulator command to capture a trace (useful for CI/CD).

### `rvcov run`

Runs the simulator, captures trace, and generates report (all-in-one).

## Trace Input Formats

### Plain Hex (simplest)
```
0x80000000
0x80000004
0x80000008
# comments ok
```

### QEMU `-d in_asm`
```
IN: _start
0x80000000:  auipc   a5,0x80002
0x80000004:  addi    sp,sp,-32
```

### Spike Commit Log
```
core   0: 0x0000000080000000 (0x00000297) auipc   t0, 0x0
core   0: 0x0000000080000004 (0x02028293) addi    t0, t0, 32
```

### Binary (packed addresses)
Just raw `uint32_t` or `uint64_t` values in little-endian.

### J-Link CSV
```
Index,Time,Address,Data
0,0.000000,80000000,00000297
1,0.000001,80000004,02028293
```

### Custom Regex
```bash
rvcov analyze --elf fw.elf --trace custom.log \
    --format custom_regex \
    --custom-regex 'PC=(?P<addr>0x[0-9a-f]+)'
```

## How It Works (Technical Details)

### Step 1: ELF/DWARF Parsing

`rvcov` uses [pyelftools](https://github.com/eliben/pyelftools) to parse the ELF file and extract:

- **Line Number Program** — DWARF `.debug_line` section maps every instruction address to a source file and line number
- **Function DIEs** — `DW_TAG_subprogram` entries give function names, address ranges, and source locations
- **Branch Detection** — The `.text` section is scanned for RISC-V branch opcodes (BEQ, BNE, BLT, BGE, etc.) and compressed branches (C.BEQZ, C.BNEZ)

### Step 2: PC Trace Capture

The Program Counter trace records every instruction address executed. Sources:

| Source | How |
|--------|-----|
| **QEMU** | `-d in_asm -D trace.log` flag |
| **Spike** | `-l --log=trace.log` flag |
| **JTAG/SWD** | Hardware trace (ETM, MTB, or sampled PC via debugger) |
| **Virtual Prototype** | SystemC/TLM models can log PC |
| **FPGA** | Trace buffer or logic analyzer on instruction bus |

### Step 3: Coverage Computation

- **Statement Coverage**: A source line is "covered" if *any* instruction address mapped to that line appears in the executed PC set
- **Decision Coverage**: For conditional branch instructions (BEQ/BNE/BLT/BGE/BLTU/BGEU/C.BEQZ/C.BNEZ), both the branch target address and the fall-through (next sequential) address must appear in the trace
- **Function Coverage**: A function is "covered" if its entry point address (low_pc) appears in the trace

### Step 4: Report Generation

HTML reports use Jinja2 with a dark-themed UI showing:
- Overall summary cards with progress bars
- Per-file table with statement, decision, and function coverage percentages
- Source code view with line-by-line coloring (green = covered, red = uncovered)
- Branch annotations showing taken (T) and not-taken (F) status
- Function table showing which functions were called

## Integration with CI/CD

```yaml
# GitHub Actions example
- name: Build firmware
  run: make -C firmware build

- name: Capture trace
  run: |
    timeout 30 qemu-system-riscv32 -machine virt -nographic \
      -bios none -kernel firmware/build/firmware.elf \
      -d in_asm -D trace.log || true

- name: Coverage report
  run: |
    pip install ./embedded_c_code_coverage
    rvcov analyze --elf firmware/build/firmware.elf \
      --trace trace.log --html-dir coverage/ \
      --source-root firmware/src/

- name: Upload report
  uses: actions/upload-artifact@v4
  with:
    name: coverage-report
    path: coverage/
```

## Integration with Hardware Trace

For real hardware (not simulation), you need to capture a PC trace. Common methods:

### Option A: JTAG Single-Stepping (Slow but Universal)
Use OpenOCD + GDB to single-step and log PC:
```python
# Example with pyOCD or OpenOCD telnet
while running:
    pc = target.read_core_register('pc')
    trace_file.write(f"0x{pc:08x}\n")
    target.step()
```

### Option B: ARM CoreSight ETM (If Available on RISC-V SoC)
Some RISC-V SoCs include trace infrastructure. Export via your debug probe.

### Option C: RISC-V Processor Trace (Nascent Standard)
The [RISC-V Processor Trace](https://github.com/riscv-non-isa/riscv-trace-spec) spec (N-Trace / E-Trace) is emerging. When available, it provides efficient compressed PC trace.

### Option D: Instruction Bus Snooping (FPGA)
For FPGA-based RISC-V cores, tap the instruction fetch bus to log PCs.

## Comparison with Other Tools

| Tool | Method | Target | Overhead | Coverage Types |
|------|--------|--------|----------|----------------|
| **rvcov** | PC trace | Any RISC-V | Zero | Statement, Decision, Function |
| **CTC++** | Source instrumentation | Host/Target | High | Statement, Decision, MC/DC |
| **gcov/lcov** | Compiler instrumentation | Host (needs runtime) | Medium | Statement, Branch |
| **Bullseye** | Source instrumentation | Host/Target | Medium | Function, Condition |
| **Squish Coco** | Source instrumentation | Host/Target | Medium | Statement, Decision, MC/DC |

**rvcov advantages:**
- Zero runtime overhead on target
- No code modification (works on release binaries with -g)
- Works with any execution environment that can produce a PC trace
- No runtime library needed on target (no `__gcov_flush()` etc.)

## Project Structure

```
embedded_c_code_coverage/
├── rvcov/                       # Main Python package
│   ├── __init__.py
│   ├── elf_parser.py            # ELF/DWARF parsing, address mapping
│   ├── trace_ingest.py          # PC trace file parsers (QEMU, Spike, etc.)
│   ├── coverage.py              # Coverage analysis engine
│   ├── report.py                # HTML report generator
│   └── cli.py                   # Command-line interface
├── scripts/
│   └── capture_trace.sh         # Helper script for trace capture
├── example/
│   ├── src/main.c               # Example RISC-V bare-metal program
│   ├── link.ld                  # Linker script
│   ├── Makefile                 # Build + trace + coverage
│   └── demo_standalone.py       # Demo without toolchain
├── pyproject.toml
└── README.md
```

## Requirements

- **Python** ≥ 3.9
- **pyelftools** (for ELF/DWARF parsing)
- **Jinja2** (for HTML report templates)
- For full flow: RISC-V GCC toolchain + QEMU or Spike

## License

MIT
