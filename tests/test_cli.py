"""
Tests for rvcov.cli module.

Tests argument parsing, command dispatch, and error handling.
Since we can't easily test with real ELF files, we focus on:
  - Parser construction and help text
  - trace-cmd command output
  - Error paths
"""

import subprocess
import sys

import pytest


# ─── CLI invocation helper ────────────────────────────────────────────────────


def run_cli(*args, expect_fail=False):
    """Run rvcov CLI as a subprocess and return (returncode, stdout, stderr)."""
    result = subprocess.run(
        [sys.executable, "-m", "rvcov.cli"] + list(args),
        capture_output=True,
        text=True,
        timeout=10,
    )
    if not expect_fail:
        # Don't assert success — some commands may fail intentionally
        pass
    return result.returncode, result.stdout, result.stderr


# ─── Basic CLI ────────────────────────────────────────────────────────────────


class TestCLIBasic:
    def test_no_args_shows_help(self):
        rc, stdout, stderr = run_cli()
        # Should print help and exit with non-zero (no command given)
        assert rc != 0 or "usage" in (stdout + stderr).lower()

    def test_help_flag(self):
        rc, stdout, stderr = run_cli("--help")
        assert rc == 0
        combined = stdout + stderr
        assert "rvcov" in combined
        assert "analyze" in combined
        assert "trace-cmd" in combined
        assert "run" in combined

    def test_version_flag(self):
        rc, stdout, stderr = run_cli("--version")
        assert rc == 0
        assert "0.1.0" in stdout + stderr

    def test_analyze_help(self):
        rc, stdout, stderr = run_cli("analyze", "--help")
        assert rc == 0
        combined = stdout + stderr
        assert "--elf" in combined
        assert "--trace" in combined
        assert "--format" in combined

    def test_trace_cmd_help(self):
        rc, stdout, stderr = run_cli("trace-cmd", "--help")
        assert rc == 0
        assert "--simulator" in stdout + stderr

    def test_run_help(self):
        rc, stdout, stderr = run_cli("run", "--help")
        assert rc == 0
        assert "--timeout" in stdout + stderr


# ─── trace-cmd command ────────────────────────────────────────────────────────


class TestTraceCmdCommand:
    def test_qemu_command(self):
        rc, stdout, stderr = run_cli("trace-cmd", "--elf", "test.elf", "--simulator", "qemu")
        assert rc == 0
        output = stdout + stderr
        assert "qemu-system-riscv" in output
        assert "test.elf" in output

    def test_spike_command(self):
        rc, stdout, stderr = run_cli("trace-cmd", "--elf", "test.elf", "--simulator", "spike")
        assert rc == 0
        output = stdout + stderr
        assert "spike" in output
        assert "test.elf" in output

    def test_custom_machine(self):
        rc, stdout, stderr = run_cli(
            "trace-cmd", "--elf", "test.elf",
            "--simulator", "qemu", "--machine", "sifive_u",
        )
        assert rc == 0
        assert "sifive_u" in stdout + stderr

    def test_custom_trace_output(self):
        rc, stdout, stderr = run_cli(
            "trace-cmd", "--elf", "test.elf",
            "--trace-output", "my_trace.log",
        )
        assert rc == 0
        assert "my_trace.log" in stdout + stderr


# ─── analyze command — error paths ────────────────────────────────────────────


class TestAnalyzeErrors:
    def test_missing_elf(self):
        rc, stdout, stderr = run_cli("analyze", "--trace", "trace.log", expect_fail=True)
        assert rc != 0

    def test_missing_trace(self):
        rc, stdout, stderr = run_cli("analyze", "--elf", "firmware.elf", expect_fail=True)
        assert rc != 0

    def test_nonexistent_elf(self):
        rc, stdout, stderr = run_cli(
            "analyze", "--elf", "/nonexistent/firmware.elf",
            "--trace", "/nonexistent/trace.log",
            expect_fail=True,
        )
        assert rc != 0


# ─── run command — error paths ────────────────────────────────────────────────


class TestRunErrors:
    def test_missing_elf(self):
        rc, stdout, stderr = run_cli("run", expect_fail=True)
        assert rc != 0

    def test_nonexistent_elf(self):
        rc, stdout, stderr = run_cli(
            "run", "--elf", "/nonexistent/firmware.elf",
            "--simulator", "qemu",
            expect_fail=True,
        )
        # Should fail because QEMU/ELF doesn't exist
        assert rc != 0
