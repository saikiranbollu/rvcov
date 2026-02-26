"""
PC Trace Ingestion Module

Supports multiple trace input formats:
  1. QEMU execution trace (-d exec,in_asm / -d cpu / plugin-based)
  2. Spike (RISC-V ISA simulator) commit log
  3. Plain text (one hex address per line)
  4. Binary trace (packed 32-bit or 64-bit addresses)
  5. Segger J-Link / JTAG trace exports (CSV)
  6. Trace32 / Lauterbach exports
  7. Custom format via regex

Each parser yields PC addresses as a stream (generator), enabling
processing of very large trace files without loading everything into memory.
"""

import csv
import io
import os
import re
import struct
from dataclasses import dataclass
from enum import Enum, auto
from typing import Generator, List, Optional, Set


class TraceFormat(Enum):
    """Supported trace input formats."""
    AUTO = auto()         # Auto-detect format
    PLAIN_HEX = auto()   # One hex address per line (0x...)
    QEMU_EXEC = auto()   # QEMU -d exec log
    QEMU_IN_ASM = auto() # QEMU -d in_asm log
    QEMU_CPU = auto()    # QEMU -d cpu log (shows PC in register dump)
    SPIKE_LOG = auto()    # Spike --log-commitlog output
    BINARY_32 = auto()   # Binary file, packed uint32 little-endian
    BINARY_64 = auto()   # Binary file, packed uint64 little-endian
    JLINK_CSV = auto()    # Segger J-Link trace CSV
    TRACE32 = auto()      # Lauterbach Trace32 export
    CUSTOM_REGEX = auto() # User-provided regex


@dataclass
class TraceConfig:
    """Configuration for trace ingestion."""
    format: TraceFormat = TraceFormat.AUTO
    custom_regex: Optional[str] = None  # regex with named group 'addr'
    addr_width: int = 32  # 32 or 64 bit addresses
    deduplicate: bool = False  # Remove duplicate consecutive PCs
    filter_range: Optional[tuple] = None  # (low_addr, high_addr) to filter


def ingest_trace(
    trace_path: str,
    config: Optional[TraceConfig] = None,
) -> Generator[int, None, None]:
    """
    Read a trace file and yield PC addresses.

    Args:
        trace_path: Path to the trace file
        config: Optional configuration for parsing

    Yields:
        Integer PC addresses
    """
    if config is None:
        config = TraceConfig()

    fmt = config.format
    if fmt == TraceFormat.AUTO:
        fmt = _detect_format(trace_path)

    parser_map = {
        TraceFormat.PLAIN_HEX: _parse_plain_hex,
        TraceFormat.QEMU_EXEC: _parse_qemu_exec,
        TraceFormat.QEMU_IN_ASM: _parse_qemu_in_asm,
        TraceFormat.QEMU_CPU: _parse_qemu_cpu,
        TraceFormat.SPIKE_LOG: _parse_spike_log,
        TraceFormat.BINARY_32: _parse_binary_32,
        TraceFormat.BINARY_64: _parse_binary_64,
        TraceFormat.JLINK_CSV: _parse_jlink_csv,
        TraceFormat.TRACE32: _parse_trace32,
        TraceFormat.CUSTOM_REGEX: lambda p: _parse_custom_regex(p, config.custom_regex),
    }

    parser = parser_map.get(fmt)
    if parser is None:
        raise ValueError(f"Unsupported trace format: {fmt}")

    last_pc = None
    for pc in parser(trace_path):
        # Apply address range filter
        if config.filter_range:
            low, high = config.filter_range
            if pc < low or pc > high:
                continue

        # Deduplicate consecutive identical PCs
        if config.deduplicate and pc == last_pc:
            continue
        last_pc = pc

        yield pc


def ingest_trace_to_set(
    trace_path: str,
    config: Optional[TraceConfig] = None,
) -> Set[int]:
    """
    Read trace file and return the set of unique executed PC addresses.
    More memory-efficient than collecting a full list when order doesn't matter.
    """
    return set(ingest_trace(trace_path, config))


def _detect_format(trace_path: str) -> TraceFormat:
    """Auto-detect trace format from file content."""
    ext = os.path.splitext(trace_path)[1].lower()

    # Binary formats
    if ext in ('.bin', '.raw'):
        return TraceFormat.BINARY_32
    if ext == '.csv':
        return TraceFormat.JLINK_CSV

    # Try to read as text
    try:
        with open(trace_path, 'r', errors='ignore') as f:
            head = f.read(4096)
    except Exception:
        return TraceFormat.BINARY_32

    # Check for QEMU signatures
    if 'Trace ' in head and 'guest_pc' in head.lower():
        return TraceFormat.QEMU_EXEC
    if 'IN:' in head or '0x' in head[:100]:
        # Check if it looks like QEMU in_asm
        if 'IN:' in head:
            return TraceFormat.QEMU_IN_ASM
        if re.search(r'pc\s*[:=]\s*0x', head, re.IGNORECASE):
            return TraceFormat.QEMU_CPU

    # Spike log
    if 'core' in head[:200] and re.search(r'0x[0-9a-f]+\s+\(0x[0-9a-f]+\)', head):
        return TraceFormat.SPIKE_LOG

    # Trace32
    if 'trace.list' in head.lower() or 'record' in head[:100].lower():
        return TraceFormat.TRACE32

    # Plain hex: lines are just hex addresses
    lines = head.strip().split('\n')[:10]
    hex_count = 0
    for line in lines:
        line = line.strip()
        if re.match(r'^(0x)?[0-9a-fA-F]{4,16}$', line):
            hex_count += 1
    if hex_count >= len(lines) * 0.5:
        return TraceFormat.PLAIN_HEX

    # Fallback
    return TraceFormat.PLAIN_HEX


# ─── Individual Format Parsers ────────────────────────────────────────────────

def _parse_plain_hex(path: str) -> Generator[int, None, None]:
    """
    Parse plain hex trace: one address per line.
    Supports formats:
        0x80000000
        80000000
        0x80000000  # optional comment
    """
    with open(path, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            # Remove trailing comments
            if '#' in line:
                line = line[:line.index('#')].strip()
            if '//' in line:
                line = line[:line.index('//')].strip()
            # Extract hex address
            match = re.match(r'(0x)?([0-9a-fA-F]+)', line)
            if match:
                yield int(match.group(2), 16)


def _parse_qemu_exec(path: str) -> Generator[int, None, None]:
    """
    Parse QEMU -d exec trace log.
    Format: Trace 0: 0x80000000 [00000000/0040006c/00101073/ff010113]
    """
    pattern = re.compile(r'Trace\s+\d+:\s+(0x[0-9a-fA-F]+)')
    with open(path, 'r') as f:
        for line in f:
            match = pattern.search(line)
            if match:
                yield int(match.group(1), 16)


def _parse_qemu_in_asm(path: str) -> Generator[int, None, None]:
    """
    Parse QEMU -d in_asm trace log.
    Format:
        IN: main
        0x80000000:  lui     a5,0x80002
        0x80000004:  addi    sp,sp,-32
    Each indented line starting with 0x is an instruction address.
    """
    pattern = re.compile(r'^\s*(0x[0-9a-fA-F]+):\s+')
    with open(path, 'r') as f:
        for line in f:
            match = pattern.match(line)
            if match:
                yield int(match.group(1), 16)


def _parse_qemu_cpu(path: str) -> Generator[int, None, None]:
    """
    Parse QEMU -d cpu log that shows register dumps.
    Looks for 'pc' in register dump lines.
    Format: pc 0000000080000000  or  PC=0x80000000
    """
    pattern = re.compile(r'(?:pc|PC)\s*[=:]\s*(0x)?([0-9a-fA-F]+)')
    with open(path, 'r') as f:
        for line in f:
            match = pattern.search(line)
            if match:
                yield int(match.group(2), 16)


def _parse_spike_log(path: str) -> Generator[int, None, None]:
    """
    Parse Spike RISC-V simulator commit log.
    Format: core   0: 0x0000000080000000 (0x00000297) auipc   t0, 0x0
    """
    pattern = re.compile(r'core\s+\d+:\s+(0x[0-9a-fA-F]+)')
    with open(path, 'r') as f:
        for line in f:
            match = pattern.search(line)
            if match:
                yield int(match.group(1), 16)


def _parse_binary_32(path: str) -> Generator[int, None, None]:
    """Parse binary trace file with packed 32-bit LE addresses."""
    with open(path, 'rb') as f:
        while True:
            data = f.read(4)
            if len(data) < 4:
                break
            yield struct.unpack('<I', data)[0]


def _parse_binary_64(path: str) -> Generator[int, None, None]:
    """Parse binary trace file with packed 64-bit LE addresses."""
    with open(path, 'rb') as f:
        while True:
            data = f.read(8)
            if len(data) < 8:
                break
            yield struct.unpack('<Q', data)[0]


def _parse_jlink_csv(path: str) -> Generator[int, None, None]:
    """
    Parse Segger J-Link trace CSV export.
    Typically has columns: Index, Time, Address, Data, ...
    """
    with open(path, 'r') as f:
        reader = csv.reader(f)
        header = None
        addr_col = None

        for row in reader:
            if header is None:
                header = [h.strip().lower() for h in row]
                # Find the address column
                for i, h in enumerate(header):
                    if 'address' in h or 'pc' in h or 'addr' in h:
                        addr_col = i
                        break
                if addr_col is None and len(header) >= 3:
                    addr_col = 2  # Common default: 3rd column
                continue

            if addr_col is not None and addr_col < len(row):
                val = row[addr_col].strip()
                match = re.match(r'(0x)?([0-9a-fA-F]+)', val)
                if match:
                    yield int(match.group(2), 16)


def _parse_trace32(path: str) -> Generator[int, None, None]:
    """
    Parse Lauterbach Trace32 trace export.
    Format varies, but typically has address in hex.
    """
    pattern = re.compile(r'(0x)?([0-9a-fA-F]{8,16})')
    with open(path, 'r') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith(';') or line.startswith('#'):
                continue
            match = pattern.search(line)
            if match:
                yield int(match.group(2), 16)


def _parse_custom_regex(path: str, regex: Optional[str]) -> Generator[int, None, None]:
    """Parse trace using a user-provided regex with named group 'addr'."""
    if regex is None:
        raise ValueError("Custom regex format requires 'custom_regex' in TraceConfig")

    pattern = re.compile(regex)
    with open(path, 'r') as f:
        for line in f:
            match = pattern.search(line)
            if match:
                try:
                    addr_str = match.group('addr')
                except IndexError:
                    # Fall back to first group
                    addr_str = match.group(1)
                addr_str = addr_str.strip()
                if addr_str.startswith('0x') or addr_str.startswith('0X'):
                    yield int(addr_str, 16)
                else:
                    yield int(addr_str, 16)


# ─── Trace Generation Helpers ─────────────────────────────────────────────────

def generate_qemu_trace_command(
    elf_path: str,
    machine: str = "virt",
    cpu: str = "rv32",
    trace_output: str = "trace.log",
    extra_args: Optional[List[str]] = None,
) -> str:
    """
    Generate the QEMU command to run an ELF and capture execution trace.

    Returns the command as a string.
    """
    qemu_binary = f"qemu-system-riscv{'64' if '64' in cpu else '32'}"
    cmd_parts = [
        qemu_binary,
        f"-machine {machine}",
        f"-cpu {cpu}",
        "-nographic",
        "-bios none",
        f"-kernel {elf_path}",
        f"-d in_asm",
        f"-D {trace_output}",
    ]
    if extra_args:
        cmd_parts.extend(extra_args)

    return " ".join(cmd_parts)


def generate_spike_trace_command(
    elf_path: str,
    isa: str = "rv32imac",
    trace_output: str = "trace.log",
) -> str:
    """Generate Spike command to produce a commit log trace."""
    return f"spike --isa={isa} -l --log={trace_output} {elf_path}"
