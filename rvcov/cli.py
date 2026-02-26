"""
CLI - Command-line interface for rvcov

Usage:
    rvcov analyze --elf firmware.elf --trace trace.log [options]
    rvcov trace-cmd --elf firmware.elf [--simulator qemu|spike]
    rvcov run --elf firmware.elf [--simulator qemu|spike] [options]
"""

import argparse
import os
import sys
import subprocess
from typing import Optional

from . import __version__
from .elf_parser import parse_elf
from .trace_ingest import (
    TraceFormat, TraceConfig, ingest_trace_to_set,
    generate_qemu_trace_command, generate_spike_trace_command,
)
from .coverage import analyze_coverage, load_source_files, print_summary
from .report import generate_html_report


def main():
    parser = argparse.ArgumentParser(
        prog='rvcov',
        description='RISC-V Embedded C Code Coverage via PC Trace',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
Examples:
  # Analyze pre-captured trace
  rvcov analyze --elf build/firmware.elf --trace trace.log --html-dir coverage/

  # Show QEMU command to capture trace
  rvcov trace-cmd --elf build/firmware.elf --simulator qemu

  # Run simulation and generate coverage (requires QEMU/Spike installed)
  rvcov run --elf build/firmware.elf --simulator qemu --html-dir coverage/

  # Use custom trace format
  rvcov analyze --elf firmware.elf --trace jtag.csv --format jlink_csv

  # Filter to specific source files only
  rvcov analyze --elf firmware.elf --trace trace.log --source-filter main.c,uart.c
""")

    parser.add_argument('--version', action='version', version=f'rvcov {__version__}')

    subparsers = parser.add_subparsers(dest='command', help='Command to run')

    # ── analyze command ─────────────────────────────────────────────
    analyze_parser = subparsers.add_parser(
        'analyze',
        help='Analyze a trace file against an ELF to produce coverage report',
    )
    analyze_parser.add_argument(
        '--elf', required=True,
        help='Path to ELF file (compiled with -g for debug info)',
    )
    analyze_parser.add_argument(
        '--trace', required=True,
        help='Path to PC trace file',
    )
    analyze_parser.add_argument(
        '--format', default='auto',
        choices=[f.name.lower() for f in TraceFormat],
        help='Trace file format (default: auto-detect)',
    )
    analyze_parser.add_argument(
        '--custom-regex', default=None,
        help='Custom regex for trace parsing (must have named group "addr")',
    )
    analyze_parser.add_argument(
        '--source-root', default=None,
        help='Root directory for source files (for resolving paths in HTML report)',
    )
    analyze_parser.add_argument(
        '--source-filter', default=None,
        help='Comma-separated list of source file names to include (e.g., main.c,uart.c)',
    )
    analyze_parser.add_argument(
        '--html-dir', default=None,
        help='Output directory for HTML report (default: no HTML, text summary only)',
    )
    analyze_parser.add_argument(
        '--title', default='Code Coverage Report',
        help='Title for the HTML report',
    )
    analyze_parser.add_argument(
        '--addr-width', type=int, default=32, choices=[32, 64],
        help='Address width in bits (32 or 64)',
    )
    analyze_parser.add_argument(
        '--no-decision', action='store_true',
        help='Skip decision/branch coverage analysis',
    )

    # ── trace-cmd command ───────────────────────────────────────────
    trace_cmd_parser = subparsers.add_parser(
        'trace-cmd',
        help='Print the command to run a simulator and capture a PC trace',
    )
    trace_cmd_parser.add_argument('--elf', required=True, help='Path to ELF file')
    trace_cmd_parser.add_argument(
        '--simulator', default='qemu', choices=['qemu', 'spike'],
        help='Simulator to use',
    )
    trace_cmd_parser.add_argument('--machine', default='virt', help='QEMU machine type')
    trace_cmd_parser.add_argument('--cpu', default='rv32', help='CPU model')
    trace_cmd_parser.add_argument('--isa', default='rv32imac', help='ISA for Spike')
    trace_cmd_parser.add_argument(
        '--trace-output', default='trace.log',
        help='Output trace file path',
    )

    # ── run command ─────────────────────────────────────────────────
    run_parser = subparsers.add_parser(
        'run',
        help='Run simulator, capture trace, and generate coverage report',
    )
    run_parser.add_argument('--elf', required=True, help='Path to ELF file')
    run_parser.add_argument(
        '--simulator', default='qemu', choices=['qemu', 'spike'],
        help='Simulator to use',
    )
    run_parser.add_argument('--machine', default='virt', help='QEMU machine type')
    run_parser.add_argument('--cpu', default='rv32', help='CPU model')
    run_parser.add_argument('--isa', default='rv32imac', help='ISA for Spike')
    run_parser.add_argument('--source-root', default=None, help='Source root path')
    run_parser.add_argument('--source-filter', default=None, help='Source file filter')
    run_parser.add_argument('--html-dir', default='coverage_report', help='HTML output dir')
    run_parser.add_argument('--title', default='Code Coverage Report', help='Report title')
    run_parser.add_argument('--timeout', type=int, default=30, help='Simulator timeout (seconds)')
    run_parser.add_argument(
        '--trace-output', default='trace.log',
        help='Intermediate trace file path',
    )
    run_parser.add_argument(
        '--qemu-args', nargs=argparse.REMAINDER, default=[],
        help='Additional QEMU arguments',
    )

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(1)

    if args.command == 'analyze':
        _cmd_analyze(args)
    elif args.command == 'trace-cmd':
        _cmd_trace_cmd(args)
    elif args.command == 'run':
        _cmd_run(args)


def _cmd_analyze(args):
    """Execute the analyze command."""
    print(f"Parsing ELF: {args.elf}")
    addr_map = parse_elf(args.elf, source_root=args.source_root)
    print(f"  Found {len(addr_map.addr_to_source)} address-to-line mappings")
    print(f"  Found {len(addr_map.functions)} functions")
    print(f"  Found {len(addr_map.branches)} branch points")
    print(f"  Source files: {len(addr_map.source_files)}")

    # Configure trace ingestion
    fmt_name = args.format.upper()
    trace_config = TraceConfig(
        format=TraceFormat[fmt_name],
        custom_regex=args.custom_regex,
        addr_width=args.addr_width,
    )

    print(f"\nIngesting trace: {args.trace}")
    executed_pcs = ingest_trace_to_set(args.trace, trace_config)
    print(f"  Unique executed addresses: {len(executed_pcs)}")

    # Source filter
    source_filter = None
    if args.source_filter:
        source_filter = [s.strip() for s in args.source_filter.split(',')]

    # Analyze coverage
    print("\nAnalyzing coverage...")
    report = analyze_coverage(addr_map, executed_pcs, source_filter)

    # Load source files for report
    load_source_files(report, source_root=args.source_root)

    # Text summary
    print_summary(report)

    # HTML report
    if args.html_dir:
        generate_html_report(
            report,
            output_dir=args.html_dir,
            title=args.title,
            source_root=args.source_root,
        )


def _cmd_trace_cmd(args):
    """Print simulator command for trace capture."""
    if args.simulator == 'qemu':
        cmd = generate_qemu_trace_command(
            elf_path=args.elf,
            machine=args.machine,
            cpu=args.cpu,
            trace_output=args.trace_output,
        )
    else:
        cmd = generate_spike_trace_command(
            elf_path=args.elf,
            isa=args.isa,
            trace_output=args.trace_output,
        )

    print("Run this command to capture a PC trace:\n")
    print(f"  {cmd}")
    print(f"\nThen analyze with:\n")
    print(f"  rvcov analyze --elf {args.elf} --trace {args.trace_output} --html-dir coverage/")


def _cmd_run(args):
    """Run simulator, capture trace, and generate report."""
    trace_path = args.trace_output

    # Build simulator command
    if args.simulator == 'qemu':
        qemu_bin = f"qemu-system-riscv{'64' if '64' in args.cpu else '32'}"
        cmd = [
            qemu_bin,
            "-machine", args.machine,
            "-cpu", args.cpu,
            "-nographic",
            "-bios", "none",
            "-kernel", args.elf,
            "-d", "in_asm",
            "-D", trace_path,
        ] + list(args.qemu_args)
    else:
        cmd = [
            "spike",
            f"--isa={args.isa}",
            "-l",
            f"--log={trace_path}",
            args.elf,
        ]

    print(f"Running {args.simulator}: {' '.join(cmd)}")
    try:
        result = subprocess.run(
            cmd,
            timeout=args.timeout,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            print(f"Warning: Simulator exited with code {result.returncode}")
            if result.stderr:
                print(f"  stderr: {result.stderr[:500]}")
    except subprocess.TimeoutExpired:
        print(f"Simulator timed out after {args.timeout}s (trace may be partial)")
    except FileNotFoundError:
        print(f"Error: {args.simulator} not found. Install it first.")
        sys.exit(1)

    if not os.path.isfile(trace_path):
        print(f"Error: Trace file not created: {trace_path}")
        sys.exit(1)

    print(f"Trace captured: {trace_path}")

    # Now analyze
    class AnalyzeArgs:
        pass

    a = AnalyzeArgs()
    a.elf = args.elf
    a.trace = trace_path
    a.format = 'qemu_in_asm' if args.simulator == 'qemu' else 'spike_log'
    a.custom_regex = None
    a.source_root = args.source_root
    a.source_filter = args.source_filter
    a.html_dir = args.html_dir
    a.title = args.title
    a.addr_width = 64 if '64' in (args.cpu if args.simulator == 'qemu' else args.isa) else 32
    a.no_decision = False

    _cmd_analyze(a)


if __name__ == '__main__':
    main()
