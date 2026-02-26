# rvcov — Architecture Document

**Document Version:** 1.0  
**Date:** 2026-02-26  
**Status:** Initial Release  

---

## 1. Introduction

### 1.1 Purpose

This document describes the high-level architecture of **rvcov**, a non-intrusive code coverage tool for embedded RISC-V systems. It is intended for developers, integrators, and technical reviewers who need to understand the system's structure, component boundaries, data flow, and rationale behind key architectural decisions.

### 1.2 Scope

rvcov produces **statement coverage (C0)**, **decision/branch coverage (C1)**, and **function coverage** reports for C code compiled for RISC-V targets. It operates entirely post-execution by correlating a Program Counter (PC) execution trace against DWARF debug information embedded in the ELF binary.

### 1.3 Definitions & Acronyms

| Term | Definition |
|------|-----------|
| **PC** | Program Counter — the CPU register holding the address of the currently executing instruction |
| **ELF** | Executable and Linkable Format — the standard binary format for RISC-V executables |
| **DWARF** | Debugging With Attributed Record Formats — debug information standard embedded in ELF files |
| **Statement Coverage (C0)** | Percentage of source code lines that were executed at least once |
| **Decision Coverage (C1)** | Percentage of branch outcomes (taken / not-taken) that were exercised |
| **Function Coverage** | Percentage of functions whose entry point was reached |
| **CU** | Compilation Unit — a single source file as seen by the compiler, represented in DWARF |
| **DIE** | Debugging Information Entry — a node in the DWARF tree describing a program construct |
| **ISA** | Instruction Set Architecture |
| **VP** | Virtual Prototype — a SystemC/TLM simulation model of the target SoC |

---

## 2. System Context

rvcov sits between the build system and the reporting stage in an embedded software development workflow. It interacts with external systems but does not modify any of them.

```
                            ┌──────────────────────────────────────────────────────┐
                            │                  Developer Workflow                   │
                            └──────────────────────────────────────────────────────┘
                                         │                        │
                                         ▼                        ▼
                               ┌──────────────┐        ┌───────────────────┐
                               │  C Source     │        │  Execution Env    │
                               │  (.c/.h)      │        │  • QEMU           │
                               └──────┬───────┘        │  • Spike          │
                                      │                 │  • Hardware+JTAG  │
                                      ▼                 │  • VP / FPGA      │
                               ┌──────────────┐        └────────┬──────────┘
                               │  RISC-V GCC  │                 │
                               │  (with -g)   │                 │ Produces
                               └──────┬───────┘                 │ PC trace
                                      │                         │
                                      ▼                         ▼
                               ┌──────────────┐        ┌──────────────┐
                               │  ELF Binary  │        │  Trace File  │
                               │  + DWARF     │        │  (.log/.csv) │
                               └──────┬───────┘        └──────┬───────┘
                                      │                        │
                                      └────────┬───────────────┘
                                               │
                                               ▼
                                      ┌────────────────┐
                                      │    rvcov       │
                                      │  (this tool)   │
                                      └────────┬───────┘
                                               │
                              ┌────────────────┼────────────────┐
                              ▼                ▼                ▼
                       ┌────────────┐  ┌────────────┐  ┌────────────┐
                       │ Text       │  │ HTML       │  │ Machine-   │
                       │ Summary    │  │ Report     │  │ Readable   │
                       │ (stdout)   │  │ (browser)  │  │ (future)   │
                       └────────────┘  └────────────┘  └────────────┘
```

### 2.1 External Interfaces

| Interface | Direction | Format | Description |
|-----------|-----------|--------|-------------|
| ELF Binary | Input | ELF + DWARF v2–v5 | Compiled with `-g` debug flag; contains `.debug_line`, `.debug_info`, `.text` sections |
| Linker Map | Input (optional) | Text (.map) | Supplementary symbol information from the GCC linker |
| PC Trace | Input | Multiple (see §4.2) | Sequence of executed instruction addresses |
| Source Files | Input (optional) | C/H text | Original source code for annotated HTML reports |
| HTML Report | Output | HTML + CSS | Per-file source-annotated coverage with summary index |
| Text Summary | Output | stdout | Quick console summary with coverage percentages |

### 2.2 Key Constraints

1. **Zero target overhead** — rvcov must never require code instrumentation, runtime libraries, or additional RAM/flash on the target
2. **ISA-aware but not ISA-coupled** — primary support is RISC-V (RV32/RV64 + C extension), but the architecture allows future ISA backends
3. **Large trace files** — trace ingestion must be streaming/generator-based to handle multi-GB traces
4. **Offline processing** — all analysis happens post-execution; no real-time requirements
5. **Python ≥ 3.9** — chosen for rapid development, rich ELF tooling (pyelftools), and easy CI/CD integration

---

## 3. Architectural Overview

### 3.1 Layered Architecture

rvcov follows a **pipeline architecture** with four processing stages, each implemented as an independent module with clean interfaces:

```
┌─────────────────────────────────────────────────────────────────────┐
│                         CLI / Orchestrator                          │
│                           (cli.py)                                  │
├──────────────┬──────────────┬──────────────────┬────────────────────┤
│              │              │                  │                    │
│  Stage 1     │  Stage 2     │  Stage 3         │  Stage 4          │
│  ELF/DWARF   │  Trace       │  Coverage        │  Report           │
│  Parser      │  Ingestion   │  Analysis        │  Generation       │
│              │              │                  │                    │
│ elf_parser.py│trace_ingest.py│ coverage.py      │ report.py         │
│              │              │                  │                    │
├──────────────┴──────────────┴──────────────────┴────────────────────┤
│                     External Libraries                              │
│                 pyelftools │ jinja2                                  │
└─────────────────────────────────────────────────────────────────────┘
```

### 3.2 Module Dependency Graph

```
cli.py
  ├── elf_parser.py      (depends on: pyelftools)
  ├── trace_ingest.py    (depends on: stdlib only)
  ├── coverage.py        (depends on: elf_parser data types)
  └── report.py          (depends on: coverage data types, jinja2)
```

Dependencies flow strictly left-to-right (pipeline order). `coverage.py` and `report.py` depend only on the *data classes* exported by earlier stages, not on their internal implementations.

### 3.3 Component Summary

| Component | Responsibility | Input | Output |
|-----------|---------------|-------|--------|
| **elf_parser** | Parse ELF/DWARF; build addr↔source mappings; detect branches | ELF file path | `AddressMap` data structure |
| **trace_ingest** | Parse PC trace from any supported format; yield addresses | Trace file path + config | `Set[int]` of executed PC addresses |
| **coverage** | Correlate executed PCs against address map; compute metrics | `AddressMap` + `Set[int]` | `CoverageReport` data structure |
| **report** | Render HTML reports with annotated source and summaries | `CoverageReport` + source files | HTML/CSS files on disk |
| **cli** | Parse CLI arguments; orchestrate the pipeline; optional auto-run | User arguments | Invokes pipeline stages |

---

## 4. Component Architecture

### 4.1 Stage 1 — ELF/DWARF Parser (`elf_parser.py`)

**Purpose:** Extract everything needed from the compiled binary to map machine addresses back to source code.

#### 4.1.1 Internal Sub-stages

```
ELF File
  │
  ├─ 1a. DWARF Line Number Program ──▶ addr_to_source, source_to_addrs
  │       (.debug_line section)          (bidirectional address↔line map)
  │
  ├─ 1b. DWARF DIE Tree ─────────────▶ functions[]
  │       (DW_TAG_subprogram entries)    (name, file, line range, addr range)
  │
  ├─ 1c. .text Section Scan ─────────▶ branches{}
  │       (instruction opcode decode)    (conditional/unconditional, target addr)
  │
  └─ 1d. Executable Section Scan ────▶ executable_addrs
          (SHF_EXECINSTR flag)           (set of all possible instruction addrs)
```

#### 4.1.2 Key Data Structures

```
AddressMap
├── addr_to_source: Dict[int, SourceLine]       # PC → source location
├── source_to_addrs: Dict[SourceLine, Set[int]] # source → all PCs for that line
├── functions: List[FunctionInfo]                # function metadata
├── branches: Dict[int, BranchInfo]             # branch instruction metadata
├── executable_addrs: Set[int]                  # all valid instruction addresses
├── source_files: Set[str]                      # unique source file paths
└── executable_lines: Dict[str, Set[int]]       # file → set of executable line numbers
```

#### 4.1.3 DWARF Line Number Program Processing

The DWARF `.debug_line` section contains a compact bytecode program (a state machine) that, when "executed," produces `(address, file, line, column)` tuples. rvcov walks each Compilation Unit's line program and records every state transition as an address-to-source mapping.

**Key considerations:**
- File indices in DWARF are 1-based and reference the line program's file table
- Include directories must be resolved to construct full file paths
- `end_sequence` states mark the end of a contiguous code region and are skipped
- Byte strings from DWARF are decoded as UTF-8 with replacement on errors

#### 4.1.4 RISC-V Branch Detection

Branch detection scans the raw `.text` section bytes and decodes RISC-V opcodes:

| Instruction Class | Opcode (bits [6:0]) | Width | Coverage Role |
|-------------------|---------------------|-------|---------------|
| BEQ, BNE, BLT, BGE, BLTU, BGEU | `0b1100011` | 32-bit | Conditional branch (C1) |
| JAL x0 | `0b1101111` (rd=0) | 32-bit | Unconditional jump |
| C.BEQZ | funct3=`0b110`, op=`0b01` | 16-bit | Conditional branch (C1) |
| C.BNEZ | funct3=`0b111`, op=`0b01` | 16-bit | Conditional branch (C1) |

For 32-bit conditional branches, the B-type immediate is decoded to compute the branch target address, enabling the coverage engine to verify whether both taken and not-taken paths were exercised.

### 4.2 Stage 2 — Trace Ingestion (`trace_ingest.py`)

**Purpose:** Parse PC traces from any supported source and produce a uniform stream of integer addresses.

#### 4.2.1 Format Support Matrix

| Format | Detection Heuristic | Parser Function | Source |
|--------|-------------------|-----------------|--------|
| Plain Hex | Lines matching `^(0x)?[0-9a-f]+$` | `_parse_plain_hex` | Any tool outputting hex PCs |
| QEMU in_asm | `IN:` keyword in header | `_parse_qemu_in_asm` | `qemu -d in_asm -D trace.log` |
| QEMU exec | `Trace` + `guest_pc` in header | `_parse_qemu_exec` | `qemu -d exec -D trace.log` |
| QEMU cpu | `pc` in register dump | `_parse_qemu_cpu` | `qemu -d cpu -D trace.log` |
| Spike Log | `core N: 0x...` pattern | `_parse_spike_log` | `spike -l --log=trace.log` |
| Binary 32 | `.bin`/`.raw` extension | `_parse_binary_32` | Custom trace hardware |
| Binary 64 | Explicit config | `_parse_binary_64` | Custom trace hardware |
| J-Link CSV | `.csv` extension + header row | `_parse_jlink_csv` | Segger J-Link trace export |
| Trace32 | `trace.list` keyword | `_parse_trace32` | Lauterbach Trace32 export |
| Custom Regex | User-provided | `_parse_custom_regex` | Any text format |

#### 4.2.2 Streaming Architecture

All parsers are implemented as **Python generators** (`yield`). This allows processing of multi-gigabyte trace files without proportional memory usage:

```python
# Generator chain: parse → filter → deduplicate → yield
for pc in parser(trace_path):
    if filter_range and not (low <= pc <= high):
        continue
    if deduplicate and pc == last_pc:
        continue
    yield pc
```

The final consumer (`ingest_trace_to_set`) collapses the stream into a `Set[int]` of unique addresses, which is the optimal structure for the coverage analysis stage (O(1) membership test).

#### 4.2.3 Auto-Detection Strategy

```
1. Check file extension (.bin → binary, .csv → J-Link)
2. Read first 4 KB of file as text
3. Search for format-specific signatures:
   - "IN:" → QEMU in_asm
   - "Trace" + "guest_pc" → QEMU exec
   - "pc =" or "PC:" → QEMU cpu
   - "core N: 0x..." → Spike
4. Count hex-only lines; if >50% → Plain hex
5. Fallback: Plain hex
```

### 4.3 Stage 3 — Coverage Analysis (`coverage.py`)

**Purpose:** Correlate the set of executed PCs against the address map to compute all coverage metrics.

#### 4.3.1 Analysis Pipeline

```
                    AddressMap                 executed_pcs (Set[int])
                        │                              │
                        └──────────┬───────────────────┘
                                   │
              ┌────────────────────┼────────────────────┐
              ▼                    ▼                    ▼
    ┌──────────────────┐ ┌──────────────────┐ ┌──────────────────┐
    │  Statement       │ │  Decision        │ │  Function        │
    │  Coverage        │ │  Coverage        │ │  Coverage        │
    │                  │ │                  │ │                  │
    │  For each        │ │  For each branch │ │  For each func   │
    │  source_line:    │ │  instruction:    │ │  entry:          │
    │  any addr in     │ │  check target +  │ │  check low_pc    │
    │  executed_pcs?   │ │  fall-through in │ │  in executed_pcs  │
    │                  │ │  executed_pcs    │ │                  │
    └────────┬─────────┘ └────────┬─────────┘ └────────┬─────────┘
             │                    │                    │
             └────────────────────┼────────────────────┘
                                  ▼
                          CoverageReport
                     ┌─────────────────────┐
                     │ files: Dict[str,     │
                     │   FileCoverage]      │
                     │   ├── lines{}        │
                     │   ├── branches[]     │
                     │   └── functions[]    │
                     └─────────────────────┘
```

#### 4.3.2 Statement Coverage Algorithm

```
For each (SourceLine → Set[address]) in addr_map.source_to_addrs:
    hit_count = |{ addr ∈ addresses : addr ∈ executed_pcs }|
    line.is_covered = (hit_count > 0)
```

A source line is "executable" if the DWARF line program assigned at least one instruction address to it. A line is "covered" if any of its associated addresses were observed in the trace. The hit count records the total number of address hits (useful for hotspot analysis).

#### 4.3.3 Decision Coverage Algorithm

For each conditional branch instruction at address `A` with target `T`:

```
branch.taken     = (T ∈ executed_pcs)          # branch outcome: jumped to target
branch.not_taken = ((A + instr_size) ∈ executed_pcs)  # branch outcome: fell through

branch.is_fully_covered = branch.taken AND branch.not_taken
```

The instruction size is 4 bytes for standard RISC-V and 2 bytes for compressed (C extension) instructions. A heuristic detects compressed branches by checking if `addr + 2` has a DWARF mapping.

#### 4.3.4 Function Coverage Algorithm

```
For each FunctionInfo with entry address low_pc:
    function.is_called = (low_pc ∈ executed_pcs)
```

Additionally, per-function statement coverage is computed by filtering the file's line coverage to lines within `[start_line, end_line]`.

#### 4.3.5 Data Model Hierarchy

```
CoverageReport
  └── files: Dict[str, FileCoverage]
        ├── file: str
        ├── lines: Dict[int, LineCoverage]
        │     ├── line: int
        │     ├── is_executable: bool
        │     └── hit_count: int
        ├── branches: List[BranchCoverage]
        │     ├── address: int
        │     ├── source: SourceLine
        │     ├── taken: bool
        │     └── not_taken: bool
        ├── functions: List[FunctionCoverage]
        │     ├── name: str
        │     ├── is_called: bool
        │     ├── executable_lines: int
        │     └── covered_lines: int
        └── source_text: Optional[List[str]]
```

### 4.4 Stage 4 — Report Generation (`report.py`)

**Purpose:** Render human-readable coverage reports.

#### 4.4.1 Output Structure

```
output_dir/
├── index.html          # Summary page: overall metrics + per-file table
├── style.css           # Shared dark-theme stylesheet
├── src_main_c.html     # Per-file: source view + branch annotations
├── src_uart_c.html     # Per-file: source view + branch annotations
└── ...
```

#### 4.4.2 Rendering Pipeline

```
CoverageReport
    │
    ├── Load source files from disk (resolve paths via source_root)
    │
    ├── Index Page
    │   ├── Summary cards (statement %, decision %, function %)
    │   ├── Progress bars with color coding (green ≥90%, yellow ≥70%, red <70%)
    │   └── Per-file table with sortable columns
    │
    └── Per-file Pages
        ├── Header with file-level metrics
        ├── Source view: line-by-line with columns:
        │   ├── Line number
        │   ├── Hit count (green = covered, red = uncovered, blank = non-executable)
        │   ├── Branch annotation (T:✓/✗ F:✓/✗ for conditional branches)
        │   └── Source code text (HTML-escaped)
        └── Function table (name, line range, called?, coverage %)
```

#### 4.4.3 Template Engine

Jinja2 templates are embedded as Python string constants within `report.py` (no external template files to manage). The `Environment` uses `BaseLoader` since templates are in-memory strings.

### 4.5 CLI / Orchestrator (`cli.py`)

**Purpose:** User-facing entry point. Parses arguments, orchestrates the four pipeline stages, and optionally invokes external simulators.

#### 4.5.1 Commands

| Command | Purpose | Stages Invoked |
|---------|---------|---------------|
| `rvcov analyze` | Offline analysis of pre-captured trace | 1 → 2 → 3 → 4 |
| `rvcov trace-cmd` | Print simulator command for trace capture | — (informational) |
| `rvcov run` | Run simulator + analyze (all-in-one) | Exec → 1 → 2 → 3 → 4 |

---

## 5. Data Flow

### 5.1 End-to-End Data Flow Diagram

```
  ┌──────┐    ┌──────┐
  │ .c   │    │ .h   │    C source files
  └──┬───┘    └──┬───┘
     │           │
     ▼           ▼
  ┌──────────────────┐
  │  riscv-gcc -g    │    Compiler (external)
  └────────┬─────────┘
           │
           ▼
  ┌──────────────────┐    ELF binary with DWARF sections:
  │  firmware.elf    │    .debug_line  → address ↔ source line
  │  + .debug_line   │    .debug_info  → function DIEs
  │  + .debug_info   │    .text        → raw instruction bytes
  │  + .text         │    .symtab      → symbol table
  └──┬─────┬─────────┘
     │     │
     │     │  ┌──────────────────────────────────────────────┐
     │     │  │ Execution Environment                        │
     │     │  │                                              │
     │     └──│─▶ QEMU / Spike / HW + JTAG / VP             │
     │        │                                              │
     │        │  Captures: PC address of each executed       │
     │        │  instruction into trace.log                  │
     │        └──────────────────┬───────────────────────────┘
     │                           │
     │                           ▼
     │                  ┌──────────────────┐
     │                  │  trace.log       │  Format: text / binary / CSV
     │                  └────────┬─────────┘
     │                           │
     ▼                           ▼
  ┌──────────────────┐  ┌──────────────────┐
  │  ELF Parser      │  │  Trace Ingest    │
  │  (elf_parser.py) │  │  (trace_ingest)  │
  │                  │  │                  │
  │  Outputs:        │  │  Outputs:        │
  │  AddressMap      │  │  Set[int]        │
  │  {addr→line,     │  │  (unique PCs)    │
  │   branches,      │  │                  │
  │   functions}     │  │                  │
  └──────┬───────────┘  └────────┬─────────┘
         │                       │
         └───────────┬───────────┘
                     │
                     ▼
          ┌──────────────────────┐
          │  Coverage Analysis   │
          │  (coverage.py)       │
          │                      │
          │  Correlates:         │
          │  executed_pcs ∩      │
          │  addr_to_source      │
          │                      │
          │  Outputs:            │
          │  CoverageReport      │
          │  {per-file lines,    │
          │   branches, funcs}   │
          └──────────┬───────────┘
                     │
                     ▼
          ┌──────────────────────┐
          │  Report Generator    │
          │  (report.py)         │
          │                      │
          │  + Source file text   │
          │                      │
          │  Outputs:            │
          │  index.html          │
          │  <file>.html (each)  │
          │  style.css           │
          └──────────────────────┘
```

### 5.2 Data Size Characteristics

| Data Item | Typical Size | Scaling Factor |
|-----------|-------------|----------------|
| ELF DWARF line info | 10K–500K entries | Proportional to code size |
| Address map in memory | ~100 bytes/entry | ~1 MB for 10K lines of C |
| Trace file | 1 MB – 10 GB | Proportional to execution duration |
| Executed PC set | 1K – 100K unique addrs | Bounded by code size |
| Coverage report (memory) | ~200 bytes/line | ~2 MB for 10K lines of C |
| HTML output | 50 KB – 5 MB | Proportional to code size |

---

## 6. Deployment Architecture

### 6.1 Development / Local Use

```
Developer Machine
├── RISC-V GCC toolchain
├── QEMU or Spike (optional)
├── Python 3.9+
│   ├── pyelftools
│   └── jinja2
└── rvcov (pip install -e .)
```

### 6.2 CI/CD Integration

```
┌─────────────────────────────────────────────────────────┐
│  CI Pipeline (GitHub Actions / Jenkins / GitLab CI)     │
│                                                         │
│  1. Checkout source                                     │
│  2. Build: riscv-gcc -g -o firmware.elf src/*.c         │
│  3. Trace: qemu-system-riscv32 ... -d in_asm -D trace  │
│  4. Analyze: rvcov analyze --elf ... --trace ... --html │
│  5. Publish: upload coverage_report/ as artifact        │
│  6. Gate: parse stdout for coverage % threshold         │
└─────────────────────────────────────────────────────────┘
```

### 6.3 Hardware-in-the-Loop

```
┌───────────────┐      ┌──────────────────┐
│  Target Board │◄────▶│  Debug Probe     │
│  (RISC-V SoC) │      │  (J-Link / FTDI) │
└───────────────┘      └────────┬─────────┘
                                │ JTAG / SWD
                                ▼
                       ┌──────────────────┐
                       │  Host PC         │
                       │  ├── OpenOCD     │
                       │  ├── GDB / Probe │
                       │  │   SW exports  │
                       │  │   trace.csv   │
                       │  └── rvcov       │
                       │      analyze     │
                       └──────────────────┘
```

---

## 7. Cross-Cutting Concerns

### 7.1 Error Handling Strategy

| Layer | Strategy |
|-------|----------|
| ELF Parser | Raises `ValueError` if ELF lacks DWARF info; tolerates missing attributes in DIEs |
| Trace Ingest | Auto-detect with graceful fallback to PLAIN_HEX; individual parse errors yield warning, not abort |
| Coverage Engine | Silently skips addresses/branches not in the address map (common for library code) |
| Report Generator | Renders "(source not available)" placeholder when source files cannot be found |
| CLI | Catches exceptions at top level; prints actionable error messages |

### 7.2 Performance Considerations

| Concern | Mitigation |
|---------|-----------|
| Large trace files (GB+) | Generator-based ingestion; only the unique PC *set* is kept |
| Large ELF files | DWARF is parsed once; results stored in dict/set for O(1) lookup |
| Coverage computation | Set intersection: O(n) where n = |source_to_addrs| |
| HTML rendering | Jinja2 with in-memory templates; one pass per file |

### 7.3 Extensibility Points

| Extension | How to Add |
|-----------|-----------|
| New trace format | Add a `_parse_<name>()` generator in `trace_ingest.py` + register in `parser_map` |
| New ISA (ARM, x86) | Replace branch opcode detection in `_extract_branches()` |
| New output format (JSON, LCOV, Cobertura) | Add a new renderer alongside `report.py` |
| MC/DC coverage | Extend `BranchCoverage` with condition-level tracking |
| Merge multiple traces | Union the `Set[int]` from multiple `ingest_trace_to_set()` calls |

### 7.4 Security & Trust

- rvcov reads binary files (ELF, trace). All parsing uses bounds-checked Python operations; no native extensions.
- No network access. No data exfiltration. No telemetry.
- Source file content is loaded read-only and HTML-escaped before rendering (XSS-safe).

---

## 8. Technology Stack

| Layer | Technology | Rationale |
|-------|-----------|-----------|
| Language | Python 3.9+ | Rich ELF ecosystem, rapid iteration, CI-friendly |
| ELF/DWARF parsing | pyelftools | Pure Python, well-maintained, DWARF v2–v5, no C dependencies |
| Templating | Jinja2 | Industry standard, fast, auto-escaping capable |
| CLI | argparse (stdlib) | Zero extra dependencies, subcommand support |
| Data structures | dataclasses | Clean, typed, low boilerplate |
| Build system | setuptools + pyproject.toml | PEP 621 standard, `pip install -e .` workflow |

---

## 9. Revision History

| Version | Date | Author | Changes |
|---------|------|--------|---------|
| 1.0 | 2026-02-26 | rvcov team | Initial architecture document |
