"""
Tests for rvcov.elf_parser module.

Since we cannot generate real ELF files in tests (no RISC-V cross-compiler),
we focus on testing the data structures, B-immediate decoding, path normalization,
map file parsing, and AddressMap operations.
"""

import os
import struct
import tempfile

import pytest

from rvcov.elf_parser import (
    AddressMap,
    BranchInfo,
    FunctionInfo,
    SourceLine,
    _decode_b_immediate,
    _normalize_path,
    parse_map_file,
)


# ─── SourceLine ───────────────────────────────────────────────────────────────


class TestSourceLine:
    """Tests for SourceLine dataclass."""

    def test_creation(self):
        sl = SourceLine(file="main.c", line=42, column=5)
        assert sl.file == "main.c"
        assert sl.line == 42
        assert sl.column == 5

    def test_default_column(self):
        sl = SourceLine(file="main.c", line=1)
        assert sl.column == 0

    def test_hash_same_file_line(self):
        a = SourceLine(file="main.c", line=10, column=0)
        b = SourceLine(file="main.c", line=10, column=5)
        # Hash only depends on (file, line), not column
        assert hash(a) == hash(b)

    def test_hash_different_lines(self):
        a = SourceLine(file="main.c", line=10)
        b = SourceLine(file="main.c", line=11)
        assert hash(a) != hash(b)

    def test_equality_ignores_column(self):
        a = SourceLine(file="main.c", line=10, column=0)
        b = SourceLine(file="main.c", line=10, column=8)
        assert a == b

    def test_inequality_different_file(self):
        a = SourceLine(file="main.c", line=10)
        b = SourceLine(file="uart.c", line=10)
        assert a != b

    def test_inequality_different_line(self):
        a = SourceLine(file="main.c", line=10)
        b = SourceLine(file="main.c", line=20)
        assert a != b

    def test_repr(self):
        sl = SourceLine(file="src/main.c", line=42)
        assert repr(sl) == "src/main.c:42"

    def test_usable_in_sets(self):
        s = {SourceLine("a.c", 1), SourceLine("a.c", 1), SourceLine("a.c", 2)}
        assert len(s) == 2

    def test_usable_as_dict_key(self):
        d = {SourceLine("a.c", 1): "first"}
        d[SourceLine("a.c", 1)] = "second"
        assert len(d) == 1
        assert d[SourceLine("a.c", 1)] == "second"


# ─── FunctionInfo ─────────────────────────────────────────────────────────────


class TestFunctionInfo:
    def test_creation(self):
        f = FunctionInfo("main", "main.c", 10, 50, 0x80000000, 0x80000100)
        assert f.name == "main"
        assert f.file == "main.c"
        assert f.start_line == 10
        assert f.end_line == 50
        assert f.low_pc == 0x80000000
        assert f.high_pc == 0x80000100

    def test_address_range(self):
        f = FunctionInfo("foo", "foo.c", 1, 10, 0x1000, 0x1040)
        assert f.high_pc - f.low_pc == 0x40


# ─── BranchInfo ───────────────────────────────────────────────────────────────


class TestBranchInfo:
    def test_conditional_branch(self):
        b = BranchInfo(
            address=0x80000008,
            source=SourceLine("main.c", 12),
            branch_type="conditional",
            target_address=0x80000020,
            is_conditional=True,
        )
        assert b.is_conditional is True
        assert b.branch_type == "conditional"
        assert b.target_address == 0x80000020

    def test_unconditional_branch(self):
        b = BranchInfo(
            address=0x80000100,
            source=SourceLine("main.c", 50),
            branch_type="unconditional",
            is_conditional=False,
        )
        assert b.is_conditional is False
        assert b.target_address == 0  # default


# ─── AddressMap ───────────────────────────────────────────────────────────────


class TestAddressMap:
    def test_empty(self):
        am = AddressMap()
        assert len(am.addr_to_source) == 0
        assert len(am.source_to_addrs) == 0
        assert len(am.functions) == 0
        assert len(am.branches) == 0
        assert len(am.executable_addrs) == 0

    def test_add_mapping(self):
        am = AddressMap()
        sl = SourceLine("main.c", 10)
        am.add_mapping(0x80000000, sl)
        assert am.addr_to_source[0x80000000] == sl
        assert 0x80000000 in am.source_to_addrs[sl]
        assert "main.c" in am.source_files
        assert 10 in am.executable_lines["main.c"]

    def test_multiple_addrs_same_line(self):
        am = AddressMap()
        sl = SourceLine("main.c", 10)
        am.add_mapping(0x80000000, sl)
        am.add_mapping(0x80000004, sl)
        assert len(am.source_to_addrs[sl]) == 2
        assert 0x80000000 in am.source_to_addrs[sl]
        assert 0x80000004 in am.source_to_addrs[sl]

    def test_different_files(self):
        am = AddressMap()
        am.add_mapping(0x1000, SourceLine("a.c", 1))
        am.add_mapping(0x2000, SourceLine("b.c", 1))
        assert am.source_files == {"a.c", "b.c"}
        assert "a.c" in am.executable_lines
        assert "b.c" in am.executable_lines

    def test_fixture_integrity(self, sample_address_map):
        am = sample_address_map
        # 11 (main) + 6 (helper) + 6 (unused) = 23 mappings
        assert len(am.addr_to_source) == 23
        assert len(am.functions) == 3
        assert len(am.branches) == 3
        assert "src/main.c" in am.source_files


# ─── B-Immediate Decoding ────────────────────────────────────────────────────


class TestBImmediateDecode:
    """Tests for RISC-V B-type immediate decoding."""

    def _encode_b_type(self, imm: int, funct3=0, rs1=0, rs2=0) -> int:
        """Helper: encode a B-type instruction word from an immediate."""
        # Ensure imm is in 2's complement 13-bit range
        if imm < 0:
            imm = imm & 0x1FFF  # 13-bit mask

        imm12 = (imm >> 12) & 0x1
        imm11 = (imm >> 11) & 0x1
        imm10_5 = (imm >> 5) & 0x3F
        imm4_1 = (imm >> 1) & 0xF

        word = (
            (imm12 << 31)
            | (imm10_5 << 25)
            | (rs2 << 20)
            | (rs1 << 15)
            | (funct3 << 12)
            | (imm4_1 << 8)
            | (imm11 << 7)
            | 0b1100011  # BRANCH opcode
        )
        return word

    def test_positive_offset(self):
        """BEQ with +8 offset."""
        word = self._encode_b_type(8)
        assert _decode_b_immediate(word) == 8

    def test_larger_positive_offset(self):
        """BNE with +256 offset."""
        word = self._encode_b_type(256)
        assert _decode_b_immediate(word) == 256

    def test_negative_offset(self):
        """BLT with -16 offset (backward branch, e.g. loop)."""
        word = self._encode_b_type(-16)
        assert _decode_b_immediate(word) == -16

    def test_larger_negative_offset(self):
        """BGE with -128 offset."""
        word = self._encode_b_type(-128)
        assert _decode_b_immediate(word) == -128

    def test_zero_offset(self):
        """Branch with 0 offset (infinite loop)."""
        word = self._encode_b_type(0)
        assert _decode_b_immediate(word) == 0

    def test_max_positive(self):
        """Maximum positive B-immediate: +4094."""
        word = self._encode_b_type(4094)
        assert _decode_b_immediate(word) == 4094

    def test_max_negative(self):
        """Maximum negative B-immediate: -4096."""
        word = self._encode_b_type(-4096)
        assert _decode_b_immediate(word) == -4096

    def test_roundtrip_various(self):
        """Test encode → decode roundtrip for many values."""
        test_values = [2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4094,
                       -2, -4, -8, -16, -32, -64, -128, -256, -512, -1024, -2048, -4096]
        for val in test_values:
            word = self._encode_b_type(val)
            decoded = _decode_b_immediate(word)
            assert decoded == val, f"Roundtrip failed for {val}: got {decoded}"


# ─── Path Normalization ──────────────────────────────────────────────────────


class TestNormalizePath:
    def test_absolute_unchanged(self):
        result = _normalize_path("/home/user/src/main.c")
        assert result == "/home/user/src/main.c"

    def test_relative_with_source_root(self):
        result = _normalize_path("main.c", source_root="/home/user/src")
        assert result == os.path.normpath("/home/user/src/main.c")

    def test_relative_without_source_root(self):
        result = _normalize_path("src/main.c")
        assert result == os.path.normpath("src/main.c")

    def test_dotdot_normalization(self):
        result = _normalize_path("/a/b/../c/main.c")
        assert result == os.path.normpath("/a/c/main.c")


# ─── Map File Parser ─────────────────────────────────────────────────────────


class TestMapFileParser:
    def test_parse_simple_map(self, tmp_path):
        map_content = """\
 0x80000000 0x100 _start
 0x80000100 0x200 main
 0x80000300 0x50  helper
"""
        map_file = tmp_path / "firmware.map"
        map_file.write_text(map_content)

        symbols = parse_map_file(str(map_file))
        assert "_start" in symbols
        assert symbols["_start"] == (0x80000000, 0x100)
        assert symbols["main"] == (0x80000100, 0x200)
        assert symbols["helper"] == (0x80000300, 0x50)

    def test_parse_decimal_size(self, tmp_path):
        map_content = " 0x1000 256 my_func\n"
        map_file = tmp_path / "test.map"
        map_file.write_text(map_content)

        symbols = parse_map_file(str(map_file))
        assert symbols["my_func"] == (0x1000, 256)

    def test_parse_empty_map(self, tmp_path):
        map_file = tmp_path / "empty.map"
        map_file.write_text("")

        symbols = parse_map_file(str(map_file))
        assert len(symbols) == 0

    def test_parse_with_noise_lines(self, tmp_path):
        map_content = """\
Memory Configuration
Name     Origin  Length
ROM      0x0000  0x10000

.text 0x80000000 0x100 main
some random noise
 0x80000100 0x50 uart_init
"""
        map_file = tmp_path / "noisy.map"
        map_file.write_text(map_content)

        symbols = parse_map_file(str(map_file))
        assert "uart_init" in symbols
