"""
Integration tests for rvcov.

Tests the full pipeline: AddressMap → trace ingestion → coverage analysis → report,
using synthetic data that simulates a real workflow.
"""

import os

import pytest

from rvcov.coverage import analyze_coverage, load_source_files, print_summary, CoverageReport
from rvcov.elf_parser import AddressMap, BranchInfo, FunctionInfo, SourceLine
from rvcov.report import generate_html_report
from rvcov.trace_ingest import TraceConfig, TraceFormat, ingest_trace_to_set


# ─── Full Pipeline: Trace File → Coverage → Report ───────────────────────────


class TestFullPipeline:
    """End-to-end test: write a trace file, ingest it, analyze, and report."""

    def _build_addr_map(self):
        """Build a slightly more realistic address map."""
        addr_map = AddressMap()

        # Simulate a startup() function: lines 5-10
        startup_addrs = {
            0x80000000: SourceLine("startup.c", 5),
            0x80000004: SourceLine("startup.c", 6),
            0x80000008: SourceLine("startup.c", 7),
            0x8000000C: SourceLine("startup.c", 8),
            0x80000010: SourceLine("startup.c", 9),
            0x80000014: SourceLine("startup.c", 10),
        }

        # Simulate a main() function: lines 15-25
        main_addrs = {
            0x80000100: SourceLine("main.c", 15),
            0x80000104: SourceLine("main.c", 16),
            0x80000108: SourceLine("main.c", 17),  # branch
            0x8000010C: SourceLine("main.c", 18),
            0x80000110: SourceLine("main.c", 19),
            0x80000114: SourceLine("main.c", 20),  # branch target
            0x80000118: SourceLine("main.c", 21),
            0x8000011C: SourceLine("main.c", 22),
            0x80000120: SourceLine("main.c", 23),
            0x80000124: SourceLine("main.c", 24),
            0x80000128: SourceLine("main.c", 25),
        }

        # Simulate dead_code(): lines 30-35
        dead_addrs = {
            0x80000200: SourceLine("main.c", 30),
            0x80000204: SourceLine("main.c", 31),
            0x80000208: SourceLine("main.c", 32),
            0x8000020C: SourceLine("main.c", 33),
            0x80000210: SourceLine("main.c", 34),
            0x80000214: SourceLine("main.c", 35),
        }

        for addr, src in {**startup_addrs, **main_addrs, **dead_addrs}.items():
            addr_map.add_mapping(addr, src)

        addr_map.functions = [
            FunctionInfo("startup", "startup.c", 5, 10, 0x80000000, 0x80000018),
            FunctionInfo("main", "main.c", 15, 25, 0x80000100, 0x8000012C),
            FunctionInfo("dead_code", "main.c", 30, 35, 0x80000200, 0x80000218),
        ]

        addr_map.branches = {
            0x80000108: BranchInfo(
                address=0x80000108,
                source=SourceLine("main.c", 17),
                branch_type="conditional",
                target_address=0x80000114,
                is_conditional=True,
            ),
        }

        for addr in range(0x80000000, 0x80000018, 4):
            addr_map.executable_addrs.add(addr)
        for addr in range(0x80000100, 0x8000012C, 4):
            addr_map.executable_addrs.add(addr)
        for addr in range(0x80000200, 0x80000218, 4):
            addr_map.executable_addrs.add(addr)

        return addr_map

    def test_plain_hex_pipeline(self, tmp_path):
        """Full pipeline with a plain hex trace file."""
        addr_map = self._build_addr_map()

        # Write trace: startup + main executed, dead_code not executed
        trace_lines = []
        # startup — all
        for addr in range(0x80000000, 0x80000018, 4):
            trace_lines.append(f"0x{addr:08x}")
        # main — all, including both branch paths
        for addr in range(0x80000100, 0x8000012C, 4):
            trace_lines.append(f"0x{addr:08x}")

        trace_file = tmp_path / "trace.txt"
        trace_file.write_text("\n".join(trace_lines) + "\n")

        # Ingest
        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        # Analyze
        report = analyze_coverage(addr_map, executed_pcs)

        # Verify multi-file report
        assert "startup.c" in report.files
        assert "main.c" in report.files

        # startup.c: 6/6 = 100%
        fc_startup = report.files["startup.c"]
        assert fc_startup.statement_coverage_pct == 100.0

        # main.c: main (11/11) + dead_code (0/6) = 11/17
        fc_main = report.files["main.c"]
        assert fc_main.covered_line_count == 11
        assert fc_main.executable_line_count == 17

        # Function coverage
        func_dict = {f.name: f for f in fc_main.functions}
        assert func_dict["main"].is_called is True
        assert func_dict["dead_code"].is_called is False

        # Overall
        assert report.total_executable_lines == 23  # 6 + 11 + 6
        assert report.total_covered_lines == 17      # 6 + 11
        assert abs(report.overall_statement_coverage_pct - (17 / 23 * 100)) < 0.1

    def test_qemu_in_asm_pipeline(self, tmp_path):
        """Full pipeline with QEMU in_asm trace format."""
        addr_map = self._build_addr_map()

        content = """\
IN: startup
0x80000000:  lui     a5,0x80002
0x80000004:  addi    sp,sp,-32
0x80000008:  sw      ra,28(sp)
0x8000000c:  sw      s0,24(sp)
0x80000010:  addi    s0,sp,32
0x80000014:  nop

IN: main
0x80000100:  addi    sp,sp,-48
0x80000104:  sw      ra,44(sp)
0x80000108:  beq     a0,zero,0x80000114
0x8000010c:  li      a1,5
0x80000110:  addi    a0,a0,1
0x80000114:  li      a2,10
0x80000118:  sw      a2,0(sp)
0x8000011c:  lw      a0,0(sp)
0x80000120:  lw      ra,44(sp)
0x80000124:  addi    sp,sp,48
0x80000128:  ret
"""
        trace_file = tmp_path / "qemu_trace.log"
        trace_file.write_text(content)

        config = TraceConfig(format=TraceFormat.QEMU_IN_ASM)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        report = analyze_coverage(addr_map, executed_pcs)

        # startup: all 6 lines covered
        assert report.files["startup.c"].statement_coverage_pct == 100.0

        # main: all 11 lines covered
        assert report.files["main.c"].covered_line_count == 11

    def test_spike_pipeline(self, tmp_path):
        """Full pipeline with Spike commit log trace format."""
        addr_map = self._build_addr_map()

        lines = []
        for addr in range(0x80000000, 0x80000018, 4):
            lines.append(f"core   0: 0x{addr:016x} (0x00000013) nop")
        for addr in range(0x80000100, 0x8000012C, 4):
            lines.append(f"core   0: 0x{addr:016x} (0x00000013) nop")

        trace_file = tmp_path / "spike.log"
        trace_file.write_text("\n".join(lines) + "\n")

        config = TraceConfig(format=TraceFormat.SPIKE_LOG)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        report = analyze_coverage(addr_map, executed_pcs)
        assert report.overall_statement_coverage_pct > 70.0

    def test_pipeline_with_html_report(self, tmp_path):
        """Full pipeline ending with HTML report generation."""
        addr_map = self._build_addr_map()

        # Write source files for the report
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "startup.c").write_text(
            "// startup\nvoid startup() {\n  init_hw();\n  init_mem();\n  init_bss();\n  main();\n}\n"
        )
        (src_dir / "main.c").write_text(
            "// main\n" * 14 +  # padding lines 1-14
            "int main() {\n"    # line 15
            "  int x = 0;\n"
            "  if (x > 0) {\n"
            "    x++;\n"
            "  }\n"
            "  return x;\n"
            "  // more\n" * 5 +
            "  int y = 0;\n"  # line 25
            "  // gap\n" * 4 +
            "  void dead_code() {\n"  # line 30
            "  int a = 1;\n"
            "  int b = 2;\n"
            "  int c = a + b;\n"
            "  return c;\n"
            "  }\n"
        )

        # Execute startup + main
        trace_lines = []
        for addr in range(0x80000000, 0x80000018, 4):
            trace_lines.append(f"0x{addr:08x}")
        for addr in range(0x80000100, 0x8000012C, 4):
            trace_lines.append(f"0x{addr:08x}")

        trace_file = tmp_path / "trace.txt"
        trace_file.write_text("\n".join(trace_lines) + "\n")

        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        report = analyze_coverage(addr_map, executed_pcs)
        load_source_files(report, source_root=str(src_dir))

        out_dir = tmp_path / "coverage_html"
        generate_html_report(report, str(out_dir), title="Integration Test", source_root=str(src_dir))

        # Verify all outputs
        assert (out_dir / "index.html").exists()
        assert (out_dir / "style.css").exists()

        index = (out_dir / "index.html").read_text()
        assert "Integration Test" in index
        assert "startup.c" in index
        assert "main.c" in index

    def test_binary_trace_pipeline(self, tmp_path):
        """Full pipeline with binary trace file."""
        import struct

        addr_map = self._build_addr_map()

        # Write binary trace
        trace_file = tmp_path / "trace.bin"
        with open(str(trace_file), "wb") as f:
            for addr in range(0x80000000, 0x80000018, 4):
                f.write(struct.pack("<I", addr))

        config = TraceConfig(format=TraceFormat.BINARY_32)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        report = analyze_coverage(addr_map, executed_pcs)
        assert report.files["startup.c"].statement_coverage_pct == 100.0


# ─── Edge Cases ───────────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_empty_trace(self, sample_address_map, tmp_path):
        """Empty trace file should produce 0% coverage."""
        trace_file = tmp_path / "empty.txt"
        trace_file.write_text("")

        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        report = analyze_coverage(sample_address_map, executed_pcs)
        assert report.overall_statement_coverage_pct == 0.0

    def test_trace_with_unmapped_addresses(self, sample_address_map, tmp_path):
        """Trace with addresses not in the address map should not crash."""
        trace_file = tmp_path / "trace.txt"
        trace_file.write_text("0xDEADBEEF\n0xCAFEBABE\n0x80000000\n")

        config = TraceConfig(format=TraceFormat.PLAIN_HEX)
        executed_pcs = ingest_trace_to_set(str(trace_file), config)

        report = analyze_coverage(sample_address_map, executed_pcs)
        # Only 0x80000000 maps to a source line → 1 line covered
        fc = report.files["src/main.c"]
        assert fc.covered_line_count >= 1

    def test_very_large_trace_set(self, sample_address_map):
        """Large PC set should not cause issues."""
        pcs = set(range(0x80000000, 0x80100000, 4))
        report = analyze_coverage(sample_address_map, pcs)
        # All lines should be covered since we covered all addresses
        fc = report.files["src/main.c"]
        assert fc.statement_coverage_pct == 100.0

    def test_address_map_with_no_branches(self, tmp_path):
        """Address map with no branches should still produce valid coverage."""
        addr_map = AddressMap()
        for i in range(10):
            addr_map.add_mapping(
                0x80000000 + i * 4,
                SourceLine("simple.c", i + 1),
            )
        addr_map.functions = [
            FunctionInfo("main", "simple.c", 1, 10, 0x80000000, 0x80000028),
        ]

        pcs = {0x80000000 + i * 4 for i in range(5)}
        report = analyze_coverage(addr_map, pcs)
        fc = report.files["simple.c"]

        assert fc.executable_line_count == 10
        assert fc.covered_line_count == 5
        assert fc.branch_count == 0
        assert fc.decision_coverage_pct == 100.0  # No branches = trivially covered

    def test_source_filter_multi_file(self, tmp_path):
        """Filter to specific files in a multi-file address map."""
        addr_map = AddressMap()
        for i in range(5):
            addr_map.add_mapping(0x80000000 + i * 4, SourceLine("keep.c", i + 1))
        for i in range(5):
            addr_map.add_mapping(0x80001000 + i * 4, SourceLine("skip.c", i + 1))

        pcs = set(range(0x80000000, 0x80000014, 4)) | set(range(0x80001000, 0x80001014, 4))
        report = analyze_coverage(addr_map, pcs, source_filter=["keep.c"])

        assert "keep.c" in report.files
        assert "skip.c" not in report.files


# ─── Summary Output ──────────────────────────────────────────────────────────


class TestSummaryOutput:
    def test_summary_includes_all_files(self, capsys, tmp_path):
        addr_map = AddressMap()
        addr_map.add_mapping(0x1000, SourceLine("file_a.c", 1))
        addr_map.add_mapping(0x2000, SourceLine("file_b.c", 1))

        report = analyze_coverage(addr_map, {0x1000})
        print_summary(report)

        out = capsys.readouterr().out
        assert "file_a.c" in out
        assert "file_b.c" in out
        assert "100.0%" in out  # file_a.c
        assert "0.0%" in out    # file_b.c
