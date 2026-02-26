"""
Shared fixtures for rvcov tests.
"""

import os
import struct
import tempfile

import pytest

from rvcov.elf_parser import AddressMap, BranchInfo, FunctionInfo, SourceLine


# ─── Commonly used constants ──────────────────────────────────────────────────

BASE_ADDR = 0x80000000


# ─── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def tmp_dir(tmp_path):
    """Provide a temporary directory."""
    return tmp_path


@pytest.fixture
def sample_source_line():
    """A simple SourceLine for testing."""
    return SourceLine(file="src/main.c", line=10, column=0)


@pytest.fixture
def sample_address_map():
    """
    Build a synthetic AddressMap resembling a small firmware.

    Layout (base 0x80000000):
      main():      lines 10-20, addrs 0x80000000-0x80000028
      helper():    lines 25-30, addrs 0x80000030-0x80000044
      unused():    lines 35-40, addrs 0x80000050-0x80000064

    Branches at:
      0x80000008: conditional (BEQ), target 0x80000018  (line 12)
      0x80000010: conditional (BNE), target 0x80000020  (line 14)
      0x80000038: conditional (BLT), target 0x80000044  (line 27)
    """
    addr_map = AddressMap()

    # ── main() lines 10–20 ──
    main_lines = {
        0x80000000: SourceLine("src/main.c", 10),
        0x80000004: SourceLine("src/main.c", 11),
        0x80000008: SourceLine("src/main.c", 12),  # branch
        0x8000000C: SourceLine("src/main.c", 13),
        0x80000010: SourceLine("src/main.c", 14),  # branch
        0x80000014: SourceLine("src/main.c", 15),
        0x80000018: SourceLine("src/main.c", 16),
        0x8000001C: SourceLine("src/main.c", 17),
        0x80000020: SourceLine("src/main.c", 18),
        0x80000024: SourceLine("src/main.c", 19),
        0x80000028: SourceLine("src/main.c", 20),
    }

    # ── helper() lines 25–30 ──
    helper_lines = {
        0x80000030: SourceLine("src/main.c", 25),
        0x80000034: SourceLine("src/main.c", 26),
        0x80000038: SourceLine("src/main.c", 27),  # branch
        0x8000003C: SourceLine("src/main.c", 28),
        0x80000040: SourceLine("src/main.c", 29),
        0x80000044: SourceLine("src/main.c", 30),
    }

    # ── unused() lines 35–40 ──
    unused_lines = {
        0x80000050: SourceLine("src/main.c", 35),
        0x80000054: SourceLine("src/main.c", 36),
        0x80000058: SourceLine("src/main.c", 37),
        0x8000005C: SourceLine("src/main.c", 38),
        0x80000060: SourceLine("src/main.c", 39),
        0x80000064: SourceLine("src/main.c", 40),
    }

    for addr, src in {**main_lines, **helper_lines, **unused_lines}.items():
        addr_map.add_mapping(addr, src)

    # Functions
    addr_map.functions = [
        FunctionInfo("main", "src/main.c", 10, 20, 0x80000000, 0x8000002C),
        FunctionInfo("helper", "src/main.c", 25, 30, 0x80000030, 0x80000048),
        FunctionInfo("unused", "src/main.c", 35, 40, 0x80000050, 0x80000068),
    ]

    # Branches (conditional)
    addr_map.branches = {
        0x80000008: BranchInfo(
            address=0x80000008,
            source=SourceLine("src/main.c", 12),
            branch_type="conditional",
            target_address=0x80000018,
            is_conditional=True,
        ),
        0x80000010: BranchInfo(
            address=0x80000010,
            source=SourceLine("src/main.c", 14),
            branch_type="conditional",
            target_address=0x80000020,
            is_conditional=True,
        ),
        0x80000038: BranchInfo(
            address=0x80000038,
            source=SourceLine("src/main.c", 27),
            branch_type="conditional",
            target_address=0x80000044,
            is_conditional=True,
        ),
    }

    # Executable addresses (every 4-byte aligned address in range)
    for addr in range(0x80000000, 0x80000068, 4):
        addr_map.executable_addrs.add(addr)

    return addr_map


@pytest.fixture
def full_execution_pcs():
    """PC set where every instruction is executed (100% coverage)."""
    return set(range(0x80000000, 0x80000068, 4))


@pytest.fixture
def partial_execution_pcs():
    """
    PC set for partial coverage:
      - main() fully executed (lines 10–20)
      - helper() partially executed (lines 25–28, not 29–30)
      - unused() not executed at all
      - Branch at 0x80000008: taken (target 0x80000018 hit) + fall-through (0x8000000C hit)
      - Branch at 0x80000010: NOT taken (target 0x80000020 not hit), fall-through only
      - Branch at 0x80000038: taken only
    """
    pcs = set()
    # main() — all lines
    for addr in range(0x80000000, 0x8000002C, 4):
        pcs.add(addr)
    # Remove 0x80000020 so branch at 0x80000010 is not fully covered
    pcs.discard(0x80000020)

    # helper() — partial
    pcs.update({0x80000030, 0x80000034, 0x80000038, 0x80000044})
    # 0x8000003C absent → fall-through not hit for branch at 0x80000038

    # unused() — nothing

    return pcs


@pytest.fixture
def empty_execution_pcs():
    """No PCs executed — 0% coverage."""
    return set()


# ─── Trace file helpers ───────────────────────────────────────────────────────


def write_trace_file(path, content):
    """Write text content to a trace file."""
    with open(path, "w") as f:
        f.write(content)


def write_binary_trace(path, addresses, width=32):
    """Write binary trace file."""
    fmt = "<I" if width == 32 else "<Q"
    with open(path, "wb") as f:
        for addr in addresses:
            f.write(struct.pack(fmt, addr))
