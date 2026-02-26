# rvcov — Detailed Design Document

**Document Version:** 1.0  
**Date:** 2026-02-26  
**Status:** Initial Release  
**Prerequisite:** [ARCHITECTURE.md](ARCHITECTURE.md) — read the architecture document first for system context  

---

## Table of Contents

1. [Design Philosophy](#1-design-philosophy)
2. [Module Design — ELF/DWARF Parser](#2-module-design--elfdwarf-parser)
3. [Module Design — Trace Ingestion](#3-module-design--trace-ingestion)
4. [Module Design — Coverage Analysis Engine](#4-module-design--coverage-analysis-engine)
5. [Module Design — Report Generator](#5-module-design--report-generator)
6. [Module Design — CLI Orchestrator](#6-module-design--cli-orchestrator)
7. [Data Structures Reference](#7-data-structures-reference)
8. [Algorithm Details](#8-algorithm-details)
9. [RISC-V ISA Reference for Coverage](#9-risc-v-isa-reference-for-coverage)
10. [Coverage Metric Definitions](#10-coverage-metric-definitions)
11. [Design Decisions & Rationale](#11-design-decisions--rationale)
12. [Limitations & Known Trade-offs](#12-limitations--known-trade-offs)
13. [Future Design Considerations](#13-future-design-considerations)

---

## 1. Design Philosophy

### 1.1 Core Principles

| # | Principle | Implication |
|---|-----------|-------------|
| P1 | **Non-intrusive** | Never modify source code, compiler output, or target behavior |
| P2 | **Post-mortem analysis** | All processing happens after execution completes; no real-time coupling |
| P3 | **Format agnostic** | Accept PC traces from any source via pluggable parsers |
| P4 | **Streaming over buffering** | Handle arbitrarily large traces without proportional RAM |
| P5 | **Separation of concerns** | Each stage is independently testable and replaceable |
| P6 | **Fail gracefully** | Missing data degrades the report, never crashes the tool |

### 1.2 Design Anti-Patterns Avoided

- **No source instrumentation** — unlike gcov/CTC++, no `#pragma`, no counter insertions
- **No runtime library on target** — no `__gcov_flush()`, no UART dump routines
- **No binary patching** — the ELF is read-only; never modified
- **No tight coupling to one simulator** — trace format is an abstraction, not hardcoded to QEMU

---

## 2. Module Design — ELF/DWARF Parser

**File:** `rvcov/elf_parser.py`  
**Public API:** `parse_elf()`, `parse_map_file()`  
**Exported types:** `AddressMap`, `SourceLine`, `FunctionInfo`, `BranchInfo`

### 2.1 Class Diagram

```
┌──────────────────────────────────────────────────────────────────┐
│                         AddressMap                                │
├──────────────────────────────────────────────────────────────────┤
│ + addr_to_source: Dict[int, SourceLine]                          │
│ + source_to_addrs: Dict[SourceLine, Set[int]]                    │
│ + functions: List[FunctionInfo]                                   │
│ + branches: Dict[int, BranchInfo]                                 │
│ + executable_addrs: Set[int]                                      │
│ + source_files: Set[str]                                          │
│ + executable_lines: Dict[str, Set[int]]                           │
├──────────────────────────────────────────────────────────────────┤
│ + add_mapping(addr: int, source: SourceLine) → void               │
└──────────────────────────────────────────────────────────────────┘
         ▲ uses                ▲ uses                ▲ uses
         │                     │                     │
┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│  SourceLine  │     │ FunctionInfo │     │  BranchInfo  │
├──────────────┤     ├──────────────┤     ├──────────────┤
│ file: str    │     │ name: str    │     │ address: int │
│ line: int    │     │ file: str    │     │ source: SL   │
│ column: int  │     │ start_line   │     │ branch_type  │
├──────────────┤     │ end_line     │     │ target_addr  │
│ __hash__()   │     │ low_pc       │     │ is_conditional│
│ __eq__()     │     │ high_pc      │     └──────────────┘
└──────────────┘     └──────────────┘
```

### 2.2 `parse_elf()` — Detailed Flow

```python
def parse_elf(elf_path, source_root=None) -> AddressMap:
```

**Preconditions:**
- `elf_path` is a valid ELF file
- ELF contains DWARF debug sections (compiled with `-g`)

**Processing steps:**

```
Step 1: _extract_line_info(dwarf, addr_map, source_root)
  │
  │  Iterates all Compilation Units (CUs) in the DWARF .debug_line section.
  │  For each CU:
  │    a) Build file_table from line program header (file index → path)
  │    b) Walk the line program state machine
  │    c) For each state with file > 0, line > 0, not end_sequence:
  │       → addr_map.add_mapping(state.address, SourceLine(file, line, col))
  │
Step 2: _extract_function_info(dwarf, addr_map, source_root)
  │
  │  Iterates all DIEs tagged DW_TAG_subprogram.
  │  For each:
  │    a) Extract DW_AT_name → function name
  │    b) Extract DW_AT_low_pc, DW_AT_high_pc → address range
  │       Note: high_pc may be absolute or relative (constant form class)
  │    c) Extract DW_AT_decl_file, DW_AT_decl_line → source location
  │    d) Estimate end_line by scanning addr_to_source within [low_pc, high_pc)
  │    e) Append FunctionInfo to addr_map.functions
  │
Step 3: _extract_branches(elf, addr_map)
  │
  │  Reads raw bytes of .text section.
  │  Walks instruction by instruction (variable length: 2 or 4 bytes):
  │    a) Check low 2 bits: if ≠ 0b11 → compressed 16-bit instruction
  │       - Check for C.BEQZ / C.BNEZ opcodes
  │    b) Else → 32-bit instruction
  │       - Check for B-type (conditional) or JAL x0 (unconditional)
  │       - For B-type: decode B-immediate → compute target address
  │    c) Only create BranchInfo if the address has a DWARF source mapping
  │
Step 4: _collect_executable_addrs(elf, addr_map)
  │
  │  Iterates all sections with SHF_EXECINSTR flag.
  │  Adds every 2-byte-aligned address to executable_addrs set.
  │  (2-byte alignment supports the C extension)
```

**Postconditions:**
- `addr_map.addr_to_source` contains all DWARF-mapped instruction addresses
- `addr_map.source_to_addrs` is the reverse mapping
- `addr_map.branches` contains all detected conditional/unconditional branches
- `addr_map.functions` lists all named subprograms

### 2.3 DWARF File Table Resolution

The file table in DWARF v2–v4 uses indexed references:

```
Header:
  include_directory[0] = "/home/user/project/src"
  include_directory[1] = "/usr/include"
  file_entry[1] = { name="main.c", dir_index=1 }   → "/home/user/project/src/main.c"
  file_entry[2] = { name="stdint.h", dir_index=2 }  → "/usr/include/stdint.h"

Line states reference file_entry by 1-based index.
```

**Path normalization:**
1. If `dir_index > 0`, prepend `include_directory[dir_index - 1]`
2. If `source_root` is provided and path is relative, prepend `source_root`
3. Apply `os.path.normpath()` to clean up `..` and redundant separators

### 2.4 B-Immediate Decoding (RISC-V)

The B-type immediate is scattered across the instruction word:

```
  31    30:25    24:20  19:15  14:12    11:8      7     6:0
┌─────┬────────┬──────┬──────┬───────┬────────┬──────┬────────┐
│imm  │ imm    │  rs2 │  rs1 │funct3 │ imm    │ imm  │ opcode │
│[12] │ [10:5] │      │      │       │ [4:1]  │ [11] │1100011 │
└─────┴────────┴──────┴──────┴───────┴────────┴──────┴────────┘

Reconstructed: imm = {imm[12], imm[11], imm[10:5], imm[4:1], 0}
Sign-extended from bit 12 to native width.
```

**Implementation:**
```python
imm = (imm12 << 12) | (imm11 << 11) | (imm10_5 << 5) | (imm4_1 << 1)
if imm12:  # sign bit set
    imm |= 0xFFFFE000
    imm -= 0x100000000  # Python int → signed
target = branch_address + imm
```

### 2.5 Supplementary Map File Parser

`parse_map_file()` parses GNU linker map output to extract `symbol → (address, size)` pairs. This is used when:
- DWARF is incomplete (e.g., assembly-only modules)
- User wants to verify function addresses against the linker output
- Symbol names are needed for assembly functions without DWARF DIEs

---

## 3. Module Design — Trace Ingestion

**File:** `rvcov/trace_ingest.py`  
**Public API:** `ingest_trace()`, `ingest_trace_to_set()`, `generate_qemu_trace_command()`, `generate_spike_trace_command()`  
**Exported types:** `TraceFormat`, `TraceConfig`

### 3.1 Parser Selection Strategy

```
ingest_trace(trace_path, config)
    │
    ├── config.format == AUTO?
    │   │
    │   YES → _detect_format(trace_path) → resolved format
    │   NO  → use config.format directly
    │
    ├── Look up parser in parser_map: Dict[TraceFormat, Callable]
    │
    └── Wrap parser output with filter chain:
        ├── Address range filter (config.filter_range)
        ├── Deduplication filter (config.deduplicate)
        └── yield pc
```

### 3.2 Parser Design Pattern

Every parser follows the same contract:

```python
def _parse_<format>(path: str) -> Generator[int, None, None]:
    """
    Open file, parse format-specific structure, yield integer PC addresses.
    Must handle:
      - Comments / blank lines (skip)
      - Malformed lines (skip gracefully)
      - Large files (streaming, no full-file buffering)
    """
```

### 3.3 Auto-Detection Decision Tree

```
                                  ┌──────────┐
                                  │  Input   │
                                  │  File    │
                                  └────┬─────┘
                                       │
                              ┌────────┴────────┐
                              │ Check extension  │
                              └────────┬────────┘
                                       │
                         ┌─────────────┼────────────────┐
                         │             │                │
                    ext=.bin/.raw   ext=.csv        other
                         │             │                │
                         ▼             ▼                ▼
                    BINARY_32     JLINK_CSV      Read 4KB header
                                                       │
                                          ┌────────────┼────────────────┐
                                          │            │                │
                                     "IN:" in     "Trace"+"guest_pc"   "pc=" or
                                      header?      in header?          "PC:" ?
                                          │            │                │
                                          ▼            ▼                ▼
                                    QEMU_IN_ASM   QEMU_EXEC       QEMU_CPU
                                                                       │
                                               ┌───────────────────────┤
                                               │                       │
                                          "core N: 0x"           >50% lines
                                          in header?              are hex?
                                               │                       │
                                               ▼                       ▼
                                          SPIKE_LOG              PLAIN_HEX
                                                                  (default)
```

### 3.4 Format-Specific Parser Details

#### 3.4.1 QEMU `-d in_asm` Parser

**Input format:**
```
IN: _start
0x80000000:  lui     a5,0x80002
0x80000004:  addi    sp,sp,-32

IN: uart_putc
0x80000100:  sb      a0,0(a1)
```

**Regex:** `^\s*(0x[0-9a-fA-F]+):\s+`  
**Behavior:** Extracts each instruction address. Block headers (`IN: <name>`) are ignored (no regex match).

#### 3.4.2 Spike Commit Log Parser

**Input format:**
```
core   0: 0x0000000080000000 (0x00000297) auipc   t0, 0x0
core   0: 0x0000000080000004 (0x02028293) addi    t0, t0, 32
```

**Regex:** `core\s+\d+:\s+(0x[0-9a-fA-F]+)`  
**Note:** Spike logs include the instruction encoding in parentheses — ignored by the regex.

#### 3.4.3 Binary Trace Parser

Reads raw packed integers in little-endian byte order:

```
Binary 32: uint32_t[N]  — 4 bytes per address, struct.unpack('<I')
Binary 64: uint64_t[N]  — 8 bytes per address, struct.unpack('<Q')
```

This format is optimal for custom trace hardware that dumps the PC bus directly to storage.

#### 3.4.4 J-Link CSV Parser

Uses Python's `csv.reader`. Auto-detects the address column by scanning the header row for keywords: `address`, `pc`, `addr`. Falls back to column index 2 if no match.

#### 3.4.5 Custom Regex Parser

Accepts a user-provided regex with a named capture group `(?P<addr>...)`:

```bash
rvcov analyze --format custom_regex \
    --custom-regex 'PC=(?P<addr>0x[0-9a-f]+)' ...
```

The captured string is parsed as hexadecimal.

### 3.5 Configuration Model

```python
@dataclass
class TraceConfig:
    format: TraceFormat       # Which parser to use (or AUTO)
    custom_regex: str | None  # For CUSTOM_REGEX format
    addr_width: int           # 32 or 64 (for binary format selection)
    deduplicate: bool         # Remove consecutive identical PCs
    filter_range: tuple|None  # (low, high) address range filter
```

`deduplicate` is useful when the trace includes repeated entries from tight loops or interrupt handlers that would inflate hit counts. `filter_range` restricts analysis to the application code region (e.g., `0x80000000–0x80100000`), excluding ROM/bootloader addresses.

---

## 4. Module Design — Coverage Analysis Engine

**File:** `rvcov/coverage.py`  
**Public API:** `analyze_coverage()`, `load_source_files()`, `print_summary()`  
**Exported types:** `CoverageReport`, `FileCoverage`, `LineCoverage`, `BranchCoverage`, `FunctionCoverage`

### 4.1 Analysis Sequence

```
analyze_coverage(addr_map, executed_pcs, source_filter)
    │
    ├── 1. _analyze_statement_coverage()
    │      For each (SourceLine → Set[addr]) in addr_map.source_to_addrs:
    │        hit_count = count of addrs present in executed_pcs
    │        Create/update LineCoverage entry
    │
    ├── 2. _analyze_decision_coverage()
    │      For each (addr → BranchInfo) in addr_map.branches:
    │        if addr ∈ executed_pcs:
    │          Check target_address ∈ executed_pcs?  → taken
    │          Check (addr + instr_size) ∈ executed_pcs?  → not_taken
    │        Create BranchCoverage entry
    │
    └── 3. _analyze_function_coverage()
           For each FunctionInfo in addr_map.functions:
             is_called = (low_pc ∈ executed_pcs)
             Count executable/covered lines in [start_line, end_line]
             Create FunctionCoverage entry
```

### 4.2 Statement Coverage — Detailed Design

**Input:** `addr_map.source_to_addrs` — maps each unique `(file, line)` to the set of instruction addresses generated for that line.

**Algorithm:**
```
for (source_line, addr_set) in source_to_addrs.items():
    apply source_filter (if provided)
    get_or_create FileCoverage for source_line.file
    hit_count = |addr_set ∩ executed_pcs|
    store LineCoverage(file, line, is_executable=True, hit_count)
```

**Why hit count, not just boolean?**  
Hit count enables future features: execution frequency heatmaps, hot-path analysis, and identifying code that executes an unexpected number of times.

**Source filter semantics:**
The filter is applied as a suffix match against the file path. This handles cases where DWARF stores absolute paths but the user specifies just `main.c`.

### 4.3 Decision Coverage — Detailed Design

**Input:** `addr_map.branches` — maps branch instruction addresses to `BranchInfo` structs containing the branch type, source location, and target address.

**For conditional branches (B-type instructions):**

```
Given: branch at address A with target T

  taken     = (T ∈ executed_pcs)
                ↑ The branch jumped to its target

  not_taken = ((A + instruction_size) ∈ executed_pcs)
                ↑ Execution continued to the next sequential instruction

  fully_covered = taken AND not_taken
```

**Instruction size heuristic:**
- Default: 4 bytes (standard RISC-V)
- If `(A + 2)` has a DWARF mapping: instruction is compressed → size = 2
- This heuristic works because compressed and standard instructions don't overlap at the same address

**Edge cases handled:**
1. *Branch instruction reached but target address unknown* (target_address == 0): Fall through is assumed; `not_taken = True`, `taken = False`
2. *Branch instruction not reached*: Both `taken` and `not_taken` remain `False`
3. *Unconditional branches* (JAL x0): Only `taken` is checked (no not-taken path exists)

### 4.4 Function Coverage — Detailed Design

**Input:** `addr_map.functions` — function metadata including entry point `low_pc`.

**Algorithm:**
```
for func in addr_map.functions:
    is_called = (func.low_pc ∈ executed_pcs)
    
    # Per-function line coverage (subset of file-level line coverage)
    executable = 0
    covered = 0
    for (line_num, line_cov) in file_coverage.lines:
        if func.start_line <= line_num <= func.end_line:
            executable += 1
            if line_cov.is_covered:
                covered += 1
    
    store FunctionCoverage(name, file, lines, is_called, executable, covered)
```

### 4.5 Aggregation Model

```
CoverageReport
 │
 ├── overall_statement_coverage_pct  = Σ covered_lines / Σ executable_lines
 ├── overall_decision_coverage_pct   = Σ branches_covered / Σ total_branches
 ├── overall_function_coverage_pct   = Σ functions_called / Σ total_functions
 │
 └── files: Dict[str, FileCoverage]
      │
      ├── statement_coverage_pct = file.covered / file.executable
      ├── decision_coverage_pct  = file.branches_covered / file.branch_count
      │
      └── functions[]
           └── line_coverage_pct = func.covered / func.executable
```

All percentages are computed as properties (lazy evaluation) so they always reflect the current state of the underlying data.

---

## 5. Module Design — Report Generator

**File:** `rvcov/report.py`  
**Public API:** `generate_html_report()`

### 5.1 Report Generation Pipeline

```
generate_html_report(report, output_dir, title, source_root)
    │
    ├── Create output_dir
    │
    ├── For each file in report.files:
    │   ├── Try to load source text from disk
    │   │   Paths tried: [source_file, source_root/source_file, source_root/basename]
    │   ├── Build annotated line array:
    │   │   For each source line:
    │   │     { num, text (HTML-escaped), css_class, hit_count }
    │   ├── Build branch annotation map:
    │   │   For each branch on this file:
    │   │     line_num → [{ status: "T:✓ F:✗", css: "branch-partial" }]
    │   └── Render file template → <safe_name>.html
    │
    ├── Render index template → index.html
    │
    └── Write style.css
```

### 5.2 HTML Structure Design

#### 5.2.1 Index Page (`index.html`)

```
┌────────────────────────────────────────────────────────────────┐
│  Header: Title + "Generated by rvcov"                          │
├────────────────────────────────────────────────────────────────┤
│  Summary Cards (grid layout):                                  │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐           │
│  │ Statement    │ │ Decision     │ │ Function     │           │
│  │   73.2%      │ │   55.6%      │ │   83.3%      │           │
│  │ 30/41 lines  │ │ 5/9 branches │ │ 5/6 funcs    │           │
│  │ ████████░░░  │ │ █████░░░░░░  │ │ █████████░░  │           │
│  └──────────────┘ └──────────────┘ └──────────────┘           │
├────────────────────────────────────────────────────────────────┤
│  File Table:                                                   │
│  ┌─────────┬───────┬──────────┬─────────┬──────────┬────────┐ │
│  │ File    │ Lines │ Stmt %   │Branches │ Dec %    │ Funcs  │ │
│  ├─────────┼───────┼──────────┼─────────┼──────────┼────────┤ │
│  │ main.c  │ 30/41 │  73.2%   │  5/9    │  55.6%   │  5/6   │ │
│  │ uart.c  │ 12/12 │ 100.0%   │  2/2    │ 100.0%   │  3/3   │ │
│  └─────────┴───────┴──────────┴─────────┴──────────┴────────┘ │
└────────────────────────────────────────────────────────────────┘
```

#### 5.2.2 Per-File Source Page (`<file>.html`)

```
┌────────────────────────────────────────────────────────────────┐
│  Header: filename + metrics + "← Back to summary"              │
├────────────────────────────────────────────────────────────────┤
│  Source View:                                                  │
│  ┌─────┬───────┬────────┬──────────────────────────────────┐  │
│  │ Ln# │ Count │ Branch │ Source Code                       │  │
│  ├─────┼───────┼────────┼──────────────────────────────────┤  │
│  │   1 │       │        │ #include <stdint.h>               │  │  ← non-executable
│  │   2 │       │        │                                   │  │
│  │   3 │     4 │        │ int abs_val(int x) {              │  │  ← covered (green)
│  │   4 │     2 │ T:✓F:✓ │     if (x < 0) {                 │  │  ← branch fully covered
│  │   5 │     1 │        │         return -x;                │  │  ← covered
│  │   6 │       │        │     } else {                      │  │
│  │   7 │     1 │        │         return x;                 │  │  ← covered
│  │  ...│       │        │                                   │  │
│  │  49 │     0 │        │ int unused_func(int x) {          │  │  ← uncovered (red)
│  │  50 │     0 │        │     return x * x;                 │  │  ← uncovered (red)
│  └─────┴───────┴────────┴──────────────────────────────────┘  │
├────────────────────────────────────────────────────────────────┤
│  Function Table:                                               │
│  ┌──────────┬───────────┬────────┬────────────┐               │
│  │ Function │ Lines     │ Called │ Coverage   │               │
│  ├──────────┼───────────┼────────┼────────────┤               │
│  │ abs_val  │ 3-8       │ Yes    │ 100.0%     │               │
│  │ unused   │ 49-51     │ No     │   0.0%     │               │
│  └──────────┴───────────┴────────┴────────────┘               │
└────────────────────────────────────────────────────────────────┘
```

### 5.3 CSS Design System

The stylesheet uses CSS custom properties for theming:

| Token | Value | Usage |
|-------|-------|-------|
| `--green` / `--green-bg` | `#a6e3a1` / 12% opacity | Covered lines, high coverage |
| `--red` / `--red-bg` | `#f38ba8` / 12% opacity | Uncovered lines, low coverage |
| `--yellow` / `--yellow-bg` | `#f9e2af` / 12% opacity | Partial coverage, medium metrics |
| `--bg` / `--bg-alt` | `#1e1e2e` / `#181825` | Page and section backgrounds |
| `--surface` | `#313244` | Card and table backgrounds |
| `--border` | `#45475a` | Subtle borders |

**Coverage threshold colors:**

| Percentage Range | CSS Class | Color |
|-----------------|-----------|-------|
| ≥ 90% | `cov-high` | Green |
| ≥ 70% | `cov-medium` | Yellow |
| < 70% | `cov-low` | Red |

### 5.4 File Naming Convention

Source file paths are sanitized for use as HTML filenames:
```
/home/user/src/main.c  →  _home_user_src_main_c.html
src/uart.c             →  src_uart_c.html
```

Characters replaced: `/`, `\`, `.`, `:` → `_`

### 5.5 Template Architecture

Templates are stored as Python triple-quoted string constants (`_INDEX_TEMPLATE`, `_FILE_TEMPLATE`) rather than external files. This eliminates file discovery issues, packaging complexity, and path resolution problems in `pip install` scenarios.

The Jinja2 `Environment` is configured with:
- `loader=BaseLoader()` — templates are passed as raw strings
- `autoescape=False` — HTML escaping is handled explicitly via `html.escape()` during line annotation building

---

## 6. Module Design — CLI Orchestrator

**File:** `rvcov/cli.py`  
**Entry point:** `main()` (registered as console script `rvcov` in pyproject.toml)

### 6.1 Command Structure

```
rvcov
├── analyze    ← Primary command: offline analysis
│   ├── --elf (required)
│   ├── --trace (required)
│   ├── --format (auto|plain_hex|qemu_in_asm|...)
│   ├── --custom-regex
│   ├── --source-root
│   ├── --source-filter
│   ├── --html-dir
│   ├── --title
│   └── --addr-width (32|64)
│
├── trace-cmd  ← Helper: print simulator command
│   ├── --elf (required)
│   ├── --simulator (qemu|spike)
│   ├── --machine, --cpu, --isa
│   └── --trace-output
│
└── run        ← All-in-one: simulate + analyze
    ├── --elf (required)
    ├── --simulator (qemu|spike)
    ├── --timeout
    ├── --qemu-args
    └── (all analyze options)
```

### 6.2 `analyze` Command — Orchestration Flow

```
_cmd_analyze(args):
    │
    ├── 1. parse_elf(args.elf, args.source_root) → addr_map
    │      Print: mapping count, function count, branch count
    │
    ├── 2. ingest_trace_to_set(args.trace, config) → executed_pcs
    │      Print: unique address count
    │
    ├── 3. analyze_coverage(addr_map, executed_pcs, source_filter) → report
    │
    ├── 4. load_source_files(report, source_root)
    │
    ├── 5. print_summary(report)  → stdout
    │
    └── 6. generate_html_report(report, html_dir, title)  [if --html-dir]
```

### 6.3 `run` Command — Simulator Integration

```
_cmd_run(args):
    │
    ├── Build subprocess command for QEMU or Spike
    │
    ├── Execute with subprocess.run(timeout=args.timeout)
    │   ├── TimeoutExpired? → Print warning, continue with partial trace
    │   ├── Non-zero exit? → Print warning, continue
    │   └── FileNotFoundError? → Print install instructions, exit
    │
    ├── Verify trace file exists
    │
    └── Call _cmd_analyze() with appropriate format setting
```

---

## 7. Data Structures Reference

### 7.1 Complete Type Hierarchy

```
Input Types (elf_parser.py)
├── SourceLine(file: str, line: int, column: int)
├── FunctionInfo(name, file, start_line, end_line, low_pc, high_pc)
├── BranchInfo(address, source, branch_type, target_address, is_conditional)
└── AddressMap(addr_to_source, source_to_addrs, functions, branches,
               executable_addrs, source_files, executable_lines)

Analysis Types (coverage.py)
├── LineCoverage(file, line, is_executable, hit_count)
│   └── .is_covered → bool
├── BranchCoverage(address, source, branch_type, taken, not_taken)
│   ├── .is_fully_covered → bool
│   └── .coverage_fraction → float
├── FunctionCoverage(name, file, start_line, end_line, is_called,
│                     executable_lines, covered_lines)
│   └── .line_coverage_pct → float
├── FileCoverage(file, lines, branches, functions, source_text)
│   ├── .executable_line_count → int
│   ├── .covered_line_count → int
│   ├── .statement_coverage_pct → float
│   ├── .branch_count → int
│   ├── .branches_fully_covered → int
│   ├── .decision_coverage_pct → float
│   ├── .function_count → int
│   └── .functions_called → int
└── CoverageReport(files)
    ├── .total_executable_lines → int
    ├── .total_covered_lines → int
    ├── .overall_statement_coverage_pct → float
    ├── .total_branches → int
    ├── .total_branches_covered → int
    ├── .overall_decision_coverage_pct → float
    ├── .total_functions → int
    ├── .total_functions_called → int
    └── .overall_function_coverage_pct → float

Config Types (trace_ingest.py)
├── TraceFormat(Enum): AUTO, PLAIN_HEX, QEMU_EXEC, QEMU_IN_ASM,
│                       QEMU_CPU, SPIKE_LOG, BINARY_32, BINARY_64,
│                       JLINK_CSV, TRACE32, CUSTOM_REGEX
└── TraceConfig(format, custom_regex, addr_width, deduplicate, filter_range)
```

### 7.2 Key Design Choices for Data Structures

| Choice | Rationale |
|--------|-----------|
| `SourceLine` uses `__hash__` on `(file, line)` only | Column-level granularity is not needed for C statement coverage; two addresses on the same line are the same statement |
| `addr_to_source` is `Dict[int, SourceLine]` | O(1) lookup by PC address during coverage analysis |
| `source_to_addrs` is the reverse mapping | O(1) iteration over all addresses for a source line |
| `executed_pcs` is `Set[int]` | O(1) membership test; order doesn't matter for coverage |
| Metrics are `@property` not pre-computed | Always consistent with underlying data; no stale cache |
| `source_text` is `Optional[List[str]]` | Decoupled from analysis; loaded only for HTML reports |

---

## 8. Algorithm Details

### 8.1 Overall Complexity

| Phase | Time Complexity | Space Complexity |
|-------|----------------|-----------------|
| ELF parsing | O(D + T) where D = DWARF entries, T = .text size | O(D) for address map |
| Trace ingestion | O(N) where N = trace entries | O(U) where U = unique addresses |
| Statement analysis | O(S) where S = source lines | O(S) for line coverage |
| Decision analysis | O(B) where B = branch instructions | O(B) for branch coverage |
| Function analysis | O(F × L) where F = functions, L = avg lines/func | O(F) for function coverage |
| HTML generation | O(S × max_line_length) | O(report size) for output |

### 8.2 Memory Budget Estimation

For a 10,000-line C project:

```
Address map:   ~20K entries × 100 bytes  =   2 MB
Executed PCs:  ~10K unique × 8 bytes      =  80 KB
Line coverage: ~5K lines × 50 bytes       = 250 KB
Branch cov:    ~500 branches × 80 bytes   =  40 KB
Function cov:  ~100 functions × 100 bytes =  10 KB
Source text:   ~10K lines × 80 bytes      = 800 KB
────────────────────────────────────────────────────
Total:                                     ~3.2 MB
```

The trace file itself (potentially gigabytes) is never fully loaded — it is streamed through a generator and collapsed to the unique PC set.

---

## 9. RISC-V ISA Reference for Coverage

### 9.1 Instruction Encoding Formats Used

```
R-type: [funct7][rs2][rs1][funct3][rd][opcode]     — not used by coverage
I-type: [imm[11:0]][rs1][funct3][rd][opcode]        — not used by coverage
S-type: [imm[11:5]][rs2][rs1][funct3][imm[4:0]][op] — not used by coverage
B-type: [imm[12|10:5]][rs2][rs1][f3][imm[4:1|11]][op] — BRANCH (coverage)
U-type: [imm[31:12]][rd][opcode]                     — not used by coverage
J-type: [imm[20|10:1|11|19:12]][rd][opcode]          — JAL (coverage)
```

### 9.2 Branch Instructions Detected

| Mnemonic | Opcode | funct3 | Condition | Coverage Type |
|----------|--------|--------|-----------|---------------|
| BEQ | 1100011 | 000 | rs1 == rs2 | Conditional (C1) |
| BNE | 1100011 | 001 | rs1 ≠ rs2 | Conditional (C1) |
| BLT | 1100011 | 100 | rs1 < rs2 (signed) | Conditional (C1) |
| BGE | 1100011 | 101 | rs1 ≥ rs2 (signed) | Conditional (C1) |
| BLTU | 1100011 | 110 | rs1 < rs2 (unsigned) | Conditional (C1) |
| BGEU | 1100011 | 111 | rs1 ≥ rs2 (unsigned) | Conditional (C1) |
| JAL x0 | 1101111 | — | Always | Unconditional |
| C.BEQZ | 01, f3=110 | — | rs1' == 0 | Conditional (C1) |
| C.BNEZ | 01, f3=111 | — | rs1' ≠ 0 | Conditional (C1) |

### 9.3 Instruction Length Detection

RISC-V uses variable-length instructions (when the C extension is present):

```
bits[1:0] of halfword:
  ≠ 11  →  16-bit compressed instruction (C extension)
  == 11 →  32-bit standard instruction
```

rvcov checks this at each address during `.text` scanning to correctly advance the parser offset by 2 or 4 bytes.

---

## 10. Coverage Metric Definitions

### 10.1 Statement Coverage (C0)

**Definition:** The percentage of executable source lines that were executed at least once.

$$
C_0 = \frac{|\{ L \in \text{executable\_lines} : \exists\, a \in \text{addrs}(L),\; a \in \text{executed\_pcs} \}|}{|\text{executable\_lines}|} \times 100\%
$$

**What is an "executable line"?**  
A line for which the DWARF line number program produced at least one instruction address. Blank lines, comments, declarations without initialization, and preprocessor directives typically produce no addresses and are therefore non-executable.

### 10.2 Decision Coverage (C1)

**Definition:** The percentage of conditional branch points for which both the "taken" and "not-taken" outcomes were exercised.

$$
C_1 = \frac{|\{ B \in \text{branches} : B.\text{taken} \wedge B.\text{not\_taken} \}|}{|\text{branches}|} \times 100\%
$$

**Mapping C to branches:**

| C Construct | Compiler Output | Coverage Requirement |
|-------------|----------------|---------------------|
| `if (cond)` | BEQ/BNE | Both `true` and `false` paths executed |
| `if-else` | BEQ/BNE | Both branches entered |
| `while (cond)` | BEQ/BNE at loop header | Loop entered and exited |
| `for (;;cond;;)` | BEQ/BNE at loop header | Loop entered and exited |
| `switch-case` | Multiple BEQ/BNE | Each compared case taken + default |
| `? :` (ternary) | BEQ/BNE | Both outcomes |

### 10.3 Function Coverage

**Definition:** The percentage of defined functions whose entry point address was executed.

$$
C_\text{func} = \frac{|\{ F \in \text{functions} : F.\text{low\_pc} \in \text{executed\_pcs} \}|}{|\text{functions}|} \times 100\%
$$

---

## 11. Design Decisions & Rationale

### DD-1: PC Trace vs. Source Instrumentation

**Decision:** Use PC trace correlation instead of source code instrumentation.

**Alternatives considered:**
1. Source instrumentation (like gcov/CTC++) — insert counter increments into C code
2. Compiler plugin — modify code generation to add coverage probes
3. Binary instrumentation — patch the ELF to add probes at branch points

**Rationale:**
- Zero overhead on target: no extra instructions, no counter memory, no flush routine
- Works with any execution environment that can export a PC trace
- Does not alter timing or code behavior (critical for safety-critical/real-time systems)
- Works on optimized code (though `-O0` produces best coverage maps)

**Trade-off:** Requires a PC trace source, which may not always be readily available on all hardware.

### DD-2: pyelftools over addr2line

**Decision:** Parse DWARF directly with pyelftools instead of shelling out to `addr2line`.

**Rationale:**
- `addr2line` requires the full RISC-V binutils toolchain installed on the analysis machine
- Calling `addr2line` per-address would be O(N) subprocess invocations
- Batch mode (`addr2line` with piped input) is fragile and hard to parse
- pyelftools is pure Python with no compiled dependencies
- Direct DWARF access enables branch detection and function boundary extraction in the same pass

### DD-3: Set-Based Coverage Computation

**Decision:** Collapse the trace to a `Set[int]` before analysis, rather than processing the trace stream directly.

**Rationale:**
- Statement coverage only cares about whether an address was *ever* hit, not how many times
- Set membership test is O(1), making the analysis phase independent of trace length
- A typical firmware has <100K unique addresses; even 64-bit addresses fit in a few MB
- Hit counts can be computed during set construction if needed

**Trade-off:** Loses execution ordering (cannot reconstruct call sequences). This is acceptable for C0/C1 coverage but would need revisiting for path coverage.

### DD-4: Streaming Trace Ingestion

**Decision:** Implement all trace parsers as Python generators.

**Rationale:**
- QEMU traces can easily reach 1–10 GB for complex test runs
- Loading a 10 GB file into memory would require ~20 GB RAM (text + integer conversion)
- Generators process one line at a time with constant memory overhead
- The upstream consumer (`ingest_trace_to_set`) collapses to a set incrementally

### DD-5: Embedded Jinja2 Templates

**Decision:** Store HTML templates as Python string constants, not external files.

**Rationale:**
- Eliminates template file discovery / path resolution issues
- `pip install` and editable installs work identically
- Templates are small (<200 lines each)
- No risk of template file not being included in the package

### DD-6: Branch Detection via Opcode Scanning

**Decision:** Detect RISC-V branch instructions by scanning raw `.text` bytes rather than using DWARF expression info.

**Rationale:**
- DWARF doesn't explicitly mark branch instructions
- GCC doesn't encode branch/decision metadata in DWARF for C
- Opcode scanning is deterministic and architecture-defined
- RISC-V has a small, fixed set of branch opcodes

**Trade-off:** Cannot distinguish `if(a && b)` from `if(a)` + `if(b)` at the machine level (both produce individual branch instructions). This means decision coverage is at the machine-branch level, not the source-condition level. Full MC/DC would require source-level analysis.

---

## 12. Limitations & Known Trade-offs

### 12.1 Optimization Level Impact

| `-O` Level | DWARF Quality | Branch Mapping | Recommendation |
|------------|---------------|----------------|----------------|
| `-O0` | Excellent: 1:1 line mapping | Accurate | Best for coverage |
| `-O1` | Good: some merging | Minor gaps | Acceptable |
| `-O2` | Fair: instruction reordering, inlining | Reduced accuracy | Use with caution |
| `-Os` | Fair: size-optimized | Similar to -O2 | Use with caution |
| `-O3` | Poor: heavy inlining, loop unrolling | Significant gaps | Not recommended |

**Recommendation:** Compile the coverage build with `-g -O0` for best results. The ELF can differ from the production binary — coverage is about testing the source logic, not the exact binary.

### 12.2 Inline Functions & Macros

- Inline functions: DWARF may map inlined code to the callee's source file, creating accurate per-line coverage but potentially confusing the function coverage view
- Macros: The preprocessor expands macros before DWARF sees them; coverage is reported for the expanded code at the call site's line number

### 12.3 Decision Coverage Granularity

rvcov operates at the **machine instruction level**, not the source expression level:

```c
if (a > 0 && b < 10)  // Two BNE/BEQ instructions in machine code
```

This generates two separate branch instructions. rvcov will correctly require both branches to have both outcomes exercised. However, it does not correlate them back to a single source-level decision. This means:

- **C1 (decision coverage) is achieved** at the instruction level
- **MC/DC is NOT achieved** — rvcov cannot determine which sub-conditions independently affect the outcome

### 12.4 Trace Completeness

The quality of coverage results depends entirely on trace completeness:

| Trace Source | Completeness | Notes |
|--------------|-------------|-------|
| QEMU `-d in_asm` | Complete | Every executed instruction logged |
| Spike `-l` | Complete | Every committed instruction logged |
| JTAG single-step | Complete but very slow | Practical only for short tests |
| ETM/MTB HW trace | Complete (cycle-accurate) | Requires trace-capable SoC |
| Sampled PC (debugger halt) | Incomplete (statistical) | Misses many instructions |
| Instruction bus snooping | Complete | Requires FPGA/custom HW |

**If the trace is incomplete**, rvcov will under-report coverage — this is safe (conservative) but not precise.

---

## 13. Future Design Considerations

### 13.1 Planned Enhancements

| Feature | Design Impact | Priority |
|---------|--------------|----------|
| **LCOV/Cobertura export** | New report module, no engine changes | High |
| **Coverage merge** | Union of multiple `Set[int]`; merge `CoverageReport` objects | High |
| **Threshold enforcement** | CLI exit code based on min coverage %; CI/CD gate | High |
| **JSON output** | Serialize `CoverageReport` to JSON for tooling integration | Medium |
| **Execution frequency heatmap** | Track per-address hit counts (already in LineCoverage) | Medium |
| **Call graph coverage** | Record call sequences from trace order; visualize as graph | Low |
| **MC/DC** | Requires source-level condition parsing (Clang AST or CIL) | Low |
| **RISC-V Processor Trace (N-Trace)** | New trace parser for compressed trace format | Future |

### 13.2 Multi-ISA Extension Points

To support a new architecture (e.g., ARM Cortex-M):

1. **Branch detection**: Replace `_extract_branches()` with ARM Thumb2 opcode decoding
2. **Instruction sizing**: Update the 2/4-byte logic for Thumb (2) / ARM (4) / Thumb2 (2 or 4)
3. **Trace parsers**: Add ARM-specific formats (ETM decoded trace, SWO, ITM)
4. **Everything else stays the same**: DWARF is architecture-independent; coverage algorithms are ISA-agnostic

### 13.3 Scalability Considerations

For very large projects (>100K lines, >100 source files):

- **Parallel ELF parsing**: Each CU can be parsed independently; use `concurrent.futures`
- **Incremental analysis**: Cache `AddressMap` to disk (pickle/JSON); re-parse only if ELF changes
- **Trace sharding**: Split large traces and ingest in parallel, union the PC sets
- **Report pagination**: Generate index page with lazy-loaded file pages for browser performance

---

## Appendix A: File Cross-Reference

| File | Lines | Public Functions | Public Types |
|------|-------|-----------------|--------------|
| `rvcov/__init__.py` | 8 | — | `__version__` |
| `rvcov/elf_parser.py` | 410 | `parse_elf()`, `parse_map_file()` | `SourceLine`, `FunctionInfo`, `BranchInfo`, `AddressMap` |
| `rvcov/trace_ingest.py` | 374 | `ingest_trace()`, `ingest_trace_to_set()`, `generate_qemu_trace_command()`, `generate_spike_trace_command()` | `TraceFormat`, `TraceConfig` |
| `rvcov/coverage.py` | 391 | `analyze_coverage()`, `load_source_files()`, `print_summary()` | `LineCoverage`, `BranchCoverage`, `FunctionCoverage`, `FileCoverage`, `CoverageReport` |
| `rvcov/report.py` | 380+ | `generate_html_report()` | — |
| `rvcov/cli.py` | 240 | `main()` | — |

## Appendix B: Glossary of DWARF Terms

| DWARF Term | Meaning in rvcov Context |
|------------|------------------------|
| **Compilation Unit (CU)** | One source file processed by the compiler; iterated to find all line programs and DIEs |
| **Line Number Program** | Bytecode in `.debug_line` that maps addresses to source locations; primary data source for statement coverage |
| **File Table** | Indexed list of source file paths in the line program header; used to resolve file indices to paths |
| **DIE (Debugging Information Entry)** | Tree node in `.debug_info`; `DW_TAG_subprogram` DIEs provide function metadata |
| **DW_AT_low_pc / DW_AT_high_pc** | Function entry and exit addresses; used for function coverage entry-point check |
| **DW_AT_decl_file / DW_AT_decl_line** | Source file index and line number where a function is declared |
| **end_sequence** | Line program state indicating end of a contiguous address range; skipped during mapping |

---

*End of Design Document*
