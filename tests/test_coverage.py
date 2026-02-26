"""
Tests for rvcov.coverage module.

Tests statement, decision, and function coverage computation using
the synthetic AddressMap fixture from conftest.
"""

import pytest

from rvcov.coverage import (
    BranchCoverage,
    CoverageReport,
    FileCoverage,
    FunctionCoverage,
    LineCoverage,
    analyze_coverage,
    load_source_files,
    print_summary,
)
from rvcov.elf_parser import SourceLine


# ─── LineCoverage ─────────────────────────────────────────────────────────────


class TestLineCoverage:
    def test_covered(self):
        lc = LineCoverage(file="main.c", line=10, is_executable=True, hit_count=3)
        assert lc.is_covered is True

    def test_not_covered(self):
        lc = LineCoverage(file="main.c", line=10, is_executable=True, hit_count=0)
        assert lc.is_covered is False

    def test_non_executable(self):
        lc = LineCoverage(file="main.c", line=1, is_executable=False, hit_count=0)
        assert lc.is_covered is False


# ─── BranchCoverage ──────────────────────────────────────────────────────────


class TestBranchCoverage:
    def test_fully_covered_conditional(self):
        bc = BranchCoverage(
            address=0x1000,
            source=SourceLine("main.c", 10),
            branch_type="conditional",
            taken=True,
            not_taken=True,
        )
        assert bc.is_fully_covered is True
        assert bc.coverage_fraction == 1.0

    def test_partial_taken_only(self):
        bc = BranchCoverage(
            address=0x1000,
            source=SourceLine("main.c", 10),
            branch_type="conditional",
            taken=True,
            not_taken=False,
        )
        assert bc.is_fully_covered is False
        assert bc.coverage_fraction == 0.5

    def test_partial_not_taken_only(self):
        bc = BranchCoverage(
            address=0x1000,
            source=SourceLine("main.c", 10),
            branch_type="conditional",
            taken=False,
            not_taken=True,
        )
        assert bc.is_fully_covered is False
        assert bc.coverage_fraction == 0.5

    def test_not_reached(self):
        bc = BranchCoverage(
            address=0x1000,
            source=SourceLine("main.c", 10),
            branch_type="conditional",
            taken=False,
            not_taken=False,
        )
        assert bc.is_fully_covered is False
        assert bc.coverage_fraction == 0.0

    def test_unconditional_reached(self):
        bc = BranchCoverage(
            address=0x1000,
            source=SourceLine("main.c", 10),
            branch_type="unconditional",
            taken=True,
        )
        assert bc.is_fully_covered is True
        assert bc.coverage_fraction == 1.0

    def test_unconditional_not_reached(self):
        bc = BranchCoverage(
            address=0x1000,
            source=SourceLine("main.c", 10),
            branch_type="unconditional",
            taken=False,
        )
        assert bc.is_fully_covered is False
        assert bc.coverage_fraction == 0.0


# ─── FunctionCoverage ─────────────────────────────────────────────────────────


class TestFunctionCoverage:
    def test_full_coverage(self):
        fc = FunctionCoverage(
            name="main", file="main.c", start_line=1, end_line=10,
            is_called=True, executable_lines=10, covered_lines=10,
        )
        assert fc.line_coverage_pct == 100.0

    def test_partial_coverage(self):
        fc = FunctionCoverage(
            name="foo", file="foo.c", start_line=1, end_line=10,
            is_called=True, executable_lines=10, covered_lines=5,
        )
        assert fc.line_coverage_pct == 50.0

    def test_zero_executable(self):
        fc = FunctionCoverage(
            name="empty", file="e.c", start_line=1, end_line=1,
            is_called=False, executable_lines=0, covered_lines=0,
        )
        assert fc.line_coverage_pct == 0.0


# ─── FileCoverage ─────────────────────────────────────────────────────────────


class TestFileCoverage:
    def test_empty_file(self):
        fc = FileCoverage(file="empty.c")
        assert fc.executable_line_count == 0
        assert fc.covered_line_count == 0
        assert fc.statement_coverage_pct == 0.0
        assert fc.branch_count == 0
        assert fc.decision_coverage_pct == 100.0  # no branches = trivially covered
        assert fc.function_count == 0
        assert fc.functions_called == 0

    def test_statement_coverage_computation(self):
        fc = FileCoverage(file="test.c")
        fc.lines[1] = LineCoverage("test.c", 1, True, hit_count=3)
        fc.lines[2] = LineCoverage("test.c", 2, True, hit_count=0)
        fc.lines[3] = LineCoverage("test.c", 3, True, hit_count=1)
        assert fc.executable_line_count == 3
        assert fc.covered_line_count == 2
        assert abs(fc.statement_coverage_pct - 66.666) < 0.1

    def test_decision_coverage_computation(self):
        fc = FileCoverage(file="test.c")
        fc.branches = [
            BranchCoverage(0x1000, SourceLine("test.c", 5), "conditional", True, True),
            BranchCoverage(0x1004, SourceLine("test.c", 8), "conditional", True, False),
        ]
        assert fc.branch_count == 2
        assert fc.branches_fully_covered == 1
        assert fc.decision_coverage_pct == 50.0

    def test_function_coverage_computation(self):
        fc = FileCoverage(file="test.c")
        fc.functions = [
            FunctionCoverage("main", "test.c", 1, 10, True, 10, 8),
            FunctionCoverage("helper", "test.c", 15, 20, False, 5, 0),
        ]
        assert fc.function_count == 2
        assert fc.functions_called == 1


# ─── CoverageReport ──────────────────────────────────────────────────────────


class TestCoverageReport:
    def test_empty_report(self):
        r = CoverageReport()
        assert r.total_executable_lines == 0
        assert r.total_covered_lines == 0
        assert r.overall_statement_coverage_pct == 0.0
        assert r.total_branches == 0
        assert r.overall_decision_coverage_pct == 100.0
        assert r.total_functions == 0
        assert r.overall_function_coverage_pct == 0.0

    def test_multi_file_aggregation(self):
        r = CoverageReport()
        fc1 = FileCoverage(file="a.c")
        fc1.lines[1] = LineCoverage("a.c", 1, True, 1)
        fc1.lines[2] = LineCoverage("a.c", 2, True, 0)

        fc2 = FileCoverage(file="b.c")
        fc2.lines[1] = LineCoverage("b.c", 1, True, 1)
        fc2.lines[2] = LineCoverage("b.c", 2, True, 1)
        fc2.lines[3] = LineCoverage("b.c", 3, True, 1)

        r.files = {"a.c": fc1, "b.c": fc2}

        assert r.total_executable_lines == 5
        assert r.total_covered_lines == 4
        assert abs(r.overall_statement_coverage_pct - 80.0) < 0.01


# ─── analyze_coverage() ──────────────────────────────────────────────────────


class TestAnalyzeCoverage:
    """Integration tests for the main analyze_coverage() function."""

    def test_full_coverage(self, sample_address_map, full_execution_pcs):
        report = analyze_coverage(sample_address_map, full_execution_pcs)
        assert "src/main.c" in report.files
        fc = report.files["src/main.c"]

        # All 23 source lines should be executable
        assert fc.executable_line_count == 23
        # All should be covered
        assert fc.covered_line_count == 23
        assert fc.statement_coverage_pct == 100.0

    def test_empty_coverage(self, sample_address_map, empty_execution_pcs):
        report = analyze_coverage(sample_address_map, empty_execution_pcs)
        fc = report.files["src/main.c"]

        assert fc.covered_line_count == 0
        assert fc.statement_coverage_pct == 0.0
        assert report.overall_statement_coverage_pct == 0.0

    def test_partial_coverage_statements(self, sample_address_map, partial_execution_pcs):
        report = analyze_coverage(sample_address_map, partial_execution_pcs)
        fc = report.files["src/main.c"]

        # main() all 11 lines covered (we removed 0x80000020 = line 18, but kept others)
        # helper() 4 of 6 lines covered
        # unused() 0 of 6 lines
        assert fc.executable_line_count == 23
        assert 0 < fc.covered_line_count < 23
        assert 0 < fc.statement_coverage_pct < 100.0

    def test_partial_coverage_decisions(self, sample_address_map, partial_execution_pcs):
        report = analyze_coverage(sample_address_map, partial_execution_pcs)
        fc = report.files["src/main.c"]

        assert fc.branch_count == 3
        # Not all branches should be fully covered
        assert fc.branches_fully_covered < 3

    def test_function_coverage_called(self, sample_address_map, partial_execution_pcs):
        report = analyze_coverage(sample_address_map, partial_execution_pcs)
        fc = report.files["src/main.c"]

        func_dict = {f.name: f for f in fc.functions}
        assert func_dict["main"].is_called is True
        assert func_dict["helper"].is_called is True
        assert func_dict["unused"].is_called is False

    def test_function_coverage_full(self, sample_address_map, full_execution_pcs):
        report = analyze_coverage(sample_address_map, full_execution_pcs)
        fc = report.files["src/main.c"]

        for func in fc.functions:
            assert func.is_called is True

    def test_source_filter(self, sample_address_map, full_execution_pcs):
        """Source filter with a non-existent file should produce empty report."""
        report = analyze_coverage(
            sample_address_map, full_execution_pcs,
            source_filter=["nonexistent.c"],
        )
        assert len(report.files) == 0

    def test_source_filter_match(self, sample_address_map, full_execution_pcs):
        """Source filter matching the actual file should work."""
        report = analyze_coverage(
            sample_address_map, full_execution_pcs,
            source_filter=["main.c"],
        )
        assert len(report.files) == 1
        assert "src/main.c" in report.files

    def test_decision_both_paths(self, sample_address_map):
        """Branch at 0x80000008 (target=0x80000018): hitting both target and fall-through."""
        pcs = {
            0x80000008,  # branch instruction itself
            0x8000000C,  # fall-through (not-taken)
            0x80000018,  # target (taken)
        }
        report = analyze_coverage(sample_address_map, pcs)
        fc = report.files["src/main.c"]

        # Find the branch at address 0x80000008
        branch_at_8 = [b for b in fc.branches if b.address == 0x80000008]
        assert len(branch_at_8) == 1
        bc = branch_at_8[0]
        assert bc.taken is True
        assert bc.not_taken is True
        assert bc.is_fully_covered is True

    def test_decision_taken_only(self, sample_address_map):
        """Branch hit but only target reached, not fall-through."""
        pcs = {
            0x80000008,  # branch instruction
            0x80000018,  # target (taken) — but NOT 0x8000000C
        }
        report = analyze_coverage(sample_address_map, pcs)
        fc = report.files["src/main.c"]

        branch_at_8 = [b for b in fc.branches if b.address == 0x80000008]
        assert len(branch_at_8) == 1
        bc = branch_at_8[0]
        assert bc.taken is True
        assert bc.not_taken is False
        assert bc.is_fully_covered is False


# ─── load_source_files ────────────────────────────────────────────────────────


class TestLoadSourceFiles:
    def test_load_existing_source(self, tmp_path, sample_address_map, full_execution_pcs):
        # Create a source file
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        (src_dir / "main.c").write_text("int main() {\n    return 0;\n}\n")

        report = analyze_coverage(sample_address_map, full_execution_pcs)
        load_source_files(report, source_root=str(tmp_path))

        fc = report.files["src/main.c"]
        assert fc.source_text is not None
        assert len(fc.source_text) == 3

    def test_load_missing_source(self, sample_address_map, full_execution_pcs):
        report = analyze_coverage(sample_address_map, full_execution_pcs)
        load_source_files(report, source_root="/nonexistent/path")

        fc = report.files["src/main.c"]
        assert fc.source_text is None


# ─── print_summary ────────────────────────────────────────────────────────────


class TestPrintSummary:
    def test_prints_without_error(self, sample_address_map, partial_execution_pcs, capsys):
        report = analyze_coverage(sample_address_map, partial_execution_pcs)
        print_summary(report)
        captured = capsys.readouterr()
        assert "CODE COVERAGE SUMMARY" in captured.out
        assert "OVERALL STATEMENT COVERAGE" in captured.out
        assert "src/main.c" in captured.out

    def test_empty_report(self, capsys):
        report = CoverageReport()
        print_summary(report)
        captured = capsys.readouterr()
        assert "CODE COVERAGE SUMMARY" in captured.out
