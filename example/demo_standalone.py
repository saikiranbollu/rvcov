#!/usr/bin/env python3
"""
Demo script that generates a synthetic trace and produces a coverage report
WITHOUT requiring QEMU, Spike, or a RISC-V toolchain.

This creates a mock ELF-like address-to-source mapping and a synthetic PC trace,
then runs the full rvcov pipeline to show what the output looks like.

Usage:
    python -m example.demo_standalone
    # or from project root:
    python example/demo_standalone.py
"""

import os
import sys
import tempfile

# Add parent to path so we can import rvcov
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from rvcov.elf_parser import AddressMap, SourceLine, FunctionInfo, BranchInfo
from rvcov.coverage import analyze_coverage, load_source_files, print_summary
from rvcov.report import generate_html_report


def create_demo_source():
    """Create a demo C source file."""
    source = """\
#include <stdint.h>

int abs_val(int x) {
    if (x < 0) {
        return -x;
    } else {
        return x;
    }
}

int clamp(int val, int lo, int hi) {
    if (val < lo) {
        return lo;
    } else if (val > hi) {
        return hi;
    } else {
        return val;
    }
}

int factorial(int n) {
    if (n <= 1) {
        return 1;
    }
    int result = 1;
    for (int i = 2; i <= n; i++) {
        result *= i;
    }
    return result;
}

const char* classify(int n) {
    if (n < 0) {
        return "negative";
    } else if (n == 0) {
        return "zero";
    } else if (n < 10) {
        return "small";
    } else if (n < 100) {
        return "medium";
    } else {
        return "large";
    }
}

/* This function is never called */
int unused_func(int x) {
    return x * x;
}

int main(void) {
    int a = abs_val(-5);
    int b = abs_val(10);
    int c = clamp(5, 0, 10);
    int d = clamp(-3, 0, 10);
    /* clamp above range NOT tested */
    int f = factorial(5);
    const char *cl = classify(-1);
    const char *c2 = classify(0);
    /* classify: small, medium, large NOT tested */
    return 0;
}
"""
    return source


def create_demo_addr_map(source_file: str) -> AddressMap:
    """
    Create a synthetic address-to-source mapping that mimics
    what would come from parsing a DWARF-enabled ELF.
    """
    addr_map = AddressMap()
    base = 0x80000000

    # Map addresses to source lines (simulating compiler output)
    # Each C line gets ~2-4 instructions (4 bytes each)
    line_to_addrs = {
        # abs_val function
        3: [base + 0x000, base + 0x004],
        4: [base + 0x008, base + 0x00C],  # if (x < 0) - branch
        5: [base + 0x010, base + 0x014],
        6: [base + 0x018],
        7: [base + 0x01C, base + 0x020],
        # clamp function
        12: [base + 0x030, base + 0x034],
        13: [base + 0x038, base + 0x03C],  # if (val < lo) - branch
        14: [base + 0x040],
        15: [base + 0x044, base + 0x048],  # else if (val > hi) - branch
        16: [base + 0x04C],
        17: [base + 0x050],
        18: [base + 0x054],
        # factorial function
        23: [base + 0x060, base + 0x064],
        24: [base + 0x068, base + 0x06C],  # if (n <= 1) - branch
        25: [base + 0x070],
        27: [base + 0x074],
        28: [base + 0x078, base + 0x07C],  # for loop - branch
        29: [base + 0x080],
        31: [base + 0x084],
        # classify function
        34: [base + 0x090, base + 0x094],
        35: [base + 0x098, base + 0x09C],  # if (n < 0) - branch
        36: [base + 0x0A0],
        37: [base + 0x0A4, base + 0x0A8],  # else if (n == 0) - branch
        38: [base + 0x0AC],
        39: [base + 0x0B0, base + 0x0B4],  # else if (n < 10) - branch
        40: [base + 0x0B8],
        41: [base + 0x0BC, base + 0x0C0],  # else if (n < 100) - branch
        42: [base + 0x0C4],
        43: [base + 0x0C8],
        44: [base + 0x0CC],
        # unused_func
        49: [base + 0x0D0, base + 0x0D4],
        50: [base + 0x0D8],
        # main
        53: [base + 0x100, base + 0x104],
        54: [base + 0x108, base + 0x10C],
        55: [base + 0x110, base + 0x114],
        56: [base + 0x118, base + 0x11C],
        57: [base + 0x120, base + 0x124],
        59: [base + 0x128, base + 0x12C],
        60: [base + 0x130, base + 0x134],
        61: [base + 0x138, base + 0x13C],
        63: [base + 0x140, base + 0x144],
    }

    for line_num, addrs in line_to_addrs.items():
        source = SourceLine(file=source_file, line=line_num)
        for addr in addrs:
            addr_map.add_mapping(addr, source)

    # Add branch info
    branches = [
        (base + 0x008, 4, True, base + 0x018),   # abs_val: if (x < 0)
        (base + 0x038, 13, True, base + 0x044),   # clamp: if (val < lo)
        (base + 0x048, 15, True, base + 0x050),   # clamp: else if (val > hi)
        (base + 0x068, 24, True, base + 0x074),   # factorial: if (n <= 1)
        (base + 0x078, 28, True, base + 0x084),   # factorial: for loop
        (base + 0x098, 35, True, base + 0x0A4),   # classify: if (n < 0)
        (base + 0x0A8, 37, True, base + 0x0B0),   # classify: else if (n == 0)
        (base + 0x0B4, 39, True, base + 0x0BC),   # classify: else if (n < 10)
        (base + 0x0C0, 41, True, base + 0x0C8),   # classify: else if (n < 100)
    ]

    for addr, line, is_cond, target in branches:
        addr_map.branches[addr] = BranchInfo(
            address=addr,
            source=SourceLine(file=source_file, line=line),
            branch_type="conditional" if is_cond else "unconditional",
            target_address=target,
            is_conditional=is_cond,
        )

    # Add function info
    addr_map.functions = [
        FunctionInfo("abs_val", source_file, 3, 8, base + 0x000, base + 0x024),
        FunctionInfo("clamp", source_file, 12, 19, base + 0x030, base + 0x058),
        FunctionInfo("factorial", source_file, 23, 31, base + 0x060, base + 0x088),
        FunctionInfo("classify", source_file, 34, 45, base + 0x090, base + 0x0D0),
        FunctionInfo("unused_func", source_file, 49, 51, base + 0x0D0, base + 0x0DC),
        FunctionInfo("main", source_file, 53, 63, base + 0x100, base + 0x148),
    ]

    return addr_map


def create_demo_executed_pcs(base=0x80000000):
    """
    Simulate the set of PC addresses that would be executed during a run.
    Deliberately skip some paths to show partial coverage.
    """
    executed = set()

    # abs_val(-5): takes the x < 0 branch (return -x)
    executed.update([base + 0x000, base + 0x004, base + 0x008, base + 0x00C,
                     base + 0x010, base + 0x014])
    # abs_val(10): takes the else branch (return x)
    executed.update([base + 0x000, base + 0x004, base + 0x008,
                     base + 0x018,  # branch target (else)
                     base + 0x01C, base + 0x020])

    # clamp(5, 0, 10): in range (else branch)
    executed.update([base + 0x030, base + 0x034, base + 0x038, base + 0x03C,
                     base + 0x044, base + 0x048,
                     base + 0x054])
    # clamp(-3, 0, 10): below range (val < lo branch taken)
    executed.update([base + 0x030, base + 0x034, base + 0x038,
                     base + 0x040])  # branch target

    # NOTE: clamp above range NOT tested (val > hi branch never taken)

    # factorial(5): loop executes
    executed.update([base + 0x060, base + 0x064, base + 0x068, base + 0x06C,
                     base + 0x074,  # result = 1
                     base + 0x078, base + 0x07C,  # loop header
                     base + 0x080,  # loop body
                     base + 0x084,  # return
                     ])

    # classify(-1): takes n < 0 branch
    executed.update([base + 0x090, base + 0x094, base + 0x098,
                     base + 0x0A0])  # return "negative"
    # classify(0): takes n == 0 branch
    executed.update([base + 0x090, base + 0x094, base + 0x098, base + 0x09C,
                     base + 0x0A4,
                     base + 0x0AC])  # return "zero"

    # NOTE: classify small/medium/large NOT tested

    # unused_func: NOT called at all

    # main: all lines executed
    for offset in range(0x100, 0x148, 4):
        executed.add(base + offset)

    return executed


def main():
    print("=" * 60)
    print("  rvcov Standalone Demo")
    print("  (No RISC-V toolchain or QEMU required)")
    print("=" * 60)
    print()

    # Create temp directory for output
    project_dir = os.path.dirname(os.path.abspath(__file__))
    output_dir = os.path.join(project_dir, 'demo_output')
    os.makedirs(output_dir, exist_ok=True)

    # Write demo source file
    source_file = os.path.join(output_dir, 'demo.c')
    source_text = create_demo_source()
    with open(source_file, 'w') as f:
        f.write(source_text)
    print(f"Demo source: {source_file}")

    # Create synthetic address map
    addr_map = create_demo_addr_map(source_file)
    print(f"Address mappings: {len(addr_map.addr_to_source)}")
    print(f"Functions: {len(addr_map.functions)}")
    print(f"Branch points: {len(addr_map.branches)}")

    # Create synthetic executed PCs
    executed_pcs = create_demo_executed_pcs()
    print(f"Executed PCs: {len(executed_pcs)}")
    print()

    # Analyze coverage
    report = analyze_coverage(addr_map, executed_pcs)

    # Load source into report
    for fc in report.files.values():
        fc.source_text = source_text.splitlines(keepends=True)

    # Print text summary
    print_summary(report)
    print()

    # Generate HTML report
    html_dir = os.path.join(output_dir, 'coverage_html')
    generate_html_report(
        report,
        output_dir=html_dir,
        title="Demo Coverage Report",
    )

    print(f"\nOpen the report: file://{html_dir}/index.html")


if __name__ == '__main__':
    main()
