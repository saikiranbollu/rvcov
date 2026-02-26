"""
Tests for rvcov.report module.

Tests HTML report generation, file naming, coverage class selection,
and template rendering.
"""

import os

import pytest

from rvcov.coverage import (
    BranchCoverage,
    CoverageReport,
    FileCoverage,
    FunctionCoverage,
    LineCoverage,
    analyze_coverage,
)
from rvcov.elf_parser import SourceLine
from rvcov.report import (
    _coverage_class,
    _safe_filename,
    generate_html_report,
)


# ─── Helper functions ─────────────────────────────────────────────────────────


class TestSafeFilename:
    def test_simple_path(self):
        assert _safe_filename("main.c") == "main_c"

    def test_nested_path(self):
        assert _safe_filename("src/main.c") == "src_main_c"

    def test_absolute_path(self):
        result = _safe_filename("/home/user/src/main.c")
        assert "/" not in result
        assert "." not in result

    def test_windows_path(self):
        result = _safe_filename("C:\\Users\\dev\\main.c")
        assert "\\" not in result
        assert ":" not in result


class TestCoverageClass:
    def test_high(self):
        assert _coverage_class(100.0) == "cov-high"
        assert _coverage_class(90.0) == "cov-high"
        assert _coverage_class(95.5) == "cov-high"

    def test_medium(self):
        assert _coverage_class(70.0) == "cov-medium"
        assert _coverage_class(89.9) == "cov-medium"
        assert _coverage_class(75.0) == "cov-medium"

    def test_low(self):
        assert _coverage_class(69.9) == "cov-low"
        assert _coverage_class(0.0) == "cov-low"
        assert _coverage_class(50.0) == "cov-low"


# ─── Full Report Generation ──────────────────────────────────────────────────


class TestGenerateHtmlReport:
    def _build_report(self, source_text=None):
        """Build a small CoverageReport for testing."""
        fc = FileCoverage(file="src/main.c")
        fc.lines = {
            1: LineCoverage("src/main.c", 1, True, 3),
            2: LineCoverage("src/main.c", 2, True, 0),
            3: LineCoverage("src/main.c", 3, True, 1),
            4: LineCoverage("src/main.c", 4, True, 2),
            5: LineCoverage("src/main.c", 5, True, 0),
        }
        fc.branches = [
            BranchCoverage(0x1000, SourceLine("src/main.c", 2), "conditional", True, True),
            BranchCoverage(0x1010, SourceLine("src/main.c", 4), "conditional", True, False),
        ]
        fc.functions = [
            FunctionCoverage("main", "src/main.c", 1, 5, True, 5, 3),
        ]
        if source_text:
            fc.source_text = source_text

        report = CoverageReport()
        report.files = {"src/main.c": fc}
        return report

    def test_creates_output_directory(self, tmp_path):
        out_dir = tmp_path / "coverage_html"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        assert out_dir.exists()

    def test_creates_index_html(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        assert (out_dir / "index.html").exists()

    def test_creates_style_css(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        assert (out_dir / "style.css").exists()

    def test_creates_file_page(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        # File page should exist
        safe = _safe_filename("src/main.c")
        assert (out_dir / f"{safe}.html").exists()

    def test_index_contains_summary(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        content = (out_dir / "index.html").read_text()
        assert "Statement Coverage" in content
        assert "src/main.c" in content
        assert "rvcov" in content

    def test_index_contains_percentages(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        content = (out_dir / "index.html").read_text()
        # 3/5 = 60% statement coverage
        assert "60.0%" in content

    def test_file_page_with_source(self, tmp_path):
        out_dir = tmp_path / "report"
        source = [
            "#include <stdio.h>\n",
            "int main() {\n",
            "    int x = 5;\n",
            "    if (x > 0) {\n",
            "        return x;\n",
        ]
        report = self._build_report(source_text=source)
        generate_html_report(report, str(out_dir))

        safe = _safe_filename("src/main.c")
        content = (out_dir / f"{safe}.html").read_text()
        assert "int main()" in content
        assert "return x" in content

    def test_file_page_has_branch_annotations(self, tmp_path):
        out_dir = tmp_path / "report"
        source = ["line1\n", "if (x) {\n", "line3\n", "if (y) {\n", "line5\n"]
        report = self._build_report(source_text=source)
        generate_html_report(report, str(out_dir))

        safe = _safe_filename("src/main.c")
        content = (out_dir / f"{safe}.html").read_text()
        # Should have branch markers
        assert "T:" in content  # taken marker

    def test_file_page_has_function_table(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))

        safe = _safe_filename("src/main.c")
        content = (out_dir / f"{safe}.html").read_text()
        assert "main" in content

    def test_custom_title(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir), title="My Custom Report")
        content = (out_dir / "index.html").read_text()
        assert "My Custom Report" in content

    def test_empty_report_generates(self, tmp_path):
        out_dir = tmp_path / "report"
        report = CoverageReport()
        generate_html_report(report, str(out_dir))
        assert (out_dir / "index.html").exists()
        assert (out_dir / "style.css").exists()

    def test_css_contains_theme_variables(self, tmp_path):
        out_dir = tmp_path / "report"
        report = self._build_report()
        generate_html_report(report, str(out_dir))
        css = (out_dir / "style.css").read_text()
        assert "--bg:" in css
        assert "--green:" in css
        assert "--red:" in css

    def test_html_escaping(self, tmp_path):
        """Source with HTML-special characters should be escaped."""
        out_dir = tmp_path / "report"
        source = ["int x = a < b && c > d;\n", "line2\n", "line3\n", "line4\n", "line5\n"]
        report = self._build_report(source_text=source)
        generate_html_report(report, str(out_dir))

        safe = _safe_filename("src/main.c")
        content = (out_dir / f"{safe}.html").read_text()
        # The < and > should be escaped
        assert "&lt;" in content
        assert "&gt;" in content

    def test_without_source_shows_placeholder(self, tmp_path):
        """When source is unavailable, report should still generate."""
        out_dir = tmp_path / "report"
        report = self._build_report(source_text=None)
        generate_html_report(report, str(out_dir))

        safe = _safe_filename("src/main.c")
        assert (out_dir / f"{safe}.html").exists()

    def test_report_with_fixtures(self, sample_address_map, partial_execution_pcs, tmp_path):
        """End-to-end with the standard fixtures."""
        report = analyze_coverage(sample_address_map, partial_execution_pcs)
        out_dir = tmp_path / "report"
        generate_html_report(report, str(out_dir), title="Fixture Test")

        assert (out_dir / "index.html").exists()
        content = (out_dir / "index.html").read_text()
        assert "Fixture Test" in content
        assert "src/main.c" in content


# ─── Multi-file report ────────────────────────────────────────────────────────


class TestMultiFileReport:
    def test_generates_page_per_file(self, tmp_path):
        report = CoverageReport()
        for name in ["a.c", "b.c", "c.c"]:
            fc = FileCoverage(file=name)
            fc.lines[1] = LineCoverage(name, 1, True, 1)
            report.files[name] = fc

        out_dir = tmp_path / "report"
        generate_html_report(report, str(out_dir))

        for name in ["a.c", "b.c", "c.c"]:
            safe = _safe_filename(name)
            assert (out_dir / f"{safe}.html").exists()

    def test_index_links_all_files(self, tmp_path):
        report = CoverageReport()
        for name in ["alpha.c", "beta.c"]:
            fc = FileCoverage(file=name)
            fc.lines[1] = LineCoverage(name, 1, True, 1)
            report.files[name] = fc

        out_dir = tmp_path / "report"
        generate_html_report(report, str(out_dir))

        content = (out_dir / "index.html").read_text()
        assert "alpha.c" in content
        assert "beta.c" in content
