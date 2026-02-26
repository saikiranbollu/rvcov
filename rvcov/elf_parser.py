"""
ELF/DWARF Parser Module

Parses ELF files with DWARF debug information to build:
  - Address-to-source-line mapping (for statement coverage)
  - Branch instruction detection and mapping (for decision coverage)
  - Function boundary information

Uses pyelftools to parse ELF and DWARF sections.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from elftools.elf.elffile import ELFFile
from elftools.dwarf.descriptions import describe_form_class


@dataclass
class SourceLine:
    """Represents a single source line mapped from DWARF."""
    file: str           # Absolute or relative source file path
    line: int           # Line number (1-based)
    column: int = 0     # Column number (0 = unknown)

    def __hash__(self):
        return hash((self.file, self.line))

    def __eq__(self, other):
        return isinstance(other, SourceLine) and self.file == other.file and self.line == other.line

    def __repr__(self):
        return f"{self.file}:{self.line}"


@dataclass
class FunctionInfo:
    """Represents a function extracted from DWARF."""
    name: str
    file: str
    start_line: int
    end_line: int
    low_pc: int
    high_pc: int


@dataclass
class BranchInfo:
    """Represents a branch/decision point in the code."""
    address: int            # PC address of the branch instruction
    source: SourceLine      # Source location
    branch_type: str        # "conditional", "unconditional", "call"
    target_address: int = 0 # Branch target address
    # For decision coverage: both taken and not-taken must be hit
    is_conditional: bool = False


@dataclass
class AddressMap:
    """Complete address-to-source mapping extracted from an ELF file."""
    # Core mappings
    addr_to_source: Dict[int, SourceLine] = field(default_factory=dict)
    source_to_addrs: Dict[SourceLine, Set[int]] = field(default_factory=dict)

    # Function info
    functions: List[FunctionInfo] = field(default_factory=list)

    # Branch/decision points
    branches: Dict[int, BranchInfo] = field(default_factory=dict)

    # All executable addresses (from .text section)
    executable_addrs: Set[int] = field(default_factory=set)

    # All unique source files
    source_files: Set[str] = field(default_factory=set)

    # All source lines that have executable code
    executable_lines: Dict[str, Set[int]] = field(default_factory=dict)

    def add_mapping(self, addr: int, source: SourceLine):
        """Add an address-to-source mapping."""
        self.addr_to_source[addr] = source
        if source not in self.source_to_addrs:
            self.source_to_addrs[source] = set()
        self.source_to_addrs[source].add(addr)
        self.source_files.add(source.file)
        if source.file not in self.executable_lines:
            self.executable_lines[source.file] = set()
        self.executable_lines[source.file].add(source.line)


def parse_elf(elf_path: str, source_root: Optional[str] = None) -> AddressMap:
    """
    Parse an ELF file with DWARF debug info and build address mappings.

    Args:
        elf_path: Path to the ELF file (compiled with -g)
        source_root: Optional root path for resolving relative source paths

    Returns:
        AddressMap with all extracted information
    """
    addr_map = AddressMap()

    with open(elf_path, 'rb') as f:
        elf = ELFFile(f)

        if not elf.has_dwarf_info():
            raise ValueError(
                f"ELF file '{elf_path}' has no DWARF debug info. "
                "Recompile with -g flag."
            )

        dwarf = elf.get_dwarf_info()

        # 1. Extract line number program (address-to-line mappings)
        _extract_line_info(dwarf, addr_map, source_root)

        # 2. Extract function information from DIEs
        _extract_function_info(dwarf, addr_map, source_root)

        # 3. Find branch instructions by analyzing .text section
        _extract_branches(elf, addr_map)

        # 4. Collect all executable addresses from .text
        _collect_executable_addrs(elf, addr_map)

    return addr_map


def _normalize_path(path: str, source_root: Optional[str] = None) -> str:
    """Normalize a source file path."""
    if source_root and not os.path.isabs(path):
        path = os.path.join(source_root, path)
    # Normalize but keep relative if no source_root
    path = os.path.normpath(path)
    return path


def _extract_line_info(dwarf, addr_map: AddressMap, source_root: Optional[str]):
    """Extract address-to-line mapping from DWARF line number program."""
    for cu in dwarf.iter_CUs():
        line_program = dwarf.line_program_for_CU(cu)
        if line_program is None:
            continue

        # Build file table (maps file index to file path)
        file_table = _build_file_table(line_program, source_root)

        # The line program is a state machine. Walk through entries.
        lp_entries = line_program.get_entries()
        for entry in lp_entries:
            state = entry.state
            if state is None:
                continue

            # Skip entries with no file or line
            if state.file == 0 or state.line == 0:
                continue

            # Skip end-of-sequence markers
            if state.end_sequence:
                continue

            file_path = file_table.get(state.file, f"<unknown file {state.file}>")
            source = SourceLine(
                file=file_path,
                line=state.line,
                column=state.column
            )
            addr_map.add_mapping(state.address, source)


def _build_file_table(line_program, source_root: Optional[str]) -> Dict[int, str]:
    """Build file index to file path mapping from DWARF line program header."""
    file_table = {}

    lp_header = line_program.header
    file_entries = lp_header.get("file_entry", [])

    # Get include directories
    include_dirs = lp_header.get("include_directory", [])

    for i, file_entry in enumerate(file_entries, start=1):
        file_name = file_entry.name
        if isinstance(file_name, bytes):
            file_name = file_name.decode('utf-8', errors='replace')

        dir_index = file_entry.dir_index
        if dir_index > 0 and dir_index <= len(include_dirs):
            dir_name = include_dirs[dir_index - 1]
            if isinstance(dir_name, bytes):
                dir_name = dir_name.decode('utf-8', errors='replace')
            file_path = os.path.join(dir_name, file_name)
        else:
            file_path = file_name

        file_table[i] = _normalize_path(file_path, source_root)

    return file_table


def _extract_function_info(dwarf, addr_map: AddressMap, source_root: Optional[str]):
    """Extract function boundaries and names from DWARF DIEs."""
    for cu in dwarf.iter_CUs():
        for die in cu.iter_DIEs():
            if die.tag != 'DW_TAG_subprogram':
                continue

            # Get function name
            name = None
            if 'DW_AT_name' in die.attributes:
                name = die.attributes['DW_AT_name'].value
                if isinstance(name, bytes):
                    name = name.decode('utf-8', errors='replace')

            if name is None:
                continue

            # Get address range
            low_pc = None
            high_pc = None
            if 'DW_AT_low_pc' in die.attributes:
                low_pc = die.attributes['DW_AT_low_pc'].value
            if 'DW_AT_high_pc' in die.attributes:
                high_pc_attr = die.attributes['DW_AT_high_pc']
                high_pc_class = describe_form_class(high_pc_attr.form)
                if high_pc_class == 'constant':
                    # high_pc is an offset from low_pc
                    high_pc = low_pc + high_pc_attr.value
                else:
                    high_pc = high_pc_attr.value

            if low_pc is None:
                continue

            # Get source file and line
            file_path = "<unknown>"
            start_line = 0
            end_line = 0

            if 'DW_AT_decl_file' in die.attributes:
                file_idx = die.attributes['DW_AT_decl_file'].value
                # Resolve file from line program
                line_program = dwarf.line_program_for_CU(cu)
                if line_program:
                    ft = _build_file_table(line_program, source_root)
                    file_path = ft.get(file_idx, file_path)

            if 'DW_AT_decl_line' in die.attributes:
                start_line = die.attributes['DW_AT_decl_line'].value

            # Estimate end line from address range
            if high_pc:
                # Find the highest source line within this function's address range
                end_line = start_line
                for addr, src in addr_map.addr_to_source.items():
                    if low_pc <= addr < high_pc and src.file == file_path:
                        end_line = max(end_line, src.line)

            func = FunctionInfo(
                name=name,
                file=file_path,
                start_line=start_line,
                end_line=end_line if end_line > start_line else start_line,
                low_pc=low_pc,
                high_pc=high_pc if high_pc else low_pc,
            )
            addr_map.functions.append(func)


# RISC-V branch opcodes (lower 7 bits of the instruction)
_RV_BRANCH_OPCODE = 0b1100011  # BEQ, BNE, BLT, BGE, BLTU, BGEU
_RV_JAL_OPCODE = 0b1101111     # JAL
_RV_JALR_OPCODE = 0b1100111    # JALR

# RISC-V compressed branch opcodes (for C extension)
_RV_C_BEQZ = 0b110  # C.BEQZ (bits [15:13] of 16-bit instruction)
_RV_C_BNEZ = 0b111  # C.BNEZ


def _extract_branches(elf, addr_map: AddressMap):
    """
    Analyze .text section to find branch instructions for decision coverage.
    Supports both RV32 and RV64, and compressed (C) extension.
    """
    text_section = elf.get_section_by_name('.text')
    if text_section is None:
        return

    data = text_section.data()
    base_addr = text_section['sh_addr']

    offset = 0
    while offset < len(data):
        addr = base_addr + offset

        # Check if this address has a source mapping (skip if not)
        source = addr_map.addr_to_source.get(addr)

        # Check for compressed instruction (16-bit) - low 2 bits != 0b11
        if offset + 1 < len(data):
            half = int.from_bytes(data[offset:offset+2], 'little')
            if (half & 0x3) != 0x3:
                # 16-bit compressed instruction
                if source:
                    funct3 = (half >> 13) & 0x7
                    op = half & 0x3
                    if op == 0x1 and funct3 in (_RV_C_BEQZ, _RV_C_BNEZ):
                        branch = BranchInfo(
                            address=addr,
                            source=source,
                            branch_type="conditional",
                            is_conditional=True,
                        )
                        addr_map.branches[addr] = branch
                offset += 2
                continue

        # 32-bit instruction
        if offset + 3 < len(data):
            word = int.from_bytes(data[offset:offset+4], 'little')
            opcode = word & 0x7F

            if source:
                if opcode == _RV_BRANCH_OPCODE:
                    # Conditional branch: extract B-immediate for target
                    imm = _decode_b_immediate(word)
                    branch = BranchInfo(
                        address=addr,
                        source=source,
                        branch_type="conditional",
                        target_address=addr + imm,
                        is_conditional=True,
                    )
                    addr_map.branches[addr] = branch
                elif opcode == _RV_JAL_OPCODE:
                    # Could be a function call (JAL ra, offset) or unconditional jump
                    rd = (word >> 7) & 0x1F
                    if rd == 0:
                        # JAL x0, offset = unconditional jump (tail call or goto)
                        branch = BranchInfo(
                            address=addr,
                            source=source,
                            branch_type="unconditional",
                            is_conditional=False,
                        )
                        addr_map.branches[addr] = branch
            offset += 4
        else:
            break


def _decode_b_immediate(word: int) -> int:
    """Decode B-type immediate from a RISC-V instruction word."""
    # B-type: imm[12|10:5|4:1|11]
    imm12 = (word >> 31) & 0x1
    imm10_5 = (word >> 25) & 0x3F
    imm4_1 = (word >> 8) & 0xF
    imm11 = (word >> 7) & 0x1

    imm = (imm12 << 12) | (imm11 << 11) | (imm10_5 << 5) | (imm4_1 << 1)

    # Sign-extend from 13 bits
    if imm12:
        imm |= 0xFFFFE000
        imm = imm - 0x100000000  # Convert to signed

    return imm


def _collect_executable_addrs(elf, addr_map: AddressMap):
    """Collect all addresses in executable sections."""
    for section in elf.iter_sections():
        if section['sh_flags'] & 0x4:  # SHF_EXECINSTR
            base = section['sh_addr']
            size = section['sh_size']
            for offset in range(0, size, 2):  # 2-byte aligned for C extension
                addr_map.executable_addrs.add(base + offset)


def parse_map_file(map_path: str) -> Dict[str, Tuple[int, int]]:
    """
    Parse a linker map file to extract symbol addresses.
    Returns dict of symbol_name -> (address, size).

    This is a supplementary parser for cases where DWARF info is incomplete.
    """
    symbols = {}
    import re

    with open(map_path, 'r') as f:
        for line in f:
            # Common map file format: address size symbol
            match = re.match(
                r'\s*(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+|\d+)\s+(\S+)',
                line
            )
            if match:
                addr = int(match.group(1), 16)
                try:
                    size = int(match.group(2), 0)
                except ValueError:
                    size = 0
                name = match.group(3)
                symbols[name] = (addr, size)

    return symbols
