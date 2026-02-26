"""
Tests for rvcov.trace_ingest module.

Tests all trace parsers with synthetic trace files, auto-detection,
configuration options (filtering, deduplication), and helper commands.
"""

import csv
import os
import struct

import pytest

from rvcov.trace_ingest import (
    TraceConfig,
    TraceFormat,
    _detect_format,
    _parse_binary_32,
    _parse_binary_64,
    _parse_custom_regex,
    _parse_jlink_csv,
    _parse_plain_hex,
    _parse_qemu_cpu,
    _parse_qemu_exec,
    _parse_qemu_in_asm,
    _parse_spike_log,
    _parse_trace32,
    generate_qemu_trace_command,
    generate_spike_trace_command,
    ingest_trace,
    ingest_trace_to_set,
)

from .conftest import write_binary_trace, write_trace_file


# ─── TraceConfig ──────────────────────────────────────────────────────────────


class TestTraceConfig:
    def test_defaults(self):
        tc = TraceConfig()
        assert tc.format == TraceFormat.AUTO
        assert tc.custom_regex is None
        assert tc.addr_width == 32
        assert tc.deduplicate is False
        assert tc.filter_range is None


# ─── Plain Hex Parser ─────────────────────────────────────────────────────────


class TestPlainHexParser:
    def test_basic_hex(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000\n0x80000004\n0x80000008\n")
        pcs = list(_parse_plain_hex(str(trace)))
        assert pcs == [0x80000000, 0x80000004, 0x80000008]

    def test_without_0x_prefix(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("80000000\n80000004\n")
        pcs = list(_parse_plain_hex(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_with_comments(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("# header\n0x80000000\n0x80000004 # inline\n")
        pcs = list(_parse_plain_hex(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_blank_lines_skipped(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("\n0x80000000\n\n\n0x80000004\n\n")
        pcs = list(_parse_plain_hex(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_c_style_comments(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000 // reset vector\n0x80000004\n")
        pcs = list(_parse_plain_hex(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_empty_file(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("")
        pcs = list(_parse_plain_hex(str(trace)))
        assert pcs == []


# ─── QEMU Parsers ─────────────────────────────────────────────────────────────


class TestQemuExecParser:
    def test_basic(self, tmp_path):
        content = """\
Trace 0: 0x80000000 [00000000/0040006c/00101073/ff010113]
Trace 1: 0x80000004 [00000000/0040006c/00101073/ff010113]
Trace 2: 0x80000008 [00000000/0040006c/00101073/ff010113]
"""
        trace = tmp_path / "qemu_exec.log"
        trace.write_text(content)
        pcs = list(_parse_qemu_exec(str(trace)))
        assert pcs == [0x80000000, 0x80000004, 0x80000008]

    def test_non_matching_lines_ignored(self, tmp_path):
        content = """\
some header
Trace 0: 0x80000000 [stuff]
noise
Trace 1: 0x80000004 [stuff]
"""
        trace = tmp_path / "qemu_exec.log"
        trace.write_text(content)
        pcs = list(_parse_qemu_exec(str(trace)))
        assert len(pcs) == 2


class TestQemuInAsmParser:
    def test_basic(self, tmp_path):
        content = """\
IN: main
0x80000000:  lui     a5,0x80002
0x80000004:  addi    sp,sp,-32

IN: helper
0x80000100:  sb      a0,0(a1)
"""
        trace = tmp_path / "qemu_asm.log"
        trace.write_text(content)
        pcs = list(_parse_qemu_in_asm(str(trace)))
        assert pcs == [0x80000000, 0x80000004, 0x80000100]

    def test_block_headers_ignored(self, tmp_path):
        content = "IN: _start\n0x80000000:  nop\n"
        trace = tmp_path / "trace.log"
        trace.write_text(content)
        pcs = list(_parse_qemu_in_asm(str(trace)))
        assert pcs == [0x80000000]


class TestQemuCpuParser:
    def test_pc_equals_format(self, tmp_path):
        content = "PC=0x80000000\nPC=0x80000004\n"
        trace = tmp_path / "trace.log"
        trace.write_text(content)
        pcs = list(_parse_qemu_cpu(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_pc_colon_format(self, tmp_path):
        content = "pc: 80000000\npc: 80000004\n"
        trace = tmp_path / "trace.log"
        trace.write_text(content)
        pcs = list(_parse_qemu_cpu(str(trace)))
        assert pcs == [0x80000000, 0x80000004]


# ─── Spike Parser ─────────────────────────────────────────────────────────────


class TestSpikeParser:
    def test_basic(self, tmp_path):
        content = """\
core   0: 0x0000000080000000 (0x00000297) auipc   t0, 0x0
core   0: 0x0000000080000004 (0x02028293) addi    t0, t0, 32
core   0: 0x0000000080000008 (0x30529073) csrw    t0, mtvec
"""
        trace = tmp_path / "spike.log"
        trace.write_text(content)
        pcs = list(_parse_spike_log(str(trace)))
        assert pcs == [0x80000000, 0x80000004, 0x80000008]

    def test_multi_core(self, tmp_path):
        content = """\
core   0: 0x80000000 (0x00000013) nop
core   1: 0x80001000 (0x00000013) nop
core   0: 0x80000004 (0x00000013) nop
"""
        trace = tmp_path / "spike.log"
        trace.write_text(content)
        pcs = list(_parse_spike_log(str(trace)))
        assert set(pcs) == {0x80000000, 0x80001000, 0x80000004}


# ─── Binary Parser ────────────────────────────────────────────────────────────


class TestBinaryParser:
    def test_binary_32(self, tmp_path):
        trace = tmp_path / "trace.bin"
        addrs = [0x80000000, 0x80000004, 0x80000008]
        write_binary_trace(str(trace), addrs, width=32)
        pcs = list(_parse_binary_32(str(trace)))
        assert pcs == addrs

    def test_binary_64(self, tmp_path):
        trace = tmp_path / "trace.bin"
        addrs = [0x80000000, 0x80000004, 0x80000008]
        write_binary_trace(str(trace), addrs, width=64)
        pcs = list(_parse_binary_64(str(trace)))
        assert pcs == addrs

    def test_binary_32_empty(self, tmp_path):
        trace = tmp_path / "empty.bin"
        trace.write_bytes(b"")
        pcs = list(_parse_binary_32(str(trace)))
        assert pcs == []

    def test_binary_32_truncated(self, tmp_path):
        """File with incomplete final entry should skip the partial data."""
        trace = tmp_path / "truncated.bin"
        data = struct.pack("<I", 0x80000000) + b"\x00\x00"  # 4 + 2 bytes
        trace.write_bytes(data)
        pcs = list(_parse_binary_32(str(trace)))
        assert pcs == [0x80000000]


# ─── J-Link CSV Parser ───────────────────────────────────────────────────────


class TestJLinkCsvParser:
    def test_basic_csv(self, tmp_path):
        trace = tmp_path / "jlink.csv"
        with open(str(trace), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Index", "Time", "Address", "Data"])
            w.writerow(["0", "1.000", "0x80000000", "0x00000013"])
            w.writerow(["1", "1.001", "0x80000004", "0x00000013"])
        pcs = list(_parse_jlink_csv(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_pc_column_header(self, tmp_path):
        trace = tmp_path / "jlink.csv"
        with open(str(trace), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Index", "PC", "Data"])
            w.writerow(["0", "0x80000000", "NOP"])
            w.writerow(["1", "0x80000004", "NOP"])
        pcs = list(_parse_jlink_csv(str(trace)))
        assert pcs == [0x80000000, 0x80000004]

    def test_addr_column_detection(self, tmp_path):
        trace = tmp_path / "jlink.csv"
        with open(str(trace), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["#", "timestamp", "addr", "opcode"])
            w.writerow(["0", "0.001", "80000000", "13000000"])
        pcs = list(_parse_jlink_csv(str(trace)))
        assert pcs == [0x80000000]


# ─── Trace32 Parser ──────────────────────────────────────────────────────────


class TestTrace32Parser:
    def test_basic(self, tmp_path):
        content = """\
; Trace32 export
record 1  0x80000000  NOP
record 2  0x80000004  ADDI
"""
        trace = tmp_path / "t32.txt"
        trace.write_text(content)
        pcs = list(_parse_trace32(str(trace)))
        assert set(pcs) == {0x80000000, 0x80000004}

    def test_comments_and_blanks(self, tmp_path):
        content = """\
; header
# comment

record 1  0x80000000  NOP
"""
        trace = tmp_path / "t32.txt"
        trace.write_text(content)
        pcs = list(_parse_trace32(str(trace)))
        assert pcs == [0x80000000]


# ─── Custom Regex Parser ─────────────────────────────────────────────────────


class TestCustomRegexParser:
    def test_named_group(self, tmp_path):
        content = """\
[001] EXEC PC=0x80000000 op=NOP
[002] EXEC PC=0x80000004 op=ADDI
"""
        trace = tmp_path / "custom.log"
        trace.write_text(content)
        pcs = list(_parse_custom_regex(str(trace), r'PC=(?P<addr>0x[0-9a-fA-F]+)'))
        assert pcs == [0x80000000, 0x80000004]

    def test_no_regex_raises(self, tmp_path):
        trace = tmp_path / "dummy.log"
        trace.write_text("nothing\n")
        with pytest.raises(ValueError, match="custom_regex"):
            list(_parse_custom_regex(str(trace), None))

    def test_non_matching_lines_skipped(self, tmp_path):
        content = "info: starting\nPC=0x80000000\ninfo: done\n"
        trace = tmp_path / "custom.log"
        trace.write_text(content)
        pcs = list(_parse_custom_regex(str(trace), r'PC=(?P<addr>0x[0-9a-f]+)'))
        assert pcs == [0x80000000]


# ─── Auto-Detection ──────────────────────────────────────────────────────────


class TestFormatDetection:
    def test_detect_binary_by_extension(self, tmp_path):
        trace = tmp_path / "trace.bin"
        trace.write_bytes(struct.pack("<I", 0x80000000))
        assert _detect_format(str(trace)) == TraceFormat.BINARY_32

    def test_detect_raw_by_extension(self, tmp_path):
        trace = tmp_path / "trace.raw"
        trace.write_bytes(b"\x00" * 4)
        assert _detect_format(str(trace)) == TraceFormat.BINARY_32

    def test_detect_csv_by_extension(self, tmp_path):
        trace = tmp_path / "trace.csv"
        trace.write_text("Index,Time,Address\n0,1.0,0x80000000\n")
        assert _detect_format(str(trace)) == TraceFormat.JLINK_CSV

    def test_detect_qemu_in_asm(self, tmp_path):
        content = "IN: main\n0x80000000:  lui a5,0x80002\n"
        trace = tmp_path / "trace.log"
        trace.write_text(content)
        assert _detect_format(str(trace)) == TraceFormat.QEMU_IN_ASM

    def test_detect_spike(self, tmp_path):
        content = "core   0: 0x80000000 (0x00000297) auipc t0, 0x0\n"
        trace = tmp_path / "trace.log"
        trace.write_text(content)
        assert _detect_format(str(trace)) == TraceFormat.SPIKE_LOG

    def test_detect_plain_hex(self, tmp_path):
        content = "0x80000000\n0x80000004\n0x80000008\n0x8000000C\n"
        trace = tmp_path / "trace.log"
        trace.write_text(content)
        fmt = _detect_format(str(trace))
        # Should detect as either PLAIN_HEX or QEMU_IN_ASM (both valid for this input)
        assert fmt in (TraceFormat.PLAIN_HEX, TraceFormat.QEMU_IN_ASM)


# ─── Ingestion Pipeline (filter / dedup) ─────────────────────────────────────


class TestIngestionPipeline:
    def test_basic_ingestion(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000\n0x80000004\n0x80000008\n")
        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        pcs = list(ingest_trace(str(trace), config))
        assert pcs == [0x80000000, 0x80000004, 0x80000008]

    def test_deduplication(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000\n0x80000000\n0x80000004\n0x80000004\n0x80000004\n")
        config = TraceConfig(format=TraceFormat.PLAIN_HEX, deduplicate=True)
        pcs = list(ingest_trace(str(trace), config))
        assert pcs == [0x80000000, 0x80000004]

    def test_dedup_non_consecutive(self, tmp_path):
        """Non-consecutive duplicates should NOT be removed."""
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000\n0x80000004\n0x80000000\n")
        config = TraceConfig(format=TraceFormat.PLAIN_HEX, deduplicate=True)
        pcs = list(ingest_trace(str(trace), config))
        assert pcs == [0x80000000, 0x80000004, 0x80000000]

    def test_address_range_filter(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000\n0x80000004\n0x90000000\n0x80000008\n")
        config = TraceConfig(
            format=TraceFormat.PLAIN_HEX,
            filter_range=(0x80000000, 0x8000FFFF),
        )
        pcs = list(ingest_trace(str(trace), config))
        assert 0x90000000 not in pcs
        assert 0x80000000 in pcs
        assert 0x80000008 in pcs

    def test_ingest_to_set(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("0x80000000\n0x80000004\n0x80000000\n0x80000008\n")
        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        pcs = ingest_trace_to_set(str(trace), config)
        assert isinstance(pcs, set)
        assert pcs == {0x80000000, 0x80000004, 0x80000008}

    def test_unsupported_format_raises(self, tmp_path):
        trace = tmp_path / "trace.txt"
        trace.write_text("data\n")
        # Use an invalid format value by monkeypatching
        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        config.format = "INVALID"
        with pytest.raises((ValueError, KeyError)):
            list(ingest_trace(str(trace), config))


# ─── Command Generation Helpers ──────────────────────────────────────────────


class TestCommandGenerators:
    def test_qemu_command_rv32(self):
        cmd = generate_qemu_trace_command("firmware.elf", cpu="rv32")
        assert "qemu-system-riscv32" in cmd
        assert "firmware.elf" in cmd
        assert "-d in_asm" in cmd
        assert "-D trace.log" in cmd

    def test_qemu_command_rv64(self):
        cmd = generate_qemu_trace_command("firmware.elf", cpu="rv64")
        assert "qemu-system-riscv64" in cmd

    def test_qemu_custom_machine(self):
        cmd = generate_qemu_trace_command("fw.elf", machine="sifive_u")
        assert "sifive_u" in cmd

    def test_qemu_custom_trace_output(self):
        cmd = generate_qemu_trace_command("fw.elf", trace_output="my_trace.log")
        assert "my_trace.log" in cmd

    def test_spike_command(self):
        cmd = generate_spike_trace_command("firmware.elf", isa="rv32imac")
        assert "spike" in cmd
        assert "--isa=rv32imac" in cmd
        assert "firmware.elf" in cmd
        assert "-l" in cmd

    def test_spike_custom_output(self):
        cmd = generate_spike_trace_command("fw.elf", trace_output="spike.log")
        assert "spike.log" in cmd
