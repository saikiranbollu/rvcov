"""
Coverage Analysis Engine

Takes:
  - AddressMap (from ELF/DWARF parser)
  - Set of executed PC addresses (from trace ingestion)

Produces:
  - Statement coverage (which source lines were executed)
  - Decision/branch coverage (which branches were taken/not-taken)
  - Function coverage (which functions were entered)
  - Per-file and overall coverage summaries
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .elf_parser import AddressMap, BranchInfo, FunctionInfo, SourceLine


@dataclass
class LineCoverage:
    """Coverage data for a single source line."""
    file: str
    line: int
    is_executable: bool = True
    hit_count: int = 0  # Number of times any address on this line was hit

    @property
    def is_covered(self) -> bool:
        return self.hit_count > 0


@dataclass
class BranchCoverage:
    """Coverage data for a single branch/decision point."""
    address: int
    source: SourceLine
    branch_type: str
    taken: bool = False       # Branch was taken at least once
    not_taken: bool = False   # Branch was NOT taken at least once (fell through)

    @property
    def is_fully_covered(self) -> bool:
        """Both outcomes exercised (for conditional branches)."""
        if self.branch_type == "conditional":
            return self.taken and self.not_taken
        return self.taken  # Unconditional: just needs to be reached

    @property
    def coverage_fraction(self) -> float:
        if self.branch_type == "conditional":
            return (int(self.taken) + int(self.not_taken)) / 2.0
        return 1.0 if self.taken else 0.0


@dataclass
class FunctionCoverage:
    """Coverage data for a single function."""
    name: str
    file: str
    start_line: int
    end_line: int
    is_called: bool = False
    # Statement coverage within this function
    executable_lines: int = 0
    covered_lines: int = 0

    @property
    def line_coverage_pct(self) -> float:
        if self.executable_lines == 0:
            return 0.0
        return 100.0 * self.covered_lines / self.executable_lines


@dataclass
class FileCoverage:
    """Aggregated coverage data for a single source file."""
    file: str
    lines: Dict[int, LineCoverage] = field(default_factory=dict)
    branches: List[BranchCoverage] = field(default_factory=list)
    functions: List[FunctionCoverage] = field(default_factory=list)

    # Source text (populated later for report generation)
    source_text: Optional[List[str]] = None

    @property
    def executable_line_count(self) -> int:
        return sum(1 for lc in self.lines.values() if lc.is_executable)

    @property
    def covered_line_count(self) -> int:
        return sum(1 for lc in self.lines.values() if lc.is_executable and lc.is_covered)

    @property
    def statement_coverage_pct(self) -> float:
        total = self.executable_line_count
        if total == 0:
            return 0.0
        return 100.0 * self.covered_line_count / total

    @property
    def branch_count(self) -> int:
        return len(self.branches)

    @property
    def branches_fully_covered(self) -> int:
        return sum(1 for b in self.branches if b.is_fully_covered)

    @property
    def decision_coverage_pct(self) -> float:
        if self.branch_count == 0:
            return 100.0  # No branches = trivially covered
        return 100.0 * self.branches_fully_covered / self.branch_count

    @property
    def function_count(self) -> int:
        return len(self.functions)

    @property
    def functions_called(self) -> int:
        return sum(1 for fc in self.functions if fc.is_called)


@dataclass
class CoverageReport:
    """Complete coverage report across all files."""
    files: Dict[str, FileCoverage] = field(default_factory=dict)

    @property
    def total_executable_lines(self) -> int:
        return sum(fc.executable_line_count for fc in self.files.values())

    @property
    def total_covered_lines(self) -> int:
        return sum(fc.covered_line_count for fc in self.files.values())

    @property
    def overall_statement_coverage_pct(self) -> float:
        total = self.total_executable_lines
        if total == 0:
            return 0.0
        return 100.0 * self.total_covered_lines / total

    @property
    def total_branches(self) -> int:
        return sum(fc.branch_count for fc in self.files.values())

    @property
    def total_branches_covered(self) -> int:
        return sum(fc.branches_fully_covered for fc in self.files.values())

    @property
    def overall_decision_coverage_pct(self) -> float:
        total = self.total_branches
        if total == 0:
            return 100.0
        return 100.0 * self.total_branches_covered / total

    @property
    def total_functions(self) -> int:
        return sum(fc.function_count for fc in self.files.values())

    @property
    def total_functions_called(self) -> int:
        return sum(fc.functions_called for fc in self.files.values())

    @property
    def overall_function_coverage_pct(self) -> float:
        total = self.total_functions
        if total == 0:
            return 0.0
        return 100.0 * self.total_functions_called / total


def analyze_coverage(
    addr_map: AddressMap,
    executed_pcs: Set[int],
    source_filter: Optional[List[str]] = None,
) -> CoverageReport:
    """
    Main coverage analysis entry point.

    Args:
        addr_map: Address-to-source mapping from ELF parser
        executed_pcs: Set of PC addresses that were executed
        source_filter: Optional list of source file paths to limit analysis to

    Returns:
        CoverageReport with full coverage data
    """
    report = CoverageReport()

    # 1. Build per-file line coverage
    _analyze_statement_coverage(addr_map, executed_pcs, report, source_filter)

    # 2. Analyze branch/decision coverage
    _analyze_decision_coverage(addr_map, executed_pcs, report)

    # 3. Analyze function coverage
    _analyze_function_coverage(addr_map, executed_pcs, report)

    return report


def _analyze_statement_coverage(
    addr_map: AddressMap,
    executed_pcs: Set[int],
    report: CoverageReport,
    source_filter: Optional[List[str]],
):
    """Compute statement (line) coverage."""

    # Build coverage for every executable source line
    for source_line, addresses in addr_map.source_to_addrs.items():
        file_path = source_line.file
        line_num = source_line.line

        # Apply source filter
        if source_filter:
            if not any(file_path.endswith(sf) for sf in source_filter):
                continue

        # Get or create file coverage
        if file_path not in report.files:
            report.files[file_path] = FileCoverage(file=file_path)
        fc = report.files[file_path]

        # Count hits
        hit_count = sum(1 for addr in addresses if addr in executed_pcs)

        if line_num not in fc.lines:
            fc.lines[line_num] = LineCoverage(
                file=file_path,
                line=line_num,
                is_executable=True,
                hit_count=hit_count,
            )
        else:
            fc.lines[line_num].hit_count += hit_count


def _analyze_decision_coverage(
    addr_map: AddressMap,
    executed_pcs: Set[int],
    report: CoverageReport,
):
    """Compute decision/branch coverage."""

    for addr, branch_info in addr_map.branches.items():
        file_path = branch_info.source.file
        if file_path not in report.files:
            continue  # Skip branches in files not in report

        fc = report.files[file_path]

        bc = BranchCoverage(
            address=addr,
            source=branch_info.source,
            branch_type=branch_info.branch_type,
        )

        if branch_info.is_conditional:
            # For conditional branches, we need to determine if both
            # taken and not-taken paths were executed.
            # "Taken" means the target_address was reached.
            # "Not taken" means the next sequential instruction was reached.

            if addr in executed_pcs:
                # The branch instruction itself was reached
                next_addr = addr + 4  # For 32-bit instructions
                # Check for compressed instructions (2-byte)
                if addr in addr_map.addr_to_source:
                    # Heuristic: if addr+2 has a mapping, branch was 2 bytes
                    if (addr + 2) in addr_map.addr_to_source:
                        next_addr = addr + 2

                # Check if branch target was executed (taken path)
                if branch_info.target_address and branch_info.target_address in executed_pcs:
                    bc.taken = True

                # Check if fall-through was executed (not-taken path)
                if next_addr in executed_pcs:
                    bc.not_taken = True

                # If we can't determine target, use heuristic:
                # if the branch addr is hit but we don't know target,
                # mark at least one path as covered
                if not bc.taken and not bc.not_taken:
                    bc.not_taken = True  # At minimum, it was reached
        else:
            # Unconditional: just check if reached
            bc.taken = addr in executed_pcs

        fc.branches.append(bc)


def _analyze_function_coverage(
    addr_map: AddressMap,
    executed_pcs: Set[int],
    report: CoverageReport,
):
    """Compute function-level coverage."""

    for func in addr_map.functions:
        file_path = func.file
        if file_path not in report.files:
            continue

        fc = report.files[file_path]

        # Check if function entry point was executed
        is_called = func.low_pc in executed_pcs

        # Count executable and covered lines within function range
        executable = 0
        covered = 0
        for line_num, lc in fc.lines.items():
            if func.start_line <= line_num <= func.end_line:
                if lc.is_executable:
                    executable += 1
                    if lc.is_covered:
                        covered += 1

        func_cov = FunctionCoverage(
            name=func.name,
            file=file_path,
            start_line=func.start_line,
            end_line=func.end_line,
            is_called=is_called,
            executable_lines=executable,
            covered_lines=covered,
        )
        fc.functions.append(func_cov)


def load_source_files(report: CoverageReport, source_root: Optional[str] = None):
    """
    Load source file text into the report for HTML generation.
    """
    import os

    for file_path, fc in report.files.items():
        paths_to_try = [file_path]
        if source_root:
            paths_to_try.insert(0, os.path.join(source_root, file_path))
            # Also try just the basename
            paths_to_try.append(os.path.join(source_root, os.path.basename(file_path)))

        for p in paths_to_try:
            if os.path.isfile(p):
                try:
                    with open(p, 'r') as f:
                        fc.source_text = f.readlines()
                except Exception:
                    fc.source_text = None
                break


def print_summary(report: CoverageReport):
    """Print a text summary of coverage to stdout."""
    print("=" * 72)
    print("CODE COVERAGE SUMMARY")
    print("=" * 72)

    # Per-file summaries
    for file_path in sorted(report.files.keys()):
        fc = report.files[file_path]
        print(f"\n  {file_path}")
        print(f"    Statement: {fc.covered_line_count}/{fc.executable_line_count}"
              f" ({fc.statement_coverage_pct:.1f}%)")
        if fc.branch_count > 0:
            print(f"    Decision:  {fc.branches_fully_covered}/{fc.branch_count}"
                  f" ({fc.decision_coverage_pct:.1f}%)")
        if fc.function_count > 0:
            print(f"    Function:  {fc.functions_called}/{fc.function_count}")

    # Overall
    print(f"\n{'─' * 72}")
    print(f"  OVERALL STATEMENT COVERAGE: "
          f"{report.total_covered_lines}/{report.total_executable_lines}"
          f" ({report.overall_statement_coverage_pct:.1f}%)")
    if report.total_branches > 0:
        print(f"  OVERALL DECISION COVERAGE:  "
              f"{report.total_branches_covered}/{report.total_branches}"
              f" ({report.overall_decision_coverage_pct:.1f}%)")
    print(f"  OVERALL FUNCTION COVERAGE:  "
          f"{report.total_functions_called}/{report.total_functions}"
          f" ({report.overall_function_coverage_pct:.1f}%)")
    print("=" * 72)
